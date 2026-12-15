# 小红花积分机制 V1（点赞制）设计

来源：`docs/龄花里银龄风采短视频平台「小红花」积分机制模型.docx`（V1.0，2026-11-29，下称「模型文档」）。本设计落地其中的获取规则、风控、评奖口径和参数配置；商城仍只做小红花全额兑换。

## 目的

现在的小红花是「选票」：用户花自己的余额给作品送花，来源只有注册 +100、报名 +10、审核通过 +50。模型文档改成「行为奖励」：鼓励创作（投稿、连续打卡）、拉新（邀请好友投稿）、互动和传播（点赞、分享）、日活（每日登录），而且点赞免费，点赞的人和作者都得花。小红花平时用于展示和商城兑换，赛道排名改看作品的有效点赞数。

## 目标 / 非目标 / 反目标

- 目标
  - 用免费点赞整体替换送花；送花接口和送花逻辑下线。
  - 实现模型文档里六类获取规则：投稿、连续创作打卡、邀新、点赞（作者和点赞者都有奖励）、分享加成、每日登录，以及各自的上限。
  - 规则参数存数据库、运营后台可改，每次修改留一个版本，流水能追溯到当时生效的参数版本。
  - 风控：无效点赞判定、批量作废并追回奖励、冻结账号、异常点赞自动标记待人工复核。
  - 排名：每个赛事（赛道）单独排，按作品有效点赞数，不设上限；冻结账号的作品不进榜。
- 非目标
  - 现金加小红花混合支付、微信支付（单独排期）。
  - 设备指纹、IP 画像等更重的反作弊；「最佳伯乐奖」「连续创作之星」榜单；奖项发放流程。
  - 取消点赞。
- 反目标
  - 任何绕过 `award()` / `apply_delta()` 直接改余额的路径（包括后台）。
  - 同一笔奖励因为重试或并发被发两次。
  - 排名受登录、打卡、邀新这类和作品无关的分数影响。

## 实现方式（已选：方案一）

- **方案一：每类行为单独建表 + 规则参数存数据库，后台可改 + 统一发放入口**（选中）。点赞、打卡、邀请、创作日各有原始记录，风控和申诉能查到每一次行为；参数可以由运营调整，满足模型文档第七章的要求。
- 方案二：结构和方案一相同，但参数写在 `rules.py` 常量里。表和页面少一些，但改一个数字就要发版，不满足「后台可调」。
- 方案三：不建行为表，统计全靠聚合流水账。没法用数据库唯一约束保证「一人一作品只赞一次」，风控复核时也看不到原始行为。

## 已和产品方确认的口径

- 送花整体换成点赞（用户确认）。
- 赛道排名按作品**有效点赞数**，不封顶；单条作品 100 朵的上限只限制发多少花，不影响排名（用户确认）。
- 赛道 = **赛事**（`events`，共 110 个）：每个赛事一个榜，点赞截止时间放在赛事上，到点就定榜（用户确认）。
- 账号冻结后，其作品移出排名，别人也不能再点赞；解冻后恢复。相当于模型文档里的「取消参赛资格」（用户确认）。
- 切换后作品点赞数从 0 开始，老的送花数不折算（用户确认）。
- 以下是我提出、用户没有反对的默认方案：
  - 点赞者奖励不用 0.5 朵：每 2 次有效点赞 +1 朵，每天最多 5 朵，总量和模型文档一致，余额保持整数。
  - 作者转发自己的作品带来的点赞，不发分享奖励。
  - 连续打卡满 7 天后从第 1 天重新开始；每满一轮 +20。
  - 追回时余额不够，先扣到 0，差额记成欠款，以后新得的花先抵欠款。
  - 注册 +100、报名 +10、审核通过 +50 这三项停发；老用户的余额和流水保留。

## 设计

### 1. 时间口径

「每天」一律指北京时间自然日（沿用 `rules.today_start_utc` / `CHINA_TZ`）。下文的 `day` 都是 `date` 类型的北京日期。

### 2. 规则参数（`flower_rule_versions`）

每次保存规则都追加一行版本记录（只增不改），`id` 最大的那行就是当前生效的规则。

| 列 | 类型 | 说明 |
| --- | --- | --- |
| id | int PK | 版本号 |
| rules | JSON | 参数，结构见下 |
| note | varchar(200) | 修改说明，必填 |
| created_by | int FK admin_accounts null | 种子版本为 null |
| created_at | timestamptz | |

`rules` 的结构用 Pydantic `FlowerRules` 校验（所有数值 ≥ 0，单项金额 ≤ 1000；`work_cap` ≤ 1000，和 `interaction_flowers` 的 CHECK 约束一致；`daily_limit`、`liker_every` ≥ 1）。默认值：

```jsonc
{
  "upload":  { "amount": 10, "daily_limit": 3 },
  "streak":  { "day_bonus": { "2": 3, "3": 5, "4": 5, "5": 5, "6": 8, "7": 8 },
               "cycle_days": 7, "cycle_bonus": 20 },
  "invite":  { "inviter": 20, "invitee_first": 10 },
  "like":    { "owner": 1, "liker_every": 2, "liker_amount": 1, "liker_daily_cap": 5, "work_cap": 100 },
  "share":   { "amount": 1 },
  "checkin": { "amount": 2 },
  "risk":    { "burst_window_minutes": 10, "burst_likes": 50 }
}
```

- 某项奖励设为 0，相当于关掉这项（例如：微信认定「分享奖励」属于诱导分享时，把 `share.amount` 改成 0）。
- 服务端每个请求读一次当前版本（数据量很小，不做缓存）；发放奖励时把版本号写进流水的 `rule_version_id`。
- 迁移时写入上面的默认值作为第 1 版。

### 3. 数据模型变更

#### 3.1 `users`（加列）

| 列 | 类型 | 说明 |
| --- | --- | --- |
| flower_debt | int not null default 0, CHECK ≥ 0 | 追回时没扣够的欠款 |
| frozen | bool not null default false | 冻结：不发任何奖励，不能点赞和投稿 |
| frozen_reason | varchar(200) null | |

#### 3.2 `submissions`（加列和改列）

| 列 | 类型 | 说明 |
| --- | --- | --- |
| upload_day | date not null | 投稿当天的北京日期；迁移时用 `created_at` 回填 |
| like_count | int not null default 0 | 有效点赞数，**排名用**，不封顶 |
| interaction_flowers | int not null default 0, CHECK ≤ 1000 | 本作品已发出的点赞加分享奖励合计，受 `like.work_cap` 限制 |
| upload_rewarded | bool not null default false | 投稿奖励是否已发（替代 `approval_bonus_granted`） |
| risk_flag | bool not null default false | 异常点赞自动标记，等人工复核 |
| last_like_at | timestamptz null | 异常检测用 |

- 原来的 `flower_count`（送花累计）保留但不再写入；`approval_bonus_granted` 同样保留不用。新的 `like_count` 从 0 开始（用户确认，不折算老送花数）。
- 加索引：`(event_id, status, like_count desc)`、`(user_id, upload_day)`。

#### 3.3 `events`（改列）

| 列 | 类型 | 说明 |
| --- | --- | --- |
| flower_count → **like_count** | int | 改列名，保留原值（种子数据和后台设置的展示数）；以后每次有效点赞 +1，作废时 −1 |
| voting_ends_at | timestamptz null | 这个时间之后不能点赞；null 表示一直开放 |

`EventPatch` 里的 `flower_count` 改名为 `like_count`，新增 `voting_ends_at`。

#### 3.4 `likes`（新表）

| 列 | 类型 | 说明 |
| --- | --- | --- |
| id | int PK | |
| user_id | FK users | 点赞人 |
| submission_id | FK submissions | |
| author_id | FK users | 冗余，方便统计 |
| event_id | FK events | 冗余 |
| sharer_id | FK users null | 通过谁的分享链接来的（已排除作者本人和点赞人自己） |
| day | date | 点赞当天的北京日期 |
| status | varchar(16) | `valid` / `invalid` |
| invalid_reason | varchar(200) null | |
| created_at / invalidated_at | timestamptz | |

- 加一列 `generation int not null default 1`：每恢复一次 +1，用来区分奖励去重键（见 §5「恢复点赞」）。
- `UNIQUE(user_id, submission_id)`：同一人对同一作品只能有一条记录；作废后用户自己不能重新点，只能由运营恢复。
- 索引：`(submission_id, created_at)`（异常检测）、`(user_id, day)`（点赞者每日计数）、`(sharer_id)`。

#### 3.5 `daily_checkins`（新表，每日登录）

`(user_id, day)` 联合主键，加 `created_at`。插入成功（当天第一次）就发 `checkin.amount`。

#### 3.6 `creation_days`（新表，连续创作打卡）

| 列 | 类型 | 说明 |
| --- | --- | --- |
| user_id, day | PK | 有审核通过投稿的「投稿日」（按 `upload_day`，不是审核日） |
| submission_id | FK | 让这一天成立的第一条投稿 |
| streak_pos | int | 截至这一天连续了几天（≥ 1） |
| awarded | int not null default 0 | 这一天已发的打卡奖励合计（日奖励加满轮奖励） |

按投稿日而不是审核日算，是为了不让「运营周末没审核」打断用户的连续记录。

#### 3.7 `invitations`（新表）

| 列 | 类型 | 说明 |
| --- | --- | --- |
| invitee_id | PK, FK users | 一个人只能被邀请一次 |
| inviter_id | FK users, index | |
| status | varchar(16) | `pending` 等首投通过 → `rewarded`；`invalid` 表示运营作废 |
| first_submission_id | FK null | |
| created_at / rewarded_at | timestamptz | |

只在**新建用户的那次登录**写入。邀请人不能是自己，也不能是已冻结的账号。

#### 3.8 `flower_ledger`（加列）

| 列 | 类型 | 说明 |
| --- | --- | --- |
| idem_key | varchar(100) null, UNIQUE | 去重键，见 §4 |
| rule_version_id | FK flower_rule_versions null | |

新增的 reason 和展示文字（加进 `REASON_TEXT`，老的 reason 全部保留）：

| reason | 文字 | ref_type / ref_id |
| --- | --- | --- |
| upload_reward | 投稿奖励 | submission |
| streak_bonus | 连续创作奖励 | submission（让这一天成立的那条投稿） |
| invite_reward | 邀请好友奖励 | user（被邀请人） |
| invitee_bonus | 新人首投奖励 | submission |
| like_received | 作品获赞 | like |
| like_given | 点赞奖励 | like（凑满一档的那次点赞） |
| share_reward | 分享奖励 | like |
| checkin | 每日打卡 | user |
| clawback | 奖励追回 | 被追回那条流水的 id（ref_type = `ledger`） |
| debt_repay | 抵扣欠款 | ledger |

`FlowerGift` 表保留，作为历史数据只读。

### 4. 统一发放入口（`services/flowers.py`）

```python
def award(db, user, amount, reason, *, idem_key, ref_type, ref_id, rules_version) -> FlowerLedger | None
def claw_back(db, entry: FlowerLedger, note) -> None
```

- `award`：调用方已经锁住 user 行。冻结用户或 `amount <= 0` 时直接返回 None。先用 `idem_key` 查是否已有记录，有就返回 None；没有就调用 `apply_delta`，成长值增加同样数额。`idem_key` 上的唯一约束作为并发兜底：插入包在 SAVEPOINT（`db.begin_nested()`）里，撞上 `IntegrityError` 只回滚这个 savepoint，当作已经发过，不能让外层的点赞或审核事务整体失效（PostgreSQL 的事务出错后就不能再用了）。
- 欠款抵扣下沉到 `apply_delta`：任何正向入账（奖励、订单取消退回、后台加花）之后，如果 `flower_debt > 0`，紧接着写一条 `debt_repay`，扣 `min(debt, balance)` 并减少 `flower_debt`。这样所有入口的行为一致。
- `claw_back`：追回金额 = 原流水的 delta。先扣 `min(balance, delta)`，写 `clawback` 流水，`idem_key = "claw:{entry.id}"`，所以同一笔不会被追回两次；扣不够的部分加到 `flower_debt`。不回退成长值（我的决定：成长值只是等级展示，回退会让等级来回跳）。
- 去重键规则：

| 奖励 | idem_key |
| --- | --- |
| 投稿 | `upload:{submission_id}:{第 n 次通过}`（n = 该投稿已有 `upload_reward` 流水条数 + 1） |
| 连续打卡 | `streak:{user_id}:{day}:{level}`（level 是这次补发后这一天的 `awarded` 累计金额） |
| 邀请人 / 新人 | `invite:{invitee_id}` / `invitee:{invitee_id}` |
| 作品获赞 / 分享 | `like_owner:{like_id}:{generation}` / `like_share:{like_id}:{generation}` |
| 点赞者 | `liker:{user_id}:{day}:{第 n 档}` |
| 每日打卡 | `checkin:{user_id}:{day}` |

- 锁的顺序：多个用户一律按 id 升序锁（沿用 `lock_users`）；涉及作品时先锁 submission 行，再锁用户。

### 5. 各规则的执行流程

**审核通过**（`review_submission` 的 approve 分支，替代原来的 +50）

1. 投稿奖励：本用户在同一 `upload_day` 已经 `upload_rewarded` 的投稿不到 `upload.daily_limit` 条时，发 `upload.amount`，并把 `upload_rewarded` 设为 true。
2. 连续打卡：插入 `creation_days(user, upload_day)`（已有就跳过，同一天第二条通过的投稿不重复计）。然后从这一天开始，对它和后面连着的每一天重新计算 `streak_pos`。每一天的应得金额 = 日奖励加上满轮奖励，其中轮内天数 `c = (streak_pos-1) % cycle_days + 1`，日奖励 = `day_bonus[c]`，`c == cycle_days` 时再加 `cycle_bonus`。按**整段连续天**对账：这一段所有天的应得金额之和减去它们 `awarded` 之和，正数才补发，补给这次重新编号的天里还没拿够的（先补靠前的），不够再补这段里更早的天，并更新 `awarded`。只补发、不往回扣。按段而不是按天对账，是因为位置会挪：补审较早的投稿、或驳回中间一天再重新通过，会让后面的天位置变大，原来在第 7 位拿了满轮奖励（28）的那天挪到第 8 位后仍保留这 28，新的第 7 位如果再按天补 28，一轮就发了两次满轮奖励；按段算，这段多出来的部分会抵掉新位置的应得，一轮始终只发 54。
3. 邀新：如果投稿人有 `pending` 状态的邀请记录，而这条是他第一条通过的投稿：邀请人得 `invite.inviter`，新人得 `invite.invitee_first`，邀请状态改为 `rewarded`。

**已通过的投稿被改成驳回**（我的决定，按模型文档「驳回不发放、不计入连续打卡，退回修改后重新计入」）：

- 追回这条投稿的投稿奖励，`upload_rewarded` 改回 false，不再占当天名额。
- 如果这一天没有其他已通过的投稿，删除这一天的 `creation_days` 记录，并重算后面连着的几天的 `streak_pos`。已发的打卡奖励不追回（审核改判很少见，追回会让用户看到负数流水，得不偿失）；以后补发时按新的位置算，`awarded` 只增不减。
- 邀新奖励不动，如要追回由运营单独作废邀请。
- 同一条投稿之后再次通过，按正常流程重新发放，去重键里的「第 n 次通过」保证不会和第一次撞车。用户重新投一条新投稿，也按新投稿正常计算。

**点赞** `POST /submissions/{id}/like`

1. 校验：点赞人已登录、没被冻结；作品已通过审核、不是自己的作品、作者没被冻结（返回 400：`该作品暂不能点赞`）；赛事的 `voting_ends_at` 还没到（返回 400：`本赛事已结束点赞`）。
2. 用 insert-ignore 写入 `likes`。如果已经点过，返回 200 并带 `already_liked: true`，不发奖励。
3. 确定 `sharer_id`：请求里带的 `from_user_id` 对应一个存在、没冻结的用户，并且既不是点赞人也不是作者，否则为 null。
4. 锁住 submission 行：`like_count += 1`、`event.like_count += 1`、更新 `last_like_at`。
5. 作者奖励：`interaction_flowers` 还没到 `work_cap`，就发 `like.owner` 给作者，计入 `interaction_flowers`；然后用剩下的额度发 `share.amount` 给分享人。超过上限的部分不发，也不排队补发。
6. 点赞者奖励：统计这个人今天的有效点赞数 n。如果 n 是 `liker_every` 的整数倍，并且 `n / liker_every * liker_amount ≤ liker_daily_cap`，就发 `liker_amount`。
7. 异常检测：如果这条作品最近 `burst_window_minutes` 分钟内的有效点赞数 ≥ `burst_likes`，把 `risk_flag` 设为 true。只做标记，不拦截、不暂缓发放，由运营复核后决定是否作废追回。

**每日登录** `POST /me/checkin`：小程序每次 `onShow` 时调用。插入 `daily_checkins`，成功（当天第一次）就发 `checkin.amount`；重复调用返回 `bonus: 0`。

**邀请绑定**：所有分享出去的路径都带 `from=<分享人 user_id>`。小程序启动时（`onLaunch` / `onShow` 的 query）把它暂存起来，登录时作为 `from_user_id` 传给后端；只有这次登录新建了用户，才写入 `invitations`。点赞的分享归属也用同一个参数。

**作废点赞**（后台）：把记录改成 `invalid`，`submission.like_count` 和 `event.like_count` 各减 1，并追回 `like_owner:{id}` 和 `like_share:{id}` 两笔流水，`interaction_flowers` 相应减少。点赞者那一档奖励不追回（它对应好几次点赞，没法精确拆分；我的决定）；如果要严惩点赞者，冻结账号就行。

**恢复点赞**（后台，申诉成功时用，我的决定：排名直接决定获奖，误判必须能纠正）：只能恢复 `invalid` 状态的点赞。恢复时 `generation += 1`，状态改回 `valid`，`like_count` 各加 1，然后按当时的上限重新发作者奖励和分享奖励（新的去重键）。之前的追回和欠款不撤销，相当于重新发了一次奖励。

**冻结账号**：之后不再发任何奖励，不能点赞和投稿；他的作品不进排名，也不能被别人点赞（用户确认）；已有余额照常可用于兑换（运营可以用 `admin_adjust` 手工扣）。解冻后一切恢复，冻结期间没发的奖励不补发。

**商城**：不变，`create_order` 和 `cancel_order` 照旧走 `apply_delta`。有欠款的用户不能下单（返回 400：`账户有待处理的小红花欠款`）。

### 6. 接口（前缀 `/api/v1`）

#### 用户端

| 方法 | 路径 | 鉴权 | 请求 | 响应 |
| --- | --- | --- | --- | --- |
| POST | `/auth/login` | – | 新增 `from_user_id?: int` | 不变 |
| POST | `/me/checkin` | ✓ | – | `{"bonus": 2\|0, "flower_balance": n}` |
| GET | `/me/flowers/summary` | ✓ | – | 见下 |
| GET | `/me/invitations` | ✓ | `?page=` | 分页 `{invitee: {id, nickname, avatar_url}, status, created_at, rewarded_at}` |
| POST | `/submissions/{id}/like` | ✓ | `{"from_user_id"?: int}` | `{"already_liked": bool, "like_count": n, "liker_bonus": 0\|1, "flower_balance": n}` |
| GET | `/submissions/{id}` | 可选 | – | `Submission` 新增 `like_count`、`liked`（未登录为 false）；去掉 `flower_count` |
| GET | `/events/{id}/submissions` | 可选 | 不变 | **这就是赛道排行榜**：按 `like_count desc, id asc` 排序，排除冻结作者；每条带 `liked` 和 `rank` |
| GET | `/rankings` | – | `?event_id=&category=&city=&limit=` | 新增 `event_id` 过滤；排序和过滤规则同上。不带 `event_id` 时是全站人气榜，只做展示，不作为评奖依据 |
| GET | `/flower-rules` | – | – | 当前生效的 `rules` 和 `version`，规则弹窗里的数字从这里取 |
| GET | `/flowers/ledger` | ✓ | 不变 | 新增 reason 的文字；外层新增 `debt` |
| POST | `/submissions/{id}/flowers` | ✓ | – | 下线：一律返回 400 `送花已升级为点赞，请更新小程序到最新版本` |
| POST | `/events/{id}/enroll` | ✓ | 不变 | `bonus` 恒为 0（报名不再发花，保留字段兼容旧版小程序） |

`/me/flowers/summary`：

```jsonc
{
  "balance": 120, "debt": 0,
  "today": { "checked_in": true, "uploads_rewarded": 1, "upload_limit": 3,
             "liker_flowers": 2, "liker_cap": 5 },
  "streak": { "days": 3, "cycle_day": 3, "next_bonus": 5 },   // days=0 表示已断签；next_bonus 是明天投稿并通过后能拿的日奖励
  "invites": { "pending": 2, "rewarded": 1 }
}
```

`User` 对象新增 `flower_debt` 和 `frozen`。

**旧版小程序兼容**（我的决定）：小程序发版要过审，用户手里的旧版会保留一段时间。所以 `Submission`、排名项和 `Event` 里的 `flower_count` 先保留一个版本，值等于 `like_count`，旧版页面不会显示空白；新版只读 `like_count`。等新版覆盖后再删掉。

#### 运营后台（`/admin`）

| 方法 | 路径 | 请求 | 响应 |
| --- | --- | --- | --- |
| GET | `/admin/flower-rules` | – | `{version, rules, note, created_at, created_by}` |
| PUT | `/admin/flower-rules` | `{rules: FlowerRules, note}` | 新版本 |
| GET | `/admin/flower-rules/versions` | `?page=` | 分页版本列表 |
| GET | `/admin/submissions/{id}/likes` | `?status=&page=` | 分页 `{id, user: {id, nickname}, sharer_id, status, invalid_reason, created_at}` |
| GET | `/admin/risk/submissions` | `?page=` | `risk_flag = true` 的作品（附最近一小时点赞数） |
| POST | `/admin/risk/submissions/{id}/clear` | – | 清除 `risk_flag` |
| POST | `/admin/likes/invalidate` | `{like_ids?: int[], user_id?: int, since?, until?, reason}`，`like_ids` 和 `user_id` 至少给一个，单次最多 1000 条 | `{invalidated: n, clawed_back: n}` |
| POST | `/admin/likes/restore` | `{like_ids: int[], reason}`，单次最多 1000 条 | `{restored: n}` |
| POST | `/admin/users/{id}/freeze` | `{frozen: bool, reason?}` | `AdminUser` |
| POST | `/admin/users/{id}/debt/waive` | `{note}` | 把欠款清零，写一条 delta = 0 的 `admin_adjust` 流水，note 里记下豁免了多少；返回 `AdminUser` |
| GET | `/admin/invitations` | `?inviter_id=&status=&page=` | 分页 |
| POST | `/admin/invitations/{invitee_id}/invalidate` | `{reason}` | 作废邀请；已发的奖励一并追回 |
| GET | `/admin/stats` | – | `flowers_today` 改为今天所有正向流水之和；新增 `likes_today`、`risk_pending` |
| PATCH | `/admin/events/{id}` | `flower_count` 改名 `like_count`，新增 `voting_ends_at` | 不变 |

### 7. 迁移（`0006_like_based_flowers`，`down_revision = "0005"`）

`0005_admin_accounts`（运营账号，目前还没提交）必须先合入，因为 `flower_rule_versions.created_by` 外键指向 `admin_accounts`。

建新表，给现有表加列、改列名（`events.flower_count → like_count`），用 `created_at` 转北京日期回填 `submissions.upload_day`，写入第 1 版规则。老数据（余额、流水、`flower_gifts`）不动。

### 8. 小程序改动（只列接口相关的部分）

- 作品页的「送花」按钮改为「点赞」（已赞时置灰并显示「已点赞」）；分享文案改为「来给我点个赞吧」，`path` 带上 `&from={当前用户 id}`；其他页面的分享路径也一样带上。
- `app.js` 暂存启动参数里的 `from`，`auth.login` 时传给后端。
- 小红花页：用 `/me/flowers/summary` 展示今日进度、连续天数、邀请情况；排名显示「n 赞」，去掉行内送花按钮。
- 赛事详情页的排行榜就是该赛道的评奖榜，显示「n 赞」。
- 规则说明弹窗：用模型文档第八章的文案，数字从 `/flower-rules` 取。
- `onShow` 时调用 `/me/checkin`，有奖励就提示「今日打卡 +2 朵小红花」。

### 9. 测试

`tests/test_flowers.py` 改写成点赞的测试，并新增：投稿奖励每日上限；连续打卡阶梯、满轮奖励，以及先审后一天、再补审前一天的投稿时补发差额；邀新只在新建用户时绑定、首投通过才发；点赞重复和自赞；单作品 100 朵上限（作者奖励优先，再发分享奖励）；点赞者每 2 次 +1、每天 5 朵封顶；同一去重键并发只发一次，且外层事务不受影响；作废点赞的追回和欠款，以及后续任何正向入账（含订单取消退回）先抵欠款；恢复点赞重新发奖；通过→驳回→再通过的投稿奖励和打卡；冻结用户的作品不进榜、不能被点赞；赛事点赞截止；规则版本修改后，新奖励使用新参数。

## 上线前风险

**微信「诱导分享」合规**：分享奖励和邀新奖励建议上线前让法务评估；这两项参数可以随时改成 0 关掉，不影响上线。

## 留给实现者

后台页面的布局和交互；分页大小（默认 20）；`FlowerRules` 各字段的具体上限；小程序的提示文案措辞。
