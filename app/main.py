from contextlib import asynccontextmanager
import asyncio
from fastapi import FastAPI,Request
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import select
from redis.exceptions import RedisError
from starlette.responses import JSONResponse
from .config import SECRET_KEY,ORGANIZER_PASSWORD,ADMIN_BOOTSTRAP_KEY,APP_ENV
from .db import Base,engine,SessionLocal,now
from .models import User,OrganizerCredential
from .cache import state
from .security import passwords
from .services.ticketing import expire_reservations
from .services.errors import ApplicationError

def _seed():
    if APP_ENV=='production':
        if len(SECRET_KEY)<32 or SECRET_KEY in ('local-dev-only-change-me','generate-a-long-random-secret-before-deploying') or len(ADMIN_BOOTSTRAP_KEY)<32 or ADMIN_BOOTSTRAP_KEY in ('change-this-admin-bootstrap-key','replace-with-a-long-private-bootstrap-key') or len(ORGANIZER_PASSWORD)<12 or ORGANIZER_PASSWORD=='rahul1234':raise RuntimeError('Set strong SECRET_KEY, ADMIN_BOOTSTRAP_KEY, and ORGANIZER_PASSWORD in production')
        state.client.ping()
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        organizer=db.scalar(select(User).where(User.role=='organizer').order_by(User.id).limit(1))
        if not organizer:
            organizer=User(name='Organizer',email='shared-organizer@local.invalid',password_hash='',role='organizer');db.add(organizer);db.flush()
        cred=db.get(OrganizerCredential,1)
        if not cred:
            cred=OrganizerCredential(id=1,password_hash=passwords.hash(ORGANIZER_PASSWORD));db.add(cred);db.flush()
        organizer.password_hash=cred.password_hash
        db.commit()
async def expiry_worker():
    while True:
        await asyncio.sleep(15)
        try:
            with SessionLocal() as db:expire_reservations(db)
        except Exception as exc:print('reservation expiry worker error:',type(exc).__name__)
@asynccontextmanager
async def lifespan(app):
    _seed()
    task=asyncio.create_task(expiry_worker())
    yield
    task.cancel()
    try:await task
    except asyncio.CancelledError:pass
app=FastAPI(title='CoreCraft Event Ticketing API',version='2.0.0',lifespan=lifespan)
app.mount('/static',StaticFiles(directory='static'),name='static')
@app.exception_handler(RedisError)
async def redis_unavailable(request,exc):return JSONResponse({'detail':'Ticket state service temporarily unavailable'},status_code=503,headers={'Retry-After':'1'})
@app.exception_handler(ApplicationError)
async def application_error_handler(request,exc):return JSONResponse({'detail':exc.detail},status_code=exc.status_code)
@app.middleware('http')
async def rate_limit_middleware(request:Request,call_next):
    if request.url.path.startswith('/api/'):
        ip=request.client.host if request.client else 'unknown'
        allowed,wait=await asyncio.to_thread(state.rate_limit,ip)
        if not allowed:return _json_error(429,'Rate limit exceeded; maximum 40 requests/second',{'Retry-After':str(max(1,(wait+999)//1000))})
    return await call_next(request)
def _json_error(code,message,headers=None):
    from starlette.responses import JSONResponse
    return JSONResponse({'detail':message},status_code=code,headers=headers or {})
@app.get('/',include_in_schema=False)
def home():return FileResponse('static/index.html')




from .api.auth import router as auth_router
from .api.events import router as events_router
from .api.bookings import router as bookings_router
from .api.organizer import router as organizer_router

app.include_router(auth_router)
app.include_router(events_router)
app.include_router(bookings_router)
app.include_router(organizer_router)
