from sqlalchemy import select, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from ..db import engine, now
from ..models import Event, Ticket, Promo, User
from ..policies import normalize_dt
from ..schemas import EventIn, PromoIn
from .ticketing import expire_reservations as _expire, lock_event as _lock_event
from .errors import ApplicationError

def events(db):
    _expire(db)
    result=[]
    for e in db.scalars(select(Event).order_by(Event.event_date)).all():
        rem={k:db.scalar(select(func.count(Ticket.id)).where(Ticket.event_id==e.id,Ticket.type==k,Ticket.situation=='available')) or 0 for k in ('vip','general')}
        result.append({'id':e.id,'title':e.title,'description':e.description,'venue':e.venue,'event_date':normalize_dt(e.event_date).isoformat(),'sales_end':normalize_dt(e.sales_end).isoformat(),'total_seats':e.total_seats,'vip_capacity':e.vip_capacity,'general_capacity':e.general_capacity,'vip_price':e.vip_price,'general_price':e.general_price,'available':rem})
    return result

def create_event(data, db, u):
    if data.total_seats!=data.vip_capacity+data.general_capacity:raise ApplicationError(422,'Total seats must equal VIP plus General capacity')
    if data.sales_end.tzinfo is None or data.event_date.tzinfo is None:raise ApplicationError(422,'Dates must include timezone')
    if normalize_dt(data.sales_end)>=normalize_dt(data.event_date) or normalize_dt(data.sales_end)<=now():raise ApplicationError(422,'Sales end must be future and before event date')
    e=Event(**data.model_dump(),organizer_id=u.id);db.add(e);db.flush()
    db.add_all([Ticket(event_id=e.id,type='vip') for _ in range(e.vip_capacity)]+[Ticket(event_id=e.id,type='general') for _ in range(e.general_capacity)])
    db.commit();db.refresh(e);return {'id':e.id,'title':e.title,'vip_capacity':e.vip_capacity,'general_capacity':e.general_capacity,'vip_price':e.vip_price,'general_price':e.general_price,'available':{'vip':e.vip_capacity,'general':e.general_capacity}}

def create_promo(data, db, u):
    if data.ticket_type not in ('vip','general','both'):raise ApplicationError(422,'Invalid ticket type')
    if data.expires_at and data.expires_at.tzinfo is None:raise ApplicationError(422,'Expiry must include timezone')
    try:
        if engine.dialect.name=='sqlite':db.connection().exec_driver_sql('BEGIN IMMEDIATE')
        e=_lock_event(db,data.event_id)
        if not e or (u.role!='admin' and e.organizer_id!=u.id):raise ApplicationError(404,'Event not found')
        existing=db.scalar(select(Promo).where(Promo.event_id==e.id,Promo.code==data.code.strip().upper()))
        if existing:raise ApplicationError(409,'That promo code already exists for this event')
        p=Promo(**data.model_dump(exclude={'code'}),code=data.code.strip().upper(),organizer_id=u.id);db.add(p);db.commit();db.refresh(p)
        return {'id':p.id,'event_id':p.event_id,'code':p.code,'ticket_type':p.ticket_type,'discount_percent':p.discount_percent,'usage_limit':p.usage_limit}
    except ApplicationError:db.rollback();raise
    except IntegrityError:db.rollback();raise ApplicationError(409,'That promo code already exists for this event')
    except Exception:db.rollback();raise

def check_promo(event_id, ticket_type, code, db):
    if ticket_type not in ('vip','general'):return {'valid':False,'message':'Choose VIP or General tickets first'}
    p=db.scalar(select(Promo).where(Promo.event_id==event_id,Promo.code==code.strip().upper(),Promo.active==True))
    if not p or p.usage_count>=p.usage_limit or (p.expires_at and normalize_dt(p.expires_at)<=now()) or p.ticket_type not in (ticket_type,'both'):return {'valid':False,'message':'Promo invalid, expired, exhausted, or ticket-incompatible'}
    return {'valid':True,'discount_percent':p.discount_percent,'remaining_uses':p.usage_limit-p.usage_count}
