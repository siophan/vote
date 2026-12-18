# 代码审查问题清单

审查日期：2026-12-18，基于 `main` 分支 `cdddcf4`。

**审查范围：** 服务端的鉴权、支付退款、订单、售后、发货、点赞、小红花账本、邀请、连续创作、OPC 分润、大秧歌专题、作品管理和后台岗位权限；小程序端的请求和登录、支付、结算页、订单页和作品页。第二轮（同日）补查了服务端剩余模块（商品与定价、会员中心、排行榜、短信、赛期与专区、后台账号、作品导出、种子数据）、后台前端全部 innerHTML 写入点（用户数据都经过 `esc()` 转义）和小程序其余页面。第三轮（同日）补查了定时任务、康养服务预约、运营内容配置、投稿与审核奖励、每日打卡、图片上传、后台用户与赛事接口、部署配置（nginx、systemd、deploy.sh），以及小程序的服务页、资料页、登录页、赛事目录和邀请海报。第四轮（同日）补查了数据升级与初始奖品脚本（`programme_rewards`、`season_programme`、`rollout_v2_basics`、`migration_compat`）、配置与支付客户端初始化、错误处理、后台账号命令行、小程序工具函数（分享归因、时间格式、地址、内容缓存）和其余页面（流水、我的作品、优选商城、赛事中心）、后台各编辑器的交互逻辑，并跑了服务端全部测试（全部通过）。这一轮没有新的独立问题，但第 2、7 项各查出一处额外影响，已补在对应条目里。第五轮（同日）用新角度复查：把后台全部接口路径和岗位权限表逐条对照（除第 3 项外，其余缺项都只给超管或另有特判），排查了所有带唯一约束的表在并发或重复提交时会不会报 500，复看了点赞作废与恢复、小红花欠款、作品工作台与获奖登记、作品导出、赛期与主题赛编辑、OPC 入驻申请、注销账号的数据清理，以及小程序的作品页（分享归因）、我的页、小红花商城、大秧歌和 OPC 页面。这一轮没有发现新问题。

资金相关流程（支付、退款、回调验签、小红花奖励、点赞、OPC 分润）的行锁、幂等键和失败回滚都处理得很仔细，没发现会造成资损的问题。

| # | 级别 | 问题 | 位置 | 状态 |
|---|------|------|------|------|
| 1 | 高 | 配置默认值不安全：模拟登录默认开启，JWT 密钥默认 `change-me` | `server/app/config.py:34` | 已修 |
| 2 | 中 | 注销账号后，该用户的 OPC 主理人身份仍然有效 | `server/app/services/users.py:265` | 已修 |
| 3 | 低 | `/admin/events` 漏在岗位权限表外，编辑岗会被拒 | `server/app/admin_roles.py:16` | 已修 |
| 4 | 低 | 大秧歌授奖连点两次返回 500 | `server/app/routers/yangge.py:198` | 误报，无需修改 |
| 5 | 低 | 订单页售后期限判断和服务端不一致 | `miniprogram/pages/orders/orders.js:51` | 已修 |
| 6 | 低 | 结算页写死"保留 15 分钟" | `miniprogram/pages/checkout/checkout.js:115` | 已修 |
| 7 | 中 | 每次部署跑的 seed 会把改过名的初始商品和大秧歌赛事重新建出来 | `server/app/seed.py:17` | 已修 |
| 8 | 低 | 报名页、赛事详情页的分享标题不替换 `{作品}` `{赛事}` 占位符 | `miniprogram/pages/submit/submit.js:201` | 已修 |
| 9 | 低 | 后台允许上传 8 MB 图片，nginx 只放行 5 MB，5–8 MB 的图片上传报"请求失败（413）" | `deploy/nginx-linghuali.conf:8` | 已修（需重新下发 nginx） |
| 10 | 低 | 邀请小程序码接口无需登录、没有服务端缓存，每次请求都调微信接口 | `server/app/routers/me.py:218` | 已修 |

---

## 1. 配置默认值不安全（高）

**位置：** `server/app/config.py:34`、`:39`

**问题：** `Settings` 默认 `WECHAT_MOCK_LOGIN=True`、`JWT_SECRET="change-me"`，启动时两项都不检查。现在线上的 `.env` 是 `deploy/bootstrap.sh` 写的，值是安全的；但如果哪天某台服务器的 `.env` 是手写的、从 `.env.example` 复制的（它本身就写着 `WECHAT_MOCK_LOGIN=true`），或者漏了 `JWT_SECRET`，会出两个口子：

- 模拟登录开着时，`/auth/login` 接受请求里的任意 `dev_openid`，任何人都能用任意 openid 登录、批量注册账号刷赞刷小红花。
- 默认密钥是公开的，任何人都能伪造用户凭证；后台管理员凭证用的是同一个密钥，伪造 `{sub: "1", typ: "admin", ver: 0}` 就能以第一个管理员身份调用 `/api/v1/admin/*`。

**修法：** 在 `Settings` 里加 `model_validator`，满足任一条件就拒绝启动：

- `JWT_SECRET` 是默认值，或短于 32 个字符；
- `WECHAT_MOCK_LOGIN` 为 true，同时配置了 `WECHAT_SECRET`，或 `WECHAT_PAY_MODE=live`。

注意本地开发和测试要能继续用模拟登录（测试里显式设置这些环境变量即可）。

**修复（12-18）：** `Settings` 增加启动检查：`JWT_SECRET` 是占位值（包括 `.env.example` 里的）或短于 32 个字符时拒绝启动；`WECHAT_MOCK_LOGIN=true` 与 `WECHAT_SECRET` 或 `WECHAT_PAY_MODE=live` 同时出现时拒绝启动。`WECHAT_MOCK_LOGIN` 默认改为 `false`。发布前已确认线上 `.env` 满足这些规则。

## 2. 注销账号后 OPC 主理人身份仍然有效（中）

**位置：** `server/app/services/users.py:265`（`delete_account`）

**问题：** 注销只删除了 `OpcApplication`，没有处理该用户的 `Promoter` 记录，它仍然是 `ACTIVE`。归属这个主理人的客户以后下现金单，`resolve_attribution` 仍返回 `MANAGER`，`record_order_commission` 会把主理人分成（渠道中心则是渠道分成）记到这个已注销账号名下，月度成交额和档位也照常累计。`opc_applications.check_new_role` 的注释说账号注销参与身份流程，但 `delete_account` 实际没碰 `Promoter`。

**补充（第四轮）：** 影响不只是老客户。`bind_user_attribution`（`server/app/services/opc.py:239`）只要求 `Promoter.status == "ACTIVE"`，所以这个已注销主理人散出去的专属码、海报，以后还会把新注册用户绑定成他的归属客户，锁定 12 个月。

**复现：** 用户 42 是已通过的 OPC 主理人，有归属客户，无未完成订单，注销账号。之后某个归属客户支付现金订单，`mark_paid` → `record_order_commission` 写出一条 `settled` 流水，`manager_id` 指向 42 的主理人记录。

**修法（二选一，需运营确认）：**

- 注销时把该用户名下的 `Promoter` 改为非 `ACTIVE` 状态（新订单会按现有逻辑进入暂挂 / 渠道自营）；或
- 用户还持有有效推广身份时拒绝注销，提示先联系运营解除身份。

**修复（12-18）：** 采用第一种方案。注销时把该用户名下所有 `Promoter` 改为 `INACTIVE`，专属码不再能绑定新用户，归属客户的新订单按现有逻辑暂挂。后台把这类身份重新设为 `ACTIVE` 时，如果它仍挂在已注销账号上会被拒绝，须先改绑到其他用户。

## 3. `/admin/events` 漏在岗位权限表外（低）

**位置：** `server/app/admin_roles.py:16`

**问题：** 编辑岗有 `events` 标签页，但 `RESOURCES` 里没有 `"events"` 这个键，`permitted()` 查不到就拒绝，所以 `GET /admin/events`、`PATCH /admin/events/{id}` 只有管理员能用。目前后台页面没有调用这两个接口（赛事走 `/admin/programme`），暂时没有实际影响。

**修法：** 在 `RESOURCES` 里加 `"events": "events"`；如果这两个接口已被 `/admin/programme` 取代，直接删掉。

**修复（12-18）：** `RESOURCES` 加入 `"events": "events"`。

## 4. 大秧歌授奖连点两次返回 500（低）

**位置：** `server/app/routers/yangge.py:198`（`award`）

**问题：** 两个并发的授奖请求都通过了 `db.get(YanggeAward, ...)` 的检查，第二个在主键（和小红花幂等键）上冲突，抛 `IntegrityError`，运营看到 500，而不是"已发放该类奖励"。奖励不会重复发。

**修法：** 在检查之前先锁住作者（或作品行），或者捕获 `IntegrityError` 返回重复提示。

**复核结论（12-18）：误报。** `award` 在检查之前已经通过 `work()` 对作品行加了 `FOR UPDATE`，PostgreSQL 下两个并发请求会排队，第二个拿到锁后能看到第一个刚提交的奖励，返回"已发放该类奖励"。只有不支持行锁的 SQLite 才会出现所述情况，线上不受影响，因此不改代码。

## 5. 订单页售后期限判断和服务端不一致（低）

**位置：** `miniprogram/pages/orders/orders.js:51`（`afterSaleExpired`）

**问题：** `completed_at` 为空时，前端一律认为没过期；服务端 `after_sales.window_closed` 会退回用 `shipped_at` 计算。对 `completed_at` 为空的老订单，前端显示"申请售后"按钮，用户填完原因提交后被服务端拒绝（已超过售后期限）。

**修法：** 前端改用 `o.completed_at || o.shipped_at`，和服务端一致。

**修复（12-18）：** 订单接口新增 `shipped_at` 字段，前端改用 `completed_at || shipped_at`，和服务端一致。

## 6. 结算页写死"保留 15 分钟"（低）

**位置：** `miniprogram/pages/checkout/checkout.js:115`

**问题：** 用户取消支付后提示"订单已保留 15 分钟"，但服务端的保留时间是 `ORDER_PAY_TIMEOUT_MINUTES`，可以配置。改成 30 或 5 分钟后提示就不对了。

**修法：** 用已创建订单的 `expire_at` 算剩余时间生成提示，不再写死 15。

**修复（12-18）：** 改为按订单的 `expire_at` 计算剩余分钟数。

## 7. 部署时的 seed 会重建改过名的初始数据（中）

**位置：** `server/app/seed.py:17`、`server/app/storefront.py:31`、`server/app/zones.py:62`；由 `deploy/deploy.sh:32` 在每次部署时执行 `python -m app.seed`

**问题：** 三处种子都按名称判断"有没有建过"：

- `seed()` 遍历 `PRODUCTS`，名称不存在就新建商品，`stock=999`、`active=True`；
- `seed_storefront()` 同样按名称补建 10 件优选商品（库存 0）；
- `seed_zones()` 按标题找大秧歌赛事，找不到就新建，带上演示用的热度、参与人数和点赞数，并挂进专区。

后台允许改商品名（`services/products.py:91`）和赛事标题，所以运营只要改过任何一个初始商品或大秧歌赛事的名字，下次部署就会多出一份旧名字的副本。最直接的影响：比如把"社区公益包"改名后，下次部署会出现一个新的"社区公益包"，库存 999、已上架，在小红花商城公益专区直接可兑换；改名后的大秧歌赛事也会冒出一个带假数据的同名旧赛事。

**修法：** 和赛期种子（`season_programme_initialized`）一样，给商品、优选商品和专区赛事各加一个 `AppSetting` 标记，首次写入后就不再补建；或者把 `app.seed` 从 `deploy.sh` 里拿掉，只在新环境初始化时手动跑。上线前先查一下线上有没有已经被重建出来的重复商品或赛事。

**补充（第四轮）：** `seed.main()` 只要这次补建了商品或赛事，就会接着跑 `link_initial_rewards`（`server/app/programme_rewards.py:46`）。它会遍历所有赛期赛事里奖品商品为空的，只要奖品文案的开头命中初始奖品名（如"暖心保温杯"），就自动关联回那件商品；找不到同名商品时还会新建一个（库存 0）。所以运营故意解除了奖品关联的赛事，会在某次部署后被悄悄重新关联。一次性标记的修法要把这一步也包进去。

**修复（12-18）：** 初始商品、优选商品和大秧歌专区赛事各加一个一次性标记（`seed:initial_products`、`seed:storefront`、`seed:zones`，存在 `AppSetting`），写入后不再补建。已经用旧代码初始化过的库（例如线上），新代码第一次运行时只写标记、不再补建。`link_initial_rewards` 只在本次真的新建了数据时才跑，现在只会发生在全新的库上，所以不会再把运营解除的奖品关联重新连回去。线上是否已有被重建出来的重复商品或赛事，仍需人工核对一次。

## 8. 分享标题占位符只在作品页生效（低）

**位置：** `miniprogram/pages/submit/submit.js:201`、`miniprogram/pages/event-detail/event-detail.js:155`

**问题：** 后台内容编辑页提示"分享标题支持 {作品} 和 {赛事}，单场赛事配置的分享文案优先"（`server/admin/content-editor.js:88`），赛事编辑里也有分享文案输入框。但只有作品页（`work.js:163`）会替换占位符；报名页和赛事详情页直接把 `share_template` 原样当标题。运营在某场赛事的分享文案里写了 `{赛事}`，用户从这两个页面转发时，微信卡片标题会显示字面的"{赛事}"。

**修法：** 把作品页的替换逻辑抽到 `utils/share.js`，三个页面共用；没有作品的页面把 `{作品}` 替换成空或赛事名。

**修复（12-18）：** 替换逻辑抽到 `utils/share.js` 的 `shareTitle`，作品页、报名页、赛事详情页共用；没有作品的页面用赛事名代替 `{作品}`。

## 9. 后台图片上传上限和 nginx 不一致（低）

**位置：** `deploy/nginx-linghuali.conf:8`（`client_max_body_size 5m`）；`server/app/routers/admin_shop.py:81`、`server/admin/media.js:45`、`server/admin/app.js:685`（都按 8 MB）

**问题：** 后台的商品主图、赛事封面、内容配图等上传，前端提示"最大 8 MB"并按 8 MB 预检，服务端 `save_image` 也按 8 MB 限制，但线上 nginx 的请求体上限是 5 MB。运营选一张 5–8 MB 的照片（手机原图很常见），请求在 nginx 就被拒，返回的是 HTML 格式的 413，后台 `api()` 解析不出 `detail`，只显示"请求失败（413）"，看不出是图片太大。

**修法：** 把 nginx 的 `client_max_body_size` 调到 9m（略大于 8 MB 加表单开销），用 `patch-nginx.sh` 重新下发；或者反过来把前后端上限都改成 4 MB。如果 `vote.jh8.ai` 那层反代也有请求体上限，要一起调。

**修复（12-18）：** nginx 的 `client_max_body_size` 调到 9m，并用 `patch-nginx.sh` 下发；后台遇到不带说明的 413 时，提示"文件太大，请压缩到 8 MB 以内后再上传"。`vote.jh8.ai` 那层旧反代没有调整，后台不经过它。

## 10. 邀请小程序码接口没有缓存（低）

**位置：** `server/app/routers/me.py:218`（`invite_qr_png`）、`server/app/wechat.py:123`（`invite_image`）

**问题：** `GET /api/v1/me/invite-qr.png?code=…` 不需要登录，邀请码又会随海报和分享链接公开。每次请求都现场调用微信 `getwxacodeunlimit` 生成图片，服务端不缓存（响应头的 `max-age=3600` 只作用于单个客户端）。有人反复请求同一个邀请码，就会持续消耗微信接口的调用频率额度，同时占住 API 的工作线程；额度被打满后，所有用户的邀请海报都生成不了小程序码。

**修法：** 按邀请码把生成的图片存到 `UPLOADS_DIR/invite-qr/{code}.png`，之后直接读文件（邀请码不变，图片也不会变）；用户被冻结或注销时，接口照旧先查库返回 404。

**修复（12-18）：** 生成的图片按邀请码存到 `UPLOADS_DIR/invite-qr/`，之后直接读文件；冻结或注销用户的邀请码仍会先查库返回 404。复核时发现 `invite_image` 原本已有进程内 `lru_cache`（每个进程 128 个），实际风险比当初描述的小，但重启后缓存会清空，邀请码多了也会被挤出去，磁盘缓存解决了这两点。
