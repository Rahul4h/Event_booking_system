from fastapi import APIRouter, Depends, Header, Request
from sqlalchemy.orm import Session
from ..api.dependencies import get_db, customer_dependency as customer_email_dep
from ..schemas import BookIn, OtpVerify, PayIn, CancelIn
from ..services.bookings import (create_booking as create_booking_use_case, verify_customer_otp as verify_otp_use_case, customer_bookings as customer_bookings_use_case, pay_reservation as pay_reservation_use_case, cancel_booking as cancel_booking_use_case)

router = APIRouter()

@router.post('/api/bookings/{kind}')
def create_booking(kind: str, data: BookIn, idempotency_key: str = Header(alias='Idempotency-Key', min_length=16, max_length=100), db: Session = Depends(get_db)):
    return create_booking_use_case(kind, data, idempotency_key, db)

@router.post('/api/customer/otp/verify')
def verify_customer_otp(data: OtpVerify, request: Request, db: Session = Depends(get_db)):
    return verify_otp_use_case(data, request, db)

@router.get('/api/customer/bookings')
def customer_bookings(email: str = Depends(customer_email_dep), db: Session = Depends(get_db)):
    return customer_bookings_use_case(email, db)

@router.post('/api/customer/bookings/{booking_id}/pay')
def pay_reservation(booking_id: int, data: PayIn, email: str = Depends(customer_email_dep), db: Session = Depends(get_db)):
    return pay_reservation_use_case(booking_id, data, email, db)

@router.post('/api/customer/bookings/{booking_id}/cancel')
def cancel_booking(booking_id: int, data: CancelIn, email: str = Depends(customer_email_dep), db: Session = Depends(get_db)):
    return cancel_booking_use_case(booking_id, data, email, db)
