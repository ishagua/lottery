# 49图库 v2.3

一个主站和三个子站共享开奖结果，各站可独立配置主题、资料栏目、客服及官网链接。主站的 /admin 提供管理员和版主两级权限。自动采集的三个彩种使用只追加的 SQLite 历史库。站内随机资料、预设演示与模拟记录不能作为官方开奖结果或预测依据。

**[详细部署、维护与回滚手册](DEPLOY.md)** · [v2.3 安装包](https://raw.githubusercontent.com/ishagua/lottery/master/dist/v2.3/49tuku-v2.3.zip)

支持 Ubuntu 20.04 / 24.04、Debian 12 / 13 的 systemd 服务器。默认安装到 `/home/wwwroot/49tuku`。准备好四个解析到服务器的域名，允许公网访问 TCP 80、443，保留 SSH。以下命令供全新服务器的 root 使用。

```bash
apt-get update
apt-get install -y git python3 ca-certificates
git clone --branch v2.3 --depth 1 https://github.com/ishagua/lottery.git /root/lottery-v2
cd /root/lottery-v2
bash install-49tuku.sh
```

按提示输入主域名和三个子域名。部署程序安装 Nginx、Certbot 和 nftables，配置 HTTPS 自动续期和 TCP 3000 外部访问拦截。已有站点请先阅读手册的备份与升级一节，重复运行安装程序只重绑域名及更新部署配置，不会更新旧站应用代码。
