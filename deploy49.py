#!/usr/bin/env python3
"""Debian / Ubuntu, systemd. Run the bundled zip with python3."""
import os,sys,re,subprocess as sp,shutil,tempfile,zipfile,json,time,secrets,pwd,socket,fcntl
from pathlib import Path
APP=Path('/home/wwwroot/49tuku')
CONF=Path('/etc/nginx/conf.d')
SITE=CONF/'49tuku-four.conf'
OLD=[CONF/'49tuku.ink.conf',CONF/'49tuku-sites.conf']
UNIT=Path('/etc/systemd/system/49tuku.service')
ROOT=Path('/var/www/tuku49-acme')
HOOK=Path('/etc/letsencrypt/renewal-hooks/deploy/49tuku-nginx')
def run(*a,**kw):
    return sp.run(a,check=True,**kw)
def check(ok,msg):
    if not ok:raise RuntimeError(msg)
def domains():
    names=[]
    for label in ('主站','子站一','子站二','子站三'):
        while True:
            h=input(label+'完整域名（不含 https://）: ').strip().lower().rstrip('.')
            if h not in names and len(h)<=253 and re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}',h):
                names.append(h);break
            print('域名重复或格式有误，请重新输入。')
    return names
def http(names,root):
    return '''server {
    listen 80;
    IPV6
    server_name HOSTS;
    location ^~ /.well-known/acme-challenge/ { root WEB; default_type text/plain; }
    location / { return 308 https://$host$request_uri; }
}
'''.replace('HOSTS',' '.join(names)).replace('WEB',str(root)).replace('IPV6','listen [::]:80;' if Path('/proc/net/if_inet6').exists() else '')
def config(names,cert):
    blocks=http(names,ROOT)
    for i,host in enumerate(names):
        blocks+='''server {
    listen 443 ssl;
    IPV6
    server_name HOST;
    ssl_certificate CERT/fullchain.pem;
    ssl_certificate_key CERT/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    server_tokens off;
    add_header X-Content-Type-Options nosniff always;
    location / {
        ACCESS
        proxy_pass http://127.0.0.1:3000;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-Proto https;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 100s;
        client_max_body_size 200k;
    }
}
'''.replace('HOST',host).replace('CERT',str(cert)).replace('ACCESS','limit_except GET { deny all; }' if i else '').replace('IPV6','listen [::]:443 ssl;' if Path('/proc/net/if_inet6').exists() else '')
    return blocks
def put(path,data,mode=0o644):
    path.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as t:
        t.write(data if isinstance(data,bytes) else data.encode());os.fchmod(t.fileno(),mode)
    os.replace(t.name,path)
def apply_nginx():
    run('nginx','-t')
    run('systemctl','reload','nginx')
def bind(source,names):
    check('def configure_sites(' in source and 'siteProfiles' in source,'旧站需先升级到 Gallery 82 或更高版本')
    source,n=re.subn(r"(?m)^MAIN_HOST='[a-z0-9.-]+'$", "MAIN_HOST="+repr(names[0]),source)
    check(n==1,'无法识别主域名配置')
    source=source.replace("ThreadingHTTPServer(('',3000)","ThreadingHTTPServer(('127.0.0.1',3000)")
    check("ThreadingHTTPServer(('127.0.0.1',3000)" in source,'未识别服务端口')
    compile(source,'server.py','exec')
    return source
def update_records(data,names):
    profiles=data.get('siteProfiles')
    if profiles is not None:
        check(len(profiles)==4,'站点数量不匹配')
        for p,h in zip(profiles,names):p['host']=h
    return json.dumps(data,ensure_ascii=False)
def main(z):
    os.umask(0o022)
    names=domains()
    fresh=not (APP/'server.py').exists()
    check(not APP.is_symlink() and (not fresh or not APP.exists() or not any(APP.iterdir())),'目标目录已有其他文件')
    source=bind(z.read('server.py').decode() if fresh else (APP/'server.py').read_text(),names)
    html=APP/'site/index.html'
    records=APP/'records.json'
    if not fresh:
        for path in [APP/'server.py',APP/'site',APP/'site/index.html',records,APP/'admin-key.txt']:
            check(path.exists() and not path.is_symlink(),'检查文件 '+str(path))
        data=json.loads(records.read_text())
        check(len(data.get('siteProfiles',[]))==4,'旧站缺少四站配置')
        update_records(data,names)
    print('全新安装' if fresh else '更新已有站点绑定，保留资料、风格和密钥')
    print('域名顺序',*names)
    for h in names:
        print(h,sorted({v[4][0] for v in socket.getaddrinfo(h,80)}))
    if os.getenv('CHECK_ONLY')=='1':
        print('域名解析与程序预检通过，未检查公网端口及签发权限。');return
    check(os.geteuid()==0,'请用 root 运行')
    email=input('Let’s Encrypt 联系邮箱（可留空）: ').strip()
    if email:check(re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+',email),'邮箱格式错误')
    print('将安装依赖、拦截非本机 TCP 3000、绑定站点、替换本项目 Nginx 配置并向 Let’s Encrypt 申请四域名证书。')
    check(input('同意 https://letsencrypt.org/repository/ 中的服务条款并部署，请输入 YES: ').strip()=='YES','已取消')
    check(Path('/run/systemd/system').exists(),'需要 systemd')
    if not all(Path(f).exists() for f in ('/usr/bin/certbot','/usr/sbin/nginx','/usr/bin/curl','/usr/sbin/nft')):
        run('apt-get','update')
        run('apt-get','install','-y','nginx','certbot','curl','nftables','ca-certificates',env=dict(os.environ,DEBIAN_FRONTEND='noninteractive'))
    run('systemctl','enable','--now','nginx')
    run('nginx','-t')
    if fresh:
        check(not UNIT.exists(),'已有 49tuku 服务，请先检查安装目录')
        try:pwd.getpwnam('tuku49')
        except KeyError:run('useradd','--system','--no-create-home','--home-dir',str(APP),'--shell','/usr/sbin/nologin','tuku49')
        user='tuku49'
    else:
        user=sp.check_output(['systemctl','show','49tuku','-p','User','--value'],text=True).strip() or 'root'
        run('systemctl','is-active','--quiet','49tuku')
    uid=pwd.getpwnam(user)
    backup=Path(tempfile.mkdtemp(prefix='49tuku-install-',dir='/root'))
    print('备份目录',backup,flush=True)
    # Protect the backend before starting it. Keep protection on deployment failure.
    firewall=Path('/etc/systemd/system/49tuku-firewall.service')
    rules=Path('/etc/49tuku.nft')
    for f in (rules,firewall):
        check(not f.is_symlink() and (not f.exists() or f.read_bytes()==z.read(f.name)), '已有自定义防火墙文件，请检查 '+str(f))
    if sp.run(['nft','list','table','inet','tuku49'],capture_output=True).returncode==0:
        check(rules.exists() and firewall.exists(),'已有同名 nft 表，请先核对 inet tuku49')
    for f in (rules,firewall):put(f,z.read(f.name))
    run('nft','-c','-f',str(rules))
    run('systemctl','daemon-reload')
    run('systemctl','enable','49tuku-firewall')
    run('systemctl','restart','49tuku-firewall')
    tmp=CONF/'49tuku-acme-bootstrap.conf'
    check(not tmp.exists(),'存在临时验证配置，请先检查 '+str(tmp))
    targets=[*OLD,SITE,HOOK]
    for f in OLD:
        if f.exists():
            check('127.0.0.1:3000' in f.read_text() and '/home/wwwroot/49tuku' in f.read_text(),'非标准旧配置，请先核对 '+str(f))
    for f in targets:
        check(not f.is_symlink(),'配置为软链接 '+str(f))
        if f.exists():shutil.copy2(f,backup/f.name)
    certname='49tuku-'+names[0]
    cert=Path('/etc/letsencrypt/live')/certname
    stopped=False
    def owned(f,data,mode=0o600):
        put(f,data,mode)
        os.chown(f,uid.pw_uid,uid.pw_gid,follow_symlinks=False)
    try:
        # Keep existing HTTPS vhosts active until the new certificate is ready.
        ROOT.mkdir(parents=True,exist_ok=True)
        token=secrets.token_hex(18)
        uri='/.well-known/acme-challenge/'+token
        def probe(h):
            return sp.run(['curl','-fsS','--noproxy','*','--max-time','5','-H','Host: '+h,'http://127.0.0.1'+uri],capture_output=True).stdout==token.encode()
        challenge=ROOT/uri[1:]
        put(challenge,token)
        legacy=APP/'site'/uri[1:]
        try:
            if not fresh:
                check(not any(p.is_symlink() for p in (legacy.parent,legacy.parent.parent)),'验证目录不能为软链接')
                put(legacy,token)
            missing=[h for h in names if not probe(h)]
            if missing:
                put(tmp,http(missing,ROOT))
                apply_nginx()
                time.sleep(1)
            args=[]
            for h in names:
                check(probe(h),'HTTP 验证失败，请检查 80 端口同名站点及目录权限 '+h)
                challenge.unlink()
                try:oldroot=probe(h)
                finally:put(challenge,token)
                args.extend(['-w',str(APP/'site' if oldroot else ROOT),'-d',h])
            run('/usr/bin/certbot','certonly','--webroot','--cert-name',certname,'--non-interactive','--agree-tos','--keep-until-expiring','--expand',*(['--email',email] if email else ['--register-unsafely-without-email']),*args)
        finally:
            challenge.unlink(missing_ok=True)
            if not fresh:legacy.unlink(missing_ok=True)
            tmp.unlink(missing_ok=True)
        for f in OLD:f.unlink(missing_ok=True)
        # Keep original validation webroots for the renewal configuration.
        text=config(names,cert)
        if not fresh:
            text=text.replace('root '+str(ROOT)+'; default_type','root '+str(ROOT)+'; try_files $uri @legacy_acme; default_type').replace('    location / { return','    location @legacy_acme { root '+str(APP/'site')+'; }\n    location / { return')
        put(SITE,text)
        put(HOOK,'#!/bin/sh\nset -eu\n/usr/sbin/nginx -t\n/usr/bin/systemctl reload nginx\n',0o755)
        run('nginx','-t')
        if fresh:
            APP.mkdir(parents=True,exist_ok=True)
            for name in z.namelist():
                if name not in ('49tuku.nft','49tuku-firewall.service','__main__.py','49tuku.service','server.py'):
                    check(not name.startswith('/') and '..' not in Path(name).parts,'非法文件名')
                    put(APP/name,z.read(name))
            put(UNIT,z.read('49tuku.service'))
            run('systemctl','daemon-reload')
            os.chown(APP,uid.pw_uid,uid.pw_gid)
            os.chmod(APP,0o750)
            source=source.replace("host=MAIN_HOST if not i else ''","host="+repr(names)+"[i]")
            stopped=True
        else:
            run('systemctl','stop','49tuku')
            stopped=True
            for f in (APP/'server.py',records,APP/'site/index.html'):
                shutil.copy2(f,backup/f.name)
            owned(records,update_records(json.loads(records.read_text()),names))
        html=APP/'site/index.html'
        data=html.read_text()
        if 'id="head"' in data and 'data-tuku-domain' not in data:
            data=data.replace('</body>',"""<script data-tuku-domain>const brandNode=document.querySelector('#head strong');if(brandNode?.firstChild?.nodeType===3)brandNode.firstChild.nodeValue=location.hostname</script></body>""",1)
            if data!=html.read_text():put(html,data)
        owned(APP/'server.py',source,0o640)
        run('systemctl','enable','--now','49tuku')
        for _ in range(35):
            if sp.run(['curl','-fsS','--noproxy','*','--max-time','5','http://127.0.0.1:3000/api?live'],capture_output=True).returncode==0:break
            time.sleep(1)
        apply_nginx()
        time.sleep(1)
        for host in names:
            run('curl','--noproxy','*','-fsS','--max-time','15','--resolve',host+':443:127.0.0.1','https://'+host+'/api','-o','/dev/null')
        run('systemctl','enable','--now','certbot.timer')
    except BaseException:
        tmp.unlink(missing_ok=True)
        if stopped:
            sp.run(['systemctl','stop','49tuku'])
            if not fresh:
                for f in (APP/'server.py',records,APP/'site/index.html'):
                    old=backup/f.name
                    if old.exists():
                        shutil.copy2(old,f);os.chown(f,uid.pw_uid,uid.pw_gid)
                sp.run(['systemctl','start','49tuku'])
            else:
                sp.run(['systemctl','disable','49tuku'])
                print('新装失败，已保留安装目录，请检查 journalctl -u 49tuku')
        for f in targets:
            old=backup/f.name
            if old.exists():shutil.copy2(old,f)
            else:f.unlink(missing_ok=True)
        apply_nginx()
        raise
    print('部署完成，主站后台 https://'+names[0]+json.loads(records.read_text()).get('adminPath','/admin'))
    print('管理密钥文件',APP/'admin-key.txt')
    print('测试续签 sudo certbot renew --cert-name '+certname+' --dry-run')
if __name__=='__main__':
    try:
        with zipfile.ZipFile(sys.argv[0]) as z:
            check(z.testzip() is None,'文件损坏')
            main(z)
    except Exception as e:sys.exit('部署停止 '+str(e))
