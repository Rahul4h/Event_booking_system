from datetime import datetime, timedelta, timezone
from contextlib import asynccontextmanager
import asyncio
from fastapi import FastAPI, Depends, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.orm import Session
from sqlalchemy import select, func
from pwdlib import PasswordHash
import jwt
from jwt.exceptions import InvalidTokenError
from pydantic import BaseModel, EmailStr, Field
from .config import SECRET_KEY, RESERVATION_HOURS
from .models import Base, engine, SessionLocal, User, Event, Ticket, Promo, Booking, PromoRedemption, Refund, now

passwords=PasswordHash.recommended()
@asynccontextmanager
async def lifespan(app):
    Base.metadata.create_all(engine)
    with SessionLocal() as db: expire_reservations(db)
    task=asyncio.create_task(expiry_worker())
    yield
    task.cancel()
    try: await task
    except asyncio.CancelledError: pass
app=FastAPI(title='CoreCraft Event Ticketing API',version='1.0.0',lifespan=lifespan)
app.mount('/static',StaticFiles(directory='static'),name='static')
@app.get('/',include_in_schema=False)
def home(): return FileResponse('static/index.html')
def get_db():
    db=SessionLocal()
    try: yield db
    finally: db.close()
async def expiry_worker():
    while True:
        await asyncio.sleep(30)
        with SessionLocal() as db: expire_reservations(db)
def normalize_dt(value):
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
def remaining_capacity(capacity, held):
    return max(0, capacity-held)
def refund_percent(purchased_at, event_at, requested_at):
    if normalize_dt(event_at).date() <= normalize_dt(requested_at).date(): return 0
    return 90 if (normalize_dt(requested_at)-normalize_dt(purchased_at)).total_seconds() <= 6*3600 else 70
def expire_reservations(db):
    expired=db.scalars(select(Booking).where(Booking.status=='reserved',Booking.reservation_expires_at<=now())).all()
    for b in expired:
        b.status='expired'; b.payment_status='deposit_forfeited'
        for t in db.scalars(select(Ticket).where(Ticket.booking_id==b.id)).all(): t.situation='available'; t.booking_id=None
    db.commit()
def current_user(token:str|None=None,db:Session=Depends(get_db)):
    from fastapi import Header
    # OAuth-friendly bearer header, defined here to keep frontend login simple
    return None
from fastapi.security import HTTPBearer,HTTPAuthorizationCredentials
bearer=HTTPBearer(auto_error=False)
def user_dep(creds:HTTPAuthorizationCredentials|None=Depends(bearer),db:Session=Depends(get_db)):
    if not creds: raise HTTPException(401,'Login required')
    try: uid=jwt.decode(creds.credentials,SECRET_KEY,algorithms=['HS256'])['sub']
    except (InvalidTokenError,KeyError): raise HTTPException(401,'Invalid or expired token')
    user=db.get(User,int(uid))
    if not user: raise HTTPException(401,'User no longer exists')
    return user
def role(*roles):
    def check(user:User=Depends(user_dep)):
        if user.role not in roles: raise HTTPException(403,'Insufficient role')
        return user
    return check
class Register(BaseModel): name:str=Field(min_length=2,max_length=100); email:EmailStr; password:str=Field(min_length=8); role:str
class Login(BaseModel): email:EmailStr; password:str
class EventIn(BaseModel): title:str=Field(min_length=2,max_length=180); description:str=''; venue:str; event_date:datetime; sales_end:datetime; total_seats:int=Field(gt=0); vip_capacity:int=Field(ge=0); general_capacity:int=Field(ge=0); vip_price:int=Field(ge=0); general_price:int=Field(ge=0)
class PromoIn(BaseModel): event_id:int; code:str=Field(min_length=2,max_length=40); ticket_type:str; discount_percent:int=Field(gt=0,le=100); usage_limit:int=Field(gt=0); expires_at:datetime|None=None
class BookIn(BaseModel): event_id:int; ticket_type:str; quantity:int=Field(gt=0,le=20); promo_code:str|None=None
class PayIn(BaseModel): amount:int=Field(gt=0)
class RefundIn(BaseModel): reason:str=Field(min_length=3,max_length=300)
@app.post('/api/auth/register')
def register(data:Register,db:Session=Depends(get_db)):
    if data.role not in ('customer','organizer'): raise HTTPException(400,'Registration role must be customer or organizer')
    if db.scalar(select(User).where(User.email==data.email)): raise HTTPException(409,'Email already registered')
    u=User(name=data.name,email=data.email,password_hash=passwords.hash(data.password),role=data.role); db.add(u); db.commit(); db.refresh(u)
    token=jwt.encode({'sub':str(u.id),'exp':now()+timedelta(days=7)},SECRET_KEY,algorithm='HS256')
    return {'access_token':token,'token_type':'bearer','user':{'id':u.id,'name':u.name,'email':u.email,'role':u.role}}
@app.post('/api/auth/login')
def login(data:Login,db:Session=Depends(get_db)):
    u=db.scalar(select(User).where(User.email==data.email))
    if not u or not passwords.verify(data.password,u.password_hash): raise HTTPException(401,'Incorrect email or password')
    token=jwt.encode({'sub':str(u.id),'exp':now()+timedelta(days=7)},SECRET_KEY,algorithm='HS256')
    return {'access_token':token,'token_type':'bearer','user':{'id':u.id,'name':u.name,'email':u.email,'role':u.role}}
@app.get('/api/me')
def me(u:User=Depends(user_dep)): return {'id':u.id,'name':u.name,'email':u.email,'role':u.role}
def event_view(db,e):
    remaining={}
    for kind,capacity in [('vip',e.vip_capacity),('general',e.general_capacity)]:
        remaining[kind]=db.scalar(select(func.count(Ticket.id)).where(Ticket.event_id==e.id,Ticket.type==kind,Ticket.situation=='available')) or 0
    return {'id':e.id,'organizer_id':e.organizer_id,'title':e.title,'description':e.description,'venue':e.venue,'event_date':e.event_date.isoformat(),'sales_end':e.sales_end.isoformat(),'total_seats':e.total_seats,'vip_capacity':e.vip_capacity,'general_capacity':e.general_capacity,'vip_price':e.vip_price,'general_price':e.general_price,'available':remaining}
@app.get('/api/events')
def events(db:Session=Depends(get_db)):
    expire_reservations(db); return [event_view(db,e) for e in db.scalars(select(Event).order_by(Event.event_date)).all()]
@app.post('/api/events')
def create_event(data:EventIn,db:Session=Depends(get_db),u:User=Depends(role('organizer','admin'))):
    if data.total_seats!=data.vip_capacity+data.general_capacity: raise HTTPException(422,'Total seats must equal VIP plus General capacity')
    if data.sales_end.tzinfo is None or data.event_date.tzinfo is None: raise HTTPException(422,'Dates must include timezone')
    if normalize_dt(data.sales_end)>=normalize_dt(data.event_date) or normalize_dt(data.sales_end)<=now(): raise HTTPException(422,'Sales end must be in the future and before event date')
    e=Event(**data.model_dump(),organizer_id=u.id); db.add(e); db.flush()
    db.add_all([Ticket(event_id=e.id,type='vip') for _ in range(e.vip_capacity)])
    db.add_all([Ticket(event_id=e.id,type='general') for _ in range(e.general_capacity)])
    db.commit(); db.refresh(e); return event_view(db,e)
@app.post('/api/promos')
def create_promo(data:PromoIn,db:Session=Depends(get_db),u:User=Depends(role('organizer','admin'))):
    e=db.get(Event,data.event_id)
    if not e or (u.role!='admin' and e.organizer_id!=u.id): raise HTTPException(404,'Event not found')
    if data.ticket_type not in ('vip','general','both'): raise HTTPException(422,'Invalid ticket type')
    if data.expires_at and data.expires_at.tzinfo is None: raise HTTPException(422,'Expiry must include timezone')
    if db.scalar(select(Promo).where(Promo.event_id==e.id,Promo.code==data.code.upper())): raise HTTPException(409,'Code already exists for event')
    p=Promo(**data.model_dump(exclude={'code'}),code=data.code.upper(),organizer_id=u.id); db.add(p); db.commit(); db.refresh(p); return {'id':p.id,'code':p.code,'usage_limit':p.usage_limit}
@app.get('/api/promos/check')
def check_promo(event_id:int,ticket_type:str,code:str,db:Session=Depends(get_db)):
    p=db.scalar(select(Promo).where(Promo.event_id==event_id,Promo.code==code.upper(),Promo.active==True))
    if not p or p.usage_count>=p.usage_limit or (p.expires_at and normalize_dt(p.expires_at)<=now()) or p.ticket_type not in (ticket_type,'both'): return {'valid':False,'message':'Invalid, expired, exhausted, or incompatible promo code'}
    return {'valid':True,'discount_percent':p.discount_percent,'remaining_uses':p.usage_limit-p.usage_count}
@app.post('/api/bookings/{kind}')
def create_booking(kind:str,data:BookIn,db:Session=Depends(get_db),u:User=Depends(role('customer'))):
    if kind not in ('book','reserve') or data.ticket_type not in ('vip','general'): raise HTTPException(422,'Invalid booking or ticket type')
    expire_reservations(db)
    try:
        # BEGIN IMMEDIATE serializes SQLite writers, preventing simultaneous oversell.
        db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        e=db.get(Event,data.event_id)
        if not e: raise HTTPException(404,'Event not found')
        if now()>=normalize_dt(e.sales_end): raise HTTPException(409,'Ticket sales have ended')
        if kind=='reserve' and (normalize_dt(e.sales_end)-now()).total_seconds()<=86400: raise HTTPException(409,'Reservations are disabled on the final day of sales')
        available=db.scalars(select(Ticket).where(Ticket.event_id==e.id,Ticket.type==data.ticket_type,Ticket.situation=='available').limit(data.quantity)).all()
        left=len(available)
        if data.quantity>left: raise HTTPException(409,f'Only {left} {data.ticket_type} tickets available')
        price=e.vip_price if data.ticket_type=='vip' else e.general_price
        subtotal=price*data.quantity; discount=0; promo=None
        if data.promo_code:
            promo=db.scalar(select(Promo).where(Promo.event_id==e.id,Promo.code==data.promo_code.upper(),Promo.active==True))
            if not promo or promo.ticket_type not in (data.ticket_type,'both') or promo.usage_count>=promo.usage_limit or (promo.expires_at and normalize_dt(promo.expires_at)<=now()): raise HTTPException(409,'Promo invalid, expired, exhausted, or incompatible')
            promo.usage_count+=1; discount=subtotal*promo.discount_percent//100
        total=subtotal-discount
        reserved=kind=='reserve'; deposit=(total*20+99)//100 if reserved else total
        deadline=normalize_dt(e.sales_end)-timedelta(hours=24)
        if reserved and deadline<=now(): raise HTTPException(409,'Reservations are disabled on the final day of sales')
        expires=min(now()+timedelta(hours=RESERVATION_HOURS),deadline) if reserved else None
        b=Booking(customer_id=u.id,event_id=e.id,ticket_type=data.ticket_type,quantity=data.quantity,unit_price=price,subtotal=subtotal,discount=discount,promo_id=promo.id if promo else None,status='reserved' if reserved else 'confirmed',payment_status='deposit_paid' if reserved else 'paid',deposit_paid=deposit,reservation_expires_at=expires)
        db.add(b); db.flush()
        if promo: db.add(PromoRedemption(promo_id=promo.id,booking_id=b.id,customer_id=u.id))
        for ticket in available: ticket.situation='reserved' if reserved else 'sold'; ticket.booking_id=b.id
        db.commit(); return {'id':b.id,'status':b.status,'quantity':b.quantity,'amount_due_now':deposit,'remaining_due':total-deposit,'reservation_expires_at':b.reservation_expires_at.isoformat() if b.reservation_expires_at else None}
    except Exception:
        db.rollback(); raise
@app.post('/api/bookings/{booking_id}/pay')
def pay_reservation(booking_id:int,data:PayIn,db:Session=Depends(get_db),u:User=Depends(role('customer'))):
    b=db.get(Booking,booking_id)
    if not b or b.customer_id!=u.id: raise HTTPException(404,'Booking not found')
    if b.status!='reserved' or (b.reservation_expires_at and normalize_dt(b.reservation_expires_at)<=now()):
        if b.status=='reserved': b.status='expired'; db.commit()
        raise HTTPException(409,'Reservation expired or cannot be paid')
    amount=b.subtotal-b.discount-b.deposit_paid
    if data.amount!=amount: raise HTTPException(422,f'Pay exactly {amount} remaining')
    b.deposit_paid+=data.amount; b.status='confirmed'; b.payment_status='paid'; b.reservation_expires_at=None
    for ticket in db.scalars(select(Ticket).where(Ticket.booking_id==b.id)).all(): ticket.situation='sold'
    db.commit(); return {'status':b.status,'payment_status':b.payment_status}
@app.get('/api/bookings/mine')
def my_bookings(db:Session=Depends(get_db),u:User=Depends(role('customer'))):
    expire_reservations(db)
    out=[]
    for b in db.scalars(select(Booking).where(Booking.customer_id==u.id).order_by(Booking.created_at.desc())).all():
        e=db.get(Event,b.event_id); out.append({'id':b.id,'event':e.title,'event_date':e.event_date.isoformat(),'ticket_type':b.ticket_type,'quantity':b.quantity,'total':b.subtotal-b.discount,'deposit_paid':b.deposit_paid,'status':b.status,'payment_status':b.payment_status})
    return out
@app.post('/api/bookings/{booking_id}/refund')
def refund(booking_id:int,data:RefundIn,db:Session=Depends(get_db),u:User=Depends(role('customer'))):
    b=db.get(Booking,booking_id)
    if not b or b.customer_id!=u.id: raise HTTPException(404,'Booking not found')
    if db.scalar(select(Refund).where(Refund.booking_id==b.id)): raise HTTPException(409,'Refund already requested')
    if b.status!='confirmed': raise HTTPException(409,'Only confirmed tickets can be refunded')
    e=db.get(Event,b.event_id)
    # Policy: request within six hours => 90%; afterward and before cutoff => 70%; cutoff day => 0%.
    pct=refund_percent(b.created_at,e.event_date,now())
    paid=b.subtotal-b.discount; amount=paid*pct//100
    if pct==0: raise HTTPException(409,'No refund on the event date')
    db.add(Refund(booking_id=b.id,customer_id=u.id,amount=amount,percentage=pct,reason=data.reason,status='approved')); b.status='refunded'; b.payment_status='refunded'
    for ticket in db.scalars(select(Ticket).where(Ticket.booking_id==b.id)).all(): ticket.situation='available'; ticket.booking_id=None
    db.commit()
    # Promo usage counts attempts/purchases and is never restored after refund.
    return {'booking_id':b.id,'refund_amount':amount,'refund_percent':pct,'status':'approved'}
@app.get('/api/organizer/summary')
def organizer_summary(db:Session=Depends(get_db),u:User=Depends(role('organizer','admin'))):
    q=select(Event).where(Event.organizer_id==u.id) if u.role!='admin' else select(Event)
    rows=[]
    for e in db.scalars(q).all():
        bs=db.scalars(select(Booking).where(Booking.event_id==e.id,Booking.status.in_(['confirmed','reserved']))).all()
        gross=sum(b.deposit_paid for b in bs)
        rows.append({'event':e.title,'confirmed_quantity':sum(b.quantity for b in bs if b.status=='confirmed'),'reserved_quantity':sum(b.quantity for b in bs if b.status=='reserved'),'paid_gross':gross,'platform_fee_10_percent':gross//10,'organizer_net':gross-gross//10,'vip_remaining':event_view(db,e)['available']['vip'],'general_remaining':event_view(db,e)['available']['general']})
    return rows
@app.get('/api/health')
def health(): return {'status':'ok'}
