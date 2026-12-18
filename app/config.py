import os
from dotenv import load_dotenv
load_dotenv()
SECRET_KEY=os.getenv('SECRET_KEY','local-dev-only-change-me')
DATABASE_URL=os.getenv('DATABASE_URL','sqlite:///./ticketing_v2.sqlite')
REDIS_URL=os.getenv('REDIS_URL','redis://localhost:6379/0')
RESERVATION_HOURS=int(os.getenv('RESERVATION_HOURS','48'))
ORGANIZER_PASSWORD=os.getenv('ORGANIZER_PASSWORD','rahul1234')
ADMIN_BOOTSTRAP_KEY=os.getenv('ADMIN_BOOTSTRAP_KEY','change-this-admin-bootstrap-key')
RATE_LIMIT_PER_SECOND=int(os.getenv('RATE_LIMIT_PER_SECOND','40'))
APP_ENV=os.getenv('APP_ENV','development').lower()
