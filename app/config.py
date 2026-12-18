import os
from dotenv import load_dotenv
load_dotenv()
SECRET_KEY=os.getenv('SECRET_KEY','local-dev-only-change-me')
DATABASE_URL=os.getenv('DATABASE_URL','sqlite:///./ticketing.db')
RESERVATION_HOURS=int(os.getenv('RESERVATION_HOURS','48'))
