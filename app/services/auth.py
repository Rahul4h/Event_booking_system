import hmac
from sqlalchemy import select
from sqlalchemy.orm import Session
from ..config import ADMIN_BOOTSTRAP_KEY, ORGANIZER_PASSWORD
from ..db import now
from ..models import User, OrganizerCredential
from ..security import passwords, issue_token as _token, credential_version as _credential_version
from .errors import ApplicationError

def admin_register(data, db):
    if not hmac.compare_digest(data.bootstrap_key,ADMIN_BOOTSTRAP_KEY):raise ApplicationError(403,'Invalid admin bootstrap key')
    if db.scalar(select(User).where(User.email==str(data.email).lower())):raise ApplicationError(409,'Email already registered')
    u=User(name=data.name,email=str(data.email).lower(),password_hash=passwords.hash(data.password),role='admin');db.add(u);db.commit();db.refresh(u)
    return {'access_token':_token(u.id,'admin'),'token_type':'bearer','user':{'name':u.name,'role':u.role}}

def admin_login(data, db):
    u=db.scalar(select(User).where(User.email==str(data.email).lower(),User.role=='admin'))
    if not u or not passwords.verify(data.password,u.password_hash):raise ApplicationError(401,'Incorrect admin email or password')
    return {'access_token':_token(u.id,'admin'),'token_type':'bearer','user':{'name':u.name,'role':u.role}}

def organizer_login(data, db):
    cred=db.get(OrganizerCredential,1);u=db.scalar(select(User).where(User.role=='organizer').order_by(User.id).limit(1))
    if not cred or not u or not passwords.verify(data.password,cred.password_hash):raise ApplicationError(401,'Incorrect organizer password')
    return {'access_token':_token(u.id,'organizer',credential_version=_credential_version(cred)),'token_type':'bearer','user':{'name':'Organizer','role':'organizer'}}

def set_organizer_password(data, db):
    cred=db.get(OrganizerCredential,1)
    if not cred:cred=OrganizerCredential(id=1,password_hash=passwords.hash(data.password));db.add(cred)
    else:cred.password_hash=passwords.hash(data.password)
    organizer=db.scalar(select(User).where(User.role=='organizer').order_by(User.id).limit(1))
    if organizer:organizer.password_hash=cred.password_hash
    cred.updated_at=now()
    db.commit();return {'updated':True}
