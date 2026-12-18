from datetime import datetime
from sqlalchemy import String, Integer, DateTime, ForeignKey, CheckConstraint, UniqueConstraint, Boolean
from sqlalchemy.orm import Mapped, mapped_column
from .db import Base, now
class User(Base):
    __tablename__='users'
    id:Mapped[int]=mapped_column(primary_key=True)
    name:Mapped[str]=mapped_column(String(100))
    email:Mapped[str]=mapped_column(String(255),unique=True,index=True)
    password_hash:Mapped[str]=mapped_column(String(255))
    role:Mapped[str]=mapped_column(String(20),index=True)
class OrganizerCredential(Base):
    __tablename__='organizer_credentials'
    id:Mapped[int]=mapped_column(primary_key=True)
    password_hash:Mapped[str]=mapped_column(String(255))
    updated_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now,onupdate=now)
class Customer(Base):
    __tablename__='customers'
    email:Mapped[str]=mapped_column(String(255),primary_key=True)
    name:Mapped[str]=mapped_column(String(100))
    phone:Mapped[str]=mapped_column(String(32))
    created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
class Event(Base):
    __tablename__='events'; __table_args__=(
        CheckConstraint('total_seats = vip_capacity + general_capacity',name='ck_event_capacity_sum'),
        CheckConstraint('vip_capacity >= 0 AND general_capacity >= 0 AND total_seats > 0',name='ck_event_capacity_nonnegative'),
        CheckConstraint('vip_price >= 0 AND general_price >= 0',name='ck_event_prices_nonnegative'),
    )
    id:Mapped[int]=mapped_column(primary_key=True)
    organizer_id:Mapped[int]=mapped_column(ForeignKey('users.id'))
    title:Mapped[str]=mapped_column(String(180)); description:Mapped[str]=mapped_column(String(2000),default='')
    venue:Mapped[str]=mapped_column(String(250)); event_date:Mapped[datetime]=mapped_column(DateTime(timezone=True)); sales_end:Mapped[datetime]=mapped_column(DateTime(timezone=True))
    total_seats:Mapped[int]=mapped_column(Integer); vip_capacity:Mapped[int]=mapped_column(Integer); general_capacity:Mapped[int]=mapped_column(Integer)
    vip_price:Mapped[int]=mapped_column(Integer); general_price:Mapped[int]=mapped_column(Integer)
class Promo(Base):
    __tablename__='promos'; __table_args__=(
        UniqueConstraint('event_id','code',name='uq_promo_event_code'),
        CheckConstraint("ticket_type in ('vip','general','both')",name='ck_promo_ticket_type'),
        CheckConstraint('discount_percent BETWEEN 1 AND 100',name='ck_promo_discount_range'),
        CheckConstraint('usage_limit > 0 AND usage_count >= 0 AND usage_count <= usage_limit',name='ck_promo_usage_bounds'),
    )
    id:Mapped[int]=mapped_column(primary_key=True); event_id:Mapped[int]=mapped_column(ForeignKey('events.id')); organizer_id:Mapped[int]=mapped_column(ForeignKey('users.id'))
    code:Mapped[str]=mapped_column(String(40)); ticket_type:Mapped[str]=mapped_column(String(10)); discount_percent:Mapped[int]=mapped_column(Integer)
    usage_limit:Mapped[int]=mapped_column(Integer); usage_count:Mapped[int]=mapped_column(Integer,default=0); expires_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=True); active:Mapped[bool]=mapped_column(Boolean,default=True)
class Booking(Base):
    __tablename__='bookings'; __table_args__=(
        CheckConstraint("ticket_type in ('vip','general')",name='ck_booking_ticket_type'),
        CheckConstraint("status in ('confirmed','reserved','cancelled','expired','refunded')",name='ck_booking_status'),
        CheckConstraint('quantity > 0',name='ck_booking_quantity_positive'),
        CheckConstraint('unit_price >= 0 AND subtotal >= 0 AND discount >= 0 AND discount <= subtotal',name='ck_booking_amounts'),
        CheckConstraint('deposit_paid >= 0 AND deposit_paid <= subtotal - discount',name='ck_booking_deposit_bounds'),
    )
    id:Mapped[int]=mapped_column(primary_key=True); customer_email:Mapped[str]=mapped_column(ForeignKey('customers.email'),index=True); event_id:Mapped[int]=mapped_column(ForeignKey('events.id'),index=True)
    ticket_type:Mapped[str]=mapped_column(String(10)); quantity:Mapped[int]=mapped_column(Integer); unit_price:Mapped[int]=mapped_column(Integer); subtotal:Mapped[int]=mapped_column(Integer)
    discount:Mapped[int]=mapped_column(Integer,default=0); promo_id:Mapped[int]=mapped_column(ForeignKey('promos.id'),nullable=True); status:Mapped[str]=mapped_column(String(20),index=True)
    payment_status:Mapped[str]=mapped_column(String(30)); deposit_paid:Mapped[int]=mapped_column(Integer,default=0); reservation_expires_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=True); created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
class Ticket(Base):
    __tablename__='tickets'; __table_args__=(CheckConstraint("type in ('vip','general')"),CheckConstraint("situation in ('sold','available','reserved')"))
    id:Mapped[int]=mapped_column(primary_key=True); event_id:Mapped[int]=mapped_column(ForeignKey('events.id'),index=True); type:Mapped[str]=mapped_column(String(10))
    situation:Mapped[str]=mapped_column(String(12),default='available',index=True); booking_id:Mapped[int]=mapped_column(ForeignKey('bookings.id'),nullable=True)
class PromoRedemption(Base):
    __tablename__='promo_redemptions'
    id:Mapped[int]=mapped_column(primary_key=True); promo_id:Mapped[int]=mapped_column(ForeignKey('promos.id')); booking_id:Mapped[int]=mapped_column(ForeignKey('bookings.id'),unique=True)
    customer_email:Mapped[str]=mapped_column(ForeignKey('customers.email')); redeemed_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
class Refund(Base):
    __tablename__='refunds'; __table_args__=(
        CheckConstraint('amount >= 0',name='ck_refund_amount_nonnegative'),
        CheckConstraint('percentage BETWEEN 0 AND 100',name='ck_refund_percentage_range'),
    )
    id:Mapped[int]=mapped_column(primary_key=True); booking_id:Mapped[int]=mapped_column(ForeignKey('bookings.id'),unique=True); customer_email:Mapped[str]=mapped_column(ForeignKey('customers.email'))
    amount:Mapped[int]=mapped_column(Integer); percentage:Mapped[int]=mapped_column(Integer); reason:Mapped[str]=mapped_column(String(300)); status:Mapped[str]=mapped_column(String(20),default='approved'); created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
class IdempotencyRecord(Base):
    __tablename__='idempotency_records'; __table_args__=(UniqueConstraint('customer_email','key'),)
    id:Mapped[int]=mapped_column(primary_key=True); customer_email:Mapped[str]=mapped_column(ForeignKey('customers.email')); key:Mapped[str]=mapped_column(String(100)); request_hash:Mapped[str]=mapped_column(String(64)); booking_id:Mapped[int]=mapped_column(ForeignKey('bookings.id'),unique=True); created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
