import asyncio,os
from datetime import datetime,timedelta,timezone
import httpx
BASE=os.getenv('BASE_URL','http://127.0.0.1:8000')
async def main():
 async with httpx.AsyncClient() as c:
  s=str(int(datetime.now().timestamp()));o=(await c.post(BASE+'/api/auth/register',json={'name':'Org','email':f'o{s}@example.com','password':'testpass123','role':'organizer'})).json();buyers=[]
  for i in range(55): buyers.append((await c.post(BASE+'/api/auth/register',json={'name':f'B{i}','email':f'b{i}{s}@example.com','password':'testpass123','role':'customer'})).json()['access_token'])
  n=datetime.now(timezone.utc);e=(await c.post(BASE+'/api/events',headers={'Authorization':'Bearer '+o['access_token']},json={'title':'Concurrency proof','venue':'Hall','event_date':(n+timedelta(days=4)).isoformat(),'sales_end':(n+timedelta(days=2)).isoformat(),'total_seats':10,'vip_capacity':5,'general_capacity':5,'vip_price':10000,'general_price':5000})).json()
  async def attempt(t):
   async with httpx.AsyncClient() as x:return await x.post(BASE+'/api/bookings/book',headers={'Authorization':'Bearer '+t},json={'event_id':e['id'],'ticket_type':'vip','quantity':1})
  rs=await asyncio.gather(*(attempt(t) for t in buyers));accepted=sum(r.status_code==200 for r in rs);rejected=sum(r.status_code==409 for r in rs);print(f'Concurrent attempts={len(rs)}; accepted={accepted}; capacity rejections={rejected}; expected accepted=5');assert accepted==5 and rejected==50
asyncio.run(main())

