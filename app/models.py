from datetime import datetime, timezone
from sqlalchemy import create_engine, String, Integer, DateTime, ForeignKey, CheckConstraint, UniqueConstraint, Boolean
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from .config import DATABASE_URL

class Base(DeclarativeBase): pass
engine=create_engine(DATABASE_URL, connect_args={"check_same_thread":False} if DATABASE_URL.startswith("sqlite") else {}, pool_pre_ping=True)
SessionLocal=sessionmaker(bind=engine,autoflush=False,expire_on_commit=False)
def now(): return datetime.now(timezone.utc)
class User(Base):
    __tablename__='users'
    id:Mapped[int]=mapped_column(primary_key=True); name:Mapped[str]=mapped_column(String(100)); email:Mapped[str]=mapped_column(String(255),unique=True,index=True); password_hash:Mapped[str]=mapped_column(String(255)); role:Mapped[str]=mapped_column(String(20),index=True)
class Event(Base):
    __tablename__='events'; __table_args__=(CheckConstraint('total_seats = vip_capacity + general_capacity'),)
    id:Mapped[int]=mapped_column(primary_key=True); organizer_id:Mapped[int]=mapped_column(ForeignKey('users.id')); title:Mapped[str]=mapped_column(String(180)); description:Mapped[str]=mapped_column(String(2000),default=''); venue:Mapped[str]=mapped_column(String(250)); event_date:Mapped[datetime]=mapped_column(DateTime(timezone=True)); sales_end:Mapped[datetime]=mapped_column(DateTime(timezone=True)); total_seats:Mapped[int]=mapped_column(Integer); vip_capacity:Mapped[int]=mapped_column(Integer); general_capacity:Mapped[int]=mapped_column(Integer); vip_price:Mapped[int]=mapped_column(Integer); general_price:Mapped[int]=mapped_column(Integer)
class Ticket(Base):
    __tablename__='tickets'
    __table_args__=(CheckConstraint("type in ('vip','general')"),CheckConstraint("situation in ('sold','available','reserved')"))
    id:Mapped[int]=mapped_column(primary_key=True); event_id:Mapped[int]=mapped_column(ForeignKey('events.id'),index=True); type:Mapped[str]=mapped_column(String(10)); situation:Mapped[str]=mapped_column(String(12),default='available',index=True); booking_id:Mapped[int]=mapped_column(ForeignKey('bookings.id'),nullable=True)
class Promo(Base):
    __tablename__='promos'; __table_args__=(UniqueConstraint('event_id','code'),)
    id:Mapped[int]=mapped_column(primary_key=True); event_id:Mapped[int]=mapped_column(ForeignKey('events.id')); organizer_id:Mapped[int]=mapped_column(ForeignKey('users.id')); code:Mapped[str]=mapped_column(String(40)); ticket_type:Mapped[str]=mapped_column(String(10)); discount_percent:Mapped[int]=mapped_column(Integer); usage_limit:Mapped[int]=mapped_column(Integer); usage_count:Mapped[int]=mapped_column(Integer,default=0); expires_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=True); active:Mapped[bool]=mapped_column(Boolean,default=True)
class Booking(Base):
    __tablename__='bookings'; __table_args__=(CheckConstraint("ticket_type in ('vip','general')"),CheckConstraint("status in ('confirmed','reserved','cancelled','expired','refunded')"))
    id:Mapped[int]=mapped_column(primary_key=True); customer_id:Mapped[int]=mapped_column(ForeignKey('users.id'),index=True); event_id:Mapped[int]=mapped_column(ForeignKey('events.id'),index=True); ticket_type:Mapped[str]=mapped_column(String(10)); quantity:Mapped[int]=mapped_column(Integer); unit_price:Mapped[int]=mapped_column(Integer); subtotal:Mapped[int]=mapped_column(Integer); discount:Mapped[int]=mapped_column(Integer,default=0); promo_id:Mapped[int]=mapped_column(ForeignKey('promos.id'),nullable=True); status:Mapped[str]=mapped_column(String(20),index=True); payment_status:Mapped[str]=mapped_column(String(30)); deposit_paid:Mapped[int]=mapped_column(Integer,default=0); reservation_expires_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),nullable=True); created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
class PromoRedemption(Base):
    __tablename__='promo_redemptions'; id:Mapped[int]=mapped_column(primary_key=True); promo_id:Mapped[int]=mapped_column(ForeignKey('promos.id')); booking_id:Mapped[int]=mapped_column(ForeignKey('bookings.id'),unique=True); customer_id:Mapped[int]=mapped_column(ForeignKey('users.id')); redeemed_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
class Refund(Base):
    __tablename__='refunds'; id:Mapped[int]=mapped_column(primary_key=True); booking_id:Mapped[int]=mapped_column(ForeignKey('bookings.id'),unique=True); customer_id:Mapped[int]=mapped_column(ForeignKey('users.id')); amount:Mapped[int]=mapped_column(Integer); percentage:Mapped[int]=mapped_column(Integer); reason:Mapped[str]=mapped_column(String(300)); status:Mapped[str]=mapped_column(String(20),default='approved'); created_at:Mapped[datetime]=mapped_column(DateTime(timezone=True),default=now)
