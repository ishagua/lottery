#!/bin/bash
set -euo pipefail
die(){ echo "$*" >&2; exit 1; }
[[ $EUID == 0 && -d /run/systemd/system ]] || die "请在使用 systemd 的服务器上以 root 执行"
for cmd in ss runuser systemctl systemd-analyze curl useradd; do command -v "$cmd" >/dev/null || die "缺少 $cmd"; done
app=/home/wwwroot/49tuku
cd "$app"
[[ -f server.py && -d site ]] || die "请先解压网站源码到 $app"
# Only these static files are public. Never recursively chmod the app.
for item in site site/{index.html,admin.html,0.jpg,1.png,2.jpg} server.py admin-key.txt records.json; do
  [[ ! -L $item ]] || die "请检查符号链接 $item"
done
chmod a+x "$app"
chmod 755 site
chmod 644 site/{index.html,admin.html,0.jpg,1.png,2.jpg}
unit=/etc/systemd/system/49tuku.service
tmp=$(mktemp -d)
trap 'rm -f "$tmp/49tuku.service"; rmdir "$tmp"' EXIT
cat >"$tmp/49tuku.service" <<'UNIT'
[Unit]
Description=49tuku.ink Python API and draw collector
Wants=network-online.target
After=network-online.target

[Service]
Type=simple
User=tuku49
Environment=TZ=UTC-8
WorkingDirectory=/home/wwwroot/49tuku
ExecStart=/usr/bin/python3 -u -B /home/wwwroot/49tuku/server.py
Restart=on-failure
RestartSec=5s
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ReadWritePaths=/home/wwwroot/49tuku
ReadOnlyPaths=/home/wwwroot/49tuku/site
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
UNIT
systemd-analyze verify "$tmp/49tuku.service"
if [[ -e $unit ]]; then
  cmp -s "$tmp/49tuku.service" "$unit" || die "已有不同的 49tuku.service，请先核对"
fi
listeners=$(ss -H -ltnp 'sport = :3000')
pid=''
if [[ -n $listeners ]]; then
  [[ $listeners != *$'\n'* && $listeners =~ pid=([0-9]+), ]] || die "无法唯一确认 3000 端口进程"
  pid=${BASH_REMATCH[1]}
  [[ $(readlink -f "/proc/$pid/cwd") == "$(pwd -P)" ]] || die "3000 端口属于其他项目"
  mapfile -d '' -t args <"/proc/$pid/cmdline"
  [[ ${args[0]##*/} == python3* && ( ${args[-1]} == server.py || ${args[-1]} == "$app/server.py" ) ]] || die "3000 端口进程与 server.py 不符"
fi
/usr/bin/python3 -I - <<'PY'
import pathlib,json
s=pathlib.Path('server.py').read_text()
assert "ThreadingHTTPServer(('',3000)" in s or "ThreadingHTTPServer(('127.0.0.1',3000)" in s, '请核对 server.py 版本'
compile(s,'server.py','exec')
if pathlib.Path('records.json').exists():json.loads(pathlib.Path('records.json').read_text())
PY
id tuku49 >/dev/null 2>&1 || useradd --system --no-create-home --home-dir "$app" --shell /usr/sbin/nologin tuku49
runuser -u tuku49 -- test -x /home/wwwroot || die "请为 tuku49 开放 /home 和 /home/wwwroot 的目录穿越权限"
backup=$(mktemp -d /root/49tuku-backup.XXXXXXXX)
echo "备份目录 $backup"
cp -p server.py "$backup/"
install -m 644 "$tmp/49tuku.service" "$unit"
systemctl daemon-reload
systemctl enable 49tuku.service
if systemctl is-active --quiet 49tuku.service; then
  systemctl stop 49tuku.service
elif [[ -n $pid ]]; then
  [[ $(readlink -f "/proc/$pid/cwd") == "$(pwd -P)" ]] || die "进程已变化"
  kill -TERM "$pid"
  for i in {1..50}; do [[ -d /proc/$pid ]] || break; sleep .1; done
fi
[[ -z $(ss -H -ltn 'sport = :3000') ]] || die "3000 端口仍被占用"
for f in admin-key.txt records.json; do
  if [[ -f $f ]]; then
    cp -p "$f" "$backup/"
    chown tuku49 "$f"
    chmod 600 "$f"
  fi
done
sed -i "s/ThreadingHTTPServer(('',3000)/ThreadingHTTPServer(('127.0.0.1',3000)/" server.py
chmod 644 server.py
chown tuku49 "$app"
chmod u+rwx "$app"
systemctl reset-failed 49tuku.service 2>/dev/null || true
systemctl start 49tuku.service
for i in {1..15}; do
  if curl --noproxy '*' -fs --max-time 2 http://127.0.0.1:3000/api >/dev/null && systemctl is-active --quiet 49tuku; then
    echo "49tuku 已运行，接口检查成功"
    for path in / /admin /api; do
      curl --noproxy '*' --resolve 49tuku.ink:443:127.0.0.1 -sS --max-time 5 -o /dev/null -w "$path HTTP %{http_code}\n" "https://49tuku.ink$path" || true
    done
    exit 0
  fi
  sleep 1
done
journalctl -u 49tuku -n 30 --no-pager
exit 1
