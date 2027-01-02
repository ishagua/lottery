# 49图库 v2.5 部署手册
## v2.5 · Gallery 116

- 主站和三个子站统一下线老澳门，停止采集和生成资料，保留已有历史记录。
- 新澳门切换实时接口，香港彩和新澳门采用分时重试、入库确认和后台手动补采。
- 更新首页公告、号码球和客服展示。

全新安装使用 49tuku-v2.5.zip。已有 Gallery 113–115 使用 gallery116.zip，已安装 Gallery 116 无需重复升级。其他版本请勿直接套用该补丁。

```bash
CHECK_ONLY=1 python3 /root/gallery116.zip &&
python3 /root/gallery116.zip &&
systemctl restart 49tuku
```

默认安装目录为 `/home/wwwroot/49tuku`。建议在全新服务器使用方式一。需要逐步检查 Nginx、证书、防火墙时使用方式二。两种方式任选其一。已有网站请先看第六节。

## 一、部署前准备

| 系统 | 自带 Python | 安装前检查 |
| --- | --- | --- |
| Ubuntu 20.04 LTS | 3.8 | 已结束标准支持，建议启用 Ubuntu Pro / ESM 或升级。确认 Universe 软件源可用 |
| Ubuntu 24.04 LTS | 3.12 | 确认 Universe 软件源可用 |
| Debian 12 | 3.11 | 启用对应版本的 main 和安全更新源 |
| Debian 13 | 3.13 | 启用对应版本的 main 和安全更新源 |

使用 systemd、APT 和发行版自带的 Python 3，无需 pip 或 Node.js。以下命令均在服务器 Bash 的 root 会话中运行。先用 `sudo -i` 切换，保留已有 SSH 会话。

1. 准备四个不同的完整域名，例如 example.com、a.example.com、b.example.com、c.example.com。全部 A 记录指向服务器公网 IPv4。只有 IPv6 可达时才添加 AAAA。首次签发建议暂时关闭 CDN 代理。输入时不要附带协议、端口、路径或通配符。
2. 云安全组和主机防火墙保留实际 SSH 端口，允许外部访问 TCP 80、443，移除 TCP 3000 的公网放行。允许服务器出站 DNS、HTTP 和 HTTPS。不要直接重置防火墙。若已启用 UFW，可执行 `ufw allow 80/tcp` 和 `ufw allow 443/tcp`。不要在未放行 SSH 前启用 UFW。
3. 后端只监听 127.0.0.1:3000。独立的 nftables 表 inet tuku49 额外丢弃非回环接口发往本机 TCP 3000 的 IPv4 和 IPv6 流量，不清空其他表。若另有服务需要公开 3000，请先迁移它。不要把应用目录设为 Nginx 静态根目录，里面包含账号密钥和数据库。
4. 单机使用一个应用进程。应用按北京时间运行，无需改服务器时区，但要保证系统时钟准确。检查 80、443、3000 端口占用、是否已有同名虚拟主机，以及 /home 是否可供服务账号穿越。

```bash
cat /etc/os-release
timedatectl status
ss -lntp | grep -E ':(80|443|3000) ' || true
apt-get update
apt-get install -y python3 ca-certificates curl git
apt-cache policy nginx certbot nftables
```

Ubuntu 如果找不到 certbot，先执行以下命令。

```bash
apt-get install -y software-properties-common
add-apt-repository -y universe
apt-get update
```

## 二、方式一 · 一键部署

### 直接使用发布包

```bash
cd /root
base=https://raw.githubusercontent.com/ishagua/lottery/v2.5/dist/v2.5
curl -fLO "$base/49tuku-v2.5.zip"
curl -fLO "$base/SHA256SUMS"
sha256sum -c SHA256SUMS
```

校验成功后可先预检。预检会询问四个域名并检查解析和程序，不写入部署目录，不能验证外网可达性。

```bash
CHECK_ONLY=1 python3 /root/49tuku-v2.5.zip
```

正式安装时再次输入域名。也可以跳过预检直接执行。

```bash
python3 /root/49tuku-v2.5.zip
```

### 从 Git 源码一键部署

如果已使用发布包，请跳过此处。脚本会从源码打包并运行同一安装程序。

```bash
git clone --branch v2.5 --depth 1 https://github.com/ishagua/lottery.git /root/lottery-v2
cd /root/lottery-v2
bash install-49tuku.sh
```

按顺序输入主站、子站一、子站二、子站三，再填写联系邮箱。核对 DNS 和条款后输入大写 YES。脚本默认安装至 /home/wwwroot/49tuku，创建 tuku49 系统账号、49tuku 服务、防火墙规则、四站反向代理和一张包含四个域名的证书。四个域名都必须能通过 HTTP 验证。成功后跳到第四节。

脚本将备份路径打印到终端。新装失败可能留下目录、服务文件、证书和防火墙保护。先查看日志并备份已有数据，不要直接删除目录或反复申请证书。对已有部署，脚本只适用于已运行的四站版，按输入顺序重新绑定站点，并会替换项目的 Nginx 配置。旧版 acme.sh 的续期任务如会停止 Nginx，应在确认新证书续期正常后单独迁移，避免两套工具争用端口。

## 三、方式二 · 手动分步部署

以下步骤在同一个 Bash 会话内依次执行。仅用于空目录和未被占用的服务名。每步检查命令结果，失败时先排查。

### 1. 安装依赖并交互生成配置

```bash
set -e
apt-get install -y nginx certbot nftables
git clone --branch v2.5 --depth 1 https://github.com/ishagua/lottery.git /root/lottery-v2
cd /root/lottery-v2
APP=/home/wwwroot/49tuku
CFG=/root/49tuku-config
python3 configure.py "$CFG"
read -r MAIN SUB1 SUB2 SUB3 < "$CFG/domains"
for h in "$MAIN" "$SUB1" "$SUB2" "$SUB3"; do getent ahosts "$h"; done
```

生成器按顺序询问四个域名，在新目录中写入服务代码、域名清单、HTTP 验证配置和 HTTPS 正式配置。检查域名顺序无误再继续。若重新登录，请重新设置 APP、CFG 并执行 read 命令。

### 2. 创建服务账号、安装应用

```bash
test ! -e "$APP"
id tuku49 >/dev/null 2>&1 || useradd --system --no-create-home --home-dir "$APP" --shell /usr/sbin/nologin tuku49
install -d -m 750 -o tuku49 -g "$(id -gn tuku49)" "$APP"
install -m 644 "$CFG/server.py" VERSION archive.json history.json macau.json marksix.graphql schedule.graphql "$APP/"
cp -r site "$APP/"
chmod -R a+rX "$APP/site"
install -m 644 49tuku.service /etc/systemd/system/
```

### 3. 设置 TCP 3000 防火墙并启动应用

已有 inet tuku49 表时先核对归属。本项目仅管理该表。不要执行 nft flush ruleset。

```bash
nft list tables
install -m 644 49tuku.nft /etc/49tuku.nft
install -m 644 49tuku-firewall.service /etc/systemd/system/
nft -c -f /etc/49tuku.nft
systemctl daemon-reload
systemctl enable --now 49tuku-firewall.service
nft list table inet tuku49
systemctl enable --now 49tuku.service
curl --retry 10 --retry-connrefused --retry-delay 1 -fsS 'http://127.0.0.1:3000/api?live' -o /dev/null
```

### 4. 配置 HTTP 验证并申请证书

```bash
WEB=/var/www/tuku49-acme
VHOST=/etc/nginx/conf.d/49tuku-four.conf
install -d -m 755 "$WEB/.well-known/acme-challenge"
install -m 644 "$CFG/http.conf" "$VHOST"
nginx -t
systemctl enable --now nginx
systemctl reload nginx
echo ready > "$WEB/.well-known/acme-challenge/check"
for h in "$MAIN" "$SUB1" "$SUB2" "$SUB3"; do
  curl -fsS "http://$h/.well-known/acme-challenge/check"
done
certbot certonly --webroot -w "$WEB" --cert-name "49tuku-$MAIN" \
  -d "$MAIN" -d "$SUB1" -d "$SUB2" -d "$SUB3"
```

应看到四次 ready。按 Certbot 提示填写邮箱和确认服务条款。证书与私钥位于 /etc/letsencrypt/live/49tuku-主域名/。保留 80 端口用于后续验证，无需停止 Nginx。

### 5. 开启 HTTPS 和自动续期

```bash
install -m 644 "$CFG/https.conf" "$VHOST"
nginx -t
systemctl reload nginx
install -d /etc/letsencrypt/renewal-hooks/deploy
cat > /etc/letsencrypt/renewal-hooks/deploy/49tuku-nginx <<'HOOK'
#!/bin/sh
set -eu
/usr/sbin/nginx -t
/usr/bin/systemctl reload nginx
HOOK
chmod 755 /etc/letsencrypt/renewal-hooks/deploy/49tuku-nginx
systemctl enable --now certbot.timer
```

## 四、上线验收与登录

两种安装方式都执行以下检查。四个站点应返回 HTTP 200，外部浏览器访问主站 /admin 可见登录页，子站 /admin 返回 404。子站的 POST 请求由 Nginx 拒绝。

```bash
read -rp '主站完整域名：' MAIN
systemctl is-active nginx 49tuku 49tuku-firewall certbot.timer
nginx -t
ss -lntp | grep ':3000 '
nft list table inet tuku49
for h in $(awk '/server_name/{gsub(/;/,"");for(i=2;i<=NF;i++)print $i;exit}' /etc/nginx/conf.d/49tuku-four.conf); do
  curl -fsS -o /dev/null -w "$h %{http_code}\n" "https://$h/api"
done
certbot certificates
systemctl list-timers --all | grep certbot
certbot renew --cert-name "49tuku-$MAIN" --dry-run
```

3000 应只显示 127.0.0.1。在另一台机器访问 http://服务器公网IP:3000 应无法连接。重载其他防火墙若清空了规则，执行 `systemctl restart 49tuku-firewall` 并复查。Certbot 定期检查证书，到期前自动续签，成功后执行部署钩子。演练通常不会运行部署钩子，可另行执行 `/etc/letsencrypt/renewal-hooks/deploy/49tuku-nginx` 检查重载。

首次登录在私密终端执行 `cat /home/wwwroot/49tuku/admin-key.txt`。管理员账号留空，填写密钥。不要把输出贴到工单、聊天或仓库。检查「站点与域名」中的四个绑定、各站主题、客服、官网链接和资料栏目。默认栏目比例为 80%、50%、60%、70%。换域名时还需同步调整 DNS、证书和 Nginx。

管理员在「版主管理」创建账号。版主可管理预设、四站客服、查看同步状态、查询历史及编辑删除新新彩和新亚彩的历史号码。其他三个彩种的采集历史只读。旧版账号保留登录能力，需要查看密钥时须先重置一次，旧密钥随即失效。新建或重置后保管好 staff-master.key。

## 五、日常维护和故障排查

```bash
systemctl status 49tuku --no-pager
journalctl -u 49tuku -n 100 --no-pager
journalctl -u certbot -n 50 --no-pager
tail -n 50 /var/log/nginx/error.log
systemctl restart 49tuku
```

| 现象 | 检查方法 |
| --- | --- |
| 首页 403 或域名不对 | 用 nginx -T 核对 server_name、重复站点、Host 转发及四站绑定。确认访问主站后台，避免直接公开项目目录 |
| 502 | 检查服务日志、127.0.0.1:3000、目录权限，确认没有旧 nohup 进程占用端口 |
| 签发或续期失败 | 逐个检查 A、AAAA、80 端口、CAA、CDN 和验证路径，查看 /var/log/letsencrypt/letsencrypt.log |
| 无法写入数据 | 用 namei -l /home/wwwroot/49tuku 检查父目录权限，确认服务用户可写应用目录，勿使用 chmod 777 |
| 历史库丢失 | 停止应用，恢复同一备份中的 records.json 和 draws.sqlite3，勿删除初始化标记 |

## 六、备份、旧站升级和回滚

先在私有位置备份，备份含密钥，应加密异地保存。运行数据包括 records.json、draws.sqlite3 及其附属文件、admin-key.txt 和可能存在的 staff-master.key。不要单独用空库覆盖生产库。

```bash
umask 077
APP=/home/wwwroot/49tuku
B=$(mktemp -d /root/49tuku-backup.XXXXXXXX)
echo "$B"
systemctl stop 49tuku
cp -a "$APP" "$B/app" || { systemctl start 49tuku; exit 1; }
systemctl start 49tuku
cp -a /etc/nginx "$B/"
systemctl cat 49tuku > "$B/unit.txt"
if test -d /etc/letsencrypt; then cp -a /etc/letsencrypt "$B/"; fi
```

### 从 v2.3（Gallery 106）直接升级到 v2.4

先完成上面的整站备份。累计补丁只更新 server.py、site/index.html、site/admin.html 和 VERSION。服务器已有自定义改动时，先预检，冲突则停止，保留输出并手工合并。已应用部分中间版本也要先预检。单独的 gallery111.zip 仅用于 Gallery 110，不能替代累计包。

```bash
cd /root
base=https://raw.githubusercontent.com/ishagua/lottery/v2.4/dist/v2.4
curl -fSLO "$base/upgrade-v2.3-v2.4.zip" &&
curl -fSLO "$base/upgrade.sha256" &&
sha256sum -c upgrade.sha256 &&
CHECK_ONLY=1 python3 upgrade-v2.3-v2.4.zip
```

确认预检通过后，在维护窗口执行。服务重启后按第四节检查四个站点。

```bash
systemctl stop 49tuku && (
  trap 'systemctl start 49tuku' EXIT
  python3 /root/upgrade-v2.3-v2.4.zip
)
systemctl status 49tuku --no-pager
curl -fsS http://127.0.0.1:3000/api?live -o /dev/null
```

若需整站回滚，将 B 设置为上面打印的完整备份目录。此操作恢复备份时的所有应用数据，保留故障现场供核查。不要与新版本同时运行。

```bash
APP=/home/wwwroot/49tuku
test -s "$B/app/server.py" && test -s "$B/app/records.json" && test -s "$B/app/draws.sqlite3" &&
systemctl stop 49tuku &&
mv "$APP" "$APP.failed.$(date +%s)" &&
cp -a "$B/app" "$APP" &&
systemctl start 49tuku
```

### v2.4 管理变化

- 主站默认入口为 /admin。管理员可修改入口及管理员、版主密钥。更改入口后旧路径关闭，请用密码管理器保存新地址。管理员密钥文件仍为 admin-key.txt，手动设置的版主密钥只保存校验值。
- 预设管理支持七格定点替换、整组粘贴，首位 5–9 自动补零。管理员和版主均可操作。
- 一键混排开启且采用量超过 81% 时，综合资料与排除区中间会追加图文插入位置。
- 内容管理中的论坛推荐使用第一彩种本地已发布资料，四站各自选择 16、24、32 栏。默认 16 栏，优先补足首页未展示的内容。

跨服务器迁移、数据核对和切回旧站见 [迁移手册](MIGRATE.md)。
