import json, os, secrets, threading, time, urllib.request, datetime, re
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
# Fixed UTC+08:00 for application clocks and Python request logs.
CST=datetime.timezone(datetime.timedelta(hours=8),'UTC+08:00')
os.environ['TZ']='UTC-8'  # POSIX TZ uses the opposite sign
if hasattr(time,'tzset'):time.tzset()
os.chdir(Path(__file__).parent)
os.umask(0o077)
key=Path('admin-key.txt')
if not key.exists(): key.write_text(secrets.token_urlsafe(24))
password=key.read_bytes().strip()
assert password
file=Path('records.json')
state=json.loads(file.read_text()) if file.exists() else dict(rows=[[],[],[],[]],info=['','',''],status={})
lock=threading.Lock()
for row in state['rows'][3]:
    if len(row['id'])<=3:row['id']=row['date'][:4]+row['id'].zfill(3)
state['status'].pop('3',None)
revision=time.time_ns()
def save():
    global revision
    tmp=file.with_suffix('.tmp')
    tmp.write_text(json.dumps(state,ensure_ascii=False))
    tmp.replace(file)
    revision=time.time_ns()
def record(i,id,date,a,auto=False):
    if i==0 and re.fullmatch('[0-9]{1,3}',id):
        id=date[:4]+id.zfill(3)
    if i==3:
        if not re.fullmatch(r'(?:[0-9]{4})?[0-9]{1,3}',id): raise ValueError()
        period=int(id[-3:])
        if not 1<=period<=366 or (len(id)>3 and id[:-3]!=date[:4]): raise ValueError()
        id=date[:4]+f'{period:03}' 
    if not (re.fullmatch('[0-9]{1,12}',id) and datetime.date.fromisoformat(date).isoformat()==date and len(a)==len(set(a))==7 and all(type(x)==int and 1<=x<=49 for x in a)): raise ValueError()
    if auto and any(r['id']==id and not r.get('auto') for r in state['rows'][i]):
        return
    rows=[r for r in state['rows'][i] if r['id']!=id]
    rows.append(dict(id=id,date=date,a=a,auto=auto))
    state['rows'][i]=sorted(rows,key=lambda r:(r['date'],int(r['id'])),reverse=True)[:None if i==0 else 60]
def parse_old(obj,now):
    parts=obj['k'].split(',')
    if len(parts)!=13 or not all(re.fullmatch('[0-9]{1,3}',v) for v in parts[:11]):
        raise ValueError()
    period,*numbers,nxt,m,d=map(int,parts[:11])
    dates=[]
    for year in range(now.year-1,now.year+2):
        try: dates.append(datetime.date(year,m,d))
        except ValueError: pass
    upcoming=min(dates,key=lambda day:abs(day-now.date()))
    drawn=upcoming-datetime.timedelta(days=1)
    if upcoming not in (now.date(),now.date()+datetime.timedelta(days=1)) or (upcoming==now.date() and now.time()>=datetime.time(21,35)):
        raise ValueError('开奖数据过期')
    if drawn==now.date() and now.time()<datetime.time(21,30):raise ValueError('未到开奖时间')
    if not 1<=nxt<=366 or (nxt!=period+1 and nxt!=1):raise ValueError()
    return str(period),drawn.isoformat(),numbers,f'第{nxt}期 {upcoming} 21:30'

def sync_old():
    with urllib.request.urlopen(urllib.request.Request('https://7788168.shop/tool/apix.php?lx=lam',headers={'User-Agent':'LotterySync/1.0','Accept':'application/json'}),timeout=10) as response:
        obj=json.load(response)
    now=datetime.datetime.now(CST)
    period,date,numbers,title=parse_old(obj,now)
    with lock:
        record(3,period,date,numbers,auto=True)
        state['status']['3']=dict(ok=True,stamp=int(time.time()*1000),next=title)
        save()

def poll(i):
    while True:
        try:
            if i==3:
                sync_old()
            else:
                with urllib.request.urlopen('https://49208.com/unite49/h5/index/lastLotteryRecord?lotteryType='+str(3-i),timeout=10) as response:
                    obj=json.load(response)
                d=obj['data']
                if obj['code']!=10000 or d['lotteryType']!=3-i: raise ValueError()
                with lock:
                    record(i,str(d['year'])+d['periodStr'],d['lotteryTime'],[int(x['number']) for x in d['numberList']])
                    state['status'][str(i)]=dict(ok=True,stamp=obj['serverTime'],next=d['title'])
                    save()
        except Exception as e:
            print('同步失败',i,e,flush=True)
            with lock: state['status'].setdefault(str(i),{})['ok']=False
        time.sleep(30)
state.setdefault('settings',dict(theme='mint',clock='22:33',seconds=35,name='澳门新新彩',notice='请理性看待开奖结果，历史数据仅供查阅。',admin='gold'))
def require(valid):
    if not valid:raise ValueError()
def start(date,cfg):
    return int(datetime.datetime.strptime(date+' '+cfg['clock'],'%Y-%m-%d %H:%M').replace(tzinfo=CST).timestamp())
# One public, date-bound set of suggestions per Beijing calendar day.
def recommendations(now):
    today=datetime.datetime.fromtimestamp(now,CST).date()
    date=today.isoformat()
    archive=state.setdefault('suggestions',{})
    if date not in archive:
        records=state['rows'][0]
        job=state.get('pending')
        planned=job if job and job['date']==date else None
        cutoff=planned['start'] if planned else start(date,state['settings'])
        already_drawn=any(row['date']==date for row in records)
        if already_drawn or (now>=cutoff and not (now-cutoff<1 and planned)):
            archive[date]=None
        else:
            rng=secrets.SystemRandom()
            signs='鼠牛虎兔龙蛇马羊猴鸡狗猪'
            archive[date]=dict(date=date,created=now,
                animals=[rng.sample(signs,n) for n in (3,5,6,9)],
                numbers=[sorted(rng.sample(range(1,50),n)) for n in (8,9,12,18,24)])
        save()
    return archive

def report(now):
    today=datetime.datetime.fromtimestamp(now,CST).date()
    archive=recommendations(now)
    def one(day):
        date=day.isoformat()
        actual=next((r for r in state['rows'][0] if r['date']==date),None)
        job=state.get('pending')
        source=actual or (job if job and job['date']==date else None)
        issue=source['id'] if source else day.strftime('%Y%j')
        return dict(date=date,id=issue,picks=archive.get(date),
                    result=actual['a'][-1] if actual else None,
                    preset=bool(actual and actual.get('preset')))
    dates=list(dict.fromkeys(row['date'] for row in state['rows'][0] if row['date']<today.isoformat()))[:5]
    recent=[one(datetime.date.fromisoformat(date)) for date in dates]
    return dict(today=one(today),previous=recent[0] if recent else one(today-datetime.timedelta(days=1)),recent=recent)

def save_links(lines):
    from urllib.parse import urlsplit
    require(isinstance(lines,str) and len(lines)<=40000)
    for line in lines.splitlines():
        if not line.strip():continue
        title,sep,url=line.partition('|')
        url=url.strip()
        parsed=urlsplit(url)
        require(sep and 0<len(title.strip())<=80 and parsed.scheme in ('http','https')
                and parsed.hostname and not parsed.username and not parsed.password
                and not any(c.isspace() for c in url))
    state['info'][1]=lines

def advance(now):
    recommendations(now)
    job=state.get('pending')
    if job and now>=job['start']+job['seconds']:
        record(0,job['id'],job['date'],job['a'])
        next(r for r in state['rows'][0] if r['id']==job['id'])['preset']=True
        state.pop('pending')
        save()
def public(now,light=False):
    advance(now)
    res=dict(now=now,revision=str(revision),timezone="UTC+08:00",settings=state['settings'],live=None,last=state['rows'][0][0]['id'] if state['rows'][0] else '')
    if not light:res.update(rows=state['rows'],info=state['info'],status=state['status'],reports=report(now))
    job=state.get('pending')
    if job:
        count=max(0,int((now-job['start'])*7/job['seconds']))
        res['live']=dict(job,a=job['a'][:count])
    return res
def process(data,now):
    advance(now)
    job=state.get('pending')
    action=data.get('action')
    cfg=state['settings']
    if action=='read':return dict(public(now),pending=job)
    if action=='settings':
        c=data['settings']
        require(c.keys()==cfg.keys() and c['theme'] in ('mint','classic','spring','night','jade') and c['admin'] in ('gold','light','blue'))
        require(type(c['seconds'])==int and 30<=c['seconds']<=45 and re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d',c['clock']))
        require(all(isinstance(c[k],str) and 0<len(c[k].strip())<=size for k,size in [('name',12),('notice',250)]))
        if job and (c['clock']!=cfg['clock'] or c['seconds']!=cfg['seconds']):
            require(now<job['start'] and start(job['date'],c)>now)
            job.update(start=start(job['date'],c),seconds=c['seconds'])
        state['settings']=c
    elif action=='schedule':
        require(not job or now<job['start'])
        date=data['date']
        when=start(date,cfg)
        issue=data['id']
        if re.fullmatch('[0-9]{1,3}',issue):issue=date[:4]+issue.zfill(3)
        require(re.fullmatch(date[:4]+'[0-9]{3}',issue) and when>now)
        require(not any(r['id']==issue or r['date']>=date for r in state['rows'][0]))
        a=data['a']
        require(isinstance(a,list) and len(a)==len(set(a))==7 and all(type(n)==int and 1<=n<=49 for n in a))
        state['pending']=dict(date=date,id=issue,start=when,seconds=cfg['seconds'],a=a)
    elif action=='cancel':
        require(job and job['start']>now)
        state.pop('pending')
    elif action=='links':
        save_links(data['links'])
    elif 'info' in data:
        a=data['info']
        require(type(a)==list and len(a)==3 and all(type(x)==str for x in a))
        state['info']=a
    else:
        i=data['i']
        require(i in (0,3))
        if i==0 and job:
            require(data['id'] not in (job['id'],job['id'][-3:]) and (data.get('delete') or data['date']<job['date']))
        if data.get('delete'):
            state['rows'][i]=[r for r in state['rows'][i] if r['id']!=data['id']]
        else:
            if i==0:require(data['date']<=datetime.datetime.fromtimestamp(now,CST).date().isoformat())
            record(i,data['id'],data['date'],data['a'])
    save()
    return dict(public(now),pending=state.get('pending'))
def ticker():
    while True:
        with lock:advance(time.time())
        time.sleep(.25)

class Handler(BaseHTTPRequestHandler):
    def log_date_time_string(self):
        return datetime.datetime.now(CST).isoformat(timespec="seconds")
    def reply(self,body,mime='application/json',code=200):
        self.send_response(code)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def do_GET(self):
        p=self.path.split('?')[0]
        if p=='/api':
            with lock: body=json.dumps(public(time.time(),self.path=='/api?live')).encode()
            return self.reply(body)
        name={'/':'index.html','/admin':'admin.html','/index.html':'index.html','/0.jpg':'0.jpg','/1.png':'1.png','/2.jpg':'2.jpg'}.get(p)
        if not name:return self.send_error(404)
        self.reply((Path('site')/name).read_bytes(), 'text/html' if name.endswith('html') else 'image/png' if name.endswith('png') else 'image/jpeg')
    def do_POST(self):
        if self.path!='/api' or not secrets.compare_digest(password,self.headers.get('X-Key','').encode()):
            time.sleep(.5)
            return self.reply(b'{}',code=403)
        try:
            n=int(self.headers['Content-Length'])
            if not 0<n<=200000:raise ValueError()
            data=json.loads(self.rfile.read(n))
            with lock: body=json.dumps(process(data,time.time())).encode()
        except (ValueError,TypeError,KeyError,IndexError,OverflowError,AttributeError):return self.reply(b'{}',code=400)
        self.reply(body)
def import_history():
    seed=Path('history.json')
    if not seed.exists() or state.get('history2026359'):return
    old=state['rows'][0]
    ids={r['date'][:4]+r['id'].zfill(3) if len(r['id'])<=3 else r['id'] for r in old}
    dates={r['date'] for r in old}
    for r in json.loads(seed.read_text()):
        if r['id'] not in ids and r['date'] not in dates:
            record(0,r['id'],r['date'],r['a'])
    state['history2026359']=True
    save()

if __name__=='__main__':
    import_history()
    recommendations(time.time())
    threading.Thread(target=ticker,daemon=True).start()
    for i in (1,2,3):threading.Thread(target=poll,args=(i,),daemon=True).start()
    ThreadingHTTPServer(('',3000),Handler).serve_forever()
