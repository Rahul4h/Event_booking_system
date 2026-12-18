import json, threading, time
from redis import Redis
from redis.exceptions import RedisError
from .config import REDIS_URL, RATE_LIMIT_PER_SECOND, APP_ENV
class RedisState:
    def __init__(self):
        self.client=Redis.from_url(REDIS_URL,decode_responses=True,socket_connect_timeout=0.25,socket_timeout=0.25)
        self.lock=threading.Lock(); self.memory={}; self.buckets={}; self.capacity=RATE_LIMIT_PER_SECOND; self.retry_after=0.0
        self.lua='''local cap=tonumber(ARGV[1]); local rate=tonumber(ARGV[2]); local now=tonumber(ARGV[3]); local vals=redis.call('HMGET',KEYS[1],'tokens','ts'); local tokens=tonumber(vals[1]) or cap; local ts=tonumber(vals[2]) or now; tokens=math.min(cap,tokens+math.max(0,now-ts)*rate/1000); local allowed=0; local wait=0; if tokens>=1 then tokens=tokens-1; allowed=1 else wait=math.ceil((1-tokens)*1000/rate) end; redis.call('HSET',KEYS[1],'tokens',tokens,'ts',now); redis.call('PEXPIRE',KEYS[1],math.ceil(cap/rate*2000)); return {allowed,wait}'''
    def _call(self,fn):
        if time.monotonic()<self.retry_after:return False,None
        try:
            value=fn();self.retry_after=0.0;return True,value
        except RedisError:
            self.retry_after=time.monotonic()+2.0;return False,None
    def rate_limit(self,key,now_ms=None):
        key='ratelimit:'+key; stamp=time.time()*1000 if now_ms is None else float(now_ms)
        ok,result=self._call(lambda:self.client.eval(self.lua,1,key,self.capacity,RATE_LIMIT_PER_SECOND,stamp))
        if ok:return bool(int(result[0])),int(result[1])
        if APP_ENV=='production':return False,1000
        mono=time.monotonic() if now_ms is None else float(now_ms)/1000
        with self.lock:
            tokens,last=self.buckets.get(key,(float(self.capacity),mono));tokens=min(self.capacity,tokens+max(0,mono-last)*RATE_LIMIT_PER_SECOND)
            if tokens>=1:tokens-=1;allowed=True;wait=0
            else:allowed=False;wait=int((1-tokens)*1000/RATE_LIMIT_PER_SECOND)+1
            self.buckets[key]=(tokens,mono);return allowed,wait
    def put(self,key,value,ttl):
        raw=value if isinstance(value,str) else json.dumps(value,separators=(',',':'))
        ok,_=self._call(lambda:self.client.setex(key,ttl,raw))
        if not ok:
            if APP_ENV=='production':raise RedisError('Redis state store unavailable')
            with self.lock:self.memory[key]=(raw,time.monotonic()+ttl)
    def get_with_ttl(self,key):
        script="local v=redis.call('GET',KEYS[1]); if not v then return nil end; return {v,redis.call('PTTL',KEYS[1])}"
        ok,result=self._call(lambda:self.client.eval(script,1,key))
        if ok:
            if not result:return None
            raw=result[0]
            try:value=json.loads(raw)
            except (TypeError,ValueError):value=raw
            return value,max(0,int(result[1]))
        if APP_ENV=='production':raise RedisError('Redis state store unavailable')
        with self.lock:
            item=self.memory.get(key)
            if not item or item[1]<=time.monotonic():self.memory.pop(key,None);return None
            try:value=json.loads(item[0])
            except (TypeError,ValueError):value=item[0]
            return value,max(0,int((item[1]-time.monotonic())*1000))
    def set_if_absent(self,key,value,ttl):
        raw=value if isinstance(value,str) else json.dumps(value,separators=(',',':'))
        ok,result=self._call(lambda:self.client.set(key,raw,nx=True,ex=ttl))
        if ok:return bool(result)
        if APP_ENV=='production':raise RedisError('Redis state store unavailable')
        with self.lock:
            item=self.memory.get(key)
            if item and item[1]>time.monotonic():return False
            self.memory[key]=(raw,time.monotonic()+ttl);return True
    def get(self,key):
        ok,value=self._call(lambda:self.client.get(key))
        if ok:
            if value is None:
                with self.lock:
                    item=self.memory.get(key)
                    if item and item[1]>time.monotonic():
                        try:return json.loads(item[0])
                        except (TypeError,ValueError):return item[0]
                    self.memory.pop(key,None)
                return None
            try:return json.loads(value)
            except (TypeError,ValueError):return value
        if APP_ENV=='production':raise RedisError('Redis state store unavailable')
        with self.lock:
            item=self.memory.get(key)
            if not item:return None
            if item[1]<=time.monotonic():self.memory.pop(key,None);return None
            try:return json.loads(item[0])
            except (TypeError,ValueError):return item[0]
    def delete(self,*keys):
        if not keys:return
        ok,_=self._call(lambda:self.client.delete(*keys))
        if not ok:
            if APP_ENV=='production':raise RedisError('Redis state store unavailable')
            with self.lock:
                for key in keys:self.memory.pop(key,None)
    def consume_field(self,key,field,expected):
        script="local v=redis.call('GET',KEYS[1]); if not v then return 0 end; local o=cjson.decode(v); if o[ARGV[1]]==ARGV[2] then redis.call('DEL',KEYS[1]); return 1 end; return 0"
        ok,result=self._call(lambda:self.client.eval(script,1,key,field,expected))
        if ok:return bool(int(result))
        if APP_ENV=='production':raise RedisError('Redis state store unavailable')
        with self.lock:
            item=self.memory.get(key)
            if not item or item[1]<=time.monotonic():self.memory.pop(key,None);return False
            try:obj=json.loads(item[0])
            except (TypeError,ValueError):return False
            if obj.get(field)!=expected:return False
            self.memory.pop(key,None);return True
    def increment_ttl(self,key,ttl):
        ok,value=self._call(lambda:self.client.incr(key))
        if ok:
            if int(value)==1:self.client.expire(key,ttl)
            return int(value)
        if APP_ENV=='production':raise RedisError('Redis state store unavailable')
        with self.lock:
            item=self.memory.get(key);count=int(item[0])+1 if item and item[1]>time.monotonic() else 1
            self.memory[key]=(str(count),time.monotonic()+ttl);return count
state=RedisState()
