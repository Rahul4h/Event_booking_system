import asyncio,os,uuid
from datetime import datetime,timedelta,timezone
import httpx
BASE=os.getenv('BASE_URL','http://127.0.0.1:8000')
async def main():
 async with httpx.AsyncClient(base_url=BASE,timeout=60) as client:
  auth=(await client.post('/api/organizer/login',json={'password':os.getenv('ORGANIZER_PASSWORD','rahul1234')})).json()
  if 'access_token' not in auth:raise RuntimeError(f'Organizer login failed: {auth}')
  now=datetime.now(timezone.utc)
  created=await client.post('/api/events',headers={'Authorization':'Bearer '+auth['access_token']},json={'title':'General concurrency proof '+uuid.uuid4().hex[:8],'venue':'Race test hall','event_date':(now+timedelta(days=4)).isoformat(),'sales_end':(now+timedelta(days=2)).isoformat(),'total_seats':10,'vip_capacity':5,'general_capacity':5,'vip_price':10000,'general_price':5000})
  if created.status_code!=200:raise RuntimeError(f'Event creation failed: {created.text}')
  event=created.json();event_id=event['id']
  assert event['general_capacity']==5 and event['general_price']==5000 and event['vip_capacity']==5 and event['vip_price']==10000
  async def attempt(i):
   body={'name':f'Race Buyer {i}','email':f'race-{uuid.uuid4().hex}@example.com','phone':f'+880170000{i:04d}','event_id':event_id,'ticket_type':'general','quantity':1,'promo_code':None,'kind':'book'}
   return await client.post('/api/bookings/book',headers={'Idempotency-Key':str(uuid.uuid4())},json=body)
  results=await asyncio.gather(*(attempt(i) for i in range(55)))
  accepted=sum(r.status_code==200 for r in results);sold_out=sum(r.status_code==409 for r in results);limited=sum(r.status_code==429 for r in results)
  await asyncio.sleep(1.1)
  final=await client.get('/api/events');after=next(e for e in final.json() if e['id']==event_id)
  summary=await client.get('/api/organizer/summary',headers={'Authorization':'Bearer '+auth['access_token']});sales=next(x for x in summary.json() if x['event']==event['title'])
  print('Concurrent General booking requests:',len(results))
  print('Initial General stock: 5 tickets @ BDT 5,000 each (BDT 25,000 gross if all sell)')
  print(f'Accepted: {accepted}; capacity rejected (409): {sold_out}; rate limited (429): {limited}')
  print('Final General available:',after['available']['general'],'| VIP available:',after['available']['vip'])
  print(f"Collected BDT: {sales['paid_gross']}; 10% platform fee: {sales['platform_fee_10_percent']}; organizer net: {sales['organizer_net']}")
  assert accepted==5 and after['available']['general']==0 and after['available']['vip']==5 and after['general_price']==5000
  assert accepted+sold_out+limited==55
  assert sales['paid_gross']==25000 and sales['platform_fee_10_percent']==2500 and sales['organizer_net']==22500
asyncio.run(main())
