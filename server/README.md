# 龄花里 · 后端（FastAPI）

接口契约见 `../docs/design.md`。前缀 `/api/v1`，静态文件 `/static/assets/*`（种子图片）与 `/static/uploads/*`（头像上传）。

技术栈：Python 3.12 · FastAPI · SQLAlchemy 2.0 · PostgreSQL（psycopg 3）· Alembic · uv · pytest（SQLite）。

## 目录

```
app/
  config.py        pydantic-settings（读 server/.env）
  db.py models.py  SQLAlchemy 引擎 / 模型
  schemas.py       请求与响应模型（契约里的 User / Event / Submission …）
  rules.py         等级、reason_text、视频号链接校验、资源 URL 拼接
  security.py      JWT（HS256）    wechat.py  jscode2session（httpx，支持 mock）
  deps.py          当前用户 / 可选用户 / 后台账号
  services/        ledger（余额 + 账本，行锁）、events（报名）、submissions（投稿/审核/送花）、orders、presenters
  routers/         auth、me、events、submissions（含账本 / 排行）、shop、admin
  seed_data.py     从 ui/dist/index.html 移植的分类 / 赛事 / 计算公式 / 商品（后加：大秧歌赛区 10 个赛事）
  seed.py          python -m app.seed（幂等）
alembic/           迁移（0001 initial schema）
scripts/sync_assets.py  从 ui/dist/assets/generated 取图片，按手机显示尺寸缩小并转 WebP（质量 75）后写入 static/assets；旧拷贝需 --force 重压一次
tests/             pytest
```

## 本地启动

```bash
cd server
uv sync
cp .env.example .env          # 已有 .env 可跳过（本地默认 mock 登录）
createdb linghuali            # 本机 PostgreSQL 17，当前系统用户
uv run python scripts/sync_assets.py
uv run alembic upgrade head
uv run python -m app.seed     # 可重复执行，已存在的数据不覆盖
uv run uvicorn app.main:app --reload --host 127.0.0.1 --port 8001
```

接口文档：<http://127.0.0.1:8001/docs>

## 测试

```bash
uv run pytest
# 可选：同一套测试跑在 PostgreSQL 上（会 drop 该库所有表，务必用一次性库）
createdb linghuali_test
TEST_DATABASE_URL=postgresql+psycopg://localhost/linghuali_test uv run pytest
```

## 配置（`.env`）

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql+psycopg://localhost/linghuali` | |
| `JWT_SECRET` | 无（必填） | ≥32 个随机字符；占位值或过短时拒绝启动 |
| `JWT_EXPIRE_DAYS` | `30` | |
| `DELETED_ID_KEY` | 空（退回用 `JWT_SECRET`） | 注销账号 openid 哈希的密钥，用来认出同一微信重新注册（承接冻结和欠款、不算新邀请、不能重复点赞）。≥32 个字符，**设置后永远不要更换**；迁库时必须沿用旧值。线上留空时等于 `JWT_SECRET`，所以轮换 `JWT_SECRET` 之前先把当前值填到这里 |
| `WECHAT_APPID` / `WECHAT_SECRET` | | 关闭 mock 后用于 jscode2session |
| `WECHAT_MOCK_LOGIN` | `false` | true 时 openid = 请求体 `dev_openid` 或 `mock_dev_user`；仅限本地开发，和 `WECHAT_SECRET` 或 `WECHAT_PAY_MODE=live` 同时出现时拒绝启动 |
| `ASSET_BASE_URL` | `http://127.0.0.1:8001/static/assets/` | 图片前缀，上线换 CDN |
| `UPLOAD_BASE_URL` | `http://127.0.0.1:8001/static/uploads/` | 上传文件前缀 |
| `ADMIN_TOKEN_EXPIRE_HOURS` | `12` | 运营后台登录有效期（小时） |
| `CORS_ORIGINS` | `*` | 逗号分隔 |
| `LEGACY_ORDER_CLIENTS` | `true` | 是否继续接受旧版小程序的下单请求（现金单不带 `expected_quote`、公益单不带 `request_id`/`expected_price`），按服务端锁内价格下单。新版小程序全量后改成 `false` |
| `WECHAT_PAY_MODE` | `off` | `off` 现金支付关闭；`mock` 本地开发 / 测试，不调微信；`live` 微信支付 v3（`off` 只停新销售，见下方「现金商城」） |
| `WECHAT_PAY_MCHID` | | 商户号 |
| `WECHAT_PAY_APIV3_KEY` | | APIv3 密钥（解密回调） |
| `WECHAT_PAY_CERT_SERIAL` | | 商户证书序列号 |
| `WECHAT_PAY_PRIVATE_KEY_PATH` | | 商户私钥文件路径 |
| `WECHAT_PAY_PUBLIC_KEY_ID` / `WECHAT_PAY_PUBLIC_KEY_PATH` | | 微信支付公钥 ID 和文件路径（验回调签名） |
| `WECHAT_PAY_NOTIFY_BASE` | | 回调地址前缀，公网 https，如 `https://linghuali.hemogundam.com/api/v1/pay/wechat`；后端在其后拼 `/notify`（支付）和 `/refund-notify`（退款） |
| `ORDER_PAY_TIMEOUT_MINUTES` | `15` | 现金订单待付款超时分钟数 |

`WECHAT_PAY_MODE=live` 时，`WECHAT_APPID` 和上面所有 `WECHAT_PAY_*` 商户项都必须填，缺任何一项后端启动就报错 `WECHAT_PAY_MODE=live requires: …`；密钥文件读不到或格式不对，启动时同样直接失败（而不是等到每次支付才报 500）。`off` 模式下 `/products` 照常返回现金商品（`/shop/config` 的 `cash_pay_enabled` 为 `false`，小程序点购买会弹窗提示未开通），现金下单、报价、支付返回 400 `现金支付暂未开通`；商户项全部填齐时，已有订单的回调、超时关单、取消和退款照常走微信。这时密钥文件坏了不会阻止启动，只记一条 ERROR 日志，投票、登录等功能照常；回调返回 500 让微信重试，关单和退款在日志里报错。商户项不全时这些都关闭（回调 404、定时任务什么也不做）。

## 常用调试

```bash
BASE=http://127.0.0.1:8001/api/v1
curl $BASE/health
curl "$BASE/events?featured=1"
TOKEN=$(curl -s -X POST $BASE/auth/login -H 'Content-Type: application/json' \
  -d '{"code":"dev","dev_openid":"tester_1"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')
curl $BASE/me -H "Authorization: Bearer $TOKEN"
curl -X POST $BASE/submissions -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"event_id":1,"title":"我的二胡","video_url":"https://weixin.qq.com/sph/AbCdEf"}'
```

## 运营后台

后端启动后打开 <http://127.0.0.1:8001/admin/>，用后台账号的用户名和密码登录。页面是 `server/admin/` 下的静态文件（原生 HTML/JS，无需构建），包含：

- **概览**：待审核投稿、待发货订单、今日新用户、今日送出小红花（今日按北京时间）。
- **投稿审核**：按状态筛选、搜索标题/作者；通过时**必须**填视频 token；驳回需填原因；已通过的作品可修改视频号信息。
- **订单发货**：查看收货地址（可复制）、填快递单号发货。
- **赛事运营**：搜索 / 按分类筛选，切换首页精选，编辑热度、奖励、封面等字段。
- **用户与小红花**：按昵称或 ID 查用户，看账本，增减小红花（备注必填，记为「运营调整」，用户账本可见）。
- **后台账号**：新增账号、改显示名、重置别人的密码、停用 / 启用；左下角「修改密码」改自己的密码。所有账号权限相同；不能停用自己。

### 后台账号

- 第一个账号（或所有人都登不进去时）用命令行建 / 找回，密码在提示符下输入两次。本地在 `server/` 下运行；线上在开发机运行 `deploy/admin-cli.sh`，参数相同：

  ```bash
  uv run python -m app.admin_cli create admin --name 管理员
  uv run python -m app.admin_cli reset-password admin   # 重置密码，同时启用并解锁
  uv run python -m app.admin_cli list
  ```

- 密码用 scrypt 加盐哈希存储，长度 8-128；用户名 3-32 位小写字母、数字或 `_ . -`，不区分大小写。
- 登录令牌 12 小时过期（`ADMIN_TOKEN_EXPIRE_HOURS`）。改密码、被重置密码、被停用后，该账号已登录的会话立即失效（`token_version` 加 1）。
- 同一账号连续输错 5 次密码锁定 15 分钟；别人重置该账号密码可立即解锁。

## 运营（admin）接口

除登录外，所有 admin 接口需要请求头 `Authorization: Bearer <后台登录令牌>`，否则 401。

```bash
BASE=http://127.0.0.1:8001/api/v1
ADMIN_TOKEN=$(curl -s -X POST $BASE/admin/auth/login -H 'Content-Type: application/json' \
  -d '{"username":"admin","password":"你的密码"}' | python3 -c 'import sys,json;print(json.load(sys.stdin)["token"])')
ADMIN="Authorization: Bearer $ADMIN_TOKEN"

# 当前账号、修改自己的密码（返回新令牌，旧令牌作废）
curl "$BASE/admin/me" -H "$ADMIN"
curl -X POST $BASE/admin/me/password -H "$ADMIN" -H 'Content-Type: application/json' \
  -d '{"old_password":"旧密码","new_password":"新密码"}'

# 后台账号：列表、新增、改显示名 / 停用（is_active=false）、重置别人的密码
curl "$BASE/admin/accounts" -H "$ADMIN"
curl -X POST $BASE/admin/accounts -H "$ADMIN" -H 'Content-Type: application/json' \
  -d '{"username":"xiaowang","display_name":"小王","password":"初始密码"}'
curl -X PATCH $BASE/admin/accounts/2 -H "$ADMIN" -H 'Content-Type: application/json' -d '{"is_active":false}'
curl -X POST $BASE/admin/accounts/2/password -H "$ADMIN" -H 'Content-Type: application/json' \
  -d '{"new_password":"新密码"}'

# 概览数字
curl "$BASE/admin/stats" -H "$ADMIN"

# 待审核投稿（status: pending 默认 / approved / rejected / all；q 搜标题或作者昵称；分页 page/page_size）
curl "$BASE/admin/submissions?status=pending" -H "$ADMIN"

# 审核通过必须带 feed_token（可沿用投稿上已有的值），否则 400「请填写视频 token」；
# 首次通过作者 +50 小红花 / +50 成长值，重复通过不再发放
curl -X POST $BASE/admin/submissions/1/review -H "$ADMIN" -H 'Content-Type: application/json' \
  -d '{"action":"approve","feed_token":"XXXX"}'

# 驳回
curl -X POST $BASE/admin/submissions/2/review -H "$ADMIN" -H 'Content-Type: application/json' \
  -d '{"action":"reject","reason":"链接无法打开，请重新提交"}'

# 待发货订单（扩展接口；status: pending_shipment 默认 / shipped / completed / cancelled / all）
curl "$BASE/admin/orders" -H "$ADMIN"

# 只修改视频号信息（不改状态；已通过的作品改完仍须满足上面的必填规则）
curl -X PATCH $BASE/admin/submissions/1 -H "$ADMIN" -H 'Content-Type: application/json' \
  -d '{"feed_token":"XXXX"}'

# 发货
curl -X POST $BASE/admin/orders/1/ship -H "$ADMIN" -H 'Content-Type: application/json' \
  -d '{"tracking_no":"SF1234567890"}'

# 修改赛事展示字段（cover_url 可传文件名 theme-scene-05.webp 或完整 URL）
curl -X PATCH $BASE/admin/events/1 -H "$ADMIN" -H 'Content-Type: application/json' \
  -d '{"heat":99,"video_status":"支持视频号链接","cover_url":"theme-scene-05.webp","featured":true}'

# 赛事列表（含 featured / sort_order）、用户列表、账本、调整小红花
curl "$BASE/admin/events?q=开放麦&category=才艺" -H "$ADMIN"
curl "$BASE/admin/users?q=桂香" -H "$ADMIN"
curl "$BASE/admin/users/1/ledger" -H "$ADMIN"
curl -X POST $BASE/admin/users/1/flowers -H "$ADMIN" -H 'Content-Type: application/json' \
  -d '{"delta":50,"note":"线下活动补发"}'
```

## 业务规则要点

- 所有余额变动经 `services/ledger.apply_delta`：写 `flower_ledger`（delta / reason / balance_after / ref_type / ref_id），先 `SELECT … FOR UPDATE` 锁用户行，余额不足返回 400 `小红花余额不足`；数据库另有 `flower_balance >= 0`、`stock >= 0` 约束兜底。
- 注册奖励、报名奖励用 `INSERT … ON CONFLICT DO NOTHING` 判定"首次"，并发下也只发一次；投稿通过奖励由 `submissions.approval_bonus_granted` 保证只发一次。
- 送花 / 兑换 / 取消都在单个事务里完成；多用户加锁按 id 升序，避免死锁。

## 现金商城

设计见 `../docs/superpowers/specs/2026-12-01-cash-mall-design.md`，规则和接口见 `../docs/design.md`。要点：

- 金额都是「分」。现金商品 `price = 0`、`cash_price > 0`、`0 <= max_deduct_cash < cash_price`，每单 1 件，必须有收货地址；运营在后台「商品管理」上架、改价和改汇率（接口 `/admin/products`、`/admin/settings`）。
- 小红花抵扣：汇率 `flower_rate`（每 1 元多少朵，默认 100，存 `app_settings`，后台可改，1–10000）。抵扣现金 = `min(max_deduct_cash, 余额 × 100 ÷ 汇率)`，小红花向上取整，账本记 `cash_deduct`；有欠款的用户余额为 0，照常全额现金购买。
- 订单状态：`pending_payment`（待付款）→ 支付成功 `pending_shipment` → `shipped`；待付款超时 / 取消 → `closed`；已付款后取消或运营退款 → `refunding` → `refunded`。关闭和退款退回库存和已抵扣的小红花（账本 `refund`），现金原路退回。
- 超时关单：`deploy/vote-jobs.timer` 每分钟触发 `vote-jobs.service`，运行 `python -m app.jobs close-expired`（关单前先向微信查单；只在关掉订单时打印；`off` 且商户项不全时不做任何事）。支付流水被标为 `abnormal` 的超时订单不会被关，但仍会查单，微信说已支付且金额一致就转为待发货。`GET /me/orders` 每次顺手最多关 1 单，并跳过支付流水异常的订单（只由定时任务对账），其余交给定时任务。`deploy/deploy.sh` 会安装并启用该 timer；本地可手动执行 `uv run python -m app.jobs close-expired`。
- 本地调试（`WECHAT_PAY_MODE=mock`）：`POST /orders` 下单 → `POST /orders/{id}/pay`（返回 `mock: true`）→ `POST /pay/mock/{id}/succeed` 模拟支付成功。`scripts/smoke_api.py` 的「cash mall」一段走的就是这条路径。
- 退款异常（后台订单详情里的「退款异常」处理）：`POST /admin/orders/{id}/refund/retry` 重新向微信申请（沿用原退款单号，不会重复打款），对退款 `failed` / `abnormal` 或卡住的 `refunding` 订单有效；`POST /admin/orders/{id}/refund/mark-offline`（备注必填）表示已在商户平台线下退完，订单置为 `refunded`，不再动小红花和库存，只对 `failed` / `abnormal` 有效。卡住：退款行 `pending`（微信没有确认）从最后一次变更起超过 10 分钟，或 `processing`（微信已受理、一直没有回调）超过 72 小时；这类订单计入概览「退款异常」、可以重试，但不能标记线下退款（微信可能仍会退款）。按钮由后端字段 `refund_retryable` / `refund_offline_allowed` 决定。标记线下退款后微信又回调退款成功时，后端记 ERROR 日志（含 `possible double refund`），退款行 `notify_raw.wechat_after_offline` 保留回调内容，后台显示「微信也已退款，可能重复退款」，需人工核对。
- 从 live 切回 off：`off` 只停新销售（现金商品照常展示，但不能下单、报价、发起支付）。只要 `.env` 里的商户项保持填齐，支付 / 退款回调、超时关单、用户取消和后台退款都照常走微信，进行中的钱不会卡住，直接改成 `off` 即可。如果还要清空商户项（比如停用商户号），要先等 `select count(*) from orders where status in ('pending_payment','refunding')` 返回 0：待付款订单至少等 16 分钟（超时 15 分钟 + 每分钟一次的关单任务），退款要等微信回调，或在后台重试 / 标记线下退款；商户项不全时回调返回 404，关单和退款全部停止。
- 发货信息上报（小程序「发货信息管理服务」，`app/services/shipping.py`）：本小程序已被纳入发货信息管理（`is_trade_managed = true`），微信支付的钱会被冻结，上报发货信息、用户确认收货后才结算。后台发货时，现金实物订单要选发货方式：「快递」必须选快递公司（微信运力 id，如 `SF`，列表见 `GET /admin/express-companies`）并填单号；「同城配送」「用户自提」单号选填。小红花订单不变。发货提交后立即调用 `upload_shipping_info`（按「商户号 + 商户单号」定位支付单，`access_token` 用 `stable_token` 获取，进程内缓存）。上报失败不影响发货：订单记下 `shipping_report_error`，后台显示「未上报微信：原因」和「重新上报发货」按钮（`POST /admin/orders/{id}/report-shipping`）。微信返回「已发货 / 已用重新发货机会 / 未更新」时视为已上报。注意：每笔支付单只能再修改一次发货信息，已上报的订单不会重复上报。只有 `WECHAT_PAY_MODE` 不是 `mock`，且 `WECHAT_APPID`、`WECHAT_SECRET`、`WECHAT_PAY_MCHID` 都填了时才上报。
- 测试：`tests/conftest.py` 把 `WECHAT_PAY_MODE` 设为 `mock`。
