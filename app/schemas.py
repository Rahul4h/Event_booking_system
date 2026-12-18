from datetime import datetime

from pydantic import BaseModel, EmailStr, Field, field_validator


class AdminRegister(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    password: str = Field(min_length=12)
    bootstrap_key: str = Field(min_length=8)


class AdminLogin(BaseModel):
    email: EmailStr
    password: str


class OrganizerLogin(BaseModel):
    password: str = Field(min_length=1, max_length=200)


class SetOrganizerPassword(BaseModel):
    password: str = Field(min_length=12, max_length=200)


class CustomerIn(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    email: EmailStr
    phone: str = Field(min_length=7, max_length=32)

    @field_validator('email')
    @classmethod
    def normalize_email(cls, value):
        return value.strip().lower()


class EventIn(BaseModel):
    title: str = Field(min_length=2, max_length=180)
    description: str = ''
    venue: str = Field(min_length=2, max_length=250)
    event_date: datetime
    sales_end: datetime
    total_seats: int = Field(gt=0, le=100000)
    vip_capacity: int = Field(ge=0)
    general_capacity: int = Field(ge=0)
    vip_price: int = Field(ge=0)
    general_price: int = Field(ge=0)


class PromoIn(BaseModel):
    event_id: int
    code: str = Field(min_length=2, max_length=40)
    ticket_type: str
    discount_percent: int = Field(gt=0, le=100)
    usage_limit: int = Field(gt=0)
    expires_at: datetime | None = None


class BookIn(CustomerIn):
    event_id: int
    ticket_type: str
    quantity: int = Field(gt=0, le=20)
    promo_code: str | None = None
    kind: str = 'book'

    @field_validator('promo_code')
    @classmethod
    def normalize_promo(cls, value):
        return value.strip().upper() if value else None


class PayIn(BaseModel):
    amount: int = Field(gt=0)


class CancelIn(BaseModel):
    reason: str = Field(min_length=3, max_length=300)


class OtpVerify(BaseModel):
    email: EmailStr
    otp: str = Field(pattern=r'^[0-9]{6}$')

    @field_validator('email')
    @classmethod
    def normalize_email(cls, value):
        return value.strip().lower()
