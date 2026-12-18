from sqlalchemy import select
from sqlalchemy.orm import Session

from ..cache import state
from ..db import SessionLocal, engine, now
from ..models import Booking, Customer, Event, Ticket
from ..policies import normalize_dt

CACHE_TTL = 86400


def expire_rows(db: Session):
    expired = db.scalars(
        select(Booking).where(
            Booking.status == 'reserved',
            Booking.reservation_expires_at <= now(),
        ).with_for_update()
    ).all()
    emails = set()
    for booking in expired:
        booking.status = 'expired'
        booking.payment_status = 'deposit_forfeited'
        emails.add(booking.customer_email)
        for ticket in db.scalars(select(Ticket).where(Ticket.booking_id == booking.id)).all():
            ticket.situation = 'available'
            ticket.booking_id = None
    return emails


def expire_reservations(db: Session):
    if engine.dialect.name == 'sqlite':
        db.connection().exec_driver_sql('BEGIN IMMEDIATE')
    emails = expire_rows(db)
    db.commit()
    for email in emails:
        refresh_customer_cache(email)


def booking_view(booking: Booking, event: Event):
    return {
        'id': booking.id,
        'event': event.title,
        'event_id': event.id,
        'event_date': normalize_dt(event.event_date).isoformat(),
        'sales_end': normalize_dt(event.sales_end).isoformat(),
        'ticket_type': booking.ticket_type,
        'quantity': booking.quantity,
        'total': booking.subtotal - booking.discount,
        'deposit_paid': booking.deposit_paid,
        'status': booking.status,
        'payment_status': booking.payment_status,
        'cancel_allowed': booking.status in ('confirmed', 'reserved')
        and normalize_dt(event.event_date).date() > now().date(),
    }


def refresh_customer_cache(email: str):
    with SessionLocal() as db:
        customer = db.get(Customer, email)
        if not customer:
            return
        bookings = []
        rows = db.scalars(
            select(Booking).where(Booking.customer_email == email).order_by(Booking.created_at.desc())
        ).all()
        for booking in rows:
            event = db.get(Event, booking.event_id)
            if event:
                bookings.append(booking_view(booking, event))
        state.put(
            'customer:' + email,
            {'name': customer.name, 'email': customer.email, 'phone': customer.phone, 'bookings': bookings},
            CACHE_TTL,
        )


def get_customer_cache(email: str):
    cached = state.get('customer:' + email)
    if isinstance(cached, dict) and isinstance(cached.get('bookings'), list):
        return cached
    refresh_customer_cache(email)
    return state.get('customer:' + email)


def lock_event(db: Session, event_id: int):
    query = select(Event).where(Event.id == event_id)
    if engine.dialect.name != 'sqlite':
        query = query.with_for_update()
    return db.scalar(query)
