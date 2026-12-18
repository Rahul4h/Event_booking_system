from getpass import getpass
from sqlalchemy import select
from .db import Base,engine,SessionLocal
from .models import User
from .main import passwords
Base.metadata.create_all(engine)
email=input('Admin email: ').strip().lower(); name=input('Admin name: ').strip(); password=getpass('Admin password (8+ chars): ')
if len(password)<8: raise SystemExit('Password must be at least 8 characters')
with SessionLocal() as db:
 if db.scalar(select(User).where(User.email==email)): raise SystemExit('Email already exists')
 db.add(User(name=name,email=email,password_hash=passwords.hash(password),role='admin'));db.commit()
print('Admin created')
