from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from ..api.dependencies import get_db, user_dependency as user_dep, require_roles as role
from ..models import User
from ..schemas import EventIn, PromoIn
from ..services.events import events as list_events, create_event as create_event_use_case, create_promo as create_promo_use_case, check_promo as check_promo_use_case
router = APIRouter()

@router.get('/api/events')
def events(db: Session = Depends(get_db)):
    return list_events(db)

@router.post('/api/events')
def create_event(data: EventIn, db: Session = Depends(get_db), user: User = Depends(role('organizer', 'admin'))):
    return create_event_use_case(data, db, user)

@router.post('/api/promos')
def create_promo(data: PromoIn, db: Session = Depends(get_db), user: User = Depends(role('organizer', 'admin'))):
    return create_promo_use_case(data, db, user)

@router.get('/api/promos/check')
def check_promo(event_id: int, ticket_type: str, code: str, db: Session = Depends(get_db)):
    return check_promo_use_case(event_id, ticket_type, code, db)
