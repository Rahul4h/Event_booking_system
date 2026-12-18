from datetime import datetime,timedelta,timezone
from contextlib import asynccontextmanager
import asyncio,hashlib,hmac,json,secrets
from fastapi import FastAPI,Depends,HTTPException,Request,Header
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from fastapi.security import HTTPBearer,HTTPAuthorizationCredentials
from sqlalchemy.orm import Session
from sqlalchemy import select,func,case
from sqlalchemy.exc import IntegrityError
from redis.exceptions import RedisError
from starlette.responses import JSONResponse
from pwdlib import PasswordHash
from pydantic import BaseModel,EmailStr,Field,field_validator
import jwt
from jwt.exceptions import InvalidTokenError
from .config import SECRET_KEY,RESERVATION_HOURS,ORGANIZER_PASSWORD,ADMIN_BOOTSTRAP_KEY,RATE_LIMIT_PER_SECOND,APP_ENV
from .models import Base,engine,SessionLocal,now,User,OrganizerCredential,Customer,Event,Ticket,Promo,Booking,PromoRedemption,Refund,IdempotencyRecord
from .cache import state

passwords=PasswordHash.recommended()
CACHE_TTL=86400; OTP_TTL=60; JWT_ALGORITHM='HS256'; bearer=HTTPBearer(auto_error=False)
def normalize_dt(value):return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
def refund_percent(purchased_at,event_at,requested_at):
    if normalize_dt(event_at).date()<=normalize_dt(requested_at).date():return 0
    return 90 if (normalize_dt(requested_at)-normalize_dt(purchased_at)).total_seconds()<=6*3600 else 70
def _seed():
    if APP_ENV=='production':
        if len(SECRET_KEY)<32 or SECRET_KEY in ('local-dev-only-change-me','generate-a-long-random-secret-before-deploying') or len(ADMIN_BOOTSTRAP_KEY)<32 or ADMIN_BOOTSTRAP_KEY in ('change-this-admin-bootstrap-key','replace-with-a-long-private-bootstrap-key') or len(ORGANIZER_PASSWORD)<12 or ORGANIZER_PASSWORD=='rahul1234':raise RuntimeError('Set strong SECRET_KEY, ADMIN_BOOTSTRAP_KEY, and ORGANIZER_PASSWORD in production')
        state.client.ping()
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        organizer=db.scalar(select(User).where(User.role=='organizer').order_by(User.id).limit(1))
        if not organizer:
            organizer=User(name='Organizer',email='shared-organizer@local.invalid',password_hash='',role='organizer');db.add(organizer);db.flush()
        cred=db.get(OrganizerCredential,1)
        if not cred:
            cred=OrganizerCredential(id=1,password_hash=passwords.hash(ORGANIZER_PASSWORD));db.add(cred);db.flush()
        organizer.password_hash=cred.password_hash
        db.commit()
def _expire_rows(db):
    rows=db.scalars(select(Booking).where(Booking.status=='reserved',Booking.reservation_expires_at<=now()).with_for_update()).all();emails=set()
    for b in rows:
        b.status='expired';b.payment_status='deposit_forfeited';emails.add(b.customer_email)
        for t in db.scalars(select(Ticket).where(Ticket.booking_id==b.id)).all():t.situation='available';t.booking_id=None
    return emails
def _expire(db):
    if engine.dialect.name=='sqlite':db.connection().exec_driver_sql('BEGIN IMMEDIATE')
    emails=_expire_rows(db);db.commit()
    for email in emails:_refresh_customer_cache(email)
async def expiry_worker():
    while True:
        await asyncio.sleep(15)
        try:
            with SessionLocal() as db:_expire(db)
        except Exception as exc:print('reservation expiry worker error:',type(exc).__name__)
@asynccontextmanager
async def lifespan(app):
    _seed()
    task=asyncio.create_task(expiry_worker())
    yield
    task.cancel()
    try:await task
    except asyncio.CancelledError:pass
app=FastAPI(title='CoreCraft Event Ticketing API',version='2.0.0',lifespan=lifespan)
app.mount('/static',StaticFiles(directory='static'),name='static')
@app.exception_handler(RedisError)
async def redis_unavailable(request,exc):return JSONResponse({'detail':'Ticket state service temporarily unavailable'},status_code=503,headers={'Retry-After':'1'})
@app.middleware('http')
async def rate_limit_middleware(request:Request,call_next):
    if request.url.path.startswith('/api/'):
        ip=request.client.host if request.client else 'unknown'
        allowed,wait=await asyncio.to_thread(state.rate_limit,ip)
        if not allowed:return _json_error(429,'Rate limit exceeded; maximum 40 requests/second',{'Retry-After':str(max(1,(wait+999)//1000))})
    return await call_next(request)
def _json_error(code,message,headers=None):
    from starlette.responses import JSONResponse
    return JSONResponse({'detail':message},status_code=code,headers=headers or {})
@app.get('/',include_in_schema=False)
def home():return FileResponse('static/index.html')
def get_db():
    db=SessionLocal()
    try:yield db
    finally:db.close()
def _credential_version(cred):return int(normalize_dt(cred.updated_at).timestamp()*1_000_000)
def _token(subject,role,ttl_hours=8,credential_version=None):
    claims={'sub':str(subject),'role':role,'exp':now()+timedelta(hours=ttl_hours)}
    if credential_version is not None:claims['credential_version']=credential_version
    return jwt.encode(claims,SECRET_KEY,algorithm=JWT_ALGORITHM)
def _claims(creds):
    if not creds:raise HTTPException(401,'Authentication required')
    try:return jwt.decode(creds.credentials,SECRET_KEY,algorithms=[JWT_ALGORITHM])
    except (InvalidTokenError,KeyError):raise HTTPException(401,'Invalid or expired token')
def user_dep(creds:HTTPAuthorizationCredentials|None=Depends(bearer),db:Session=Depends(get_db)):
    c=_claims(creds)
    if c.get('role') not in ('organizer','admin'):raise HTTPException(403,'Organizer or admin role required')
    try:u=db.get(User,int(c['sub']))
    except (ValueError,TypeError):u=None
    if not u or u.role!=c['role']:raise HTTPException(401,'Account is no longer active')
    if u.role=='organizer':
        cred=db.get(OrganizerCredential,1)
        if not cred or c.get('credential_version')!=_credential_version(cred):raise HTTPException(401,'Organizer password changed; sign in again')
    return u
def role(*roles):
    def check(u:User=Depends(user_dep)):
        if u.role not in roles:raise HTTPException(403,'Insufficient role')
        return u
    return check
def customer_email_dep(creds:HTTPAuthorizationCredentials|None=Depends(bearer)):
    c=_claims(creds)
    if c.get('role')!='customer':raise HTTPException(403,'Customer session required')
    email=state.get('customer_session:'+str(c.get('sub')))
    if not isinstance(email,str):raise HTTPException(401,'Customer session expired; verify a current OTP')
    return email

def _otp_digest(email,code):return hmac.new(SECRET_KEY.encode(),(email+'|'+code).encode(),hashlib.sha256).hexdigest()
def _issue_otp(email):
    key='otp:'+email
    for _ in range(3):
        current=state.get_with_ttl(key)
        if current and isinstance(current[0],dict) and current[0].get('code'):
            return str(current[0]['code']),max(1,(current[1]+999)//1000)
        code=f'{secrets.randbelow(1_000_000):06d}'
        if state.set_if_absent(key,{'digest':_otp_digest(email,code),'code':code},OTP_TTL):return code,OTP_TTL
    raise HTTPException(503,'Unable to issue a customer OTP; retry with the same Idempotency-Key')
def _booking_view(b,e):
    return {'id':b.id,'event':e.title,'event_id':e.id,'event_date':normalize_dt(e.event_date).isoformat(),'sales_end':normalize_dt(e.sales_end).isoformat(),'ticket_type':b.ticket_type,'quantity':b.quantity,'total':b.subtotal-b.discount,'deposit_paid':b.deposit_paid,'status':b.status,'payment_status':b.payment_status,'cancel_allowed':b.status in ('confirmed','reserved') and normalize_dt(e.event_date).date()>now().date()}
def _refresh_customer_cache(email):
    with SessionLocal() as db:
        customer=db.get(Customer,email)
        if not customer:return
        rows=db.scalars(select(Booking).where(Booking.customer_email==email).order_by(Booking.created_at.desc())).all()
        bookings=[]
        for b in rows:
            event=db.get(Event,b.event_id)
            if event:bookings.append(_booking_view(b,event))
        state.put('customer:'+email,{'name':customer.name,'email':customer.email,'phone':customer.phone,'bookings':bookings},CACHE_TTL)

def _cache_customer(email):
    cached=state.get('customer:'+email)
    if isinstance(cached,dict) and isinstance(cached.get('bookings'),list):return cached
    _refresh_customer_cache(email)
    return state.get('customer:'+email)
def _lock_event(db,event_id):
    query=select(Event).where(Event.id==event_id)
    if engine.dialect.name!='sqlite':query=query.with_for_update()
    return db.scalar(query)
class AdminRegister(BaseModel):name:str=Field(min_length=2,max_length=100);email:EmailStr;password:str=Field(min_length=12);bootstrap_key:str=Field(min_length=8)
class AdminLogin(BaseModel):email:EmailStr;password:str
class OrganizerLogin(BaseModel):password:str=Field(min_length=1,max_length=200)
class SetOrganizerPassword(BaseModel):password:str=Field(min_length=12,max_length=200)
class CustomerIn(BaseModel):
    name:str=Field(min_length=2,max_length=100)
    email:EmailStr
    phone:str=Field(min_length=7,max_length=32)
    @field_validator('email')
    @classmethod
    def normalize_email(cls,v):return v.strip().lower()
class EventIn(BaseModel):title:str=Field(min_length=2,max_length=180);description:str='';venue:str=Field(min_length=2,max_length=250);event_date:datetime;sales_end:datetime;total_seats:int=Field(gt=0,le=100000);vip_capacity:int=Field(ge=0);general_capacity:int=Field(ge=0);vip_price:int=Field(ge=0);general_price:int=Field(ge=0)
class PromoIn(BaseModel):event_id:int;code:str=Field(min_length=2,max_length=40);ticket_type:str;discount_percent:int=Field(gt=0,le=100);usage_limit:int=Field(gt=0);expires_at:datetime|None=None
class BookIn(CustomerIn):
    event_id:int
    ticket_type:str
    quantity:int=Field(gt=0,le=20)
    promo_code:str|None=None
    kind:str='book'
    @field_validator('promo_code')
    @classmethod
    def normalize_promo(cls,v):return v.strip().upper() if v else None
class PayIn(BaseModel):amount:int=Field(gt=0)
class CancelIn(BaseModel):reason:str=Field(min_length=3,max_length=300)
class OtpVerify(BaseModel):
    email:EmailStr
    otp:str=Field(pattern=r'^[0-9]{6}$')
    @field_validator('email')
    @classmethod
    def normalize_email(cls,v):return v.strip().lower()

@app.post('/api/admin/register')
def admin_register(data:AdminRegister,db:Session=Depends(get_db)):
    if not hmac.compare_digest(data.bootstrap_key,ADMIN_BOOTSTRAP_KEY):raise HTTPException(403,'Invalid admin bootstrap key')
    if db.scalar(select(User).where(User.email==str(data.email).lower())):raise HTTPException(409,'Email already registered')
    u=User(name=data.name,email=str(data.email).lower(),password_hash=passwords.hash(data.password),role='admin');db.add(u);db.commit();db.refresh(u)
    return {'access_token':_token(u.id,'admin'),'token_type':'bearer','user':{'name':u.name,'role':u.role}}
@app.post('/api/admin/login')
def admin_login(data:AdminLogin,db:Session=Depends(get_db)):
    u=db.scalar(select(User).where(User.email==str(data.email).lower(),User.role=='admin'))
    if not u or not passwords.verify(data.password,u.password_hash):raise HTTPException(401,'Incorrect admin email or password')
    return {'access_token':_token(u.id,'admin'),'token_type':'bearer','user':{'name':u.name,'role':u.role}}
@app.post('/api/organizer/login')
def organizer_login(data:OrganizerLogin,db:Session=Depends(get_db)):
    cred=db.get(OrganizerCredential,1);u=db.scalar(select(User).where(User.role=='organizer').order_by(User.id).limit(1))
    if not cred or not u or not passwords.verify(data.password,cred.password_hash):raise HTTPException(401,'Incorrect organizer password')
    return {'access_token':_token(u.id,'organizer',credential_version=_credential_version(cred)),'token_type':'bearer','user':{'name':'Organizer','role':'organizer'}}
@app.put('/api/admin/organizer-password')
def set_organizer_password(data:SetOrganizerPassword,db:Session=Depends(get_db),u:User=Depends(role('admin'))):
    cred=db.get(OrganizerCredential,1)
    if not cred:cred=OrganizerCredential(id=1,password_hash=passwords.hash(data.password));db.add(cred)
    else:cred.password_hash=passwords.hash(data.password)
    organizer=db.scalar(select(User).where(User.role=='organizer').order_by(User.id).limit(1))
    if organizer:organizer.password_hash=cred.password_hash
    cred.updated_at=now()
    db.commit();return {'updated':True}
@app.get('/api/me')
def me(u:User=Depends(user_dep)):return {'name':u.name,'role':u.role}
@app.get('/api/events')
def events(db:Session=Depends(get_db)):
    _expire(db)
    result=[]
    for e in db.scalars(select(Event).order_by(Event.event_date)).all():
        rem={k:db.scalar(select(func.count(Ticket.id)).where(Ticket.event_id==e.id,Ticket.type==k,Ticket.situation=='available')) or 0 for k in ('vip','general')}
        result.append({'id':e.id,'title':e.title,'description':e.description,'venue':e.venue,'event_date':normalize_dt(e.event_date).isoformat(),'sales_end':normalize_dt(e.sales_end).isoformat(),'total_seats':e.total_seats,'vip_capacity':e.vip_capacity,'general_capacity':e.general_capacity,'vip_price':e.vip_price,'general_price':e.general_price,'available':rem})
    return result
@app.post('/api/events')
def create_event(data:EventIn,db:Session=Depends(get_db),u:User=Depends(role('organizer','admin'))):
    if data.total_seats!=data.vip_capacity+data.general_capacity:raise HTTPException(422,'Total seats must equal VIP plus General capacity')
    if data.sales_end.tzinfo is None or data.event_date.tzinfo is None:raise HTTPException(422,'Dates must include timezone')
    if normalize_dt(data.sales_end)>=normalize_dt(data.event_date) or normalize_dt(data.sales_end)<=now():raise HTTPException(422,'Sales end must be future and before event date')
    e=Event(**data.model_dump(),organizer_id=u.id);db.add(e);db.flush()
    db.add_all([Ticket(event_id=e.id,type='vip') for _ in range(e.vip_capacity)]+[Ticket(event_id=e.id,type='general') for _ in range(e.general_capacity)])
    db.commit();db.refresh(e);return {'id':e.id,'title':e.title,'vip_capacity':e.vip_capacity,'general_capacity':e.general_capacity,'vip_price':e.vip_price,'general_price':e.general_price,'available':{'vip':e.vip_capacity,'general':e.general_capacity}}
@app.post('/api/promos')
def create_promo(data:PromoIn,db:Session=Depends(get_db),u:User=Depends(role('organizer','admin'))):
    if data.ticket_type not in ('vip','general','both'):raise HTTPException(422,'Invalid ticket type')
    if data.expires_at and data.expires_at.tzinfo is None:raise HTTPException(422,'Expiry must include timezone')
    try:
        if engine.dialect.name=='sqlite':db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        e=_lock_event(db,data.event_id)
        if not e or (u.role!='admin' and e.organizer_id!=u.id):raise HTTPException(404,'Event not found')
        existing=db.scalar(select(Promo).where(Promo.event_id==e.id,Promo.code==data.code.strip().upper()))
        if existing:raise HTTPException(409,'That promo code already exists for this event')
        p=Promo(**data.model_dump(exclude={'code'}),code=data.code.strip().upper(),organizer_id=u.id);db.add(p);db.commit();db.refresh(p)
        return {'id':p.id,'event_id':p.event_id,'code':p.code,'ticket_type':p.ticket_type,'discount_percent':p.discount_percent,'usage_limit':p.usage_limit}
    except HTTPException:db.rollback();raise
    except IntegrityError:db.rollback();raise HTTPException(409,'That promo code already exists for this event')
    except Exception:db.rollback();raise
@app.get('/api/promos/check')
def check_promo(event_id:int,ticket_type:str,code:str,db:Session=Depends(get_db)):
    if ticket_type not in ('vip','general'):return {'valid':False,'message':'Choose VIP or General tickets first'}
    p=db.scalar(select(Promo).where(Promo.event_id==event_id,Promo.code==code.strip().upper(),Promo.active==True))
    if not p or p.usage_count>=p.usage_limit or (p.expires_at and normalize_dt(p.expires_at)<=now()) or p.ticket_type not in (ticket_type,'both'):return {'valid':False,'message':'Promo invalid, expired, exhausted, or ticket-incompatible'}
    return {'valid':True,'discount_percent':p.discount_percent,'remaining_uses':p.usage_limit-p.usage_count}

@app.post('/api/bookings/{kind}')
def create_booking(kind:str,data:BookIn,idempotency_key:str=Header(alias='Idempotency-Key',min_length=16,max_length=100),db:Session=Depends(get_db)):
    if kind not in ('book','reserve') or kind!=data.kind or data.ticket_type not in ('vip','general'):raise HTTPException(422,'Invalid booking kind or ticket type')
    email=str(data.email).lower();digest=hashlib.sha256(json.dumps({'event_id':data.event_id,'ticket_type':data.ticket_type,'quantity':data.quantity,'promo':(data.promo_code or '').upper(),'kind':kind,'name':data.name,'phone':data.phone},sort_keys=True).encode()).hexdigest()
    try:
        if engine.dialect.name=='sqlite':db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        expired_emails=_expire_rows(db)
        prior=db.scalar(select(IdempotencyRecord).where(IdempotencyRecord.customer_email==email,IdempotencyRecord.key==idempotency_key))
        if prior:
            if prior.request_hash!=digest:raise HTTPException(409,'Idempotency key was already used for a different purchase')
            b=db.get(Booking,prior.booking_id);e=db.get(Event,b.event_id)
            otp,otp_ttl=_issue_otp(email);_refresh_customer_cache(email)
            db.commit();return {'booking_id':b.id,'status':b.status,'quantity':b.quantity,'amount_paid_now':b.deposit_paid,'remaining_due':b.subtotal-b.discount-b.deposit_paid,'total':b.subtotal-b.discount,'discount':b.discount,'unit_price':b.unit_price,'otp':otp,'otp_expires_seconds':otp_ttl,'reservation_expires_at':normalize_dt(b.reservation_expires_at).isoformat() if b.reservation_expires_at else None,'event':e.title}
        e=_lock_event(db,data.event_id)
        if not e:raise HTTPException(404,'Event not found')
        if now()>=normalize_dt(e.sales_end):raise HTTPException(409,'Ticket sales have ended')
        if kind=='reserve' and (normalize_dt(e.sales_end)-now()).total_seconds()<=86400:raise HTTPException(409,'Reservations are disabled on the final day')
        available=db.scalars(select(Ticket).where(Ticket.event_id==e.id,Ticket.type==data.ticket_type,Ticket.situation=='available').limit(data.quantity)).all()
        if len(available)<data.quantity:raise HTTPException(409,f'Only {len(available)} {data.ticket_type} tickets available')
        customer=db.get(Customer,email)
        if not customer:customer=Customer(email=email,name=data.name,phone=data.phone);db.add(customer);db.flush()
        else:customer.name=data.name;customer.phone=data.phone
        price=e.vip_price if data.ticket_type=='vip' else e.general_price;subtotal=price*data.quantity;discount=0;promo=None
        if data.promo_code:
            pq=select(Promo).where(Promo.event_id==e.id,Promo.code==data.promo_code.upper(),Promo.active==True)
            if engine.dialect.name!='sqlite':pq=pq.with_for_update()
            promo=db.scalar(pq)
            if not promo or promo.ticket_type not in (data.ticket_type,'both') or promo.usage_count>=promo.usage_limit or (promo.expires_at and normalize_dt(promo.expires_at)<=now()):raise HTTPException(409,'Promo invalid, expired, exhausted, or incompatible')
            promo.usage_count+=1;discount=subtotal*promo.discount_percent//100
        total=subtotal-discount;reserved=kind=='reserve';deposit=(total*20+99)//100 if reserved else total
        deadline=normalize_dt(e.sales_end)-timedelta(hours=24)
        if reserved and deadline<=now():raise HTTPException(409,'Reservations are disabled on the final day')
        expires=min(now()+timedelta(hours=RESERVATION_HOURS),deadline) if reserved else None
        b=Booking(customer_email=email,event_id=e.id,ticket_type=data.ticket_type,quantity=data.quantity,unit_price=price,subtotal=subtotal,discount=discount,promo_id=promo.id if promo else None,status='reserved' if reserved else 'confirmed',payment_status='deposit_paid' if reserved else 'paid',deposit_paid=deposit,reservation_expires_at=expires)
        db.add(b);db.flush()
        if promo:db.add(PromoRedemption(promo_id=promo.id,booking_id=b.id,customer_email=email))
        for ticket in available:ticket.situation='reserved' if reserved else 'sold';ticket.booking_id=b.id
        db.add(IdempotencyRecord(customer_email=email,key=idempotency_key,request_hash=digest,booking_id=b.id));db.commit()
        for expired_email in expired_emails:_refresh_customer_cache(expired_email)
        otp,otp_ttl=_issue_otp(email);_refresh_customer_cache(email)
        return {'booking_id':b.id,'status':b.status,'quantity':b.quantity,'amount_paid_now':deposit,'remaining_due':total-deposit,'total':total,'discount':discount,'unit_price':price,'otp':otp,'otp_expires_seconds':otp_ttl,'reservation_expires_at':normalize_dt(expires).isoformat() if expires else None,'event':e.title}
    except HTTPException:db.rollback();raise
    except IntegrityError:
        db.rollback();existing=db.scalar(select(IdempotencyRecord).where(IdempotencyRecord.customer_email==email,IdempotencyRecord.key==idempotency_key))
        if existing:
            if existing.request_hash!=digest:raise HTTPException(409,'Idempotency key reused for different purchase')
            b=db.get(Booking,existing.booking_id);otp,otp_ttl=_issue_otp(email);_refresh_customer_cache(email)
            return {'booking_id':b.id,'status':b.status,'quantity':b.quantity,'total':b.subtotal-b.discount,'discount':b.discount,'unit_price':b.unit_price,'otp':otp,'otp_expires_seconds':otp_ttl,'idempotent_replay':True}
        raise
    except Exception:db.rollback();raise

@app.post('/api/customer/otp/verify')
def verify_customer_otp(data:OtpVerify,request:Request,db:Session=Depends(get_db)):
    email=str(data.email).strip().lower();code=data.otp
    if len(code)!=6 or not code.isdigit():raise HTTPException(401,'Invalid or expired OTP')
    ip=request.client.host if request.client else 'unknown';attempts=state.increment_ttl(f'otp-attempts:{email}:{ip}',60)
    if attempts>5:raise HTTPException(429,'Too many OTP attempts; wait one minute')
    digest=_otp_digest(email,code)
    if not state.consume_field('otp:'+email,'digest',digest):raise HTTPException(401,'Invalid or expired OTP')
    customer=db.get(Customer,email)
    if not customer:raise HTTPException(404,'Customer not found')
    _cache_customer(email);state.delete(f'otp-attempts:{email}:{ip}');sid=secrets.token_urlsafe(32);state.put('customer_session:'+sid,email,CACHE_TTL)
    return {'access_token':_token(sid,'customer',24),'token_type':'bearer','expires_in':CACHE_TTL}
@app.get('/api/customer/bookings')
def customer_bookings(email:str=Depends(customer_email_dep),db:Session=Depends(get_db)):
    cache=_cache_customer(email)
    return {'bookings':cache['bookings']}
@app.post('/api/customer/bookings/{booking_id}/pay')
def pay_reservation(booking_id:int,data:PayIn,email:str=Depends(customer_email_dep),db:Session=Depends(get_db)):
    try:
        if engine.dialect.name=='sqlite':db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        b=db.scalar(select(Booking).where(Booking.id==booking_id,Booking.customer_email==email).with_for_update())
        if not b:raise HTTPException(404,'Booking not found')
        if b.status=='reserved' and b.reservation_expires_at and normalize_dt(b.reservation_expires_at)<=now():
            b.status='expired';b.payment_status='deposit_forfeited'
            for t in db.scalars(select(Ticket).where(Ticket.booking_id==b.id)).all():t.situation='available';t.booking_id=None
            db.commit();_refresh_customer_cache(email);raise HTTPException(409,'Reservation expired; seats released and deposit forfeited')
        if b.status!='reserved':raise HTTPException(409,'Reservation cannot be paid')
        amount=b.subtotal-b.discount-b.deposit_paid
        if data.amount!=amount:raise HTTPException(422,f'Pay exactly {amount} remaining')
        b.deposit_paid+=data.amount;b.status='confirmed';b.payment_status='paid';b.reservation_expires_at=None
        for t in db.scalars(select(Ticket).where(Ticket.booking_id==b.id)).all():t.situation='sold'
        db.commit();_refresh_customer_cache(email);return {'status':b.status,'payment_status':b.payment_status}
    except HTTPException:db.rollback();raise
    except Exception:db.rollback();raise
@app.post('/api/customer/bookings/{booking_id}/cancel')
def cancel_booking(booking_id:int,data:CancelIn,email:str=Depends(customer_email_dep),db:Session=Depends(get_db)):
    try:
        if engine.dialect.name=='sqlite':db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        b=db.scalar(select(Booking).where(Booking.id==booking_id,Booking.customer_email==email).with_for_update())
        if not b:raise HTTPException(404,'Booking not found')
        if b.status=='cancelled':return {'booking_id':b.id,'status':'cancelled','already_cancelled':True}
        if b.status not in ('confirmed','reserved'):raise HTTPException(409,'This booking cannot be cancelled')
        e=_lock_event(db,b.event_id)
        if normalize_dt(e.event_date).date()<=now().date():raise HTTPException(409,'Cancellation is closed on event day')
        pct=refund_percent(b.created_at,e.event_date,now());amount=b.deposit_paid*pct//100
        db.add(Refund(booking_id=b.id,customer_email=email,amount=amount,percentage=pct,reason=data.reason,status='approved'))
        b.status='cancelled';b.payment_status='refunded' if amount>=b.deposit_paid else 'partially_refunded'
        for t in db.scalars(select(Ticket).where(Ticket.booking_id==b.id)).all():t.situation='available';t.booking_id=None
        db.commit();_refresh_customer_cache(email);return {'booking_id':b.id,'status':'cancelled','refund_amount':amount,'refund_percent':pct}
    except HTTPException:db.rollback();raise
    except IntegrityError:
        db.rollback();return {'booking_id':booking_id,'status':'cancelled','already_cancelled':True}
    except Exception:db.rollback();raise
@app.get('/api/organizer/summary')
def organizer_summary(db:Session=Depends(get_db),u:User=Depends(role('organizer','admin'))):
    q=select(Event).where(Event.organizer_id==u.id) if u.role=='organizer' else select(Event);rows=[]
    for e in db.scalars(q).all():
        bs=db.scalars(select(Booking).where(Booking.event_id==e.id,Booking.status.in_(['confirmed','reserved']))).all();gross=sum(b.deposit_paid for b in bs)
        left={k:db.scalar(select(func.count(Ticket.id)).where(Ticket.event_id==e.id,Ticket.type==k,Ticket.situation=='available')) or 0 for k in ('vip','general')}
        rows.append({'event':e.title,'confirmed_quantity':sum(b.quantity for b in bs if b.status=='confirmed'),'reserved_quantity':sum(b.quantity for b in bs if b.status=='reserved'),'paid_gross':gross,'platform_fee_10_percent':gross//10,'organizer_net':gross-gross//10,'vip_remaining':left['vip'],'general_remaining':left['general']})
    return rows
@app.get('/api/organizer/customers')
def organizer_customers(event_id:int|None=None,db:Session=Depends(get_db),u:User=Depends(role('organizer'))):
    sold=func.coalesce(func.sum(case((Booking.status=='confirmed',Booking.quantity),else_=0)),0).label('sold_tickets')
    reserved=func.coalesce(func.sum(case((Booking.status=='reserved',Booking.quantity),else_=0)),0).label('reserved_tickets')
    q=select(Customer.name,Customer.email,Customer.phone,Event.id.label('event_id'),Event.title.label('event'),sold,reserved).join(Booking,Booking.customer_email==Customer.email).join(Event,Event.id==Booking.event_id).where(Event.organizer_id==u.id,Booking.status.in_(['confirmed','reserved']))
    if event_id is not None:q=q.where(Event.id==event_id)
    q=q.group_by(Customer.name,Customer.email,Customer.phone,Event.id,Event.title).order_by(Customer.email,Event.title)
    return [{'name':r.name,'email':r.email,'phone':r.phone,'event_id':r.event_id,'event':r.event,'sold_tickets':int(r.sold_tickets),'reserved_tickets':int(r.reserved_tickets)} for r in db.execute(q)]
@app.get('/api/health')
def health():return {'status':'ok','rate_limit_per_second':RATE_LIMIT_PER_SECOND}
