from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from ..api.dependencies import get_db, user_dependency as user_dep, require_roles as role
from ..models import User
from ..config import RATE_LIMIT_PER_SECOND
from ..services.reports import organizer_summary as build_summary, organizer_customers as list_customers
router = APIRouter()

@router.get('/api/organizer/summary')
def organizer_summary(db: Session = Depends(get_db), user: User = Depends(role('organizer', 'admin'))):
    return build_summary(db, user)

@router.get('/api/organizer/customers')
def organizer_customers(event_id: int | None = None, db: Session = Depends(get_db), user: User = Depends(role('organizer'))):
    return list_customers(event_id, db, user)

@router.get('/api/health')
def health():
    return {'status': 'ok', 'rate_limit_per_second': RATE_LIMIT_PER_SECOND}
