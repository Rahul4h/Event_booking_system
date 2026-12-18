from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session
from ..api.dependencies import get_db, user_dependency as user_dep, require_roles as role
from ..models import User
from ..schemas import AdminRegister, AdminLogin, OrganizerLogin, SetOrganizerPassword
from ..security import issue_token as _token
from ..services.auth import admin_register as register_admin, admin_login as authenticate_admin, organizer_login as authenticate_organizer, set_organizer_password as change_organizer_password
router = APIRouter()

@router.post('/api/admin/register')
def admin_register(data: AdminRegister, db: Session = Depends(get_db)):
    return register_admin(data, db)

@router.post('/api/admin/login')
def admin_login(data: AdminLogin, db: Session = Depends(get_db)):
    return authenticate_admin(data, db)

@router.post('/api/organizer/login')
def organizer_login(data: OrganizerLogin, db: Session = Depends(get_db)):
    return authenticate_organizer(data, db)

@router.put('/api/admin/organizer-password')
def set_organizer_password(data: SetOrganizerPassword, db: Session = Depends(get_db), user: User = Depends(role('admin'))):
    return change_organizer_password(data, db)

@router.get('/api/me')
def me(user: User = Depends(user_dep)):
    return {'name': user.name, 'role': user.role}
