from sqlalchemy import select, func, case
from sqlalchemy.orm import Session
from ..models import Event, Booking, Ticket, Customer, User

def organizer_summary(db, u):
    q=select(Event).where(Event.organizer_id==u.id) if u.role=='organizer' else select(Event);rows=[]
    for e in db.scalars(q).all():
        bs=db.scalars(select(Booking).where(Booking.event_id==e.id,Booking.status.in_(['confirmed','reserved']))).all();gross=sum(b.deposit_paid for b in bs)
        left={k:db.scalar(select(func.count(Ticket.id)).where(Ticket.event_id==e.id,Ticket.type==k,Ticket.situation=='available')) or 0 for k in ('vip','general')}
        rows.append({'event':e.title,'confirmed_quantity':sum(b.quantity for b in bs if b.status=='confirmed'),'reserved_quantity':sum(b.quantity for b in bs if b.status=='reserved'),'paid_gross':gross,'platform_fee_10_percent':gross//10,'organizer_net':gross-gross//10,'vip_remaining':left['vip'],'general_remaining':left['general']})
    return rows

def organizer_customers(event_id, db, u):
    sold=func.coalesce(func.sum(case((Booking.status=='confirmed',Booking.quantity),else_=0)),0).label('sold_tickets')
    reserved=func.coalesce(func.sum(case((Booking.status=='reserved',Booking.quantity),else_=0)),0).label('reserved_tickets')
    q=select(Customer.name,Customer.email,Customer.phone,Event.id.label('event_id'),Event.title.label('event'),sold,reserved).join(Booking,Booking.customer_email==Customer.email).join(Event,Event.id==Booking.event_id).where(Event.organizer_id==u.id,Booking.status.in_(['confirmed','reserved']))
    if event_id is not None:q=q.where(Event.id==event_id)
    q=q.group_by(Customer.name,Customer.email,Customer.phone,Event.id,Event.title).order_by(Customer.email,Event.title)
    return [{'name':r.name,'email':r.email,'phone':r.phone,'event_id':r.event_id,'event':r.event,'sold_tickets':int(r.sold_tickets),'reserved_tickets':int(r.reserved_tickets)} for r in db.execute(q)]
