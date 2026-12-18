from datetime import timedelta
import hashlib, json, secrets
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from ..cache import state
from ..config import RESERVATION_HOURS
from ..db import engine, now
from ..models import Customer, Ticket, Event, Promo, Booking, PromoRedemption, Refund, IdempotencyRecord
from ..policies import normalize_dt, refund_percent, refund_amount
from ..schemas import BookIn, OtpVerify, PayIn, CancelIn
from ..security import issue_otp as _issue_otp, otp_digest as _otp_digest, issue_token as _token
from .errors import ApplicationError
from .ticketing import expire_rows as _expire_rows, lock_event as _lock_event, refresh_customer_cache as _refresh_customer_cache, get_customer_cache as _cache_customer, CACHE_TTL

def create_booking(kind, data, idempotency_key, db):
    if kind not in ('book','reserve') or kind!=data.kind or data.ticket_type not in ('vip','general'):raise ApplicationError(422,'Invalid booking kind or ticket type')
    email=str(data.email).lower();digest=hashlib.sha256(json.dumps({'event_id':data.event_id,'ticket_type':data.ticket_type,'quantity':data.quantity,'promo':(data.promo_code or '').upper(),'kind':kind,'name':data.name,'phone':data.phone},sort_keys=True).encode()).hexdigest()
    try:
        if engine.dialect.name=='sqlite':db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        expired_emails=_expire_rows(db)
        prior=db.scalar(select(IdempotencyRecord).where(IdempotencyRecord.customer_email==email,IdempotencyRecord.key==idempotency_key))
        if prior:
            if prior.request_hash!=digest:raise ApplicationError(409,'Idempotency key was already used for a different purchase')
            b=db.get(Booking,prior.booking_id);e=db.get(Event,b.event_id)
            otp,otp_ttl=_issue_otp(email);_refresh_customer_cache(email)
            db.commit();return {'booking_id':b.id,'status':b.status,'quantity':b.quantity,'amount_paid_now':b.deposit_paid,'remaining_due':b.subtotal-b.discount-b.deposit_paid,'total':b.subtotal-b.discount,'discount':b.discount,'unit_price':b.unit_price,'otp':otp,'otp_expires_seconds':otp_ttl,'reservation_expires_at':normalize_dt(b.reservation_expires_at).isoformat() if b.reservation_expires_at else None,'event':e.title}
        e=_lock_event(db,data.event_id)
        if not e:raise ApplicationError(404,'Event not found')
        if now()>=normalize_dt(e.sales_end):raise ApplicationError(409,'Ticket sales have ended')
        if kind=='reserve' and (normalize_dt(e.sales_end)-now()).total_seconds()<=86400:raise ApplicationError(409,'Reservations are disabled on the final day')
        available=db.scalars(select(Ticket).where(Ticket.event_id==e.id,Ticket.type==data.ticket_type,Ticket.situation=='available').limit(data.quantity)).all()
        if len(available)<data.quantity:raise ApplicationError(409,f'Only {len(available)} {data.ticket_type} tickets available')
        customer=db.get(Customer,email)
        if not customer:customer=Customer(email=email,name=data.name,phone=data.phone);db.add(customer);db.flush()
        else:customer.name=data.name;customer.phone=data.phone
        price=e.vip_price if data.ticket_type=='vip' else e.general_price;subtotal=price*data.quantity;discount=0;promo=None
        if data.promo_code:
            pq=select(Promo).where(Promo.event_id==e.id,Promo.code==data.promo_code.upper(),Promo.active==True)
            if engine.dialect.name!='sqlite':pq=pq.with_for_update()
            promo=db.scalar(pq)
            if not promo or promo.ticket_type not in (data.ticket_type,'both') or promo.usage_count>=promo.usage_limit or (promo.expires_at and normalize_dt(promo.expires_at)<=now()):raise ApplicationError(409,'Promo invalid, expired, exhausted, or incompatible')
            promo.usage_count+=1;discount=subtotal*promo.discount_percent//100
        total=subtotal-discount;reserved=kind=='reserve';deposit=(total*20+99)//100 if reserved else total
        deadline=normalize_dt(e.sales_end)-timedelta(hours=24)
        if reserved and deadline<=now():raise ApplicationError(409,'Reservations are disabled on the final day')
        expires=min(now()+timedelta(hours=RESERVATION_HOURS),deadline) if reserved else None
        b=Booking(customer_email=email,event_id=e.id,ticket_type=data.ticket_type,quantity=data.quantity,unit_price=price,subtotal=subtotal,discount=discount,promo_id=promo.id if promo else None,status='reserved' if reserved else 'confirmed',payment_status='deposit_paid' if reserved else 'paid',deposit_paid=deposit,reservation_expires_at=expires)
        db.add(b);db.flush()
        if promo:db.add(PromoRedemption(promo_id=promo.id,booking_id=b.id,customer_email=email))
        for ticket in available:ticket.situation='reserved' if reserved else 'sold';ticket.booking_id=b.id
        db.add(IdempotencyRecord(customer_email=email,key=idempotency_key,request_hash=digest,booking_id=b.id));db.commit()
        for expired_email in expired_emails:_refresh_customer_cache(expired_email)
        otp,otp_ttl=_issue_otp(email);_refresh_customer_cache(email)
        return {'booking_id':b.id,'status':b.status,'quantity':b.quantity,'amount_paid_now':deposit,'remaining_due':total-deposit,'total':total,'discount':discount,'unit_price':price,'otp':otp,'otp_expires_seconds':otp_ttl,'reservation_expires_at':normalize_dt(expires).isoformat() if expires else None,'event':e.title}
    except ApplicationError:db.rollback();raise
    except IntegrityError:
        db.rollback();existing=db.scalar(select(IdempotencyRecord).where(IdempotencyRecord.customer_email==email,IdempotencyRecord.key==idempotency_key))
        if existing:
            if existing.request_hash!=digest:raise ApplicationError(409,'Idempotency key reused for different purchase')
            b=db.get(Booking,existing.booking_id);otp,otp_ttl=_issue_otp(email);_refresh_customer_cache(email)
            return {'booking_id':b.id,'status':b.status,'quantity':b.quantity,'total':b.subtotal-b.discount,'discount':b.discount,'unit_price':b.unit_price,'otp':otp,'otp_expires_seconds':otp_ttl,'idempotent_replay':True}
        raise
    except Exception:db.rollback();raise

def verify_customer_otp(data, request, db):
    email=str(data.email).strip().lower();code=data.otp
    if len(code)!=6 or not code.isdigit():raise ApplicationError(401,'Invalid or expired OTP')
    ip=request.client.host if request.client else 'unknown';attempts=state.increment_ttl(f'otp-attempts:{email}:{ip}',60)
    if attempts>5:raise ApplicationError(429,'Too many OTP attempts; wait one minute')
    digest=_otp_digest(email,code)
    if not state.consume_field('otp:'+email,'digest',digest):raise ApplicationError(401,'Invalid or expired OTP')
    customer=db.get(Customer,email)
    if not customer:raise ApplicationError(404,'Customer not found')
    _cache_customer(email);state.delete(f'otp-attempts:{email}:{ip}');sid=secrets.token_urlsafe(32);state.put('customer_session:'+sid,email,CACHE_TTL)
    return {'access_token':_token(sid,'customer',24),'token_type':'bearer','expires_in':CACHE_TTL}

def customer_bookings(email, db):
    cache=_cache_customer(email)
    return {'bookings':cache['bookings']}

def pay_reservation(booking_id, data, email, db):
    try:
        if engine.dialect.name=='sqlite':db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        b=db.scalar(select(Booking).where(Booking.id==booking_id,Booking.customer_email==email).with_for_update())
        if not b:raise ApplicationError(404,'Booking not found')
        if b.status=='reserved' and b.reservation_expires_at and normalize_dt(b.reservation_expires_at)<=now():
            b.status='expired';b.payment_status='deposit_forfeited'
            for t in db.scalars(select(Ticket).where(Ticket.booking_id==b.id)).all():t.situation='available';t.booking_id=None
            db.commit();_refresh_customer_cache(email);raise ApplicationError(409,'Reservation expired; seats released and deposit forfeited')
        if b.status!='reserved':raise ApplicationError(409,'Reservation cannot be paid')
        amount=b.subtotal-b.discount-b.deposit_paid
        if data.amount!=amount:raise ApplicationError(422,f'Pay exactly {amount} remaining')
        b.deposit_paid+=data.amount;b.status='confirmed';b.payment_status='paid';b.reservation_expires_at=None
        for t in db.scalars(select(Ticket).where(Ticket.booking_id==b.id)).all():t.situation='sold'
        db.commit();_refresh_customer_cache(email);return {'status':b.status,'payment_status':b.payment_status}
    except ApplicationError:db.rollback();raise
    except Exception:db.rollback();raise

def cancel_booking(booking_id, data, email, db):
    try:
        if engine.dialect.name=='sqlite':db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        b=db.scalar(select(Booking).where(Booking.id==booking_id,Booking.customer_email==email).with_for_update())
        if not b:raise ApplicationError(404,'Booking not found')
        if b.status=='cancelled':return {'booking_id':b.id,'status':'cancelled','already_cancelled':True}
        if b.status not in ('confirmed','reserved'):raise ApplicationError(409,'This booking cannot be cancelled')
        e=_lock_event(db,b.event_id)
        if normalize_dt(e.event_date).date()<=now().date():raise ApplicationError(409,'Cancellation is closed on event day')
        pct=refund_percent(b.created_at,e.event_date,now());amount=refund_amount(b.deposit_paid,pct)
        db.add(Refund(booking_id=b.id,customer_email=email,amount=amount,percentage=pct,reason=data.reason,status='approved'))
        b.status='cancelled';b.payment_status='refunded' if amount>=b.deposit_paid else 'partially_refunded'
        for t in db.scalars(select(Ticket).where(Ticket.booking_id==b.id)).all():t.situation='available';t.booking_id=None
        db.commit();_refresh_customer_cache(email);return {'booking_id':b.id,'status':'cancelled','refund_amount':amount,'refund_percent':pct}
    except ApplicationError:db.rollback();raise
    except Exception:db.rollback();raise
