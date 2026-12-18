import hashlib
import hmac
import secrets
from datetime import timedelta

import jwt
from fastapi import HTTPException
from jwt.exceptions import InvalidTokenError
from pwdlib import PasswordHash
from sqlalchemy.orm import Session

from .cache import state
from .config import SECRET_KEY
from .db import now
from .models import OrganizerCredential, User

passwords = PasswordHash.recommended()


def credential_version(credential) -> int:
    stamp = credential.updated_at
    if stamp.tzinfo is None:
        from datetime import timezone
        stamp = stamp.replace(tzinfo=timezone.utc)
    return int(stamp.timestamp() * 1_000_000)


def issue_token(subject, role_name, ttl_hours=8, credential_version=None):
    claims = {'sub': str(subject), 'role': role_name, 'exp': now() + timedelta(hours=ttl_hours)}
    if credential_version is not None:
        claims['credential_version'] = credential_version
    return jwt.encode(claims, SECRET_KEY, algorithm='HS256')


def decode_token(credentials):
    if not credentials:
        raise HTTPException(401, 'Authentication required')
    try:
        return jwt.decode(credentials.credentials, SECRET_KEY, algorithms=['HS256'])
    except (InvalidTokenError, KeyError):
        raise HTTPException(401, 'Invalid or expired token')


def authenticated_user(credentials, db: Session):
    claims = decode_token(credentials)
    if claims.get('role') not in ('organizer', 'admin'):
        raise HTTPException(403, 'Organizer or admin role required')
    try:
        user = db.get(User, int(claims['sub']))
    except (ValueError, TypeError):
        user = None
    if not user or user.role != claims['role']:
        raise HTTPException(401, 'Account is no longer active')
    if user.role == 'organizer':
        credential = db.get(OrganizerCredential, 1)
        if not credential or claims.get('credential_version') != credential_version(credential):
            raise HTTPException(401, 'Organizer password changed; sign in again')
    return user


def customer_email(credentials):
    claims = decode_token(credentials)
    if claims.get('role') != 'customer':
        raise HTTPException(403, 'Customer session required')
    email = state.get('customer_session:' + str(claims.get('sub')))
    if not isinstance(email, str):
        raise HTTPException(401, 'Customer session expired; verify a current OTP')
    return email


def otp_digest(email: str, code: str) -> str:
    return hmac.new(SECRET_KEY.encode(), (email + '|' + code).encode(), hashlib.sha256).hexdigest()


def issue_otp(email: str, ttl: int = 60):
    key = 'otp:' + email
    for _ in range(3):
        current = state.get_with_ttl(key)
        if current and isinstance(current[0], dict) and current[0].get('code'):
            return str(current[0]['code']), max(1, (current[1] + 999) // 1000)
        code = f'{secrets.randbelow(1_000_000):06d}'
        if state.set_if_absent(key, {'digest': otp_digest(email, code), 'code': code}, ttl):
            return code, ttl
    raise HTTPException(503, 'Unable to issue a customer OTP; retry with the same Idempotency-Key')
