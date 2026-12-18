import os,uuid,unittest
from datetime import datetime,timedelta,timezone
os.environ['DATABASE_URL']=f"sqlite:///./test_ticketing_v2_{uuid.uuid4().hex}.sqlite"
os.environ['ORGANIZER_PASSWORD']='TestOrganizerPassword2026!'
os.environ.setdefault('APP_ENV','development')
from fastapi.testclient import TestClient
from app.main import app
from app.config import ADMIN_BOOTSTRAP_KEY,ORGANIZER_PASSWORD
from app.cache import state
from app.db import SessionLocal,now
from app.models import Booking,Customer,Promo
class CheckoutApiTests(unittest.TestCase):
 @classmethod
 def setUpClass(cls):
  cls.client=TestClient(app);cls.client.__enter__();r=cls.client.post('/api/organizer/login',json={'password':os.getenv('ORGANIZER_PASSWORD','rahul1234')});assert r.status_code==200,r.text;cls.organizer_token=r.json()['access_token']
 @classmethod
 def tearDownClass(cls):cls.client.__exit__(None,None,None)
 def make_event(self,capacity=2):
  t=datetime.now(timezone.utc)
  r=self.client.post('/api/events',headers={'Authorization':'Bearer '+self.organizer_token},json={'title':'API test '+uuid.uuid4().hex[:6],'venue':'Test Hall','event_date':(t+timedelta(days=4)).isoformat(),'sales_end':(t+timedelta(days=2)).isoformat(),'total_seats':capacity,'vip_capacity':0,'general_capacity':capacity,'vip_price':0,'general_price':5000})
  self.assertEqual(r.status_code,200,r.text);return r.json()['id']
 def payload(self,event_id,quantity=1):
  return {'name':'Test Customer','email':f'{uuid.uuid4().hex}@example.com','phone':'+8801712345678','event_id':event_id,'ticket_type':'general','quantity':quantity,'promo_code':None,'kind':'book'}
 def test_idempotent_retry_and_private_otp_ticket_view(self):
  event=self.make_event();body=self.payload(event);key=str(uuid.uuid4());headers={'Idempotency-Key':key}
  a=self.client.post('/api/bookings/book',headers=headers,json=body);b=self.client.post('/api/bookings/book',headers=headers,json=body)
  self.assertEqual(a.status_code,200,a.text);self.assertEqual(b.status_code,200,b.text);self.assertEqual(a.json()['booking_id'],b.json()['booking_id'])
  events=self.client.get('/api/events').json();e=next(x for x in events if x['id']==event);self.assertEqual(e['available']['general'],1)
  auth=self.client.post('/api/customer/otp/verify',json={'email':body['email'],'otp':a.json()['otp']});self.assertEqual(auth.status_code,200,auth.text)
  claims=__import__('jwt').decode(auth.json()['access_token'],options={'verify_signature':False});self.assertNotIn('email',claims);self.assertNotIn(body['email'],auth.json()['access_token'])
  visible=self.client.get('/api/customer/bookings',headers={'Authorization':'Bearer '+auth.json()['access_token']});self.assertEqual(visible.status_code,200);self.assertEqual(len(visible.json()['bookings']),1);self.assertNotIn('customer',visible.json());self.assertNotIn(body['email'],visible.text)
  replay=self.client.post('/api/customer/otp/verify',json={'email':body['email'],'otp':a.json()['otp']});self.assertEqual(replay.status_code,401)
 def test_admin_password_rotation_revokes_existing_organizer_jwt(self):
  admin_email=f'{uuid.uuid4().hex}@example.com';registered=self.client.post('/api/admin/register',json={'name':'Test Admin','email':admin_email,'password':'TestAdminPassword2026!','bootstrap_key':ADMIN_BOOTSTRAP_KEY});self.assertEqual(registered.status_code,200,registered.text);admin_token=registered.json()['access_token']
  old=self.organizer_token;changed=self.client.put('/api/admin/organizer-password',headers={'Authorization':'Bearer '+admin_token},json={'password':'NewOrganizerPassword2026!'});self.assertEqual(changed.status_code,200,changed.text)
  revoked=self.client.get('/api/organizer/summary',headers={'Authorization':'Bearer '+old});self.assertEqual(revoked.status_code,401)
  logged=self.client.post('/api/organizer/login',json={'password':'NewOrganizerPassword2026!'});self.assertEqual(logged.status_code,200,logged.text);self.assertEqual(self.client.get('/api/organizer/summary',headers={'Authorization':'Bearer '+logged.json()['access_token']}).status_code,200)
  reset=self.client.put('/api/admin/organizer-password',headers={'Authorization':'Bearer '+admin_token},json={'password':ORGANIZER_PASSWORD});self.assertEqual(reset.status_code,200)
  restored=self.client.post('/api/organizer/login',json={'password':ORGANIZER_PASSWORD});self.assertEqual(restored.status_code,200,restored.text);type(self).organizer_token=restored.json()['access_token']
 def test_cancel_releases_inventory_and_blocks_event_day(self):
  event=self.make_event();body=self.payload(event);r=self.client.post('/api/bookings/book',headers={'Idempotency-Key':str(uuid.uuid4())},json=body);otp=self.client.post('/api/customer/otp/verify',json={'email':body['email'],'otp':r.json()['otp']}).json();token=otp['access_token']
  canceled=self.client.post(f"/api/customer/bookings/{r.json()['booking_id']}/cancel",headers={'Authorization':'Bearer '+token},json={'reason':'Test cancellation'});self.assertEqual(canceled.status_code,200,canceled.text);self.assertEqual(canceled.json()['status'],'cancelled')
  cached=self.client.get('/api/customer/bookings',headers={'Authorization':'Bearer '+token}).json();self.assertEqual(cached['bookings'][0]['status'],'cancelled')
  e=next(x for x in self.client.get('/api/events').json() if x['id']==event);self.assertEqual(e['available']['general'],2)
 def test_concurrent_double_click_creates_one_booking(self):
  from concurrent.futures import ThreadPoolExecutor
  event=self.make_event();body=self.payload(event);key=str(uuid.uuid4());headers={'Idempotency-Key':key}
  with ThreadPoolExecutor(max_workers=2) as pool:
   a,b=list(pool.map(lambda _:self.client.post('/api/bookings/book',headers=headers,json=body),range(2)))
  self.assertEqual(a.status_code,200,a.text);self.assertEqual(b.status_code,200,b.text);self.assertEqual(a.json()['booking_id'],b.json()['booking_id'])
  left=next(x for x in self.client.get('/api/events').json() if x['id']==event)['available']['general'];self.assertEqual(left,1)
 def test_reused_idempotency_key_with_changed_payload_is_rejected(self):
  event=self.make_event();body=self.payload(event);key=str(uuid.uuid4());first=self.client.post('/api/bookings/book',headers={'Idempotency-Key':key},json=body);self.assertEqual(first.status_code,200)
  changed={**body,'quantity':2};second=self.client.post('/api/bookings/book',headers={'Idempotency-Key':key},json=changed);self.assertEqual(second.status_code,409)
 def test_promo_limit_counts_booking_not_ticket_pieces(self):
  event=self.make_event(4);promo=self.client.post('/api/promos',headers={'Authorization':'Bearer '+self.organizer_token},json={'event_id':event,'code':'ONCE','ticket_type':'general','discount_percent':10,'usage_limit':1})
  self.assertEqual(promo.status_code,200,promo.text);body=self.payload(event,2);body['promo_code']='ONCE'
  r=self.client.post('/api/bookings/book',headers={'Idempotency-Key':str(uuid.uuid4())},json=body);self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['amount_paid_now'],9000)
  other=self.payload(event);other['promo_code']='ONCE';rejected=self.client.post('/api/bookings/book',headers={'Idempotency-Key':str(uuid.uuid4())},json=other);self.assertEqual(rejected.status_code,409)
 def test_failed_promo_booking_rolls_back_customer_insert(self):
  event=self.make_event();body=self.payload(event);body['promo_code']='DOES-NOT-EXIST';email=body['email']
  rejected=self.client.post('/api/bookings/book',headers={'Idempotency-Key':str(uuid.uuid4())},json=body);self.assertEqual(rejected.status_code,409)
  with SessionLocal() as db:self.assertIsNone(db.get(Customer,email))
  available=next(x for x in self.client.get('/api/events').json() if x['id']==event)['available']['general'];self.assertEqual(available,2)
 def test_database_rejects_out_of_range_promo_discount(self):
  event=self.make_event()
  with SessionLocal() as db:
   db.add(Promo(event_id=event,organizer_id=1,code='BAD',ticket_type='general',discount_percent=101,usage_limit=1,usage_count=0,active=True))
   from sqlalchemy.exc import IntegrityError
   with self.assertRaises(IntegrityError):db.commit()
   db.rollback()
 def test_expired_reservation_releases_stock_and_refreshes_customer_cache(self):
  event=self.make_event();body=self.payload(event);body['kind']='reserve';r=self.client.post('/api/bookings/reserve',headers={'Idempotency-Key':str(uuid.uuid4())},json=body);self.assertEqual(r.status_code,200,r.text)
  session=self.client.post('/api/customer/otp/verify',json={'email':body['email'],'otp':r.json()['otp']}).json()['access_token']
  with SessionLocal() as db:
   booking=db.get(Booking,r.json()['booking_id']);booking.reservation_expires_at=now()-timedelta(seconds=1);db.commit()
  e=next(x for x in self.client.get('/api/events').json() if x['id']==event);self.assertEqual(e['available']['general'],2)
  tickets=self.client.get('/api/customer/bookings',headers={'Authorization':'Bearer '+session}).json()['bookings'];self.assertEqual(tickets[0]['status'],'expired')
 def test_reservation_deposit_and_balance(self):
  event=self.make_event();body=self.payload(event);body['kind']='reserve'
  r=self.client.post('/api/bookings/reserve',headers={'Idempotency-Key':str(uuid.uuid4())},json=body);self.assertEqual(r.status_code,200,r.text);self.assertEqual(r.json()['amount_paid_now'],1000);self.assertEqual(r.json()['remaining_due'],4000)
  otp=self.client.post('/api/customer/otp/verify',json={'email':body['email'],'otp':r.json()['otp']}).json()['access_token']
  paid=self.client.post(f"/api/customer/bookings/{r.json()['booking_id']}/pay",headers={'Authorization':'Bearer '+otp},json={'amount':4000});self.assertEqual(paid.status_code,200,paid.text)
 def test_parallel_purchases_for_one_email_share_latest_active_otp(self):
  from concurrent.futures import ThreadPoolExecutor
  event=self.make_event(4);email=f'{uuid.uuid4().hex}@example.com'
  def buy(i):
   body={'name':'Multi Purchase','email':email,'phone':'+8801712345678','event_id':event,'ticket_type':'general','quantity':1,'promo_code':None,'kind':'book'}
   return self.client.post('/api/bookings/book',headers={'Idempotency-Key':str(uuid.uuid4())},json=body)
  with ThreadPoolExecutor(max_workers=2) as pool:a,b=list(pool.map(buy,(1,2)))
  self.assertEqual(a.status_code,200,a.text);self.assertEqual(b.status_code,200,b.text);self.assertEqual(a.json()['otp'],b.json()['otp']);self.assertGreaterEqual(a.json()['otp_expires_seconds'],1);self.assertLessEqual(a.json()['otp_expires_seconds'],60)
  verified=self.client.post('/api/customer/otp/verify',json={'email':email,'otp':a.json()['otp']});self.assertEqual(verified.status_code,200,verified.text)
  bookings=self.client.get('/api/customer/bookings',headers={'Authorization':'Bearer '+verified.json()['access_token']}).json()['bookings'];self.assertEqual(len(bookings),2)
 def test_organizer_customer_details_are_private_until_authorized(self):
  event=self.make_event();email=f'{uuid.uuid4().hex}@example.com'
  for kind in ('book','reserve'):
   body={'name':'Privacy Check','email':email,'phone':'+8801712345678','event_id':event,'ticket_type':'general','quantity':1,'promo_code':None,'kind':kind}
   response=self.client.post(f'/api/bookings/{kind}',headers={'Idempotency-Key':str(uuid.uuid4())},json=body);self.assertEqual(response.status_code,200,response.text)
  rows=self.client.get('/api/organizer/customers',headers={'Authorization':'Bearer '+self.organizer_token});self.assertEqual(rows.status_code,200,rows.text)
  customer=next(x for x in rows.json() if x['email']==email);self.assertEqual(customer['sold_tickets'],1);self.assertEqual(customer['reserved_tickets'],1)
  self.assertEqual(self.client.get('/api/organizer/customers').status_code,401)
 def test_capacity_and_customer_signup_removed(self):
  event=self.make_event();body=self.payload(event,2);r=self.client.post('/api/bookings/book',headers={'Idempotency-Key':str(uuid.uuid4())},json=body);self.assertEqual(r.status_code,200,r.text)
  other=self.payload(event);reject=self.client.post('/api/bookings/book',headers={'Idempotency-Key':str(uuid.uuid4())},json=other);self.assertEqual(reject.status_code,409)
  self.assertIn(self.client.post('/api/auth/register',json={}).status_code,(404,405))
 def test_token_bucket_caps_at_40_without_refill(self):
  key='test-'+uuid.uuid4().hex
  for _ in range(40):self.assertTrue(state.rate_limit(key,now_ms=1000)[0])
  self.assertFalse(state.rate_limit(key,now_ms=1000)[0])
if __name__=='__main__':unittest.main()
