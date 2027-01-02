# 49图库 v2.5 · 换服务器并保留数据

适用标准路径 /home/wwwroot/49tuku、systemd 服务 49tuku、已完成 SQLite 初始化的 v2.3、v2.4 或 v2.5 四站版。目标机先安装 v2.5。建议先在隔离环境演练。两台机器都用 root，准备至少三倍运行数据的空闲空间。脚本支持解压后小于 8 GiB 的备份。

| 迁移内容 | 处理方式 |
|---|---|
| records.json | 保留开奖、资料、预设、四站风格、客服、论坛、栏目顺序、后台地址和账号。四站域名沿用目标机的主站及子站 1–3 顺序 |
| draws.sqlite3 | SQLite 在线备份接口生成一致副本，包含已提交的 WAL 记录，检查完整性 |
| admin-key.txt、staff-master.key | 恢复原管理员及版主登录资料。版主主密钥存在时一起迁移 |
| history-backups | 迁移程序生成的历史导入备份 JSON |
| 程序、主题图片、Nginx、证书、服务和防火墙 | 由新机安装。自改源码、额外图片、定时任务及其他服务器配置需单独核对 |

备份为**未加密的私有 ZIP**，权限 600。只通过 SSH 传输，核对主机指纹，长期保存时另行加密。不要放入网站目录或上传 GitHub。仅恢复可信来源的包，内部校验值只检测损坏。

## 1. 两台机器准备脚本

```bash
cd /root
base=https://raw.githubusercontent.com/ishagua/lottery/v2.5
curl -fsSLO "$base/migrate49.py" &&
curl -fsSLO "$base/dist/v2.5/migrate49.sha256" &&
sha256sum -c migrate49.sha256
python3 migrate49.py --help
df -h /root /home
```

提前降低 DNS TTL，保留旧机。若更换域名，可先按 [部署手册](DEPLOY.md) 在新机完成安装并测试。沿用原域名时，在维护窗口停旧站后切换四个域名的 A 和 AAAA 记录，确认生效后在新机安装，留出证书签发时间。新机安装后至恢复完成前，限制访客访问，保持 HTTP 证书验证路径可用。

## 2. 旧机导出并传输

先暂停管理员操作，避开开奖窗口。普通备份省略 --hold，完成后自动启动服务。正式迁移保留 --hold，成功后旧机服务保持停止，避免双写。不要重启旧机。将 NEW_HOST 换成目标主机 SSH 地址。

```bash
cd /root
umask 077
python3 migrate49.py backup /root/49-data.zip --hold &&
python3 migrate49.py verify /root/49-data.zip &&
sha256sum 49-data.zip > 49-data.sha256 &&
scp 49-data.zip 49-data.sha256 root@NEW_HOST:/root/
```

脚本拒绝覆盖已有备份。记录输出的各库记录数量。若中止迁移，确认新机未接收写入后在旧机运行 systemctl start 49tuku。

## 3. 新机校验与恢复

确认新站已正常启动，四个站点的顺序正确。下面命令会覆盖目标站原有数据。在终端输入 RESTORE 确认后，脚本先停服并生成 /root/49-before-时间戳.zip，再恢复数据并按服务账号设置权限。启动后检查本机 API。检查失败时脚本尝试换回原数据并重新启动。

```bash
cd /root
sha256sum -c 49-data.sha256 &&
python3 migrate49.py verify /root/49-data.zip &&
python3 migrate49.py restore /root/49-data.zip
systemctl status 49tuku --no-pager
curl -fsS http://127.0.0.1:3000/api?live -o /dev/null
nginx -t
```

## 4. 验收与回退

核对旧机和新机打印的记录数、五个彩种最新期号、预设、站名、主题、论坛和客服。用旧站的后台地址和密钥登录主站，确认子站不能进入后台。若源站为 v2.3，新模块按默认配置初始化。检查 HTTPS 和 certbot.timer，按部署手册测试续签。确认无误再恢复对外访问。

若新机尚无新增数据，可先停新机 49tuku，恢复 DNS 到旧机，再启动旧机。若新机已经产生新记录，先单独备份新机并核对差异，避免直接覆盖。仅需撤销目标机导入时，在目标服务正常运行的情况下，用 restore 指向上面自动生成的 49-before 备份。无法启动时先检查 journalctl -u 49tuku -n 80，保留所有备份。
