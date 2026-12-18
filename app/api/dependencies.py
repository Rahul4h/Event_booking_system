from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.orm import Session

from ..db import SessionLocal
from ..security import authenticated_user, customer_email

bearer = HTTPBearer(auto_error=False)


def get_db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


def user_dependency(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
):
    return authenticated_user(credentials, db)


def require_roles(*allowed_roles):
    def dependency(user=Depends(user_dependency)):
        if user.role not in allowed_roles:
            raise HTTPException(403, 'Insufficient role')
        return user
    return dependency


def customer_dependency(credentials: HTTPAuthorizationCredentials | None = Depends(bearer)):
    return customer_email(credentials)
