#!/usr/bin/env python3
"""49图库 v2.5 · 仅迁移应用数据，保留目标域名。"""
import argparse, hashlib, json, os, re, shutil, sqlite3, subprocess, tempfile, time, urllib.request, zipfile
from pathlib import Path

APP = Path('/home/wwwroot/49tuku')
FILES = ('records.json', 'admin-key.txt', 'draws.sqlite3', 'staff-master.key')
HISTORY = 'history-backups'
SIDE = tuple('draws.sqlite3'+s for s in ('-journal','-wal','-shm'))

def check(ok, msg):
    if not ok:
        raise ValueError(msg)

def validate(root):
    for name in FILES[:3]:
        check((root/name).is_file() and (root/name).stat().st_size, '缺少或空文件 '+name)
    data = json.loads((root/'records.json').read_text())
    check(data.get('sqliteImported') and len(data['rows']) == 5 and len(data['siteProfiles']) == 4, '需要已初始化的四站 SQLite 版本')
    if any(a.get('nonce') for a in data.get('moderators',{}).values()):
        check((root/'staff-master.key').stat().st_size == 32, '版主密钥文件异常')
    db = sqlite3.connect((root/'draws.sqlite3').as_uri()+'?mode=ro&immutable=1', uri=True)
    try:
        check(db.execute('pragma integrity_check').fetchall() == [('ok',)], 'SQLite 校验失败')
        print('SQLite 记录', db.execute('select count(*) from draws').fetchone()[0],
              '另两彩种', len(data['rows'][0]), len(data['rows'][4]))
    finally:
        db.close()
    return data

def digest(p):
    h = hashlib.sha256()
    with p.open('rb') as f:
        for chunk in iter(lambda: f.read(1048576), b''):
            h.update(chunk)
    return h.hexdigest()

def snapshot(root, output):
    check(not root.is_symlink() and not (root/HISTORY).is_symlink(), '目录不能为软链接')
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        stage = Path(tmp)
        for name in FILES + SIDE:
            check(not (root/name).is_symlink(), '不支持软链接 '+name)
        for p in [root/n for n in FILES if n!='draws.sqlite3'] + list((root/HISTORY).glob('*.json')):
            if p.exists():
                check(p.is_file() and not p.is_symlink(), '文件异常 '+p.name)
                dst = stage/p.relative_to(root)
                dst.parent.mkdir(exist_ok=True)
                shutil.copyfile(p,dst)
        src = sqlite3.connect((root/'draws.sqlite3').as_uri()+'?mode=ro',uri=True)
        dst = sqlite3.connect(str(stage/'draws.sqlite3'))
        try:
            src.backup(dst)
            dst.execute('pragma journal_mode=delete')
        finally:
            src.close()
            dst.close()
        validate(stage)
        for f in (stage/HISTORY).glob("*.json"):
            check(re.fullmatch(r"[0-9]+-[0-9]+\.json", f.name), "非标准历史备份 "+f.name)
        with zipfile.ZipFile(stage/'bundle.tmp','x',zipfile.ZIP_DEFLATED) as z:
            hashes = {}
            for p in stage.rglob('*'):
                if p.is_file() and p.name!='bundle.tmp':
                    name = p.relative_to(stage).as_posix()
                    hashes[name] = digest(p)
                    z.write(p,name)
            z.writestr('manifest.json',json.dumps(hashes))
        os.link(stage/'bundle.tmp',output)
        print('私有备份',output,flush=True)

def unpack(package, stage):
    with zipfile.ZipFile(package) as z:
        names = z.namelist()
        check(len(names)==len(set(names)) and sum(f.file_size for f in z.infolist()) < 8*1024**3,'重复文件或备份超过 8 GiB')
        hashes = json.loads(z.read('manifest.json'))
        check(set(names)==set(hashes)|{'manifest.json'},'清单不匹配')
        for name,h in hashes.items():
            check(name in FILES or re.fullmatch(r'history-backups/[0-9]+-[0-9]+\.json',name),'未知文件 '+name)
            p = stage/name
            p.parent.mkdir(exist_ok=True)
            with z.open(name) as src, p.open('xb') as dst:
                shutil.copyfileobj(src,dst)
            check(digest(p)==h,'内容校验失败 '+name)
    return validate(stage)

def service(action):
    subprocess.run(['systemctl',action,'49tuku'],check=True)

def healthy():
    client = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    for _ in range(40):
        try:
            with client.open('http://127.0.0.1:3000/api?live',timeout=2) as response:
                if isinstance(json.load(response),dict):
                    return
        except (OSError,ValueError):
            pass
        time.sleep(1)
    raise RuntimeError('服务检查失败')

def restore(stage,data,root,work,uid,gid):
    current = json.loads((root/'records.json').read_text())
    hosts = [p['host'] for p in current['siteProfiles']]
    check(len(hosts)==4 and all(hosts) and len(set(hosts))==4,'目标站四域名未就绪')
    for p,h in zip(data['siteProfiles'],hosts):
        p['host']=h
    (stage/'records.json').write_text(json.dumps(data,ensure_ascii=False))
    for p in stage.rglob('*'):
        os.chown(p,uid,gid)
        p.chmod(0o700 if p.is_dir() else 0o600)
    old = work/'old'
    old.mkdir()
    moved, installed = [], []
    try:
        for n in FILES + SIDE + (HISTORY,):
            if (root/n).exists():
                (root/n).rename(old/n)
                moved.append(n)
        for p in list(stage.iterdir()):
            p.rename(root/p.name)
            installed.append(p.name)
        service('start')
        healthy()
    except BaseException:
        service('stop')
        for n in set(installed) | set(moved) | (set(SIDE) if "draws.sqlite3" in installed else set()):
            if (root/n).exists():
                (root/n).rename(work/n)
        for n in moved:
            (old/n).rename(root/n)
        raise
    print('恢复成功，保留目标域名',*hosts)

def main():
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=['backup','verify','restore'])
    parser.add_argument('file',type=Path)
    parser.add_argument('--hold',action='store_true',help='备份成功后保持停服')
    args=parser.parse_args()
    package=args.file.absolute()
    if args.action=='verify':
        with tempfile.TemporaryDirectory() as tmp:
            unpack(package,Path(tmp))
        print('校验通过')
        return
    check(os.geteuid()==0 and not APP.is_symlink(),'请用 root 操作标准安装目录')
    check(APP not in package.resolve().parents,'备份必须在应用目录之外')
    import fcntl, pwd
    lock=open('/run/49tuku-migrate.lock','a')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    user=subprocess.check_output(['systemctl','show','49tuku','-p','User','--value'],text=True).strip()
    account=pwd.getpwnam(user or 'root')
    with tempfile.TemporaryDirectory(dir=APP.parent) as tmp:
        work=Path(tmp)
        stage=work/'incoming'
        stage.mkdir()
        if args.action=='restore':
            check(not args.hold,'--hold 仅适用于备份')
            data=unpack(package,stage)
            check(input('将替换目标站数据、登录密钥和后台路径，输入 RESTORE 确认: ')=='RESTORE','已取消')
        else:
            check(not package.exists(),'请指定新备份文件名')
        service('is-active')
        service('stop')
        restart=True
        try:
            if args.action=='backup':
                snapshot(APP,package)
                restart=not args.hold
                if args.hold: print('旧站已停服，请勿重启旧机或服务')
            else:
                snapshot(APP,Path('/root')/('49-before-'+str(time.time_ns())+'.zip'))
                restore(stage,data,APP,work,account.pw_uid,account.pw_gid)
                restart=False
        finally:
            if restart:
                service('start')

if __name__=='__main__':
    main()
