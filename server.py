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

revision=time.time_ns()
def save():
    global revision
    tmp=file.with_suffix('.tmp')
    saved=state
    if state.get('sqliteImported'):
        saved=dict(state,rows=[state['rows'][0],[],[],[],state['rows'][4]])
    tmp.write_text(json.dumps(saved,ensure_ascii=False))
    tmp.replace(file)
    revision=time.time_ns()
def record(i,id,date,a,auto=False):
    if i in (0,4) and re.fullmatch('[0-9]{1,3}',id):
        id=date[:4]+id.zfill(3)
    require(i in (0,4))
    if not (re.fullmatch('[0-9]{1,12}',id) and datetime.date.fromisoformat(date).isoformat()==date and len(a)==len(set(a))==7 and all(type(x)==int and 1<=x<=49 for x in a)): raise ValueError()
    rows=[r for r in state['rows'][i] if r['id']!=id]
    rows.append(dict(id=id,date=date,a=a,auto=auto))
    state['rows'][i]=sorted(rows,key=lambda r:(r['date'],int(r['id'])),reverse=True)
def parse_macau(data,year):
    require(data['code']==200 and data['result'] is True)
    for item in data['data']:
        try:
            issue=str(item['expect'])
            date=datetime.date.fromisoformat(item['openTime'][:10])
            nums=list(map(int,item['openCode'].split(',')))
            if (date.year==year and re.fullmatch(str(year)+r'\d{3}',issue)
                and 1<=int(issue[-3:])<=366 and len(nums)==len(set(nums))==7 and min(nums)>=1 and max(nums)<=49):
                yield dict(id=issue,date=date.isoformat(),a=nums,auto=True)
        except (ValueError,KeyError,TypeError,AttributeError):continue

import sqlite3,gzip
from contextlib import closing
DB='draws.sqlite3'
HK_QUERY=Path('marksix.graphql').read_text()
def jsfetch(url,payload=None):
    headers={'User-Agent':'Mozilla/5.0','Accept':'application/json'}
    if payload:headers.update({'Content-Type':'application/json','Origin':'https://bet.hkjc.com'})
    req=urllib.request.Request(url,data=json.dumps(payload).encode() if payload else None,headers=headers)
    with urllib.request.urlopen(req,timeout=12) as r:b=r.read()
    if b[:2]==b'\x1f\x8b':b=gzip.decompress(b)
    return json.loads(b)

def hk_rows(items):
    for x in items:
        if x.get('status')!='Result' or not x.get('drawResult'):continue
        result=x['drawResult']
        yield dict(id=str(x['year'])+str(x['no']).zfill(3),date=x['drawDate'][:10],a=result['drawnNo']+[result['xDrawnNo']])

def hk_fetch(variables):
    obj=jsfetch('https://info.cld.hkjc.com/graphql/base-get/',dict(query=HK_QUERY,operationName='marksixResult',variables=dict(variables,drawType='All')))
    return list(hk_rows(obj['data']['lotteryDraws']))

def valid_draw(r):
    a=r['a']
    return (re.fullmatch('[0-9]{7}',r['id']) and r['id'][:4]==r['date'][:4] and
            datetime.date.fromisoformat(r['date']).isoformat()==r['date'] and
            r['date']<=datetime.datetime.now(CST).date().isoformat() and
            len(a)==len(set(a))==7 and all(type(n)==int and 1<=n<=49 for n in a))

def append_draws(db,i,rows):
    count=0
    for r in rows:
        if not valid_draw(r):continue
        prior=db.execute('SELECT issue,day,nums FROM draws WHERE game=? AND (issue=? OR day=?)',(i,r['id'],r['date'])).fetchone()
        if prior:
            a=json.loads(prior[2])
            if prior[:2]!=(r['id'],r['date']) or (a!=r['a'] and not (i==2 and a[-1]==r['a'][-1] and sorted(a[:6])==sorted(r['a'][:6]))):
                print('保留原有记录，来源冲突',i,r['id'],flush=True)
            continue
        db.execute('INSERT INTO draws VALUES(?,?,?,?)',(i,r['id'],r['date'],json.dumps(r['a'])))
        count+=1
    return count

def load_rows(db,i):
    return [dict(id=k,date=d,a=json.loads(a),auto=True) for k,d,a in db.execute('SELECT issue,day,nums FROM draws WHERE game=? ORDER BY day DESC',(i,))]

ACTIVE_GAMES=(0,4,1,2)
SYNC_GAMES=(1,2)
PICK_GAMES=ACTIVE_GAMES

def init_db():
    seed=json.loads(Path('archive.json').read_text())
    with closing(sqlite3.connect(DB)) as db,db:
        db.execute('CREATE TABLE IF NOT EXISTS draws(game INTEGER,issue TEXT,day TEXT,nums TEXT,PRIMARY KEY(game,issue),UNIQUE(game,day))')
        for op in ('UPDATE','DELETE'):
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS forbid_{op} BEFORE {op} ON draws BEGIN SELECT RAISE(ABORT,'read only'); END""")
        db.execute("""CREATE TRIGGER IF NOT EXISTS no_replace BEFORE INSERT ON draws WHEN EXISTS(SELECT 1 FROM draws WHERE game=NEW.game AND (issue=NEW.issue OR day=NEW.day)) BEGIN SELECT RAISE(ABORT,'duplicate'); END""")
        if not state.get('sqliteImported'):
            for i in (1,2,3):
                append_draws(db,30 if i==3 else i,state['rows'][i])
                state['status'].pop(str(i),None)
        append_draws(db,1,json.loads(Path('macau.json').read_text()))
        append_draws(db,2,seed['2'])
        # Keep archived draws in SQLite. Slot 3 stays empty to preserve IDs.
        state['rows'][3]=[]
        state['status'].pop('3',None)
        for i in SYNC_GAMES:state['rows'][i]=load_rows(db,i)
        if state['rows'][1]:
            r=state['rows'][1][0]
            day=datetime.date.fromisoformat(r['date'])+datetime.timedelta(days=1)
            issue=int(r['id'][-3:])+1 if str(day.year)==r['date'][:4] else 1
            state['status'].setdefault('1',{})['next']=f'第{issue}期 {day} 21:32'
    state['sqliteImported']=True
    save()

HK_SCHEDULE=Path('schedule.graphql').read_text()
def hk_schedule(items,today):
    results=[datetime.date.fromisoformat(x['drawDate'][:10]) for x in items if x['status']=='Result']
    upcoming=sorted((datetime.date.fromisoformat(x['drawDate'][:10]),int(x['no'])) for x in items if x['status']=='Defined')
    result=dict(day=today.isoformat(),mode='unknown')
    if results:result['lastResult']=max(results).isoformat()
    if today in results:result['mode']='done'
    if upcoming:
        day,no=upcoming[0]
        if today<=day<=today+datetime.timedelta(days=45):
            result.update(date=day.isoformat(),issue=no)
            if day==today:result['mode']='today'
            elif results and max(results)<today:result['mode']='off'
    return result

def update_calendar(now):
    day=now.date()
    try:
        data=jsfetch('https://info.cld.hkjc.com/graphql/base-get/',dict(query=HK_SCHEDULE,operationName='marksix',variables={}))
        plan=hk_schedule(data['data']['lotteryDraws'],day)
    except Exception as exc:
        print('香港排期暂不可用',exc,flush=True)
        plan=dict(day=day.isoformat(),mode='unknown')
    with lock:
        previous=state.get('hkPlan',{})
        if plan['mode']=='unknown' and previous.get('date')==day.isoformat():
            plan.update(date=previous['date'],issue=previous.get('issue'))
        if plan!=previous:
            for d in (previous.get('date'),plan.get('lastResult'),previous.get('lastResult')):
                if d and d<day.isoformat():state['hkDue']=max(d,state.get('hkDue',''))
            state['hkPlan']=plan
            save()
    return plan

def calendar_worker():
    last=None
    while True:
        now=datetime.datetime.now(CST)
        slot=(now.date(),now.hour*100+now.minute>=2129)
        if last!=slot:
            plan=update_calendar(now)
            if plan['mode']!='unknown':last=slot
            else:
                if slot[1]:
                    time.sleep(60 if now.hour==21 else 300)
                else:
                    time.sleep(min(1800,max(15,(now.replace(hour=21,minute=29,second=0)-now).total_seconds())))
                continue
        time.sleep(30)

def fetch_draws(i,now,history):
    if i==2:return hk_fetch({'lastNDraw':30 if history else 3})
    require(i==1)
    if history:
        obj=jsfetch(f'https://history.macaumarksix.com/history/macaujc2/y/{now.year}')
        return list(parse_macau(obj,now.year))
    item=jsfetch('https://api-macaujc.com/api/macaujc2.com')[0]
    require(str(item['type'])=='8')
    return list(parse_macau(dict(code=200,result=True,data=[item]),int(item['expect'][:4])))

# 北京时间，按时钟分档。网络等待时间不叠加到下一次轮询间隔。
import queue
sync_jobs={i:queue.Queue(maxsize=1) for i in SYNC_GAMES}
sync_busy=set()
sync_manual={}
def queue_sync(data):
    i=data.get('i')
    require(type(i)==int and i in sync_jobs and set(data)=={'action','i'})
    now=time.monotonic()
    if i in sync_busy or not sync_jobs[i].empty():return
    if now-sync_manual.get(i,-60)<15:return
    sync_manual[i]=now
    sync_jobs[i].put_nowait(True)

def sync_interval(now,draw_day):
    m=now.hour*60+now.minute
    if not draw_day or m<1292:return 1800
    if m<1293:return 30
    if m<1294:return 15
    if m<1305:return 30
    if m<1320:return 60
    return 300

def sync_goal(i,now):
    day=now.date()
    today=day.isoformat()
    evening=(now.hour,now.minute)>=(21,32)
    if i==1:
        return (day if evening else day-datetime.timedelta(days=1)).isoformat(),evening
    plan=state.get('hkPlan',{})
    mode=plan.get('mode') if plan.get('day')==today else None
    known=plan.get('date')==today or mode in ('today','done') or state.get('hkDue')==today
    if known and evening:return today,True
    # 即使在非开奖日，仍要追补之前排期已到但未入库的结果。
    dates=[state.get('hkDue',''),plan.get('lastResult','')]
    if plan.get('date','')<today:dates.append(plan.get('date',''))
    return max((d for d in dates if d and d<today),default=''),False

def run_sync(i,now,target,history,force_history=False):
    key=str(i)
    stamp=int(time.time()*1000)
    with lock:
        s=dict(state['status'].get(key,{}),requested=stamp,ok=False,message='采集中')
        state['status'][key]=s
        if i==2 and target:state['hkDue']=max(target,state.get('hkDue',''))
    try:
        # 新澳门优先实时源，补采时独立访问年度源，实时源故障不阻断历史补采。
        rows=[]
        if i==2:
            rows=fetch_draws(i,now,history)
        else:
            try:rows=fetch_draws(i,now,False)
            except Exception:
                if not history:raise
            if history and not (any(r['date']==target for r in rows) and not force_history):
                years={now.year}
                if target:years.add(int(target[:4]))
                if now.month==1 and now.day<=2:years.add(now.year-1)
                for year in sorted(years,reverse=True):
                    try:rows+=fetch_draws(i,now.replace(year=year),True)
                    except Exception as exc:print('年度补录失败',i,year,repr(exc),flush=True)
        require(rows and all(valid_draw(r) for r in rows))
        with lock:
            with closing(sqlite3.connect(DB)) as db,db:
                added=append_draws(db,i,rows)
                updated=load_rows(db,i)
            # 离开事务后再发布。重复、旧期、冲突均不能刷新入库时间。
            state['rows'][i]=updated
            if added:
                s['inserted']=int(time.time()*1000)
            first=updated[0]
            if i==1:
                day=datetime.date.fromisoformat(first['date'])+datetime.timedelta(days=1)
                issue=int(first['id'][-3:])+1 if str(day.year)==first['date'][:4] else 1
                s['next']=f"第{issue}期 {day} 21:32"
            if i==2 and first['date']==now.date().isoformat():
                target=first['date']
                state['hkDue']=target
            due=next((x for x in updated if x['date']==target),None)
            conflict=any(r['date']==target and (not due or r['id']!=due['id'] or
                (r['a']!=due['a'] and not (i==2 and r['a'][-1]==due['a'][-1] and sorted(r['a'][:6])==sorted(due['a'][:6])))) for r in rows)
            s['ok']=bool(due and not conflict)
            s['message']=('来源冲突，保留原记录' if conflict else '已确认入库' if due else
                          '等待当期结果' if target else '已检查近期记录，等待排期确认')
            s['message']+=f' · 新增 {added} 期'
            if s['ok']:s['stamp']=int(time.time()*1000)
            state['status'][key]=s
            save()
    except Exception as exc:
        print('开奖同步失败',i,repr(exc),flush=True)
        with lock:
            s.update(ok=False,message='请求或校验失败，等待重试')
            state['status'][key]=s
            save()

def sync_worker(i):
    last=None
    first=True
    while True:
        try:
            now=datetime.datetime.now(CST)
            with lock:
                target,high=sync_goal(i,now)
                missing=bool(target and not any(r['date']==target for r in state['rows'][i]))
                unknown=i==2 and state.get('hkPlan',{}).get('mode','unknown')=='unknown'
                interval=sync_interval(now,high)
                slot=(target,interval,int(now.timestamp())//interval)
                manual=not sync_jobs[i].empty()
                if manual:sync_jobs[i].get_nowait()
                pending=missing or (unknown and not high and not any(r['date']==now.date().isoformat() for r in state['rows'][i]))
                run=manual or (first and not (high and not missing)) or (pending and last!=slot)
                if run:sync_busy.add(i)
            if run:
                history=first or manual or not high or last is None or last[0]!=target or interval>=300
                force_history=manual or first
                last=slot
                first=False
                try:run_sync(i,now,target,history,force_history)
                finally:
                    with lock:sync_busy.discard(i)
            # 排期更新和补采按秒观察，不在等待过程中持有全局锁。
            time.sleep(min(1,interval-time.time()%interval))
        except Exception as exc:
            print('同步调度异常',i,repr(exc),flush=True)
            time.sleep(3)

state.setdefault('settings',dict(theme='mint',clock='22:33',seconds=45,name='澳门新新彩',notice='请理性看待开奖结果，历史数据仅供查阅。',admin='gold'))
# Preserve existing indices for the external feeds.
GAMES={0:('settings','pending','live'),4:('xinya','pending4','live4')}
def migrate():
    changed=False
    if len(state['rows'])==4:
        state['rows'].append([])
        changed=True
    if 'xinya' not in state:
        state['xinya']=dict(name='新亚彩',clock='23:35',seconds=45)
        changed=True
    for config,pending,_ in GAMES.values():
        if 'effect' not in state[config]:
            state[config]['effect']='classic'
            changed=True
        if 'enabled' not in state[config]:
            state[config]['enabled']=True
            changed=True
        for item in (state[config],state.get(pending)):
            if item and not 45<=item['seconds']<=60:
                if item is state.get(pending) and item['start']<=time.time():continue
                item['seconds']=45
                changed=True
    if changed:save()
migrate()
def require(valid):
    if not valid:raise ValueError()
def start(date,cfg):
    return int(datetime.datetime.strptime(date+' '+cfg['clock'],'%Y-%m-%d %H:%M').replace(tzinfo=CST).timestamp())
# One public, date-bound set of suggestions per Beijing calendar day.
SIZES={'animals':[1,3,5,6,9,7,8,3],'numbers':[5,8,10,12,15,18,20,24,30],'traits':[2,3,1,3,1,1,1,1,3,1,3,16,6,6]}
HOME_SIGNS='牛马羊鸡狗猪'
WILD_SIGNS='鼠虎兔龙蛇猴'
TRAITS=[['红波','蓝波','绿波'],list('0123456789'),['单数','双数'],list('金木水火土'),['凶肖','吉肖'],['阴肖','阳肖'],['家禽','野兽'],['天肖','地肖'],list('01234'),['大','小'],list('春夏秋冬')]
SIGNS='鼠牛虎兔龙蛇马羊猴鸡狗猪'
from contextvars import ContextVar
from contextlib import contextmanager
SITE=ContextVar('site',default=0)
THEMES=('classic','mint','spring','night','jade')
MAIN_HOST='49tuku.ink'
SITE_RATES=(80,50,60,70)
import random
THEME_STYLE={'mint':'朴素','jade':'朴素','classic':'混合型','spring':'华丽','night':'华丽'}
PLAIN={'art':(0,1,3,5,10,11,13,14,15,16,17,18,19,24),'animals':(0,1,2,3),
       'numbers':(0,1,2,3,4),'traits':(1,2,4,5,6,7,9)}
EXTRA={
 'ranges':['头尾分段','36码中特','精准28码','五段中特','七尾中特','稳中八尾','精准四头'],
 'sums':['单双合数','三半单双','单双三尾','单双两肖','合数单双','合数大小'],
 'combo':['生肖组合','十肖中特','六肖十二码','八肖16码','前后三肖','家野两肖','家野四肖','天地四肖'],
 'kind':['生肖属性','男肖女肖','琴棋书画','文武生肖','草菜肉肖','红蓝绿肖'],
 'flat':['平特','平特一肖','平特一尾','平特二连','平特三连','复式连肖'],
 'avoid':['排除','绝杀一段','绝杀半头','暴杀一波','绝杀一肖','绝杀二肖','绝杀一行','绝杀八码','绝杀一头','绝杀二尾','砍杀一季','禁杀五码','绝杀一尾']}
SIZES.update(ranges=[36,28,5,7,8,4],sums=[3,4,3,1,1],combo=[10,6,8,4,2,4,4],
             kind=[1]*5,flat=[1,1,2,3,4],avoid=[1,1,1,1,2,1,8,1,2,1,5,1])
KINDS=[
 {'男':'鼠牛虎龙马猴狗','女':'兔蛇羊鸡猪'},
 {'琴':'兔蛇鸡','棋':'鼠牛狗','书':'虎龙马','画':'羊猴猪'},
 {'文':'鼠兔龙羊猴猪','武':'牛虎蛇马鸡狗'},
 {'草':'牛兔马羊','菜':'鼠猴鸡猪','肉':'虎龙蛇狗'},
 {'红':'鼠兔马鸡','蓝':'虎蛇猴猪','绿':'牛龙羊狗'}]
def extra_pick(k,i,n,rng):
    pick=rng.sample
    if k=='ranges':
        return sorted(pick([range(1,50),range(1,50),range(1,8),range(10),range(10),range(5)][i],n))
    if k=='sums':
        if not i:return pick(['小单','小双','大单','大双'],3)
        return [rng.choice('大小' if i==4 else '单双')]+(pick(range(10),3) if i==1 else pick(SIGNS,2) if i==2 else [])
    if k=='combo':
        if i==0:return pick(SIGNS,n)
        if i in (1,2):return [[z,rng.randrange(60)] for z in pick(SIGNS,n)]
        if i==3:
            side=rng.choice('前后')
            return [side]+pick(SIGNS[6:] if side=='前' else SIGNS[:6],3)
        a,b=('龙兔牛马猴猪','鼠虎蛇羊鸡狗') if i==6 else (HOME_SIGNS,WILD_SIGNS)
        return pick(a,n//2)+pick(b,n//2)
    if k=='kind':return [rng.choice(list(KINDS[i]))]
    if k=='flat':return pick(range(10) if i==1 else SIGNS,n)
    pools=[range(1,8),[str(h)+x for h in range(5) for x in '单双'],TRAITS[0],SIGNS,SIGNS,TRAITS[3],range(1,50),range(5),range(10),TRAITS[10],range(1,50),range(10)]
    return sorted(pick(pools[i],n))

PLAIN.update(ranges=(2,3,5),sums=(0,3,4),combo=(3,4,6),kind=(0,2,3),flat=(0,1,2),avoid=(0,3,5,7,9,11))
GROUPS={**{k:len(v) for k,v in SIZES.items()},'art':26}
COLUMN_STYLE={k+str(j):('朴素' if j in PLAIN[k] else '华丽')
              for k,n in GROUPS.items() for j in range(n)}

def matched(profile,theme):
    # Deterministic priority sampling without replacement, stratified by group.
    seed=profile.get('matchSeed') or ','.join(profile.get('defaultColumns',profile['columns']))
    rng=random.Random(str(profile['rate'])+theme+seed)
    rate=profile['rate']
    quota={k:n*rate//100 for k,n in GROUPS.items()}
    extra=(len(COLUMN_STYLE)*rate+50)//100-sum(quota.values())
    for k in sorted(GROUPS,key=lambda k:GROUPS[k]*rate%100,reverse=True)[:extra]:
        quota[k]+=1
    result=[]
    mixed=THEME_STYLE[theme]=='混合型'
    preferred='朴素' if mixed else THEME_STYLE[theme]
    plain_extra=rng.randrange(2)
    for k,n in GROUPS.items():
        keys=[k+str(j) for j in range(n)]
        rng.shuffle(keys)
        same=[col for col in keys if COLUMN_STYLE[col]==preferred]
        other=[col for col in keys if COLUMN_STYLE[col]!=preferred]
        target=(quota[k]*3+2)//4
        if mixed:
            target=(quota[k]+plain_extra)//2
            if quota[k]%2:plain_extra=1-plain_extra
        count=max(quota[k]-len(other),min(len(same),target))
        result.extend(same[:count]+other[:quota[k]-count])
    return result

def overrides(profile):
    if 'manualColumns' in profile:return profile['manualColumns']
    current=set(profile['columns'])
    return {k:k in current for k in current.symmetric_difference(profile.get('defaultColumns',current))}

def apply_theme(profile,theme,manual):
    profile.setdefault('defaultColumns',profile['columns'][:])
    base=matched(profile,theme)
    profile.update(theme=theme,manualColumns=manual,
                   columns=[k for k in COLUMN_STYLE if manual.get(k,k in base)])

ART_NAMES=['书童解肖', '六合特肖', '皇道五行', '典故解码', '新图挂牌', '济公解诗', '六肖18码', '玉女心经', '八仙神算', '白姐透码', '周公解梦', '老子悟道', '神算子', '刘伯温·推背图', '诸葛·神算', '鬼谷子','雁寄锦书','喜鹊报春','梅花密语','竹简玄机','财神送宝','钟馗镇肖','金榜题名','花灯藏谜','教师课堂','女佣蜜语']

def init_names(profiles):
    rng=secrets.SystemRandom()
    for p in profiles:
        if 'columnOrder' not in p and p.get('expanded98') and p['columns']:
            # Keep all old choices. Add the new art up to the revised quota.
            fresh=['art24','art25']
            if THEME_STYLE[p['theme']]=='华丽':fresh.reverse()
            elif THEME_STYLE[p['theme']]=='混合型':rng.shuffle(fresh)
            for field in ('columns','defaultColumns'):
                if field in p:
                    gap=max(0,(97*p['rate']+50)//100-len(p[field]))
                    p[field].extend(k for k in fresh[:gap] if k not in p[field])
        order=p.setdefault('columnOrder',{})
        for k,size in GROUPS.items():
            seq=order.get(k,[])
            if sorted(seq)!=list(range(size)):
                seq=list(range(size))
                while seq==list(range(size)) or any(q.get('columnOrder',{}).get(k)==seq for q in profiles if q is not p):
                    rng.shuffle(seq)
                order[k]=seq
    used=set()
    pending=[]
    for p in profiles:
        name=p.get('siteName','').strip()
        if name and name not in used:used.add(name)
        else:pending.append(p)
    for p in pending:
        base=first_art_name(p) or ('主站' if p is profiles[0] else '子站')
        name=base
        n=1
        while name in used:
            n+=1
            name=base+'·'+str(n)
        p['siteName']=name
        used.add(name)

def first_art_name(profile):
    for game in ACTIVE_GAMES:
        if game in (0,4) and state['settings' if game==0 else 'xinya'].get('enabled') is False:
            continue
        flags=art_flags(game)
        for i in profile['columnOrder']['art']:
            if flags[i] and 'art'+str(i) in profile['columns']:
                return ART_NAMES[i]
    return ''

def valid_rate(value):
    return type(value) is int and 20<=value<=100

def init_sites():
    if 'siteProfiles' in state:
        for p,rate in zip(state['siteProfiles'],SITE_RATES):
            if not valid_rate(p.get('rate')):p['rate']=rate
            if not p.get('expanded95'):
                manual=overrides(p)
                p.setdefault('defaultColumns',p['columns'][:])
                add=[c for c in matched(p,p['theme']) if c.rstrip('0123456789') in EXTRA]
                for field in ('columns','defaultColumns'):
                    p[field]=list(dict.fromkeys(p[field]+add))
                p.update(expanded95=True,manualColumns=manual)
            if not p.get('expanded98'):
                manual=overrides(p)
                fresh=['art'+str(j) for j in range(16,24)]
                if p['columns']:
                    wanted=matched(p,p['theme'])
                    random.Random(p.get('matchSeed') or str(p['columns'])).shuffle(fresh)
                    style=THEME_STYLE[p['theme']]
                    if style=='混合型':
                        a,b=([k for k in fresh if COLUMN_STYLE[k]==t] for t in ('朴素','华丽'))
                        order=[k for pair in zip(a,b) for k in pair]
                    else:
                        order=sorted(fresh,key=lambda k:COLUMN_STYLE[k]!=style)
                    for field in ('columns','defaultColumns'):
                        if field in p:
                            count=min((8*p['rate']+50)//100,max(0,len(wanted)-len(p[field])))
                            p[field].extend(order[:count])
                p.update(expanded98=True,manualColumns=manual)
        init_names(state['siteProfiles'])
        save()
        return
    main=state['settings']['theme']
    themes=[main]+[v for v in THEMES if v!=main]
    profiles=[]
    for i,p in enumerate(SITE_RATES):
        profile=dict(host=MAIN_HOST if not i else '',rate=p,matchSeed=secrets.token_hex(12),columns=[])
        apply_theme(profile,themes[i],{})
        profile['defaultColumns']=profile['columns'][:]
        profile['expanded95']=profile['expanded98']=True
        profiles.append(profile)
    init_names(profiles)
    state['siteProfiles']=profiles
    save()

def checked_contact(contact):
    limits={'wechat':64,'qq':32,'other':160}
    require(type(contact)==dict and contact.keys()==limits.keys())
    require(all(type(contact[k])==str and len(contact[k])<=n for k,n in limits.items()))
    return {k:v.strip() for k,v in contact.items()}

def configure_sites(items):
    require(type(items)==list and len(items)==4)
    seen=set()
    profiles=[]
    for i,item in enumerate(items):
        host=item['host'].strip().lower().rstrip('.')
        theme=item['theme']
        require(theme in THEMES and theme not in [p['theme'] for p in profiles])
        require(i or host==MAIN_HOST)
        if host:
            require(host not in seen and len(host)<=253 and re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}',host))
            seen.add(host)
        profile=state['siteProfiles'][i]
        default=profile.get('defaultColumns',profile['columns'])
        allowed=set(COLUMN_STYLE)
        cols=item.get('columns',profile['columns'])
        require(type(cols)==list and all(type(k)==str and k in allowed for k in cols) and len(cols)==len(set(cols)))
        official=item.get('officialLinks',profile.get('officialLinks',True))
        site_name=item.get('siteName',profile.get('siteName',''))
        require(type(site_name)==str and len(site_name)<=20 and site_name.isprintable())
        require(site_name.strip() and all(p['siteName']!=site_name.strip() for p in profiles))
        rate=item.get('rate',profile['rate'])
        require(valid_rate(rate))
        mix=item.get('mixArt',profile.get('mixArt',False))
        require(type(official) is bool and type(mix) is bool)
        contact=checked_contact(item['contact']) if 'contact' in item else profile.get('contact',state.get('contact',{}))
        visible=item.get('showContact',profile.get('showContact',False))
        require(type(visible) is bool)
        updated=dict(profile,showContact=visible,rate=rate,siteName=site_name.strip(),contact=contact,host=host,defaultColumns=default,officialLinks=official,mixArt=mix)
        manual=item.get('manualColumns',overrides(profile))
        require(type(manual)==dict and all(k in allowed and type(v)==bool for k,v in manual.items()))
        if rate!=profile['rate'] or theme!=profile['theme'] or item.get('rematch') is True:
            apply_theme(updated,theme,manual)
        else:
            if 'manualColumns' not in item:
                manual.update({k:k in cols for k in set(cols)^set(profile['columns'])})
            updated.update(columns=cols,manualColumns=manual)
        profiles.append(updated)
    state['siteProfiles']=profiles
    state['settings']['theme']=profiles[0]['theme']

def site_number(host):
    host=host.lower().split(':')[0].rstrip('.')
    if host in ('localhost','127.0.0.1',MAIN_HOST):return 0
    return next((i for i,p in enumerate(state['siteProfiles']) if host and p['host']==host),None)

@contextmanager
def site_scope(i):
    token=SITE.set(i)
    try:yield
    finally:SITE.reset(token)

def local_name(key):
    return ('child%d_'%SITE.get() if SITE.get() else '')+key

def pick_key(base,game):
    name=base+str(game) if game else base
    return name if base in ('pickEnabled','releaseHour','artFlags','reports') else local_name(name)

def empty_sets(value):
    return {k:[value]*len(sizes) for k,sizes in SIZES.items()}

def flags(game=0):
    key=pick_key('pickEnabled',game)
    if key not in state:state[key]=empty_sets(True)
    cfg=state[key]
    if 'traits' not in cfg:
        active=any(map(any,cfg.values()))
        old=dict(zip([5,8,12,18,24],cfg['numbers']))
        cfg['numbers']=[old.get(n,any(old.values())) for n in SIZES['numbers']]
        cfg['traits']=[active]*8
    for k in ('animals','traits'):
        cfg[k].extend([any(cfg[k])]*(len(SIZES[k])-len(cfg[k])))
    for k in EXTRA:cfg.setdefault(k,[True]*len(SIZES[k]))
    return cfg

def normalize(entry):
    if entry and 'traits' not in entry:
        if 'edits' in entry:
            entry['edits']={('numbers'+str([0,1,3,5,7][int(k[-1])]) if k.startswith('numbers') else k):v for k,v in entry['edits'].items()}
        else:entry['edits']={}
        for k in ('animals','numbers'):
            old={len(a):a for a in entry[k] if a}
            if k=='numbers' and 9 in old:entry['legacyNine']=old[9]
            entry[k]=[old.get(n) for n in SIZES[k]]
            if k=="animals":entry[k][7]=None
        entry['traits']=[None]*8
    if entry:
        for k in ('animals','traits'):
            entry[k].extend([None]*(len(SIZES[k])-len(entry[k])))
        for k in EXTRA:entry.setdefault(k,[None]*len(SIZES[k]))
    return entry

def art_flags(game):
    return (state.get(pick_key('artFlags',game),[])+[True]*26)[:26]

init_sites()


# Six independent illustrated templates per issue, one shuffled deck per game.
ART_POEM_COUNT=300
def bai_pair(date):
    # ID 12 is the Eight Immortals illustration. Reserve a pair per Beijing date.
    if state.get(local_name('baiPairDate'))!=date:
        rng=secrets.SystemRandom()
        deck=state.setdefault(local_name('baiPairs24'),[])
        if not deck:
            ids=[i for i in range(25) if i!=12]
            last=state.get(local_name('baiPair'),[state.get(local_name('lastBai')),state.get(local_name('lastBai4'))])
            while True:
                left,right=rng.sample(ids,24),rng.sample(ids,24)
                if left[0]!=last[0] and right[0]!=last[1] and all(x!=y for x,y in zip(left,right)):break
            deck.extend([x,y] for x,y in zip(left,right))
        state[local_name('baiPair')]=deck.pop(0)
        state[local_name('baiPairDate')]=date
    return state[local_name('baiPair')]

def generate_art(game,date,future=False):
    rng=secrets.SystemRandom()
    deck=state.setdefault(pick_key('poemDeck',game),[])
    if not deck:
        deck.extend(range(ART_POEM_COUNT))
        rng.shuffle(deck)
    selected=[deck.pop() for _ in range(6)]
    portraits=state.setdefault(pick_key('portraitDeck',game),[])
    if not portraits:
        portraits.extend(range(12))
        rng.shuffle(portraits)
        if portraits[-1]==state.get(pick_key('lastPortrait',game)):
            portraits[0],portraits[-1]=portraits[-1],portraits[0]
    if len(portraits)==12:
        last=state.get(pick_key('lastPortrait',game))
        if portraits[-2]==last:portraits[-2],portraits[0]=portraits[0],portraits[-2]
    portrait=portraits.pop()
    state[pick_key('lastPortrait',game)]=portrait
    scenes=state.setdefault(pick_key('festivalDeck',game),[])
    if not scenes:
        scenes.extend(range(12))
        rng.shuffle(scenes)
        if scenes[-1]==state.get(pick_key('lastFestival',game)):
            scenes[0],scenes[-1]=scenes[-1],scenes[0]
    scene=scenes.pop()
    state[pick_key('lastFestival',game)]=scene
    stories=state.setdefault(pick_key('storyDeck',game),[])
    size_key=pick_key('storyDeckSize',game)
    if stories and state.get(size_key,24)==24:
        stories.extend(range(24,36))
        rng.shuffle(stories)
    state[size_key]=36
    if not stories:
        stories.extend(range(36))
        rng.shuffle(stories)
        if stories[-1]==state.get(pick_key('lastStory',game)):
            stories[0],stories[-1]=stories[-1],stories[0]
    story=stories.pop()
    state[pick_key('lastStory',game)]=story
    if game in GAMES:
        photo=bai_pair(date)[int(game==4)]
    else:
        preview=state.get(local_name('hkArtPreview'),{})
        used=set() if future else set(bai_pair(date))
        if game!=2 and preview.get('date')==date:used.add(preview['art']['bai'])
        for other in SYNC_GAMES:
            used.add(state.get(pick_key('suggestions',other),{}).get(date,{}).get('art',{}).get('bai'))
        photo=rng.choice([x for x in range(25) if x!=12 and x not in used])
    extra=rng.sample([j for j in range(ART_POEM_COUNT) if j not in selected],12)
    photos=[]
    for j in range(2):
        deck=state.setdefault(pick_key('photo100_'+str(j)+'_',game),[])
        if not deck:
            deck.extend(rng.sample(range(24),24))
        photos.append(deck.pop())
    return dict(photos100=photos,poetry100=rng.sample([j for j in range(ART_POEM_COUNT) if j not in selected+extra],2),seeds98=[rng.getrandbits(32) for _ in range(8)],bai=photo,extraVerses=extra,story=story,festival=scene,portrait=portrait,verseIds=selected,secondHalf=rng.randrange(2),numbers=rng.sample(range(1,50),49),tails=rng.sample(range(10),10),
                elements=rng.sample(list('金木水火土'),5),poems=rng.sample(range(24),8))

def separate_portraits(date):
    # Only reconcile the two posters for the same Beijing date.
    pair=[state.get(pick_key('suggestions',g),{}).get(date,{}).get('art') for g in (0,4)]
    if not all(pair):return
    first,second=pair
    def photo(a):
        return a.get('portrait',(a['numbers'][0]+a['tails'][0])%12)
    changed=False
    def bai_id(a):
        return a.get('bai',(a['numbers'][8]+a['tails'][4])%12)
    if bai_id(first)==bai_id(second):
        second['bai']=next(x for x in reversed(bai_pair(date)) if x!=bai_id(first))
        changed=True
    if photo(first)==photo(second):
        deck=state.get(local_name('portraitDeck4'),[])
        old=photo(second)
        if deck and deck[-1]!=old:
            second['portrait'],deck[-1]=deck[-1],old
        elif state.get(local_name('portraitDeck')) and state[local_name('portraitDeck')][-1]!=old:
            first['portrait'],state[local_name('portraitDeck')][-1]=state[local_name('portraitDeck')][-1],old
            state[local_name('lastPortrait')]=first['portrait']
        else:
            second['portrait']=(old+1+secrets.randbelow(11))%12
        state[local_name('lastPortrait4')]=second['portrait']
        changed=True
    left,right=state.get(local_name('portraitDeck'),[]),state.get(local_name('portraitDeck4'),[])
    if len(left)==len(right)==1 and left[0]==right[0]:
        second['portrait'],right[0]=right[0],photo(second)
        state[local_name('lastPortrait4')]=second['portrait']
        changed=True
    for field in ('verseIds','poems'):
        if field=='poems' and any(a.get('verseIds') for a in pair):continue
        if not all(a.get(field) for a in pair):continue
        ids=second[field]
        if ids[-1]==first[field][-1]:
            ids[0],ids[-1]=ids[-1],ids[0]
            changed=True
    if changed:save()

def pick_issue(game,date):
    if game==2:
        plan=state.get('hkPlan',{})
        if plan.get('date')==date and plan.get('mode') in ('today','off','done') and plan.get('issue'):
            return date[:4]+str(plan['issue']).zfill(3)
        return None
    day=datetime.date.fromisoformat(date)
    if game==1 and state['rows'][game]:
        prev=state['rows'][game][0]
        if prev['date'][:4]==date[:4] and prev['date']<date:
            return date[:4]+str(int(prev['id'][-3:])+(day-datetime.date.fromisoformat(prev['date'])).days).zfill(3)
    return day.strftime('%Y%j')

def pick_cutoff(game,date):
    if game in GAMES:
        job=state.get(GAMES[game][1])
        return job['start'] if job and job['date']==date else start(date,state[GAMES[game][0]])
    return start(date,dict(clock={1:'21:32',2:'21:30'}[game]))

def recommendations(now,game=0):
    require(game in PICK_GAMES)
    date=datetime.datetime.fromtimestamp(now,CST).date().isoformat()
    archive=state.setdefault(pick_key('suggestions',game),{})
    entry=normalize(archive.get(date))
    if entry and entry.get("art") and len(entry["traits"][11] or [])==16 and all(all(entry[k]) for k in SIZES):return archive
    issue=pick_issue(game,date)
    if not issue:return archive
    cutoff=pick_cutoff(game,date)
    if now>=cutoff or any(row['date']==date for row in state['rows'][game]):return archive
    if not entry:
        entry=archive[date]=dict(date=date,created=now,edits={},**empty_sets(None))
    if game not in GAMES:entry['issue']=issue
    if not entry.get("art"):
        preview=state.get(local_name('hkArtPreview'),{})
        if game==2 and preview.get('id')==issue:
            entry['art']=preview['art']
            entry['previewDay']=preview['createdDay']
        else:entry['art']=generate_art(game,date)
    fill_missing(entry)
    save()
    return archive

def fill_missing(entry,simulated_at=None):
    changed=False
    rng=secrets.SystemRandom()
    for k,sizes in SIZES.items():
        for i,n in enumerate(sizes):
            if k=='traits' and i==11 and len(entry[k][i] or [])==8:
                old=entry[k][i]
                label='双' if old[0]%2 else '单'
                extra=rng.sample(range(2 if old[0]%2 else 1,50,2),8)
                entry[k][i]=old+extra if old[0]%2 else extra+old
                if simulated_at is not None:
                    entry['edits']['traits11extra']=dict(at=simulated_at,label='模拟补齐'+label+'数组')
                changed=True
            if not entry[k][i]:
                if k in EXTRA:entry[k][i]=extra_pick(k,i,n,rng)
                elif k=='traits' and i==13:
                    entry[k][i]=rng.sample(HOME_SIGNS,3)+rng.sample(WILD_SIGNS,3)
                elif k=='traits' and i==12:
                    entry[k][i]=[x+'头' for x in sorted(rng.sample(TRAITS[8],2))]+[x+'尾' for x in sorted(rng.sample(TRAITS[1],4))]
                elif k=='traits' and i==11:
                    entry[k][i]=rng.sample(range(1,50,2),8)+rng.sample(range(2,50,2),8)
                else:entry[k][i]=rng.sample(TRAITS[i],n) if k=='traits' else rng.sample(SIGNS,n) if k=='animals' else sorted(rng.sample(range(1,50),n))
                if simulated_at is not None:
                    entry['edits'][k+str(i)]=dict(at=simulated_at,label='模拟回测',late=True,simulated=True)
                changed=True
    return changed

def edit_pick(data,now,game):
    k,i,day,a=data['key'],data['index'],data['date'],data['values']
    require(k not in EXTRA and k in SIZES and type(i)==int and 0<=i<len(SIZES[k]) and flags(game)[k][i])
    require(type(a)==list and len(a)==SIZES[k][i] and len(set(a))==len(a))
    if k=='traits' and i==11:
        require(all(type(x)==int and 1<=x<=49 for x in a) and sum(x%2 for x in a)==8)
        a=sorted(a,key=lambda x:-(x%2))
    elif k=='traits' and i==12:
        require(all(x in [v+'头' for v in TRAITS[8]] for x in a[:2]) and all(x in [v+'尾' for v in TRAITS[1]] for x in a[2:]))
    elif k=='traits' and i==13:
        require(all(type(x)==str and len(x)==1 and x in (HOME_SIGNS if j<3 else WILD_SIGNS) for j,x in enumerate(a)))
    else:require(all(x in TRAITS[i] for x in a) if k=='traits' else all(type(x)==str and len(x)==1 and x in SIGNS for x in a) if k=='animals' else all(type(x)==int and 1<=x<=49 for x in a))
    reports=report(now,True,game)
    rec=next((x for x in [reports['today']]+reports['recent'] if x['date']==day),None)
    require(rec and rec['id']==data['issue'])
    entry=rec['picks'] or dict(date=day,created=now,edits={},**empty_sets(None))
    entry.pop('simExtra',None)
    old=entry[k][i]
    require(old==data['before'])
    key=k+str(i)
    late=bool(rec['result']) or now>=pick_cutoff(game,day)
    state.setdefault('pickLog',[]).append(dict(game=game,day=day,key=key,at=now,before=old,after=a))
    entry['edits'][key]=dict(at=now,label=('开奖后' if rec['result'] else '截止后' if late else '手动')+('修改' if old else '补录'),late=late)
    entry[k][i]=a
    state[pick_key('suggestions',game)][day]=entry

def release_hour(game):
    return state.get(pick_key('releaseHour',game),0)

def public_revision(now):
    clock=datetime.datetime.fromtimestamp(now,CST)
    return str(revision)+clock.strftime('-%Y%m%d-')+''.join(str(int(clock.hour>=release_hour(i))) for i in PICK_GAMES)

def report(now,admin=False,game=0):
    today=datetime.datetime.fromtimestamp(now,CST).date()
    archive=recommendations(now,game)
    selected=set(state['siteProfiles'][SITE.get()]['columns'])
    enabled=flags(game)
    artwork=art_flags(game)
    if not admin:
        enabled={k:[v and k+str(i) in selected for i,v in enumerate(a)] for k,a in enabled.items()}
        artwork=[v and 'art'+str(i) in selected for i,v in enumerate(artwork)]
    def one(day):
        date=day.isoformat()
        actual=next((r for r in state['rows'][game] if r['date']==date),None)
        job=state.get(GAMES[game][1]) if game in GAMES else None
        source=actual or (job if job and job['date']==date else None)
        issue=source['id'] if source else pick_issue(game,date) or archive.get(date,{}).get('issue','—')
        picks=normalize(archive.get(date))
        if picks:
            picks=dict(picks,simExtra=[k+str(j) for k in EXTRA for j in range(len(SIZES[k])) if picks.get('edits',{}).get(k+str(j),{}).get('simulated')])
        if picks and not admin:
            picks=dict(picks)
            picks.pop('legacyNine',None)
            if not any(artwork):picks.pop('art',None)
            picks['edits']=dict(picks['edits'])
            for k in SIZES:
                picks[k]=list(picks[k])
                for i,on in enumerate(enabled[k]):
                    if not on:
                        picks[k][i]=None
                        picks['edits'].pop(k+str(i),None)
            picks.pop('edits')
        return dict(date=date,id=issue,picks=picks,
                    result=actual['a'][-1] if actual else None,draw=actual['a'] if actual else [],
                    preset=bool(actual and actual.get('preset')))
    day=today.isoformat()
    completed=sorted({r['date'] for r in state['rows'][game] if r['date']<=day},reverse=True)
    if completed:
        changed=False
        for date in completed[:10]:
            entry=normalize(archive.get(date))
            if not entry:
                entry=archive[date]=dict(date=date,created=now,edits={},**empty_sets(None))
            changed |= fill_missing(entry,now)
        if changed:save()
    idle=''
    if game==2 and day not in completed and not pick_issue(game,day) and not archive.get(day):
        plan=state.get('hkPlan',{})
        idle='今晚不开奖' if plan.get('day')==day and plan.get('mode')=='off' else '排期待确认'
        if plan.get('day')==day and plan.get('mode')=='done':idle='开奖结果同步中'
        if completed:
            day=completed[0]
            today=datetime.date.fromisoformat(day)
    dates=[date for date in completed[:10] if date<day]
    recent=[one(datetime.date.fromisoformat(date)) for date in dates]
    current=one(today)
    hour=release_hour(game)
    waiting=datetime.datetime.fromtimestamp(now,CST).hour<hour and not current['result']
    if waiting and not admin:current['picks']=None
    if game==0 and not admin and not waiting and not current['result'] and current['picks'] and state['settings']['enabled']:
        current['noticeCombo']=archive[day]['combo'][1]
    artPreview=None
    if game==2:
        plan=state.get('hkPlan',{})
        local=datetime.datetime.fromtimestamp(now,CST)
        stamp=local.date().isoformat()
        target=plan.get('date','')
        if idle and plan.get('day')==stamp and plan.get('mode')=='off' and target>stamp:
            issue=pick_issue(2,target)
            if issue:
                preview=state.get(local_name('hkArtPreview'),{})
                if preview.get('id')!=issue or preview.get('date')!=target:
                    art=preview['art'] if preview.get('id')==issue else generate_art(2,target,future=True)
                    preview=dict(id=issue,date=target,art=art,createdDay=stamp)
                    state[local_name('hkArtPreview')]=preview
                    save()
                visible=admin or preview['createdDay']<stamp or local.hour>=hour
                artPreview=dict(id=issue,date=target,picks=dict(art=preview['art']) if visible else None)
        elif waiting and archive.get(stamp,{}).get('previewDay') and not idle:
            artPreview=dict(id=current['id'],date=stamp,picks=dict(art=archive[stamp]['art']))
    # Keep the last published poster separate from the current text and draw.
    if not admin and any(artwork) and not (artPreview or {}).get('picks') and (idle or not (current['picks'] or {}).get('art')):
        stamp=datetime.datetime.fromtimestamp(now,CST).date().isoformat()
        prior=max((d for d,e in archive.items() if d<stamp and e.get('art')),default=None)
        if prior:
            old=one(datetime.date.fromisoformat(prior))
            artPreview=dict(id=old['id'],date=prior,picks=dict(art=archive[prior]['art']),retained=True)
        elif completed and (game not in GAMES or state[GAMES[game][0]]['enabled']):
            # Brand new site, no pre-draw archive. Keep retrospective artwork labelled.
            key=pick_key('reviewPoster',game)
            if key not in state:
                d=completed[0]
                row=next(r for r in state['rows'][game] if r['date']==d)
                state[key]=dict(id=row['id'],date=d,picks=dict(art=generate_art(game,d)),retained=True,review=True)
                save()
            artPreview=state[key]
    return dict(artPreview=artPreview if any(artwork) else None,idle=idle,artFlags=artwork,enabled=enabled,releaseHour=hour,waiting=waiting,today=current,previous=recent[0] if recent else one(today-datetime.timedelta(days=1)),recent=recent)

# Local forum. Only store permutations and switches, never a second issue archive.
FORUM_NAMES='49图库 118图库 大赢家 大三巴 聚宝盆 澳利澳论坛 彩霸王 凤凰阁 百家园 通天论坛 铁算盘 状元红 金玉堂 紫竹轩 云中阁 福满堂 墨香阁 如意坊 春风楼 千里马 文昌阁 明月楼 星河馆 万象阁 碧水轩 青松堂 金桂坊 白云居 知秋阁 红梅社 龙门客栈 青云阁 莲花台 竹林居 松鹤堂 风雅集 听雨楼 八方汇 长乐坊 海棠阁 锦绣堂 银杏社 山海阁 观星台 风云榜 岭南居 桃源阁 百花园'.split()
FORUM_LABELS={'animals': ['点金一肖', '招财三肖', '金榜五肖', '福星六肖', '乾坤九肖', '北斗七肖', '八方来财·八肖', '神算子·杀特三肖'], 'numbers': ['点金五码', '招财八码', '玄机10码', '发财12码', '聚宝15码', '狙杀18码', '金榜20码', '致富24码', '乾坤30码'], 'traits': ['玄机波色', '招财三尾', '乾坤单双', '金榜五行', '吉凶探肖', '阴阳秘肖', '家野争锋', '天地奇肖', '点金三头', '大小擂台', '四季来财', '单双夺金8码', '头尾双杀', '家野六侠']}
FORUM_LABELS.update(art=ART_NAMES,**{k:v[1:] for k,v in EXTRA.items()})
FORUM_IDS={k+str(i):(k,i) for k,n in GROUPS.items() for i in range(n)}

def new_forum():
    rng=secrets.SystemRandom()
    return dict(enabled=True,limit=16,brands=rng.sample(range(48),48),order=rng.sample(list(FORUM_IDS),len(FORUM_IDS)))

def forum_allowed():
    return {k+str(i) for k,row in dict(flags(0),art=art_flags(0)).items() for i,on in enumerate(row) if on}

def forum_order(config,profile,allowed):
    # Keep established positions. Swap only overlaps that can be avoided.
    order=[x for x in config['order'] if x in allowed]
    shown=set(profile['columns'])
    for size in (16,24,32):
        spare=[j for j in range(len(order)-1,size-1,-1) if order[j] not in shown]
        for j in reversed(range(min(size,len(order)))):
            if not spare:break
            if order[j] in shown:
                candidate=spare.pop()
                order[j],order[candidate]=order[candidate],order[j]
    return order

def sync_forums():
    configs=state.get('localForums')
    if not configs:
        configs=state['localForums']=[new_forum() for _ in range(4)]
    allowed=forum_allowed()
    for c,p in zip(configs,state['siteProfiles']):
        ordered=iter(forum_order(c,p,allowed))
        c['order']=[next(ordered) if x in allowed else x for x in c['order']]

def configure_forum(data):
    i=data['site']
    require(type(i)==int and 0<=i<4)
    cfg=state['localForums'][i]
    require(data['before']==cfg)
    require(type(data['enabled'])==bool and type(data['limit'])==int and data['limit'] in (16,24,32))
    require(sorted(data['brands'])==list(range(48)) and all(type(x)==int for x in data['brands']))
    require(sorted(data['order'])==sorted(FORUM_IDS))
    state['localForums'][i]={k:data[k] for k in ('enabled','limit','brands','order')}
    sync_forums()

def local_forum(report0):
    idx=SITE.get()
    c=state['localForums'][idx]
    if not c['enabled'] or not state['settings']['enabled']:return []
    archive=state.get(pick_key('suggestions',0),{})
    current=report0['today']
    day=current['date']
    # Select only a published issue, even if a future issue already exists.
    if not current['picks']:
        day=max((d for d,e in archive.items() if d<day and e),default=None)
    entry=normalize(archive.get(day))
    if not entry:return []
    period=current['id'] if day==current['date'] else next((r['id'] for r in state['rows'][0] if r['date']==day),pick_issue(0,day))
    available=forum_allowed()
    for col in list(available):
        k,i=FORUM_IDS[col]
        if not (entry.get('art') if k=='art' else entry[k][i]):available.remove(col)
    items=[]
    for j,col in enumerate(forum_order(c,state['siteProfiles'][idx],available)[:c['limit']]):
        k,i=FORUM_IDS[col]
        brand=c['brands'][j]
        edit=entry.get('edits',{}).get(col,{})
        items.append(dict(name=FORUM_NAMES[brand],brand=brand,desc=FORUM_LABELS[k][i],k=k,i=i,
            period=period,date=day,prior=day!=current['date'],note=edit.get('label',''),
            value=None if k=='art' else entry[k][i]))
    return items

sync_forums()
save()

def seed_hkjc_links():
    if state.get('hkjcLinks73'):return
    from urllib.parse import urlsplit
    def key(url):
        try:
            u=urlsplit(url.strip())
            return (u.hostname,u.path.rstrip('/').lower())
        except ValueError:return None
    original=state['info'][1]
    seen={key(line.partition('|')[2]) for line in original.splitlines()}
    links=original
    for route,title in [('home','六合彩首页'),('results','开奖结果'),('fixtures','开奖日程'),('resmatrix','号码统计表')]:
        url='https://bet.hkjc.com/ch/marksix/'+route
        if key(url) not in seen:
            links+=('\n' if links and not links.endswith('\n') else '')+'香港赛马会 · '+title+'|'+url
    if len(links)>40000:
        print('论坛推荐已达长度限制，未添加链接',flush=True)
        return
    state['info'][1]=links
    state['hkjcLinks73']=True
    save()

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

last_generation=None
def advance(now):
    global last_generation
    day=datetime.datetime.fromtimestamp(now,CST).date().isoformat()
    signature=(day,str(state.get('hkPlan')),state['settings']['enabled'],state['xinya']['enabled'])
    if signature!=last_generation:
        for i in range(4):
            with site_scope(i):
                for game in PICK_GAMES:recommendations(now,game)
                separate_portraits(day)
                if state.get('hkPlan',{}).get('mode')=='off':report(now,False,2)
        last_generation=signature
    for i,(_,pending,_) in GAMES.items():
        job=state.get(pending)
        if job and now>=job['start']+job['seconds']:
            record(i,job['id'],job['date'],job['a'])
            next(r for r in state['rows'][i] if r['id']==job['id'])['preset']=True
            state.pop(pending)
            save()
SECTION_DEFAULTS=dict(analysis=True,sign=True,num=True,wave=True)
def public(now,light=False,admin=False):
    advance(now)
    res=dict(activeGames=ACTIVE_GAMES,now=now,revision=public_revision(now),timezone="UTC+08:00",settings=state['settings'],live=None,last=state['rows'][0][0]['id'] if state['rows'][0] else '')
    res['noticeEnabled']=state.get('noticeEnabled',True)
    if not admin and not res['noticeEnabled']:
        res['settings']=dict(res['settings'],notice='')
    res['columnRate']=state['siteProfiles'][SITE.get()]['rate']
    res['columnOrder']=state['siteProfiles'][SITE.get()]['columnOrder']
    res['siteName']=state['siteProfiles'][SITE.get()].get('siteName','')
    if not light:res['mixArt']=state['siteProfiles'][SITE.get()].get('mixArt',False)
    profile=state['siteProfiles'][SITE.get()]
    res['showContact']=profile.get('showContact') is True
    if not light:res.update(rows=state['rows'],info=state['info'],status=state['status'],contact=profile.get('contact',state.get('contact',{})) if admin or res['showContact'] else {})
    if not light:
        for game in PICK_GAMES:
            res['reports'+str(game or '')]=report(now,admin,game)
        res.update(extraGroups=EXTRA,signKinds=KINDS)
        res['revision']=public_revision(now)
        res['forum']=[]
        if admin:
            res.update(forumConfigs=state['localForums'],forumNames=FORUM_NAMES,forumLabels=FORUM_LABELS,forumAllowed=sorted(forum_allowed()))
        else:
            res['forum']=local_forum(res['reports'])
            if any(it['k']=='art' for it in res['forum']):
                res['forumArt']=state[pick_key('suggestions',0)][res['forum'][0]['date']]['art']
            res['info']=list(state['info'])
    if admin:
        res['themeStyle']=THEME_STYLE
        res['columnStyle']=COLUMN_STYLE
        res['sites']=[dict(p,manualColumns=overrides(p),matches={t:matched(p,t) for t in THEMES})
                      for p in state['siteProfiles']]
    if SITE.get():
        res['settings']=dict(res['settings'],theme=state['siteProfiles'][SITE.get()]['theme'],bound=True)
    res['sections']={k:state.get('sections',{}).get(k,v) for k,v in SECTION_DEFAULTS.items()}
    if not admin and not light and not state['siteProfiles'][SITE.get()].get('officialLinks',True):
        res['info'][1]=''
    res['hkPlan']=state.get('hkPlan',{})
    res['xinya']=state['xinya']
    for _,pending,live in GAMES.values():
        job=state.get(pending)
        res[live]=None
        if job:
            count=max(0,int((now-job['start'])*7/job['seconds']))
            res[live]=dict(job,a=job['a'][:count])
    if not admin:
        if not light:res['rows']=list(state['rows'])
        for i,(cfg,_,live) in GAMES.items():
            if state[cfg]['enabled']:continue
            res[live]=None
            if not light:res['rows'][i]=[]
            if i==0:
                res['last']=''
            if not light:res[pick_key('reports',i)]={}
    return res

import hashlib, hmac, base64

def staff_secret(name,nonce,create=False):
    master=Path('staff-master.key')
    if create and not master.exists():
        with master.open('xb') as f:
            f.write(secrets.token_bytes(32))
    if not master.exists():return None
    seed=master.read_bytes()
    require(len(seed)==32)
    raw=hmac.digest(seed,('staff-v1:'+name+':'+nonce).encode(),'sha256')
    return base64.urlsafe_b64encode(raw).decode().rstrip('=')

def staff_digest(key):
    return hashlib.sha256(key).hexdigest()

def staff_matches(account,raw):
    if 'salt' in account:
        digest=hashlib.pbkdf2_hmac('sha256',raw,bytes.fromhex(account['salt']),600000).hex()
    else:
        digest=staff_digest(raw)
    return secrets.compare_digest(account['digest'],digest)

def security_change(data):
    global password
    if not secrets.compare_digest(password,data['current'].encode()):
        return dict(error='当前管理员密钥不正确')
    op=data['op']
    if op=='path':
        path=data['value']
        if not re.fullmatch('/[a-zA-Z0-9_-]{1,64}',path) or path.lower()=='/api':
            return dict(error='入口格式不正确或与系统路径冲突')
        old=state.get('adminPath','/admin')
        state['adminPath']=path
        try:save()
        except OSError:
            state['adminPath']=old
            raise
        return dict(path=path)
    secret=data['value']
    if not re.fullmatch('[!-~]{16,128}',secret) or secret!=data['repeat']:
        return dict(error='请两次输入相同的 16–128 位可见英文字符、数字或符号，不含空格')
    raw=secret.encode()
    if secrets.compare_digest(raw,password) or any(staff_matches(a,raw) for a in state.get('moderators',{}).values()):
        return dict(error='请使用未被其他账号或当前账号使用的新密钥')
    if op=='admin':
        import tempfile
        with tempfile.NamedTemporaryFile(dir=key.parent,delete=False) as f:
            tmp=Path(f.name)
            f.write(raw)
        try:tmp.replace(key)
        finally:tmp.unlink(missing_ok=True)
        password=raw
        history_previews.clear()
        return dict(path=state.get('adminPath','/admin'))
    require(op=='staff')
    name=data['name']
    accounts=state['moderators']
    prior=accounts[name]
    salt=secrets.token_bytes(16)
    accounts[name]=dict(enabled=prior['enabled'],salt=salt.hex(),
        digest=hashlib.pbkdf2_hmac('sha256',raw,salt,600000).hex())
    try:save()
    except OSError:
        accounts[name]=prior
        raise
    return dict(ok=True)

def account_change(data,now):
    name=data['name']
    require(isinstance(name,str) and re.fullmatch('[a-zA-Z0-9_-]{2,32}',name) and name.lower()!='admin')
    accounts=state.setdefault('moderators',{})
    op=data['op']
    secret=None
    if op in ('create','reset'):
        require((name not in accounts and len(accounts)<100) if op=='create' else name in accounts)
        nonce=secrets.token_hex(24)
        secret=staff_secret(name,nonce,True)
        accounts[name]=dict(nonce=nonce,digest=staff_digest(secret.encode()),enabled=op=='create' or accounts[name]['enabled'])
    elif op=='view':
        require(name in accounts)
        account=accounts[name]
        if 'salt' in account:return dict(admin_view(now),keyNotice='手动设置的密钥仅保存校验值，无法查看。可以修改或随机重置。')
        nonce=account.get('nonce')
        secret=staff_secret(name,nonce) if nonce else None
        if not secret or not secrets.compare_digest(staff_digest(secret.encode()),account['digest']):
            return dict(admin_view(now),keyNotice='旧版密钥无法还原，请先重置密钥。' if not nonce else '密钥文件缺失或不匹配，请恢复 staff-master.key。')
        return dict(admin_view(now),newKey=secret)
    elif op in ('enable','disable'):
        require(name in accounts)
        accounts[name]['enabled']=op=='enable'
    elif op=='remove':
        require(name in accounts)
        del accounts[name]
    else:raise ValueError()
    save()
    return dict(admin_view(now),newKey=secret)

def next_slot(i,now):
    cfg,pending,_=GAMES[i]
    job=state.get(pending)
    if job:return dict(date=job['date'],id=job['id'])
    day=datetime.datetime.fromtimestamp(now,CST).date()
    if start(str(day),state[cfg])<=now or any(r['date']==str(day) for r in state['rows'][i]):
        day+=datetime.timedelta(days=1)
    return dict(date=str(day),id=day.strftime('%Y%j'))

def moderator_view(now):
    out=dict(role='moderator',activeGames=ACTIVE_GAMES,now=now,rows=state['rows'],status=state['status'],
             hkPlan={'mode':state.get('hkPlan',{}).get('mode')},sites=[
        dict(host=p['host'],showContact=p.get('showContact',False),contact=p.get('contact',state.get('contact',{}))) for p in state['siteProfiles']])
    for i,(cfg,pending,_) in GAMES.items():
        out[cfg]={k:state[cfg][k] for k in ('name','clock','seconds','effect','enabled')}
        out[cfg]['slot']=next_slot(i,now)
        out[pending]=state.get(pending)
    return out

def moderator_action(data,now,user):
    action=data.get('action')
    if action=='read' and set(data)=={'action'}:return moderator_view(now)
    if action=='syncNow':
        queue_sync(data)
        log_staff(user,action,data['i'],now)
        save()
        return moderator_view(now)
    if action in ('historyEdit','historyDelete'):
        i=data['i']
        fields={'action','i','id','date','before'}
        if action=='historyEdit':fields.add('a')
        if type(i)!=int or i not in GAMES or set(data)!=fields:raise PermissionError()
        row=next((r for r in state['rows'][i] if r['id']==data['id']),None)
        require(row and row['date']==data['date'] and row['a']==data['before'])
        job=state.get(GAMES[i][1])
        require(not job or row['id']!=job['id'])
        old=dict(row)
        if action=='historyEdit':
            a=data['a']
            require(type(a)==list and len(a)==7 and all(type(n)==int and 1<=n<=49 for n in a) and len(set(a))==7)
            row['a']=a
        else:
            state['rows'][i].remove(row)
        log_staff(user,action,i,now)
        state['staffLog'][-1].update(previous=old,after=data.get('a'))
        save()
        return moderator_view(now)
    if action=='siteContact' and set(data) in ({'action','site','host','contact'},{'action','site','host','contact','showContact'}):
        i=data['site']
        require(type(i)==int and 0<=i<4)
        site=state['siteProfiles'][i]
        require(site['host']==data['host'])
        visible=data.get('showContact',site.get('showContact',False))
        require(type(visible) is bool)
        site['contact']=checked_contact(data['contact'])
        site['showContact']=visible
    elif action=='schedule' and set(data)=={'action','i','date','id','a'}:
        i=data['i']
        require(type(i)==int and i in GAMES and state[GAMES[i][0]]['enabled'])
        require(next_slot(i,now)==dict(date=data['date'],id=data['id']))
        return process(data,now,moderator=user)
    else:raise PermissionError()
    log_staff(user,action,i,now)
    save()
    return moderator_view(now)

def log_staff(user,action,i,now):
    state['staffLog']=(state.get('staffLog',[])+[dict(user=user,action=action,index=i,at=now)])[-500:]
    print('版主操作',user,action,i,flush=True)

def admin_view(now):
    return dict(public(now,admin=True),role='admin',moderators={k:v['enabled'] for k,v in state.get('moderators',{}).items()},pending=state.get('pending'),pending4=state.get('pending4'))

def process(data,now,moderator=None):
    advance(now)
    action=data.get('action')
    if action=='syncNow':
        queue_sync(data)
        return admin_view(now)
    game=data.get('i',0)
    require(type(game)==int and game in (PICK_GAMES if action in ('pickFlags','editPick') else GAMES))
    if action in ('schedule','cancel'):require(game in GAMES)
    config,pending,_=GAMES.get(game,GAMES[0])
    job=state.get(pending)
    cfg=state[config]
    if action=='account' and not moderator:return account_change(data,now)
    if action=='read':return admin_view(now)
    if action=='sites':configure_sites(data['sites'])
    elif action=='contact':
        state['siteProfiles'][0]['contact']=checked_contact(data['contact'])
    elif action=='sections':
        cfg=data['sections']
        require(type(cfg)==dict and cfg.keys()==SECTION_DEFAULTS.keys() and all(type(v)==bool for v in cfg.values()))
        state['sections']=cfg
    elif action=='pickFlags':
        enabled=data['enabled']
        require(type(enabled)==dict and enabled.keys()==SIZES.keys() and all(type(v)==list and len(v)==len(SIZES[k]) and all(type(x)==bool for x in v) for k,v in enabled.items()))
        hour=data.get('releaseHour',release_hour(game))
        require(type(hour)==int and hour in (0,4,8,12,16,17))
        art=data.get('artFlags',art_flags(game))
        require(type(art)==list and len(art) in (8,10,12,13,15,16,24,26) and all(type(x)==bool for x in art))
        state[pick_key('artFlags',game)]=art+art_flags(game)[len(art):]
        state[pick_key('releaseHour',game)]=hour
        state[pick_key('pickEnabled',game)]=enabled
        recommendations(now,game)
    elif action=='editPick':
        edit_pick(data,now,game)
    elif action=='notice':
        require(not moderator and type(data['enabled']) is bool and type(data['text']) is str)
        text=data['text'].strip()
        require(len(text)<=250 and (text or not data['enabled']))
        if text:state['settings']['notice']=text
        state['noticeEnabled']=data['enabled']
    elif action=='settings':
        c=data['settings']
        c['notice']=state['settings']['notice']
        require(c['theme'] in ('mint','classic','spring','night','jade') and c['admin'] in ('gold','light','blue'))
        require(isinstance(c['notice'],str) and 0<len(c['notice'].strip())<=250)
        changes=[]
        for conf,slot,_ in GAMES.values():
            new=data.get(conf,state[conf])
            old=state[conf]
            new={'effect':old['effect'],'enabled':old['enabled'],**new}
            require(new['effect'] in ('classic','drum','orbit','popup'))
            require(type(new['enabled']) is bool)
            require(new.keys()==old.keys() and isinstance(new['name'],str) and 0<len(new['name'].strip())<=12)
            require(type(new['seconds'])==int and 45<=new['seconds']<=60 and re.fullmatch(r'([01]\d|2[0-3]):[0-5]\d',new['clock']))
            plan=state.get(slot)
            if plan and (new['clock']!=old['clock'] or new['seconds']!=old['seconds']):
                when=start(plan['date'],new)
                require(now<plan['start'] and when>now)
                changes.append((slot,dict(plan,start=when,seconds=new['seconds'])))
            changes.append((conf,new))
        if c['theme']!=state['settings']['theme']:
            choices=state['siteProfiles']
            for child in choices[1:]:
                if child['theme']==c['theme']:
                    require(not child['host'])
                    apply_theme(child,state['settings']['theme'],overrides(child))
            apply_theme(choices[0],c['theme'],overrides(choices[0]))
        state.update(changes)
    elif action=='schedule':
        require(not job or now<job['start'])
        date=data['date']
        when=start(date,cfg)
        issue=data['id']
        if re.fullmatch('[0-9]{1,3}',issue):issue=date[:4]+issue.zfill(3)
        require(re.fullmatch(date[:4]+'[0-9]{3}',issue) and when>now)
        require(not any(r['id']==issue or r['date']>=date for r in state['rows'][game]))
        a=data['a']
        require(isinstance(a,list) and len(a)==len(set(a))==7 and all(type(n)==int and 1<=n<=49 for n in a))
        state[pending]=dict(date=date,id=issue,start=when,seconds=cfg['seconds'],a=a)
    elif action=='cancel':
        require(job and job['start']>now)
        state.pop(pending)
    elif action=='officialLinks':
        save_links(data['links'])
    elif action=='localForum':configure_forum(data)
    elif action=='links':save_links(data['links'])
    elif 'info' in data:
        a=data['info']
        require(type(a)==list and len(a)==3 and all(type(x)==str for x in a))
        state['info']=a
    else:
        i=data['i']
        require(i in (0,4))
        if i in (0,4) and job:
            require(data['id'] not in (job['id'],job['id'][-3:]) and (data.get('delete') or data['date']<job['date']))
        if data.get('delete'):
            state['rows'][i]=[r for r in state['rows'][i] if r['id']!=data['id']]
        else:
            if i in (0,4):require(data['date']<=datetime.datetime.fromtimestamp(now,CST).date().isoformat())
            record(i,data['id'],data['date'],data['a'])
    if action in ('sites','settings','pickFlags'):sync_forums()
    if moderator:log_staff(moderator,action,game,now)
    save()
    return moderator_view(now) if moderator else admin_view(now)
events=threading.Condition(lock)

def ticker():
    previous=None
    while True:
        with events:
            now=time.time()
            advance(now)
            current=public_revision(now)
            if current!=previous:
                previous=current
                events.notify_all()
        time.sleep(.25)

# Admin-only history imports. Remote requests never hold the draw lock.
history_previews={}
history_slot=threading.BoundedSemaphore(2)

class NoHistoryRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args):
        return None

def download_history(url):
    m=re.fullmatch(r'https://8691\.top/lottery/([1-9][0-9]{0,5})/?',url)
    if not m:raise ValueError()
    client=urllib.request.build_opener(NoHistoryRedirect())
    client.addheaders=[("User-Agent","Mozilla/5.0"),("Accept","application/json")]
    rows=[]
    seen=set()
    dates=set()
    deadline=time.monotonic()+45
    for page in range(1,101):
        endpoint=f'https://8691.top/api/lottery/{m[1]}/history?page={page}&pageSize=100'
        require(time.monotonic()<deadline)
        with client.open(endpoint,timeout=10) as response:
            obj=json.loads(response.read(2000000))
        data=obj['data']
        batch=data['list']
        if page==1:total=data['total']
        require(obj['code']==0 and type(total)==int and 0<total<=10000 and
                data['total']==total and data['page']==page and data['pageSize']==100 and
                len(batch)==min(100,total-len(rows)))
        for x in batch:
            require(x['status']=='drawn' and x.get('results_released',True) is True)
            nums=x['draw_numbers']
            require(len(nums['numbers'])==6 and len(nums['special'])==1)
            raw=nums['numbers']+nums['special']
            require(all(re.fullmatch('[0-9]{1,2}',str(n)) for n in raw))
            day=x['draw_time'][:10]
            issue=str(x['issue_number'])
            if re.fullmatch('[0-9]{1,3}',issue):issue=day[:4]+issue.zfill(3)
            row=dict(id=issue,date=day,a=list(map(int,raw)),auto=False)
            require(valid_draw(row) and issue not in seen and day not in dates)
            seen.add(issue)
            dates.add(day)
            rows.append(row)
        if len(rows)==total:return sorted(rows,key=lambda r:r['date'],reverse=True)
    raise ValueError()

def history_request(data):
    i=data.get('i')
    if type(i)!=int or i not in GAMES:return dict(error='请选择可手动编辑的彩种')
    preview=data['action']=='historyPreview'
    if preview:
        if not history_slot.acquire(False):return dict(error='下载任务繁忙，请稍后重试')
        try:
            rows=download_history(data['url'])
        except Exception:
            return dict(error='下载失败或数据不完整，请检查 8691.top 网址、期号、日期和号码。未写入。')
        finally:history_slot.release()
    with lock:
        now=time.monotonic()
        for k in list(history_previews):
            if history_previews[k][0]<now:del history_previews[k]
        old=state['rows'][i]
        snapshot=json.dumps(old,sort_keys=True)
        if preview:
            token=secrets.token_urlsafe(24)
            if len(history_previews)>=8:del history_previews[next(iter(history_previews))]
            history_previews[token]=(now+900,i,snapshot,rows)
            prior={r['id']:r for r in old}
            details=[]
            for r in rows:
                before=prior.pop(r['id'],None)
                kind='新增' if not before else '相同' if (before['a'],before['date'])==(r['a'],r['date']) else '不同'
                details.append(dict(kind=kind,row=r,before=before))
            return dict(token=token,details=details,local=list(prior.values()))
        item=history_previews.pop(data.get('token'),None)
        if not item or item[1]!=i or item[2]!=snapshot:return dict(error='预览失效或本地数据已变动，请重新下载')
        rows=item[3]
        job=state.get(GAMES[i][1])
        if job and any(r['date']>=job['date'] or r['id']==job['id'] for r in rows):
            return dict(error='与待开奖期次冲突，请检查预设')
        prior={r['id']:r for r in old}
        result=[]
        for r in rows:
            before=prior.pop(r['id'],None)
            result.append(before if before and before['a']==r['a'] and before['date']==r['date'] else r)
        if data.get('replaceAll') is not True:result.extend(prior.values())
        if len({r['date'] for r in result})!=len(result):return dict(error='同一日期存在不同期号，请核对后再导入')
        backup=Path('history-backups')/f'{i}-{time.time_ns()}.json'
        try:
            backup.parent.mkdir(exist_ok=True)
            backup.write_text(snapshot)
            state['rows'][i]=sorted(result,key=lambda r:r['date'],reverse=True)
            save()
        except OSError:
            state['rows'][i]=old
            return dict(error='备份或保存失败，未覆盖')
        return dict(count=len(result),backup=str(backup))

class Handler(BaseHTTPRequestHandler):
    def log_date_time_string(self):
        return datetime.datetime.now(CST).isoformat(timespec="seconds")
    def reply(self,body,mime='application/json',code=200):
        self.send_response(code)
        self.send_header('Content-Type',mime+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('Content-Length',str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def stream_updates(self):
        self.send_response(200)
        self.send_header('Content-Type','text/event-stream')
        self.send_header('Cache-Control','no-store, no-transform')
        self.send_header('X-Accel-Buffering','no')
        self.end_headers()
        last=None
        try:
            while True:
                with events:
                    events.wait_for(lambda: public_revision(time.time())!=last,timeout=15)
                    current=public_revision(time.time())
                # Heartbeats keep proxy connections open without fetching any records.
                message=': ping' if current==last else 'data: '+current
                self.wfile.write((message+'\n\n').encode())
                self.wfile.flush()
                last=current
        except OSError:
            return

    def do_GET(self):
        site=site_number(self.headers.get('Host',''))
        if site is None:return self.send_error(421)
        art=re.fullmatch(r'/api[?]art=([1-8]|11|12|13|14|15|16|1[789]|2[0-4]|11[789]|12[0-4]|2[0-3][0-9]|24[0-7]|63|64|65|66)',self.path)
        scene=re.fullmatch(r'/api[?]festival=([0-9]|1[01])',self.path)
        story=re.fullmatch(r'/api[?]story=([0-9]|[12][0-9]|3[0-5])',self.path)
        duo=re.fullmatch(r'/api[?]duo=([0-9]|1[0-9]|2[0-4])',self.path)
        scholar=re.fullmatch(r'/api[?]scholar=([12])',self.path)
        if duo or story or art or scene or scholar or self.path in ('/api?portraits=1','/api?header=112'):
            source=Path('site/art')/('duo'+duo[1]+'.jpg' if duo else 'story'+story[1]+'.jpg' if story else 'scholar'+scholar[1]+'.jpg' if scholar else 'festival'+scene[1]+'.jpg' if scene else art[1]+'.jpg' if art else 'header112.png' if self.path=='/api?header=112' else 'portraits.png')
            if not source.is_file():return self.send_error(404)
            self.send_response(200)
            self.send_header('Content-Type','image/jpeg' if duo or story or art or scene or scholar else 'image/png')
            self.send_header('Cache-Control','public, max-age=604800')
            self.send_header('Content-Length',str(source.stat().st_size))
            self.end_headers()
            self.wfile.write(source.read_bytes())
            return
        if self.path=='/api?events':return self.stream_updates()
        p=self.path.split('?')[0]
        if p=='/api':
            with lock,site_scope(site): body=json.dumps(public(time.time(),self.path=='/api?live')).encode()
            return self.reply(body)
        if not site and p==state.get('adminPath','/admin'):
            return self.reply(Path('site/admin.html').read_bytes(),'text/html')
        name={'/':'index.html','/index.html':'index.html','/0.jpg':'0.jpg','/1.png':'1.png','/2.jpg':'2.jpg'}.get(p)
        if not name:return self.send_error(404)
        self.reply((Path('site')/name).read_bytes(), 'text/html' if name.endswith('html') else 'image/png' if name.endswith('png') else 'image/jpeg')
    def do_POST(self):
        try:
            if site_number(self.headers.get('Host',''))!=0 or self.path!='/api':raise PermissionError()
            key=self.headers.get('X-Key','').encode()
            user=self.headers.get('X-Moderator','')
            n=int(self.headers['Content-Length'])
            if not 0<n<=200000:raise ValueError()
            data=json.loads(self.rfile.read(n))
            require(type(data)==dict)
            if data.get('action') in ('historyPreview','historyApply'):
                if user or not secrets.compare_digest(password,key):raise PermissionError()
                return self.reply(json.dumps(history_request(data)).encode())
            with lock:
                if not user and secrets.compare_digest(password,key):
                    if data.get('action')=='security':
                        try:result=security_change(data)
                        except OSError:result=dict(error='写入失败，请检查应用目录权限和磁盘空间')
                    elif data.get('action')=='previewRate':
                        i,rate=data['site'],data['rate']
                        require(type(i) is int and 0<=i<4 and valid_rate(rate))
                        profile=dict(state['siteProfiles'][i],rate=rate)
                        result={t:matched(profile,t) for t in THEMES}
                    else:
                        result=process(data,time.time())
                else:
                    account=state.get('moderators',{}).get(user)
                    if not account or not account['enabled'] or not staff_matches(account,key):
                        raise PermissionError()
                    now=time.time()
                    advance(now)
                    result=moderator_action(data,now,user)
                body=json.dumps(result).encode()
        except PermissionError:
            time.sleep(.5)
            return self.reply(b'{}',code=403)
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
    if state.get('sqliteImported') and not Path(DB).is_file():raise RuntimeError('缺少 draws.sqlite3，请恢复备份')
    import_history()
    init_db()
    seed_hkjc_links()
    recommendations(time.time())
    threading.Thread(target=calendar_worker,daemon=True).start()
    threading.Thread(target=ticker,daemon=True).start()
    for i in SYNC_GAMES:threading.Thread(target=sync_worker,args=(i,),daemon=True).start()
    ThreadingHTTPServer(('127.0.0.1',3000),Handler).serve_forever()
