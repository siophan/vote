# 现金商品 + 小红花抵扣（Cash Mall）设计

## 目的

让小红花「更值钱」，从而提高用户参加赛事、投稿的积极性。做法：商城上架用人民币标价、走微信支付的实物商品，下单时可以用小红花按全站统一汇率抵扣一部分现金。用户能清楚地算出「参加一次活动挣的花值多少钱」。

现状：商城只有小红花兑换（`Product.price` 单位为朵），下单在一个事务里扣花、扣库存，实物订单直接 `pending_shipment`；没有待付款状态、没有支付配置、后台没有商品管理（商品来自 seed）。

## 目标 / 非目标 / 反目标

- **目标**
  - 现金商品：明码标价（元），可设置「最多抵扣 X 元」。
  - 全站统一抵扣汇率（默认 100 朵 = 1 元），运营后台可改，下单时快照。
  - 微信支付 JSAPI 下单、回调、查单、关单、退款完整闭环；15 分钟未付自动关单并退花、回库存。
  - 发货前用户可取消（现金 + 小红花全额原路退回）；发货后运营可在后台「全额退款」。
  - 后台：商品管理（新增 / 编辑 / 上下架 / 库存 / 现金价 / 抵扣上限）、抵扣汇率设置、订单支付与退款信息、退款操作。
  - 小程序：现金商品展示、结算页（地址 + 抵扣开关 + 金额明细）、调起支付、订单页待付款 / 继续支付 / 退款状态。
  - 支付开关 `WECHAT_PAY_MODE = off | mock | live`：无商户号时用 mock 把全流程开发、测试完；生产在资质到位前保持 off。
- **非目标（本期不做）**
  - 部分退款、退货物流、售后工单。
  - 购物车、一单多件（现金商品数量固定为 1）、优惠券、运费（统一包邮）。
  - 发票、分账、对账单自动核对（本期只保证 `payments` 流水可查）。
  - 公益专区收现金（公开募捐需慈善组织资质）；用现金购买小红花（会使小红花变成预付凭证，且 iOS 涉及虚拟支付限制）。
- **反目标（即使功能能跑也算失败）**
  - 以小程序 `requestPayment` 的成功回调作为已支付依据。
  - 金额在前端计算并被后端采信。
  - 小红花凭空多出或丢失：任何扣减 / 退回都必须走 `apply_delta` 记账本，且与订单一一对应、不重复。
  - 重复回调导致重复发货状态迁移或重复退款。

## 约束

- **资质（上线前置条件，不阻塞开发）**：小程序须为企业 / 个体工商户主体；申请微信支付商户号并与 appid 绑定；补充实物销售相关服务类目（食品类商品需《食品经营许可证》）；有实物交易的小程序须通过「发货信息管理」接口上报发货，否则影响资金结算。
- 回调地址必须是公网 HTTPS：`https://linghuali.hemogundam.com/api/v1/pay/wechat/notify`（以及退款回调）。
- 金额一律以「分」为单位的整数存储与计算。
- 测试跑在 SQLite（`FOR UPDATE` 无效），并发正确性靠 PostgreSQL 行锁 + 状态检查保证，测试覆盖状态机与幂等。
- 迁移链：本功能迁移为 `0007_cash_mall`，`down_revision` 指向积分机制 V1 的 `0006_like_based_flowers`。
- 只有一个生产环境，没有测试环境；小程序真机直连生产。所以生产必须能在「代码已部署、支付未开通」的状态下安全运行。
- 线上 uvicorn 跑 2 个 worker，不能用进程内定时器做关单。

## 与积分机制 V1 的关系

《小红花积分机制 V1》（`docs/superpowers/specs/2026-12-01-flower-points-design.md`）正在另一个会话的 `feat/flower-points` 分支上实施。**本功能在 V1 合入 main 之后开始**（用户确认），基于 V1 之后的代码，必须遵守 V1 的规则：

- 余额变动仍只走 `apply_delta`。V1 让它在任何正向入账后自动抵扣欠款（写一条 `debt_repay`）。所以关单和退款退回的小红花，如果用户有欠款，会先被用来还欠款。测试里的「全额退回」要改为核对整本账是否守恒（余额 = 所有流水 delta 之和、欠款变化与 `debt_repay` 一致），而不是检查余额是否回到原值。
- **有欠款的用户**可以买现金商品，但只能全额付现金。有欠款时余额必然为 0，抵扣不了，quote 返回 `deduct_cash = 0`。V1 的「有欠款不能下单」只适用于纯小红花兑换（我的决定，用户未反对）。
- **被冻结的用户**可以照常用花抵扣，这和 V1 规定的「冻结期间已有余额照常可以兑换」一致。
- `REASON_TEXT`、`/admin/stats`、后台导航都在 V1 的版本上追加，不要覆盖 V1 新增的项目。
- 默认汇率仍是 100 朵 = 1 元，只作为初始值。V1 停发了注册、报名、审核奖励，改为点赞、打卡等方式获得，赚花速度会变；正式汇率由运营在上线前按 V1 的实际发放数据在后台设定。

## 方案

### 抵扣规则（已选：A）

- **A. 全站统一汇率 + 每个商品单独设抵扣上限** —— 选中。小红花在用户心里有稳定的价值（「100 朵 = 1 元」），最契合「让花更值钱」；运营可按商品控制让利成本。
- B. 每个商品固定组合价（如 ¥19.9 + 2000 朵）—— 同样的花在不同商品上价值不同，用户感知不到「花值多少」；花不够的人无法部分抵扣。
- C. 统一汇率 + 全站统一比例上限（如最多抵 50%）—— 无法按商品控制成本。

### 技术实现（我的判断，用户已授权）

- **支付客户端：自写精简微信支付 v3 客户端（`httpx` + `cryptography`）** —— 选中。只需下单 / 查单 / 关单 / 退款 / 回调验签解密几个接口，约 200 行；模拟模式能与现有 `WECHAT_MOCK_LOGIN` 风格统一。
  - 未选 `wechatpayv3` SDK：多一个依赖，mock 不好统一。
  - 未选第三方聚合支付：多一层费率与合同。
- **数据：扩展 `orders` + 新增 `payments` 流水表** —— 选中。一套订单状态机，「我的订单」和后台无需合并两张表。未选「另建现金订单表」。
- **超时关单：systemd timer 每分钟跑 CLI + 读订单时顺带检查** —— 选中。2 个 worker 下不能用进程内调度。

## 设计

### 1. 数据模型（迁移 `0007_cash_mall`）

**新表 `app_settings`**（键值配置）
- `key` str 主键，`value` JSON，`updated_at`。
- 本期只有 `flower_rate`：每 1 元需要多少朵，正整数，默认 100，取值 1–10000。读取不到时用默认值。

**`products` 加字段**
- `cash_price` int，分，默认 0。`> 0` 即为「现金商品」。
- `max_deduct_cash` int，分，默认 0，0 表示不可抵扣。
- 约束：
  - `cash_price >= 0`、`max_deduct_cash >= 0`；
  - `cash_price = 0 OR max_deduct_cash < cash_price`（抵扣后至少付 0.01 元）；
  - 现金商品的 `price`（朵）必须为 0，`kind` 必须为 `goods`（在 service 层校验，后台表单同样限制）。

**`orders` 加字段**
- `cash_total` int 分（商品现金原价 × 数量，纯花订单为 0）
- `deduct_cash` int 分、`deduct_flowers` int 朵（未抵扣为 0）
- `pay_amount` int 分（`cash_total - deduct_cash`）
- `flower_rate` int（下单时汇率快照，纯花订单为 null）
- `out_trade_no` str(32) 唯一，可空（纯花订单为空）
- `transaction_id` str(64) 可空、`prepay_id` str(64) 可空、`prepay_at` 时间可空
- `paid_at`、`expire_at`、`closed_at`、`refunded_at` 时间，可空
- `shipping_reported` bool 默认 false（发货信息是否已上报微信）
- 现有 `total_price` 语义保持「本单消耗的小红花」：纯花订单 = 价格 × 数量；现金订单 = `deduct_flowers`。账本、旧界面无需改语义。

**新表 `payments`**（支付 / 退款流水，每次请求一行）
- `id`、`order_id` FK、`kind`（`pay` / `refund`）
- `out_no` 唯一（`out_trade_no` 或 `out_refund_no`）
- `amount` 分、`status`（`pending` / `success` / `closed` / `failed` / `abnormal`）
- `wx_id`（`transaction_id` 或 `refund_id`）、`notify_raw` JSON（解密后的回调资源，用于排查）
- `created_at`、`updated_at`

**订单状态**（`ORDER_STATUS_TEXT` 增加）
- `pending_payment` 待付款、`closed` 已关闭、`refunding` 退款中、`refunded` 已退款。
- 纯花订单状态机不变：`pending_shipment → shipped`，取消 → `cancelled`；公益 → `completed`。
- 现金订单：

```
pending_payment ──支付成功──▶ pending_shipment ──发货──▶ shipped
   │ 超时 / 用户取消                │ 用户取消              │ 运营退款
   ▼                                ▼                       ▼
 closed                          refunding ──退款成功──▶ refunded
（退花、回库存）              （发货前：退花、回库存；发货后：只退花）
```

**账本 reason**：新增 `cash_deduct`（现金抵扣，负数）；关单 / 退款退回小红花沿用 `refund`。`ref_type="order"`。

### 2. 抵扣计算（后端唯一实现）

`quote(product, user, use_flowers, rate)`：

- `cash_total = product.cash_price`（数量固定 1）
- 不抵扣或 `max_deduct_cash = 0`：`deduct_cash = deduct_flowers = 0`
- 否则：
  - `affordable = user.flower_balance * 100 // rate`（余额最多能抵多少分）
  - `deduct_cash = min(product.max_deduct_cash, affordable)`
  - `deduct_flowers = ceil(deduct_cash * rate / 100)`（必然 ≤ 余额）
- `pay_amount = cash_total - deduct_cash`（由约束保证 ≥ 1 分）

示例：汇率 100、商品 ¥39.90、上限 ¥15、余额 2300 朵 → 抵 ¥15.00、用 1500 朵、实付 ¥24.90。

### 3. 后端接口

用户端（`routers/shop.py` 扩展，新增 `routers/pay.py`）：

- `GET /products`：`ProductOut` 增加 `cash_price`、`max_deduct_cash`。
- `GET /shop/config` → `{flower_rate}`（匿名，用于商城卡片显示「可抵 ¥X」）。
- `POST /orders/quote`（需登录）`{product_id, use_flowers}` → `{cash_total, deduct_cash, deduct_flowers, pay_amount, flower_balance, flower_rate}`。结算页金额只以此为准。
- `POST /orders`：`OrderIn` 增加 `use_flowers: bool = true`。
  - 纯花商品：行为不变。
  - 现金商品：必须有地址，`quantity` 必须为 1；锁用户 → 锁商品 → 扣库存 → 按 quote 扣花（`cash_deduct`）→ 建订单 `pending_payment`，`expire_at = now + 15min`，生成 `out_trade_no`。不在这一步调微信。
- `POST /orders/{id}/pay`（需登录、本人、`pending_payment` 且未过期）→ `PayParams{timeStamp, nonceStr, package, signType, paySign, mock}`。
  - 有未超过 2 小时的 `prepay_id` 就复用，否则调 JSAPI 下单（`amount.total = pay_amount`，`time_expire = expire_at`，`payer.openid`），记一条 `payments(kind=pay)`。
  - 首次支付与「继续支付」共用此接口。
- `POST /orders/{id}/sync`（需登录、本人）：对 `pending_payment` 订单主动查单，已支付则走「标记已支付」逻辑；返回最新 `OrderOut`。小程序支付返回后调用。
- `POST /orders/{id}/cancel` 扩展：
  - `pending_payment`：先查单（已付则转为已支付后按下一条处理），未付则调关单 → `closed`，退花、回库存。
  - 现金订单 `pending_shipment`：发起退款 → `refunding`，立即退花、回库存。
  - 纯花订单：行为不变。
- `POST /pay/wechat/notify`、`POST /pay/wechat/refund-notify`（无登录，必须验签）。
- `POST /pay/mock/{order_id}/succeed`：仅 `WECHAT_PAY_MODE=mock` 时注册，模拟支付成功回调。
- `OrderOut` 增加 `cash_total`、`deduct_cash`、`deduct_flowers`、`pay_amount`、`expire_at`、`paid_at`。

运营端（`routers/admin.py`）：

- `GET /admin/products?q=&page=`、`POST /admin/products`、`PATCH /admin/products/{id}`。字段：名称、副标题、分类、图片、`kind`、花价或现金价、抵扣上限、库存、精选、上下架、排序。按上文约束校验。不提供删除，用下架代替，因为订单外键引用商品。
- `GET /admin/settings`、`PUT /admin/settings` `{flower_rate}`。
- `GET /admin/orders` 的状态筛选增加新状态，返回支付字段（`out_trade_no`、`transaction_id`、`pay_amount`、`deduct_*`），以及该单的 `payments` 列表。
- `POST /admin/orders/{id}/refund`：仅限现金订单且状态为 `pending_shipment` / `shipped` / `completed`。全额退现金和小红花；发货前回库存，发货后不回。
- `POST /admin/orders/{id}/refund/retry`：仅 `refunding` 且退款流水为 `failed` / `abnormal` 的订单。用**同一个** `out_refund_no` 重新调用退款接口（微信按此号幂等）。
- `POST /admin/orders/{id}/refund/mark-offline` `{note}`：运营已在商户平台或线下退完款后，把订单标记为 `refunded`，流水记 `success` 并把 note 写进 `notify_raw`。不再动花和库存（发起退款时已退）。
- `GET /admin/stats` 增加 `refund_abnormal`：处于 `refunding` 且退款流水为 `failed` / `abnormal` 的订单数。

### 4. 支付核心逻辑（`services/payments.py` + `app/wechat_pay.py`）

**`wechat_pay.py`（纯客户端，无数据库）**
- 请求签名：`WECHATPAY2-SHA256-RSA2048`，用商户私钥和证书序列号。
- 小程序调起参数签名：`appId\ntimeStamp\nnonceStr\npackage\n`，RSA-SHA256。
- 接口：
  - JSAPI 下单：`POST /v3/pay/transactions/jsapi`
  - 查单：`GET /v3/pay/transactions/out-trade-no/{no}?mchid=`
  - 关单：`POST /v3/pay/transactions/out-trade-no/{no}/close`
  - 退款：`POST /v3/refund/domestic/refunds`，带 `notify_url`
- 回调验签：用「微信支付公钥」模式（`Wechatpay-Serial` 必须等于配置的公钥 ID），验签串为 `timestamp\nnonce\nbody\n`，时间戳偏差不超过 5 分钟；`resource` 用 APIv3 密钥做 AEAD_AES_256_GCM 解密。
- `WECHAT_PAY_MODE=mock` 时换成 mock 实现：下单返回假 `prepay_id`；「是否已支付」存在 `payments` 行上（不放内存，2 个 worker 与 jobs 进程共享）；查单读该行；关单和退款直接成功，退款成功由 mock 同步触发。

**`mark_paid(order, transaction_id, amount)`**：锁订单后按状态处理，全部幂等。
- 校验：`amount == order.pay_amount`，回调里的 mchid、appid 与配置一致。不一致时记 `abnormal`、打错误日志，不改订单。
- `pending_payment` → `pending_shipment`，写 `paid_at`、`transaction_id`，对应 pay 流水改 `success`。
- 已是 `pending_shipment` 及以后的状态：直接返回成功。
- `closed` / `cancelled`（支付晚于关单到达）：流水记 `success`，立即发起全额退款，订单改 `refunding`。此时花已在关单时退过，不再重复退。

**`close_expired()`**：选出 `pending_payment` 且 `expire_at < now` 的订单，逐单处理：
1. 锁订单；
2. 查单，已支付则转 `mark_paid`；
3. 未支付则关单 → `closed`，退花、回库存。

单个订单失败只记日志，不影响其他订单。

**退款**：生成 `out_refund_no`，金额为 `pay_amount`（全额）。订单改 `refunding`，花和库存立即退回（先在本地事务里提交状态和退花，再调微信）。
- 退款接口同步报错（如商户可用余额不足、网络失败）→ 流水记 `failed`，订单保持 `refunding`，计入「退款异常」。
- 退款回调 `SUCCESS` → `refunded`，写 `refunded_at`。
- 回调 `ABNORMAL` / `CLOSED` → 流水记 `abnormal`，订单保持 `refunding`，计入「退款异常」。
- 「退款异常」的出口只有两个后台操作：「重试退款」和「标记已线下退款」（见第 3 节）。不做自动重试（我的决定：退款失败多半是余额或账户问题，自动重试只会反复失败）。

**回调响应**：处理成功或幂等命中时返回 200。验签失败、解密失败或系统错误返回 4xx/5xx 和 `{"code":"FAIL"}`，让微信重试。

**锁顺序**：沿用现有约定——用户 → 商品；订单相关流程先锁订单，再锁用户。

### 5. 定时任务

- 新增 `app/jobs.py`，CLI 为 `python -m app.jobs close-expired`。
- `deploy/` 下新增 `vote-jobs.service` 和 `vote-jobs.timer`，每分钟执行一次。
- `GET /me/orders` 时顺带对本人已过期的待付款订单执行 `close_expired`，作为兜底；失败不影响返回订单列表。

### 6. 发货信息上报（第二期，真实收款上线的前置条件）

- 后台发货时，如果是现金订单且为 `live` 模式，调用小程序「发货信息录入」接口 `upload_shipping_info`。需要 access_token，用 `stable_token` 接口、appid 加 secret 获取，并在进程内缓存。
- 上报成功后 `shipping_reported = true`。失败不阻塞发货，后台订单上显示「未上报」，并提供「重新上报」按钮。

### 7. 配置（`config.py`）

**支付开关 `WECHAT_PAY_MODE`**（我的决定，替代原来的布尔 mock 开关）：

| 取值 | 行为 |
|---|---|
| `off`（默认） | 现金商品不出现在 `/products`；`/orders/quote`、现金商品下单、`/pay` 返回 400「现金支付暂未开通」；后台仍可新建、编辑现金商品，方便提前备货；回调和 mock 路由都不注册 |
| `mock` | 只用于本地和测试；注册 mock 成功接口。`.env.example` 和 `deploy/` 里写明生产禁止使用 |
| `live` | 真实微信支付；下列商户配置缺任何一项时启动报错退出 |

这样第一期代码可以合进 main、部署到生产，生产保持 `off`，不会出现「点确认就算付了款」的风险。

```
WECHAT_PAY_MODE=off
WECHAT_PAY_MCHID=
WECHAT_PAY_APIV3_KEY=
WECHAT_PAY_CERT_SERIAL=          # 商户 API 证书序列号
WECHAT_PAY_PRIVATE_KEY_PATH=     # apiclient_key.pem，不进仓库，chmod 600，属主 vote
WECHAT_PAY_PUBLIC_KEY_ID=        # 微信支付公钥 ID
WECHAT_PAY_PUBLIC_KEY_PATH=
WECHAT_PAY_NOTIFY_BASE=https://linghuali.hemogundam.com/api/v1/pay/wechat
ORDER_PAY_TIMEOUT_MINUTES=15
```

`live` 模式启动时，如果上述字段缺失，直接报错退出，不允许带着残缺配置运行。

### 8. 小程序

**商城卡片**
- 现金商品显示「¥39.90」，抵扣上限大于 0 时加一行小字「小红花最多抵 ¥15」，按钮为「购买」。
- 纯花商品保持原样。

**新增结算页 `pages/checkout/checkout`**（现金商品专用，大字号适老化）

```
┌───────────────────────────────┐
│ [图] 艾草暖腰带          ¥39.90 │
├───────────────────────────────┤
│ 收货地址  张阿姨 138****  >     │
├───────────────────────────────┤
│ 用小红花抵扣          [开 ●]    │
│ 用 1500 朵抵 ¥15.00（有 2300 朵）│
├───────────────────────────────┤
│ 商品金额              ¥39.90    │
│ 小红花抵扣           -¥15.00    │
│ 实付                  ¥24.90    │
├───────────────────────────────┤
│        [ 提交并支付 ¥24.90 ]    │
└───────────────────────────────┘
```

- 进入页面和切换抵扣开关时都调用 `/orders/quote`。
- 提交流程：`POST /orders` → `POST /orders/{id}/pay` → `wx.requestPayment` → `POST /orders/{id}/sync` → 跳转订单页。
- mock 模式下 `pay` 返回 `mock=true`，用确认框代替 `requestPayment`，点确认后调用 mock 成功接口。
- 支付未开通（`off`）时商城里看不到现金商品；结算页收到「现金支付暂未开通」时提示并返回。
- 用户取消支付：提示「订单已保留 15 分钟，可在我的订单里继续支付」。

**订单页**
- 待付款订单显示剩余分钟数、「去支付」「取消订单」两个按钮。
- 新增状态色：退款中、已退款、已关闭。
- 金额行显示「实付 ¥24.90 · 抵扣 1500 朵」。
- 取消确认文案按类型区分：
  - 待付款：「取消后小红花退回」
  - 已付款：「取消后款项原路退回微信，小红花退回」

### 9. 测试（mock 支付，SQLite）

- **抵扣计算**：不抵扣、余额不足上限、余额充足、上限为 0、汇率不整除（向上取整，且不超过余额）。
- **下单校验**：缺地址、数量不为 1、库存不足、商品下架、现金商品拒绝 `price>0` 的配置。
- **支付**：mock 成功后状态迁移；重复回调幂等；金额不一致时不改单；验签失败返回 FAIL（用测试密钥对构造真实签名）。
- **关单**：超时关单后退花、回库存；关单前查到已支付则转为已支付；支付晚于关单到达时自动退款、不重复退花。
- **取消与退款**：待付款取消；已付款取消发起退款并回库存；发货后后台退款不回库存；退款同步失败、回调成功、回调异常；重试退款复用同一 `out_refund_no`；标记已线下退款后不再退花。
- **支付开关**：`off` 时现金商品不可见、不可下单；`live` 缺配置启动失败。
- **后台**：商品增改校验、汇率修改后新订单使用新汇率、旧订单保留快照。
- **回归**：账本守恒——任意流程结束后，用户余额 = 账本 delta 之和。

### 10. 分期

本次实施计划**只覆盖第一期**。

1. **第一期（不依赖资质，可合进 main，生产保持 `off`）**：迁移、抵扣计算、完整订单状态机（含退款、退款异常的后台出口）、支付开关与 mock 实现、关单 CLI 与 timer、后台商品管理与汇率设置、小程序结算页和订单页、全部测试。微信支付 v3 客户端的签名和验签可以先写好，用测试密钥对做单元测试。
2. **第二期（资质到位后）**：`live` 模式联调真实下单、回调、退款；发货信息上报；部署证书；先用 0.01 元测试商品在线上走通，再切真实商品。发货上报完成前不切 `live`。

## 留给实现者

- 后台和小程序的样式细节、分页大小。
- `out_trade_no` 和 `out_refund_no` 的具体格式（建议 `LHL` + 日期 + 订单 id + 随机后缀，不超过 32 位）。
- 日志格式。
- 「微信支付公钥」和「平台证书」两种模式只实现公钥模式；新开通的商户号默认就是公钥模式。
