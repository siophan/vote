# linghuali.hemogundam.com 部署手册

服务器：阿里云上海 106.14.112.40（Alibaba Cloud Linux 3），用 `root` 登录。同机还有宝塔 nginx 上的其他站点（hemogundam.com 各子域、cy.jh8.ai 等）、MySQL 和 n8n，本项目只新增自己的用户、目录、服务、数据库和站点配置，不改它们。

2026-12-16 从 AWS 香港 18.162.184.136（域名 vote.jh8.ai）迁来。服务器在大陆，访问不了 GitHub：uv 二进制要从开发机拷上去（见第一节第 1 步），Python 走 npmmirror 镜像（`bootstrap.sh` 默认已设）。

- 系统用户 `vote`，目录 `/www/wwwroot/vote`：`app/`（代码、`.venv`、图片 `static/assets`）、`uploads/`（用户上传的头像，`app/static/uploads` 是指向它的软链接，发布不会删）、`.env`（配置，600）。
- 服务 `vote-api`：uvicorn，监听 `127.0.0.1:8030`，2 个 worker。
- 数据库：PostgreSQL 18（只听本机 5432）：库 `linghuali`，属主角色 `vote`。手动查库：`cd /tmp && sudo -u postgres psql linghuali`（psql 不在 PATH 上时用安装目录下的完整路径）。
- 站点：宝塔站点 `linghuali.hemogundam.com`，配置文件 `/www/server/panel/vhost/nginx/html_linghuali.hemogundam.com.conf`，证书由面板签发和续期（`/www/server/panel/vhost/cert/linghuali.hemogundam.com/`）。

## 一、首次部署

1. 开发机：先下载 Linux x86_64 版 uv（`uv-x86_64-unknown-linux-gnu.tar.gz`，GitHub releases），解压后 `scp` 到服务器 `/www/wwwroot/vote/.local/bin/uv`（属主 `vote`）；再 `ssh root@106.14.112.40 bash -s -- linghuali.hemogundam.com < deploy/bootstrap.sh`。建用户和目录、装 uv 和 Python 3.12、建 Postgres 角色和库，并生成 `.env`（随机 `JWT_SECRET` 和数据库密码，`WECHAT_MOCK_LOGIN=false`）。
2. 服务器：编辑 `/www/wwwroot/vote/.env` 填 `WECHAT_SECRET`（小程序后台 → 开发管理 → 开发设置），然后 `sudo systemctl restart vote-api`。不填时小程序登录会失败，其余接口和后台正常。
3. 开发机：`deploy/deploy.sh`（见第二节）。
4. nginx：`ssh root@106.14.112.40 bash /www/wwwroot/vote/app/deploy/patch-nginx.sh`，它按 `deploy/nginx-linghuali.conf` 改站点配置（可重复执行，`nginx -t` 不过会自动还原）。删掉面板默认的两个静态文件正则块（不删的话 `/admin/app.js` 和图片会去空的站点根目录找，返回 404），在原位置放 `#VOTE-API-START…END` 之间的内容；保留面板的证书、HTTPS 跳转和 well-known 段。改前先备份到 `/root/vote-nginx-backup/`，然后 `/www/server/nginx/sbin/nginx -t && /www/server/nginx/sbin/nginx -s reload`。注意：在面板里改这个站点的设置（比如重新开关 SSL）可能重写这个文件，改完检查这一段还在。
5. 验证：`curl https://linghuali.hemogundam.com/api/v1/health` 返回 `{"status":"ok"}`；首次部署后先在开发机上建后台账号：`deploy/admin-cli.sh create admin --name 管理员`（密码在提示符下输两次），再打开 <https://linghuali.hemogundam.com/admin/> 登录。

## 二、发布新版本

开发机：`deploy/deploy.sh`（默认 `root@106.14.112.40`）。只从干净的 `origin/main` 发布（`deploy/require-main.sh`）。脚本会 rsync `server/`（含 `static/assets` 图片，它不在 git 里；新克隆的仓库先 `cd server && uv run python scripts/sync_assets.py`）、`uv sync`、`alembic upgrade head`、`python -m app.seed`（幂等，不覆盖已有数据）、装 systemd 单元、重启并检查 `/api/v1/health`。

回滚：在 main 上 `git revert`，推送后再发布。迁移只向前，回滚不会撤销已应用的迁移。

依赖变了（`uv.lock` 有新包）时，`uv sync` 从官方 PyPI 下载，在这台服务器上很慢。可以先在服务器上用阿里云镜像装好再发布：在 `/www/wwwroot/vote/app` 下以 `vote` 用户执行 `uv export --frozen --no-dev --no-emit-project -o /tmp/vote-req.txt`，再执行 `uv pip install --python .venv/bin/python --require-hashes -r /tmp/vote-req.txt --index-url https://mirrors.aliyun.com/pypi/simple/`。哈希和锁文件一致，之后 `uv sync --frozen` 会认为依赖已满足。

## 三、日常

- 日志：`sudo journalctl -u vote-api -f`；nginx 访问日志 `/www/wwwlogs/linghuali.hemogundam.com.log`。
- 运营后台：<https://linghuali.hemogundam.com/admin/>。后台账号在后台「后台账号」页管理；所有人都登不进去时，在开发机上 `deploy/admin-cli.sh reset-password <用户名>` 找回。
- 接口文档：<https://linghuali.hemogundam.com/docs>。

## 四、小程序侧

`miniprogram/config.js` 的 trial / release 指向 `https://linghuali.hemogundam.com/api/v1` 和 `https://linghuali.hemogundam.com/static/assets/`。在小程序后台「开发管理 → 开发设置 → 服务器域名」把 `https://linghuali.hemogundam.com` 加到 request、uploadFile、downloadFile 合法域名。

## 五、旧域名过渡（vote.jh8.ai）

2026-12-16 切换后，旧服务器 18.162.184.136 上的 `vote-api` 和两个定时任务已停用并取消开机自启，旧库 `linghuali` 原样保留（切换前的最终备份：`/www/wwwroot/vote/backups/linghuali-final-migrate-20261216-144444.dump`）。旧站点配置 `html_vote.jh8.ai.conf` 的 `#VOTE-API-START…END` 改成整站反代到 `https://linghuali.hemogundam.com`（改前的配置备份在 `/root/vote-nginx-backup/`），这样还在调用 `vote.jh8.ai` 的旧版小程序仍然可用，数据都写进新库。新服务器看到的这部分请求来源 IP 是旧服务器。

新版小程序全量上线、新服务器访问日志里不再有来自 18.162.184.136 的请求后，可以撤掉这个反代和旧服务器上的 vote 服务。
