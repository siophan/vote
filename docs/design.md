# 龄花里小程序 · 设计与接口契约

UI 来源：`ui/dist/index.html`（H5 原型）。本文件是小程序（`miniprogram/`）和后端（`server/`）之间的唯一契约。

## 范围

- 原生微信小程序，只做用户端：发现、赛事、赛事详情、投稿、点赞与排行、小红花、商城、我的（+ 我的作品 / 我的订单 / 小红花账本 / 我的邀请 / 编辑资料）。
- 小程序不做原型里的「封面管理」页；运营使用后端托管的网页后台 `/admin/`（调用 admin API；用户名密码登录，账号存 `admin_accounts` 表，所有账号权限相同，可在后台增减账号、重置密码，见 `server/README.md`「后台账号」），设计见 `docs/superpowers/specs/2026-11-26-admin-console-design.md`。
- 投稿不上传视频，只提交**视频号视频链接**。审核**通过时必须**补充 `feed_token`（用于 `<channel-video>`），否则 400 `请填写视频 token`。`<channel-video>` 只认带 `token/` 前缀的 token（不带报 `fail 1416106`），后端保存时统一补前缀（迁移 0004 补齐旧数据）；token 和小程序 AppID 绑定，别的小程序的 token 也报 1416106；驳回不要求。`finder_user_name` / `feed_id` 字段保留但后台不再填写。已通过作品用 PATCH 修改时不能清空 `feed_token`。作品页：有 `feed_token` 时用 `<channel-video>` 页内播放（基础库 ≥ 2.31.1，非同主体不能自动播放）；没有 token 或播放器报错时退回复制链接，开发版 / 体验版会显示报错原因。
- 图片全部走网络地址：后端返回完整 URL，前缀由 `ASSET_BASE_URL` 配置。开发期由后端 `/static/assets/` 直接托管；上线换 CDN。

## 技术栈

- 小程序：原生 WXML/WXSS/JS，自定义 tabBar，`appid = wx934103463fee505b`。
- 后端：Python 3.12 + FastAPI + SQLAlchemy 2.0 + PostgreSQL（psycopg 3）+ Alembic，uv 管理依赖，pytest（SQLite）测试。
- 鉴权：`wx.login` → `POST /api/v1/auth/login` → 后端 `jscode2session` 换 openid → 签发 JWT（HS256）。`WECHAT_MOCK_LOGIN=true` 时不调微信，openid 固定为 `mock_dev_user`（或请求体里的 `dev_openid`）。

## 业务规则

奖励参数不写死，存在 `flower_rule_versions`（只增不改，`id` 最大的一行生效），客户端从 `GET /flower-rules` 取数字；下表是第 1 版默认值。所有奖励都经 `award()` 发放，带去重键 `idem_key`，同一笔不会发两次；成长值与小红花同额增加。设计全文见 `docs/superpowers/specs/2026-12-01-flower-points-design.md`。

| 事件 | 小红花 | reason |
| --- | --- | --- |
| 新用户注册 | 0 | – |
| 报名赛事 | 0（`bonus` 恒为 0，字段保留兼容旧版） | – |
| 投稿审核通过 | +10，同一投稿日最多奖励 3 条 | `upload_reward` |
| 连续创作 | 按投稿日连续天数发日奖励：第 2–7 天 +3/+5/+5/+5/+8/+8，满 7 天一轮再 +20（一轮共 54） | `streak_bonus` |
| 邀请好友 | 新人首投通过：邀请人 +20，新人 +10 | `invite_reward` / `invitee_bonus` |
| 作品被点赞 | 作者 +1，分享人 +1，单作品合计最多 100 | `like_received` / `share_reward` |
| 点赞别人 | 当天每 2 个有效点赞 +1，每天最多 +5 | `like_given` |
| 每日打卡 | +2（北京日每天一次） | `checkin` |
| 商城兑换 | −price×qty | `redeem` |
| 取消待发货订单 | +退回 | `refund` |
| 现金抵扣 | −抵扣的小红花（现金商品下单时扣，见下） | `cash_deduct` |
| 现金订单取消 / 超时关闭 / 退款 | +退回已抵扣的小红花 | `refund` |
| 运营追回 / 抵扣欠款 | 见下 | `clawback` / `debt_repay` |

- 点赞：免费，一人对一个作品只能点一次，不能给自己的作品点赞，只能点已通过审核、作者没被冻结、赛事 `voting_ends_at` 未到的作品。作品排名按 `like_count desc, id asc`，不封顶；冻结作者不进排名。已被作废的点赞用户自己不能重点；同一微信号注销后重新注册，也不能再点以前账号点过的作品（含已作废的），返回 `already_liked`。分享链接带 `from=<分享人 id>`，点赞请求的 `from_user_id` 用来给分享人发奖励（排除作者和点赞人自己、冻结账号）。作品的分享访问数（`share_count`，作品台和后台排行榜的「访问」）按经分享打开的不同观看者人数计，作者本人打开自己的作品不记录也不计入。
- 连续创作按**投稿日**（`upload_day`，北京日期）而不是审核日算；已发的奖励只补不扣，按整段连续天对账（应得之和减已发之和，只补正差），补审或改判挪动位置不会让一轮满轮奖励发两次。已通过的投稿被改判驳回时，追回它的投稿奖励，以及点赞给作者和分享人发的奖励（点赞人自己的奖励不追回；作品再次通过时补发被追回的点赞奖励），当天没有其他通过的投稿则这一天不再计入连续。
- 邀请：登录时带 `from_user_id`，只有新建用户的那次登录才会绑定；邀请人不能是自己或冻结账号。被邀请人第一条投稿通过后，状态由 `pending` 变 `rewarded` 并发奖；运营可作废（`invalid`）并追回。
- 欠款与冻结：追回时余额不够扣的部分记入 `users.flower_debt`；之后任何入账都先抵扣欠款（`debt_repay`）。有欠款不能下单，400 `账户有待处理的小红花欠款`。冻结账号（`users.frozen`）不再获得任何奖励，不能点赞和投稿；冻结时打卡不写打卡记录，解冻后当天还能打卡，冻结期间的天数不补发。同一微信号注销后重新注册时，新账号承接以前账号的全部欠款（旧账号清零，各记一条 `delta = 0` 的 `admin_adjust` 流水说明），最近一个旧账号注销前已被冻结的，新账号沿用同一冻结原因。运营手动调整（`POST /admin/users/{id}/flowers`）的流水记 `ref_type = "admin"`、`ref_id` = 后台账号 id，后台账本显示操作人；请求可带 `request_id`（8–64 位字母数字 `_-`，后台每次填写生成一个），作为去重键 `admin-adjust:{request_id}`，重发只入账一次，同一编号换了会员或数量返回 400。已注销账号不能加花、豁免欠款、冻结 / 解冻或改资料（400 `该用户已注销`），账本只读可查。
- 「每天」按北京时间自然日（UTC+8）计算（`rules.china_day`）。
- 送花已下线：`POST /submissions/{id}/flowers` 一律返回 400 `送花已升级为点赞，请更新小程序到最新版本`；历史送花数据（`flower_gifts`）只读保留。
- 同一条视频链接（规范化后完全相同）全站只能对应一条「审核中 / 已通过」的投稿，跨用户、跨赛事都算；被驳回后可重新投稿。链接先规范化再比较：scheme / host 转小写，去掉默认端口、`#` 片段和末尾 `/`，path 和 query 保持原样。数据库有部分唯一索引 `uq_submissions_live_video` 兜底。同一视频的短链可能每次复制都不同，所以审核通过时还会比对运营补充的 `feed_token`（以及旧数据里的 `finder_user_name + feed_id`）；如果和另一条审核中或已通过的投稿相同，返回 400 `这条视频与作品 #N 是同一条视频，请驳回本条投稿`。自己重复投 → `这条视频已经投过稿了，同一条视频只能参加一个赛事`；别人已投 → `这条视频已被其他用户投稿，如有疑问请联系客服`。
- 城市：新用户 `city` 为空（未设置）；写入和 `/rankings?city=` 查询都会去掉末尾的「市」（`杭州市` → `杭州`），所以地区选择器和手填的写法能对上。
- 余额变动必须写 `flower_ledger`（`delta`, `reason`, `balance_after`, `ref_type`, `ref_id`, `idem_key`, `rule_version_id`），变动时对 user 行加锁（`FOR NO KEY UPDATE`，多用户按 id 升序），余额不能为负。
- 等级（按成长值）：0 银龄新人 / 300 社区新星 / 1000 银龄新星 / 3000 龄花达人 / 8000 龄花名家。
- 投稿会自动报名该赛事。
- 视频链接校验：必须是 `https`，host 为 `weixin.qq.com`、`*.weixin.qq.com`（含 `channels.weixin.qq.com`）或 `finder.video.qq.com`；否则 400，`detail = "请粘贴视频号视频链接（weixin.qq.com / channels.weixin.qq.com）"`。链接只取 ASCII 部分（粘在后面的中文去掉），可以夹在分享文案里（文案中只能有一个链接）；只有域名、path 为空或 `/` 的视为无效。
- 商品 `kind = goods` 需要收货地址，订单状态 `pending_shipment → shipped`；`kind = charity` 不需要地址，订单直接 `completed`。
- 现金商城（设计见 `docs/superpowers/specs/2026-12-01-cash-mall-design.md`）：金额一律为「分」的整数。现金商品 `kind = goods`、`price = 0`、`cash_price > 0`、`0 <= max_deduct_cash < cash_price`（否则 400 `抵扣上限必须小于现金价`），每单数量固定 1（否则 400 `现金商品每单只能买 1 件`），必须有收货地址；商品名称不能重复（400 `商品名称已存在`）。纯小红花商品 `cash_price = 0`，流程不变。
- 现金抵扣：汇率 `flower_rate` = 每 1 元抵多少朵小红花，默认 100，存 `app_settings`，后台可改，取值 1–10000（否则 400 `汇率需在 1–10000 之间`）。下单时勾选 `use_flowers`，抵扣现金 = `min(max_deduct_cash, 余额 × 100 ÷ 汇率)`，需要的小红花向上取整；实付 = `cash_price − 抵扣现金`。按下单时锁定的余额计价，不信任客户端之前的报价；汇率、抵扣额、实付都记在订单上，之后改汇率不影响已下的单。有欠款（`flower_debt`）的用户余额为 0，可以照常买现金商品、全额现金支付；冻结用户同样可以抵扣。欠款限制（400 `账户有待处理的小红花欠款`）只针对小红花兑换订单。
- 现金订单状态：`pending_payment`（待付款）→ 支付成功 `pending_shipment` →（运营发货）`shipped`；待付款超时或用户取消 → `closed`（已关闭）。已付款订单取消或运营退款 → `refunding`（退款中）→ `refunded`（已退款）。下单即扣库存和抵扣的小红花；关闭和退款会退回库存（已发货之后的运营退款不退库存）和小红花，现金原路退回。同一用户对同一商品已有待付款订单时再下单返回 400 `你有一笔该商品的待付款订单，请先去支付或取消`；超时后支付返回 400 `订单已超时，请重新下单`。
- 待付款超时 `ORDER_PAY_TIMEOUT_MINUTES`（默认 15 分钟）。关单由 `vote-jobs.timer`（systemd，每分钟一次）执行 `python -m app.jobs close-expired`；`off` 模式下什么也不做。关单前先向微信查单，已支付的按已付款处理，不会误关。同一个 `vote-jobs.service` 随后执行 `python -m app.jobs auto-confirm`：发货满 10 天（`AUTO_CONFIRM_DAYS`）仍未确认收货、且没有处理中售后（待受理 / 已受理 / 退款处理中 / 退款待核实）的订单自动变 `completed`，和用户确认收货同一路径；这一步不受支付模式影响，小红花订单同样处理。
- 售后期限：已完成订单只在完成后 7 天内（`AFTER_SALE_DAYS`，`completed_at` 为空的旧订单从发货时间算）可申请商品售后，超期 400 `已超过售后期限，如有问题请联系客服`，小程序超期不再显示售后按钮；待发货、已发货订单不受限。
- 退款异常：微信退款同步失败（`failed`）或最终异常 / 关闭（`abnormal`）时订单停在 `refunding`，运营在后台订单详情有两个出口：「重试退款」（`POST /admin/orders/{id}/refund/retry`，沿用原 `out_refund_no`，微信按同一笔处理，不会重复打款）和「标记线下已退」（`POST /admin/orders/{id}/refund/mark-offline`，备注必填，订单变 `refunded`，不再动小红花和库存）。「标记线下已退」只对 `failed` / `abnormal` 的退款有效；「重试退款」另外也对卡住的退款有效：退款行 `pending`（微信没有确认）从最后一次变更（`updated_at`）起超过 10 分钟，或 `processing`（微信同步答复已受理、一直没有回调）超过 72 小时。其余返回 400 `该订单不需要重试退款` / `该订单不需要标记线下退款`，因为仍在微信处理中的退款可能重复打款。后台订单接口返回 `refund_retryable` / `refund_offline_allowed`，按钮按这两个字段显示。标记线下已退之后微信又回调退款成功，后端记 ERROR 日志（`possible double refund`），并在退款行 `notify_raw.wechat_after_offline` 留证，后台显示「微信也已退款，可能重复退款」。
- 支付模式 `WECHAT_PAY_MODE`：`off`（默认）现金支付关闭：`/products` 照常返回现金商品，`/shop/config` 的 `cash_pay_enabled` 为 `false`，小程序点「购买」弹窗提示「现金支付暂未开通」、不进结算页；现金下单 / 报价 / 支付返回 400 `现金支付暂未开通`；`mock` 本地开发和测试用，不调微信，`POST /orders/{id}/pay` 返回 `mock: true`，再调 `POST /pay/mock/{id}/succeed` 模拟支付成功，退款同步成功；`live` 走微信支付 v3，需要配齐商户配置，见下方「配置」。`off` 只停新销售：商户配置填齐时，已有订单的支付 / 退款回调、超时关单、取消和退款照常走微信，所以从 `live` 切回 `off` 不会卡住进行中的钱；商户配置不全时这些都关闭，清空商户配置之前要先排空待付款和退款中的订单，见 `server/README.md`「现金商城 / 从 live 切回 off」。小程序调起微信支付成功后，如果 `/sync` 返回的订单仍是 `pending_payment`（微信还没确认到账），提示「支付结果确认中，请稍后查看订单」而不是「支付成功」。
- OPC 主理人 / 渠道服务中心（`server/app/services/opc.py`）：现金订单净利润按平台 / 风险 / 渠道池三分，渠道池在主理人和渠道中心之间按主理人上月核定档位再分（`MANAGER`）；没有有效归属时整个渠道池记渠道（`CHANNEL_SELF`），`channel_id` 为空即「平台待分配」。
  - 归属：用户用专属码绑定（`POST /opc/bind` 或登录时带 `invite_code`），12 个月一期，复购顺延；`user_attributions.first_order_at` 记的是绑定时间。有效期内不改绑：`/opc/bind` 绑另一个码返回 409 `你已归属其他服务者，有效期至 YYYY-MM-DD`（北京日期），再绑同一个码照常 200，成功时返回 `message`（`绑定成功，归属有效期至 YYYY-MM-DD`），小程序直接显示后端文案。
  - 订单只按下单时刻判归属：下单时间须在 `[first_order_at, valid_until]` 内，先下单后绑定再支付的订单不算归属（`CHANNEL_SELF`）。月度成交额（档位核定）用同一规则：有流水的按流水上的 `manager_id`，没有流水（净利润为 0）的按归属有效期并排除主理人自购。
  - 自购不计酬：不能绑定自己的码，也不能绑定自己所运营渠道中心名下主理人的码（同 400 `专属码无效或不可绑定`）。计提时再校验一次：买家是归属主理人本人 → `CHANNEL_SELF`、渠道为空（平台待分配），主理人和渠道都不拿；买家是主理人所属渠道中心的运营者 → 仍记 `MANAGER`，主理人照拿，渠道份额 `channel_id` 为空（平台待分配）；买家是直接归属渠道中心的运营者 → `CHANNEL_SELF`、渠道为空。运营后台给推广者关联会员（`PATCH /admin/opc/promoters/{id}` 的 `user_id`）时，删掉该会员此前绑到这个推广者（关联的是渠道中心时，含它名下主理人）的归属。
  - 状态：主理人非 `ACTIVE` 时订单暂挂（`pending_hold`），运营可释放；渠道中心非 `ACTIVE` 时不再分润，直接归属它的订单记 `CHANNEL_SELF`、渠道为空，经它名下主理人的订单主理人照拿、渠道份额为空（平台待分配，暂挂单同理）。
  - 月度档位：`POST /admin/opc/settle-monthly-tiers`（`{"stat_month"?: "YYYY-MM"}`，不传为上个自然月）和 `python -m app.jobs settle-monthly-tiers [--month YYYY-MM]` 共用同一校验（`check_stat_month`）：月份须为 `YYYY-MM`（01–12）且是已结束的月份（北京时间），否则接口 400、命令行报错退出；已核定的月份不重算。`vote-opc-settle.timer` 不带 `--month`，核定上个月。月度成交额按**支付时间**（`paid_at`，北京自然月）计入，月末下单、次月支付的订单算次月；计提选档位也按支付月的上月核定结果。计提时如果上月已结束但该主理人还没有核定记录（定时任务还没跑到或失败），先在同一事务里补核定该主理人的上月再取档位。核定（定时任务、后台按钮、补核定）由 PostgreSQL 咨询锁串行，后到的跳过已核定的记录。人工释放暂挂流水和退款冲正都先锁订单再锁流水，已冲正的流水不能再释放。
- 服务报名（`server/app/routers/service_catalog.py`）：康养游学、旧版康养旅游团期和线上课以开始（出发）时间为报名截止点，过了即视为已结束，不再接受报名或修改人数。管理员可在「游学报名管理」里取消游学和旧版康养旅游线路的报名并释放名额。报名对 OPC 归属的顺延只限线上课、康养游学和康养旅游，且同一会员对同一服务只在首次报名时顺延一次；改人数、直播预约、杏林学堂报名都不顺延。取消报名保留一条人数为 0 的记录（各列表和名额只算人数大于 0 的），所以取消后再报名不会再次顺延。
- 个人资料与注销：昵称不能含控制字符、格式字符（emoji 组合用的 ZWJ 除外）、未分配码位和非字符（U+FFFE / U+FFFF 等；表情区块的新表情放行）等不可见字符，去掉空白和填充符后不能为空，不能是「已注销用户」或含「官方」「客服」；区县、社区不能含控制字符。头像只能通过 `POST /me/avatar` 上传，`PATCH /me` 的 `avatar_url` 只接受清空或原值。有现金订单的发货信息还没上报微信时不能注销（400 `有订单的发货信息还在同步中，请稍后再注销`）。作品导出 xlsx 过滤 XML 1.0 不允许的字符。注销时同一事务清空本人作品的视频号昵称 / 账号、`feed_token` 和描述，删除服务报名和赛期预约，作品详情对外返回 404；提交后删除本人头像文件。

## 种子数据

- 15 个分类、110 个赛事、封面选择规则、奖励文案、热度 / 参与人数 / AI 标签 / 视频号状态的计算公式：全部照搬 `ui/dist/index.html` 第 587–807 行（`categoryMeta`、`categoryIconKeys`、`categoryRewards`、`themeSceneFiles`、`eventRows`、`eventCatalog` 的 map 逻辑）。分类图片用 `.webp` 版本（如 `category-talent.webp`）。
- 商品 5 个（`featured` 的 4 个出现在首页「参加赛事，赢取好礼」）：

| name | category | kind | price | image | subtitle | reward_desc | featured |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 艾草暖腰带 | 暖心日用 | goods | 680 | reward-warm-belt.webp | 适合日常保暖与送长辈 | 健康打卡、太极和健步走赛季奖励 | ✓ |
| 轻食食养礼盒 | 食养好物 | goods | 520 | reward-food-box.webp | 把安心食材带回家 | 家常菜、面点和节气食养赛事奖励 | ✓ |
| 手作工具包 | 暖心日用 | goods | 520 | reward-craft-kit.webp | 木作、书法、剪纸都用得上 | 木作、书法、剪纸和编织赛季奖励 | ✓ |
| 银龄出行包 | 暖心日用 | goods | 860 | reward-travel-bag.webp | 轻便收纳，陪你走得更远 | 慢旅行、摄影和骑行赛事奖励 | ✓ |
| 社区公益包 | 公益专区 | charity | 300 | reward-craft-kit.webp | 把一份心意送到需要的地方 | 社区公益项目 | ✗ |

库存默认 999。

## 接口（前缀 `/api/v1`）

通用：JSON；鉴权头 `Authorization: Bearer <token>`；错误统一 `{"detail": "中文提示"}`（400 业务错误 / 401 未登录 / 403 / 404）。时间为 ISO8601 字符串。分页参数 `page`（从 1 起）、`page_size`（默认 20，最大 100），分页响应 `{"items": [...], "total": n}`。标注「可选鉴权」的接口带 token 时返回与当前用户相关的字段。

### 对象

```jsonc
// User
{ "id": 1, "nickname": "银龄生活家", "avatar_url": "https://…|null", "city": "", "district": "", "community": "",
  "flower_balance": 110, "growth_value": 10, "level_name": "银龄新人", "next_level_name": "社区新星", "next_level_value": 300,
  "enrolled_count": 1, "submission_count": 0, "flower_debt": 0, "frozen": false, "created_at": "…" }

// Category
{ "name": "才艺", "note": "唱跳、器乐与舞台表达", "icon_key": "microphone", "image_url": "…/category-talent.webp", "event_count": 6 }

// Event
{ "id": 1, "title": "银龄才艺开放麦", "category": "才艺", "desc": "…", "geo": "城市→社区组", "status_text": "报名进行中",
  "emoji": "🎤", "icon_key": "microphone", "cover_url": "…", "heat": 97, "participant_count": 818, "like_count": 1280, "flower_count": 1280,  // flower_count 兼容旧版小程序，值同 like_count，下个版本删除
 
  "reward_text": "舞台麦克风支架 · 420 朵", "ai_allowed": false, "ai_label": "原声/实拍优先",
  "track": "才艺 · 城市 / 社区组", "video_status": "已接入测试 · 待验证", "enrolled": false }

// Submission
{ "id": 1, "event_id": 1, "event_title": "银龄才艺开放麦", "title": "…", "description": "…", "video_url": "https://…",
  "finder_user_name": null, "feed_id": null, "feed_token": null,
  "status": "pending|approved|rejected", "reject_reason": null, "like_count": 0, "flower_count": 0, "liked": false, "rank": null,  // flower_count 同上；rank 只在排行列表里有值
  "author": { "id": 1, "nickname": "…", "avatar_url": null, "city": "杭州" }, "created_at": "…" }

// LedgerEntry
{ "id": 1, "delta": 2, "reason": "checkin", "reason_text": "每日打卡", "balance_after": 2, "note": null, "created_at": "…" }  // note：运营调整的备注
// reason_text: redeem 商城兑换 / refund 订单退回 / admin_adjust 运营调整 /
//              upload_reward 投稿奖励 / streak_bonus 连续创作奖励 / invite_reward 邀请好友奖励 / invitee_bonus 新人首投奖励 /
//              like_received 作品获赞 / like_given 点赞奖励 / share_reward 分享奖励 / checkin 每日打卡 /
//              clawback 奖励追回 / debt_repay 抵扣欠款
//              仅历史流水（已停发，不再新写入）：signup_bonus 新人礼 / enroll_bonus 报名奖励 / submission_approved 投稿通过 /
//              send_flower 送出小红花 / receive_flower 收到小红花

// Invitation
{ "invitee": { "id": 2, "nickname": "…", "avatar_url": null }, "status": "pending|rewarded|invalid",
  "created_at": "…", "rewarded_at": null }

// FlowerSummary（GET /me/flowers/summary）
{ "balance": 120, "debt": 0,
  "today": { "checked_in": true, "uploads_rewarded": 1, "upload_limit": 3, "liker_flowers": 2, "liker_cap": 5 },
  "streak": { "days": 3, "cycle_day": 3, "next_bonus": 5, "today_counted": true },  // days=0 表示已断签；next_bonus 是下一个投稿日通过后能拿的日奖励；today_counted=true 表示今天已计入，下一个投稿日是明天，否则是今天
  "invites": { "pending": 2, "rewarded": 1 } }

// Product
{ "id": 1, "name": "艾草暖腰带", "subtitle": "…", "reward_desc": "…", "category": "暖心日用", "kind": "goods",
  "price": 680, "image_url": "…", "stock": 999, "featured": true }

// Order
{ "id": 1, "product": Product, "quantity": 1, "total_price": 680,
  "status": "pending_shipment|shipped|completed|cancelled", "status_text": "待发货|已发货|已完成|已取消",
  "address": { "name": "", "phone": "", "province": "", "city": "", "district": "", "detail": "" } | null,
  "tracking_no": null, "created_at": "…",
  // 现金订单字段（分）；小红花订单全为 0 / null
  "cash_total": 0, "deduct_cash": 0, "deduct_flowers": 0, "pay_amount": 0, "expire_at": null, "paid_at": null }
// 现金订单 status 另有：pending_payment 待付款 / closed 已关闭 / refunding 退款中 / refunded 已退款
// Product 另有 cash_price（分，0 = 纯小红花商品）、max_deduct_cash（分，抵扣上限）
// PayParams：{"timeStamp", "nonceStr", "package", "signType", "paySign", "mock": bool}，前五项直接传 wx.requestPayment，mock 为 true 时小程序弹模拟支付
// Quote：{"cash_total", "deduct_cash", "deduct_flowers", "pay_amount", "flower_balance", "flower_rate"}
```

### 路由

| 方法 | 路径 | 鉴权 | 请求 | 响应 |
| --- | --- | --- | --- | --- |
| GET | `/health` | – | – | `{"ok": true}` |
| POST | `/auth/login` | – | `{"code": "...", "dev_openid"?: "...", "from_user_id"?: n}`（邀请人，仅新建用户时生效） | `{"token": "...", "user": User}` |
| GET | `/me` | ✓ | – | `User` |
| PATCH | `/me` | ✓ | `{nickname?, avatar_url?, city?, district?, community?}` | `User` |
| POST | `/me/avatar` | ✓ | multipart `file`（≤2MB 图片） | `{"avatar_url": "..."}` |
| GET | `/categories` | – | – | `Category[]` |
| GET | `/events/summary` | – | – | `{"event_count": 110, "category_count": 15, "geo_levels": 6}` |
| GET | `/events` | 可选 | `?category=&featured=1&page=&page_size=` | 分页 `Event`；`featured=1` 返回首页 6 个（原型索引 0,6,12,18,24,30） |
| GET | `/events/{id}` | 可选 | – | `Event` |
| POST | `/events/{id}/enroll` | ✓ | – | `{"enrolled": true, "first_time": bool, "bonus": 0, "participant_count": n, "flower_balance": n}`（报名不再发花，`bonus` 恒为 0，仅为兼容旧版小程序保留） |
| GET | `/events/{id}/submissions` | 可选 | `?page=&page_size=` | 分页 `Submission`（仅 approved，排除冻结作者，按 `like_count desc, id asc`；带 `liked` 和 `rank`），这就是赛道排行榜 |
| GET | `/me/enrollments` | ✓ | – | `Event[]` |
| POST | `/submissions` | ✓ | `{"event_id", "title", "description"?, "video_url"}` | `Submission`（pending） |
| GET | `/submissions/{id}` | 可选 | – | `Submission`（非 approved 只有作者能看） |
| GET | `/me/submissions` | ✓ | – | `Submission[]` |
| POST | `/submissions/{id}/like` | ✓ | `{"from_user_id"?: n}` | `{"already_liked": bool, "like_count": n, "liker_bonus": 0\|1, "flower_balance": n}`；400 `该作品暂不能点赞` / `本赛事已结束点赞` 等 |
| POST | `/submissions/{id}/flowers` | ✓ | – | 已下线，一律 400 `送花已升级为点赞，请更新小程序到最新版本` |
| POST | `/me/checkin` | ✓ | – | `{"bonus": 2\|0, "flower_balance": n}`；小程序每次 `onShow` 调用，当天重复调用 `bonus` 为 0 |
| GET | `/me/flowers/summary` | ✓ | – | `FlowerSummary` |
| GET | `/me/invitations` | ✓ | `?page=&page_size=` | 分页 `Invitation` |
| GET | `/flower-rules` | – | – | `{"version": n, "rules": {upload, streak, invite, like, share, checkin}}`（不含 `risk` 风控阈值，仅后台可见），规则弹窗里的数字从这里取 |
| GET | `/flowers/ledger` | ✓ | `?page=&page_size=` | `{"balance": n, "debt": n, "items": LedgerEntry[], "total": n}` |
| GET | `/rankings` | – | `?event_id=&city=&category=&limit=20` | `[{"rank", "submission_id", "author_id", "title", "event_title", "author_nickname", "author_avatar_url", "city", "like_count", "flower_count"}]`，排序规则同赛道排行榜；不带 `event_id` 是全站人气榜，只做展示 |
| GET | `/products` | – | `?category=&featured=1` | `Product[]` |
| POST | `/orders` | ✓ | `{"product_id", "quantity"?: 1, "address"?: {...}}` | `Order`；有欠款时 400 `账户有待处理的小红花欠款` |
| GET | `/me/orders` | ✓ | – | `Order[]` |
| POST | `/orders/{id}/cancel` | ✓ | – | `Order`；待付款现金单 → `closed`，待发货现金单 → 走退款 |
| POST | `/orders/quote` | ✓ | `{"product_id", "use_flowers": bool}` | `Quote`（仅现金商品；支付未开通 400 `现金支付暂未开通`） |
| POST | `/orders/{id}/pay` | ✓ | – | `PayParams`；同一订单 2 小时内复用 `prepay_id` |
| POST | `/orders/{id}/sync` | ✓ | – | `Order`；向微信查单，把支付结果同步到订单（回调丢失时小程序主动调） |
| GET | `/shop/config` | – | – | `{"flower_rate": n, "cash_pay_enabled": bool}`（`WECHAT_PAY_MODE` 不是 `off` 时为 `true`） |
| POST | `/pay/mock/{id}/succeed` | ✓ | – | 仅 `mock` 模式，其余 404；模拟支付成功，返回 `Order` |
| POST | `/pay/wechat/notify` / `/pay/wechat/refund-notify` | 微信签名 | 微信回调 | 204；`off` 模式 404 |
| GET | `/admin/stats` | admin | – | `{"pending_submissions", "pending_shipments", "users_today", "flowers_today", "likes_today", "risk_pending", "refund_abnormal"}`；`flowers_today` 是今天（北京时间）所有正向流水之和，`likes_today` 是今天的有效点赞数，`risk_pending` 是待复核（`risk_flag`）的作品数，`refund_abnormal` 是停在 `refunding` 等运营处理的订单数：最新退款失败、异常，或卡住（`pending` 超过 10 分钟 / `processing` 超过 72 小时） |
| GET | `/admin/submissions` | admin | `?status=pending&q=&page=` | `{"items": Submission[], "total"}` |
| POST | `/admin/submissions/{id}/review` | admin | `{"action": "approve|reject", "reason"?, "finder_user_name"?, "feed_id"?, "feed_token"?}`（approve 须有 feed_token） | `Submission` |
| PATCH | `/admin/submissions/{id}` | admin | 任意 `finder_user_name, feed_id, feed_token` | `Submission` |
| GET | `/admin/orders` | admin | `?status=pending_shipment&page=` | `{"items": OrderAdmin[], "total"}`；`OrderAdmin` = Order + `{"user_id", "user_nickname", "out_trade_no", "transaction_id", "payments": [{"kind", "out_no", "amount", "status", "wx_id", "created_at", "wechat_after_offline"}], "refund_retryable", "refund_offline_allowed"}` |
| POST | `/admin/orders/{id}/ship` | admin | `{"tracking_no"?, "logistics_type"?, "express_company"?}` | `OrderAdmin`；现金实物单 `logistics_type` 1 快递（必填 `express_company` 和 `tracking_no`）/ 2 同城配送 / 4 用户自提，发货后自动上报微信发货信息 |
| POST | `/admin/orders/{id}/report-shipping` | admin | – | `OrderAdmin`；重新上报发货信息，仅 `shipping_report_needed` 的订单，已上报的不重复上报 |
| GET | `/admin/express-companies` | admin | – | `[{code, name}]` 微信运力 id |
| POST | `/admin/orders/{id}/refund` | admin | – | `OrderAdmin`；已付款现金单（待发货 / 已发货 / 已完成）全额退款，待发货才退库存 |
| POST | `/admin/orders/{id}/refund/retry` | admin | – | `OrderAdmin`；仅 `refunding` 且 `refund_retryable`（退款 `failed` / `abnormal`，或卡住） |
| POST | `/admin/orders/{id}/refund/mark-offline` | admin | `{"note": "必填"}` | `OrderAdmin`；仅 `refunding` 且 `refund_offline_allowed`（退款 `failed` / `abnormal`），订单变 `refunded` |
| GET | `/admin/products` | admin | `?q=&page=` | `{"items": Product + {"active", "sort_order", "image"}[], "total"}` |
| POST | `/admin/products` | admin | `name, subtitle, reward_desc, category, kind, price, cash_price, max_deduct_cash, stock, featured, active, sort_order, image` | 商品；校验见业务规则 |
| PATCH | `/admin/products/{id}` | admin | 同上任意字段 | 商品 |
| GET / PUT | `/admin/settings` | admin | PUT `{"flower_rate": 1–10000}` | `{"flower_rate": n}` |
| GET | `/admin/events` | admin | `?q=&category=&featured=&page=` | `{"items": Event + {"featured", "sort_order"}[], "total"}` |
| PATCH | `/admin/events/{id}` | admin | 任意 `heat, participant_count, like_count, voting_ends_at, reward_text, ai_allowed, ai_label, track, video_status, cover_url, featured`（`flower_count` 已改名 `like_count`；`voting_ends_at` 之后不能点赞，传 `null` 重新开放） | `Event + {"featured", "sort_order"}` |
| GET | `/admin/users` | admin | `?q=`（昵称模糊或用户 ID）`&page=` | `{"items": User + {"openid"}[], "total"}` |
| GET | `/admin/users/{id}/ledger` | admin | `?page=` | 同 `/flowers/ledger` |
| POST | `/admin/users/{id}/flowers` | admin | `{"delta": ±n（≠0，绝对值 ≤100000）, "note": "必填"}`，记 `admin_adjust`，不改成长值 | `User + {"openid"}` |
| POST | `/admin/users/{id}/freeze` | admin | `{"frozen": bool, "reason"?: "..."}`；冻结后不发任何奖励、不能点赞和投稿，作品不进榜也不能被点赞；解冻后恢复，冻结期间的奖励不补发 | `User + {"openid"}` |
| POST | `/admin/users/{id}/debt/waive` | admin | `{"note": "必填"}`；欠款清零，写一条 `delta = 0` 的 `admin_adjust` 流水，note 为 `豁免欠款 n 朵：{note}`；没有欠款时不写流水 | `User + {"openid"}` |
| GET | `/admin/flower-rules` | admin | – | `{"version", "rules", "note", "created_at", "created_by"}`（当前生效版本；种子版本 `created_by` 为 null） |
| PUT | `/admin/flower-rules` | admin | `{"rules": {upload, streak, invite, like, share, checkin, risk}, "note": "必填"}`；校验不过返回 400 | 新版本，结构同上；之后发放的奖励按新参数，流水记新版本号 |
| GET | `/admin/flower-rules/versions` | admin | `?page=&page_size=` | 分页版本列表（新的在前） |
| GET | `/admin/submissions/{id}/likes` | admin | `?status=valid\|invalid&page=` | 分页 `{"id", "user": {"id", "nickname"}, "sharer_id", "status", "invalid_reason", "created_at"}`（新的在前） |
| POST | `/admin/likes/invalidate` | admin | `{"like_ids"?: [n], "user_id"?: n, "since"?, "until"?, "reason": "必填"}`；`like_ids` 和 `user_id` 至少给一个（否则 400 `请指定要作废的点赞或用户`），单次最多 1000 条（否则 400 `单次最多处理 1000 条`）；只处理有效点赞：作品和赛事 `like_count` 各减 1，追回作者和分享奖励（不够扣记欠款），点赞者奖励不追回 | `{"invalidated": n, "clawed_back": n}`（`clawed_back` 是追回的流水笔数） |
| POST | `/admin/likes/restore` | admin | `{"like_ids": [n], "reason": "必填"}`，单次最多 1000 条；只处理已作废的点赞：计数加回，按当前规则和作品剩余上限重新发作者和分享奖励（冻结账号不发），之前的追回和欠款不撤销；`invalid_reason` 记为 `已恢复：{reason}` | `{"restored": n}` |
| GET | `/admin/risk/submissions` | admin | `?page=` | 分页 `Submission + {"likes_last_hour"}`（`risk_flag = true` 的作品） |
| POST | `/admin/risk/submissions/{id}/clear` | admin | – | 清除 `risk_flag`，返回 `Submission` |
| GET | `/admin/invitations` | admin | `?inviter_id=&status=pending\|rewarded\|invalid&page=` | 分页 `{"inviter": {"id", "nickname"}, "invitee": {"id", "nickname"}, "status", "first_submission_id", "created_at", "rewarded_at"}` |
| POST | `/admin/invitations/{invitee_id}/invalidate` | admin | `{"reason": "必填"}`；作废邀请并追回已发的邀请奖励；没有邀请记录 404 `邀请记录不存在` | 同上一行的单条 |

## 配置（后端环境变量，`server/.env`）

`DATABASE_URL`（默认 `postgresql+psycopg://localhost/linghuali`）、`JWT_SECRET`、`WECHAT_APPID`、`WECHAT_SECRET`、`WECHAT_MOCK_LOGIN`（默认 true）、`ASSET_BASE_URL`（默认 `http://127.0.0.1:8001/static/assets/`）、`UPLOAD_BASE_URL`（默认 `http://127.0.0.1:8001/static/uploads/`）、`ADMIN_TOKEN_EXPIRE_HOURS`（默认 12）、`CORS_ORIGINS`。

现金支付（详见 `server/README.md`）：`WECHAT_PAY_MODE`（`off` / `mock` / `live`，默认 `off`）、`WECHAT_PAY_MCHID`、`WECHAT_PAY_APIV3_KEY`、`WECHAT_PAY_CERT_SERIAL`、`WECHAT_PAY_PRIVATE_KEY_PATH`、`WECHAT_PAY_PUBLIC_KEY_ID`、`WECHAT_PAY_PUBLIC_KEY_PATH`、`WECHAT_PAY_NOTIFY_BASE`（`live` 时全部必填，缺任何一项或密钥文件读不到，后端启动即报错；`off` 下填齐则继续处理已有订单，密钥坏了只记 ERROR 日志，不影响启动）、`ORDER_PAY_TIMEOUT_MINUTES`（默认 15）。

## 小程序配置

`miniprogram/config.js`：`API_BASE`（默认 `http://127.0.0.1:8001/api/v1`）。开发者工具需勾选「不校验合法域名」（`project.config.json` 已设 `urlCheck: false`）。
