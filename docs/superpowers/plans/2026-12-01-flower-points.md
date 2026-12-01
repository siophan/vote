# 小红花积分机制 V1（点赞制）Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 用免费点赞替换送花，按模型文档发放六类小红花奖励（投稿、连续打卡、邀新、点赞、分享、每日登录），规则参数可在后台调整，带风控（作废/恢复点赞、冻结、欠款），赛事内按有效点赞数排名。

**Architecture:** 每类行为一张记录表（`likes`、`daily_checkins`、`creation_days`、`invitations`）；所有奖励经 `services/flowers.award()` 发放，流水表 `idem_key` 唯一约束配合 SAVEPOINT 防重；规则参数是 `flower_rule_versions` 里 id 最大的一行（JSON，Pydantic 校验）。余额变动仍只经 `services/ledger.apply_delta()`，它负责自动抵扣欠款。

**Tech Stack:** Python 3.12 · FastAPI · SQLAlchemy 2.0 · Alembic · PostgreSQL（测试 SQLite，可选 `TEST_DATABASE_URL` 跑 PG）· pytest · uv；原生微信小程序；`server/admin/` 原生 JS 后台。

**Spec:** `docs/superpowers/specs/2026-12-01-flower-points-design.md`（每个任务都要对照它读）

**前置条件:** 工作区里未提交的运营账号改动（`0005_admin_accounts.py`、`app/services/admin_accounts.py` 等）由另一个会话负责，必须先提交合入 main，本计划才能开始。每次 commit 只 `git add` 本任务列出的文件。

## Global Constraints

- 「今天」= 北京时间自然日：用 `app.rules.china_day()`（Task 1 新增）和已有的 `today_start_utc()`，不得用服务器本地时区。
- 任何余额变动只能走 `apply_delta()`（底层）或 `award()` / `claw_back()`（奖励层）；路由和后台不得直接改 `users.flower_balance` / `flower_debt`。
- 所有用户可见报错是 `{"detail": "中文"}`，文案逐字使用本计划给出的字符串。
- 同一时刻锁多个用户时，一律按 id 升序（`lock_users`）；需要锁作品时先锁 submission 再锁用户。
- 代码同时在 SQLite（测试）和 PostgreSQL（生产）上跑：唯一冲突用 `insert_ignore` 或 `db.begin_nested()` 包裹，不依赖 PG 专有语法（迁移脚本除外）。
- 默认规则（第 1 版）逐字取自 spec §2 的 JSON。
- 测试命令：`cd server && uv run pytest`；提交信息用英文，以 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` 结尾。

## Review Focus

1. 用户连点两下「点赞」（或网络重试）→ 只有一条点赞、作者只得一次奖励，第二次返回 `already_liked: true` 且不报错。→ Task 6 `test_like_twice_is_idempotent`
2. 分享链接里的 `from` 是自己、作者、不存在的 id 或非数字 → 忽略，不发分享奖励，不 500。→ Task 6 `test_bad_sharer_ignored`
3. 运营在当天中途把每日上限调低（如投稿 `daily_limit` 3→1）→ 当天已达上限的人不再得奖，不报错、不出现负数。→ Task 3 `test_daily_limit_lowered_midday`
4. 用户还在用旧版小程序：点「送花」得到「请更新小程序」提示，排名和作品页仍能显示数字（`flower_count` 别名）。→ Task 6 `test_legacy_flowers_endpoint_and_alias`
5. `voting_ends_at` 在 SQLite 下取回是 naive datetime → 截止判断不能因 naive/aware 比较抛 TypeError。→ Task 6 `test_voting_closed`（用 `presenters.aware()` 归一化）

---

### Task 1: 数据模型、迁移与规则参数

**Files:**
- Modify: `server/app/models.py`（新表 + 加列 + `Event.flower_count` 改名 `like_count`）
- Create: `server/alembic/versions/0006_like_based_flowers.py`
- Create: `server/app/services/flower_rules.py`
- Modify: `server/app/rules.py`（`china_day()`、`REASON_TEXT` 新 reason）
- Modify: `server/app/seed.py`（写入第 1 版规则）
- Modify: `server/app/services/presenters.py`、`server/app/schemas.py`、`server/app/seed_data.py`、`server/app/routers/admin.py`（跟随 `like_count` 改名）
- Test: `server/tests/test_flower_rules.py`；修 `server/tests/test_events.py`、`server/tests/test_admin.py` 里 `flower_count` 的断言

**Interfaces:**
- Produces:
  - 模型：`FlowerRuleVersion(id, rules: dict, note, created_by, created_at)`、`Like(id, user_id, submission_id, author_id, event_id, sharer_id, day: date, status, invalid_reason, generation, created_at, invalidated_at)`、`DailyCheckin(user_id, day, created_at)`、`CreationDay(user_id, day, submission_id, streak_pos, awarded)`、`Invitation(invitee_id, inviter_id, status, first_submission_id, created_at, rewarded_at)`；列名、约束、索引完全按 spec §3。
  - `User.flower_debt: int`、`User.frozen: bool`、`User.frozen_reason: str|None`；`Submission.upload_day: date`、`like_count`、`interaction_flowers`、`upload_rewarded`、`risk_flag`、`last_like_at`；`Event.like_count`（原 `flower_count`）、`Event.voting_ends_at`；`FlowerLedger.idem_key`（unique）、`FlowerLedger.rule_version_id`。
  - `rules.china_day(now: datetime | None = None) -> date`
  - `flower_rules.FlowerRules`（嵌套 `UploadRules / StreakRules / InviteRules / LikeRules / ShareRules / CheckinRules / RiskRules`），`DEFAULT_RULES: FlowerRules`
  - `flower_rules.current_rules(db: Session) -> tuple[int, FlowerRules]`（版本号, 参数）
  - `flower_rules.save_rules(db: Session, rules: FlowerRules, note: str, admin_id: int | None) -> FlowerRuleVersion`（不 commit）
  - `flower_rules.streak_target(pos: int, s: StreakRules) -> int`

- [ ] **Step 1: 写失败测试** `tests/test_flower_rules.py`

```python
def test_seed_has_default_rules(db):
    vid, rules = current_rules(db)
    assert vid == 1
    assert rules == DEFAULT_RULES
    assert rules.upload.amount == 10 and rules.like.work_cap == 100 and rules.checkin.amount == 2

def test_save_rules_creates_new_version(db):
    r = DEFAULT_RULES.model_copy(deep=True); r.checkin.amount = 3
    save_rules(db, r, "调高打卡", admin_id=1); db.commit()
    vid, cur = current_rules(db)
    assert vid == 2 and cur.checkin.amount == 3

@pytest.mark.parametrize("patch", [{"like": {"work_cap": 1001}}, {"upload": {"amount": -1}},
                                   {"upload": {"daily_limit": 0}}, {"like": {"liker_every": 0}}])
def test_rules_validation(patch):
    data = DEFAULT_RULES.model_dump(); data = deep_merge(data, patch)   # deep_merge: 测试内小工具
    with pytest.raises(ValidationError):
        FlowerRules.model_validate(data)

@pytest.mark.parametrize("pos,expected", [(1, 0), (2, 3), (3, 5), (5, 5), (6, 8), (7, 28), (8, 0), (9, 3), (14, 28)])
def test_streak_target(pos, expected):
    assert streak_target(pos, DEFAULT_RULES.streak) == expected

def test_china_day_boundary():
    assert china_day(datetime(2026, 12, 1, 15, 59, tzinfo=UTC)) == date(2026, 12, 1)
    assert china_day(datetime(2026, 12, 1, 16, 0, tzinfo=UTC)) == date(2026, 12, 2)
```

- [ ] **Step 2: 运行确认失败**

Run: `cd server && uv run pytest tests/test_flower_rules.py -v`
Expected: FAIL（ImportError: `current_rules` 等不存在）

- [ ] **Step 3: 实现**
  - 模型和列按 spec §3；`Like` 上 `UniqueConstraint("user_id", "submission_id", name="uq_likes_user_submission")`；`User` 上 `CheckConstraint("flower_debt >= 0")`；`Submission` 上 `CheckConstraint("interaction_flowers <= 1000")`；`DailyCheckin`、`CreationDay` 用 `(user_id, day)` 复合主键；`Invitation.invitee_id` 为主键。
  - `FlowerRules` 字段校验：金额字段 `Field(ge=0, le=1000)`，`work_cap: Field(ge=0, le=1000)`，`daily_limit / liker_every / cycle_days: Field(ge=1)`，`liker_daily_cap / burst_*: Field(ge=0)`；`StreakRules.day_bonus: dict[str, int]`，键是 "1".."cycle_days"。
  - `streak_target`：`c = (pos-1) % cycle_days + 1`，返回 `day_bonus.get(str(c), 0) + (cycle_bonus if c == cycle_days else 0)`。
  - `current_rules` 取 `max(id)` 那行并 `FlowerRules.model_validate`；没有任何版本时抛 `RuntimeError`（seed / 迁移保证至少一行）。
  - `seed()` 在没有规则版本时插入 `DEFAULT_RULES`，`note="初始默认规则"`。
  - `REASON_TEXT` 加入 spec §3.8 表中 10 个 reason 及文字。
  - `Event.flower_count` 改名 `like_count` 并随之改 presenters / `EventPatch`（字段改 `like_count`，新增 `voting_ends_at: datetime | None`）/ seed_data / admin；`EventOut` 增加 `like_count`，并保留 `flower_count`（值 = `like_count`，旧版兼容）。
- [ ] **Step 4: 写迁移 `0006_like_based_flowers.py`**（`revision="0006"`, `down_revision="0005"`）：建 5 张表；加列（新 NOT NULL 列都给 `server_default`）；`op.alter_column("events", "flower_count", new_column_name="like_count")`；`submissions.upload_day` 先可空，`UPDATE submissions SET upload_day = (created_at AT TIME ZONE 'Asia/Shanghai')::date`，再设 NOT NULL；插入第 1 版规则（JSON 取 `DEFAULT_RULES.model_dump()`）；`downgrade` 反向。
- [ ] **Step 5: 验证迁移**

Run: `createdb linghuali_mig_test && cd server && DATABASE_URL=postgresql+psycopg://localhost/linghuali_mig_test uv run alembic upgrade head && DATABASE_URL=postgresql+psycopg://localhost/linghuali_mig_test uv run alembic downgrade 0005 && DATABASE_URL=postgresql+psycopg://localhost/linghuali_mig_test uv run alembic upgrade head; dropdb linghuali_mig_test`
Expected: 三次命令都无报错

- [ ] **Step 6: 全量测试通过**

Run: `cd server && uv run pytest -q`
Expected: 全部 PASS（`test_events.py` / `test_admin.py` 里的 `flower_count` 断言已改成 `like_count`，并保留一条断言 `flower_count == like_count`）

- [ ] **Step 7: Commit**

```bash
git add server/app/models.py server/alembic/versions/0006_like_based_flowers.py server/app/services/flower_rules.py server/app/rules.py server/app/seed.py server/app/seed_data.py server/app/services/presenters.py server/app/schemas.py server/app/routers/admin.py server/tests/test_flower_rules.py server/tests/test_events.py server/tests/test_admin.py
git commit -m "feat(server): schema and rule versions for like-based flowers"
```

---

### Task 2: 发放核心（award / claw_back / 欠款抵扣）

**Files:**
- Modify: `server/app/services/ledger.py`
- Create: `server/app/services/flowers.py`
- Test: `server/tests/test_flower_ledger.py`

**Interfaces:**
- Consumes: Task 1 的模型、`current_rules`。
- Produces:
  - `apply_delta(db, user, delta, reason, *, ref_type=None, ref_id=None, growth=0, idem_key: str | None = None, rule_version_id: int | None = None, note: str | None = None) -> FlowerLedger`。行为变化：`delta > 0` 且 `user.flower_debt > 0` 时，主流水之后再写一条 `debt_repay`（`delta = -min(debt, balance)`，`ref_type="ledger"`，`ref_id=主流水 id`），并减少 `flower_debt`。返回主流水。
  - `award(db, user, amount: int, reason: str, *, idem_key: str, ref_type: str, ref_id: int, rule_version_id: int) -> FlowerLedger | None`：调用方已锁 user。`user.frozen` 或 `amount <= 0` 返回 None；`idem_key` 已存在返回 None；否则在 `db.begin_nested()` 里 `apply_delta(..., growth=amount)`，`IntegrityError` 时返回 None。
  - `claw_back(db, entry: FlowerLedger, note: str) -> int`：调用方已锁 `entry.user_id` 对应用户。`idem_key="claw:{entry.id}"` 已存在则返回 0。扣 `min(balance, entry.delta)` 写 `clawback`（`ref_type="ledger"`, `ref_id=entry.id`），差额加到 `flower_debt`，返回 `entry.delta`。不动成长值。
  - `find_award(db, idem_key: str) -> FlowerLedger | None`

- [ ] **Step 1: 写失败测试**（直接用 `db` fixture 和服务函数）

```python
def test_award_is_idempotent(db):           # 同一 idem_key 两次 → 第二次 None，余额只加一次
def test_award_skips_frozen_and_zero(db):   # frozen 用户、amount=0 → None，无流水
def test_award_conflict_keeps_outer_txn(db):
    # 先插一条同 idem_key 的流水但绕过存在性检查（monkeypatch find_award 返回 None），
    # award 返回 None，且之后同一事务里还能正常 db.add + commit 其他行
def test_claw_back_full_and_debt(db):
    # 余额 5，追回一笔 +8 → 余额 0、flower_debt == 3，流水 clawback delta == -5，返回 8
def test_claw_back_twice_noop(db):          # 第二次返回 0，余额和欠款不变
def test_positive_delta_repays_debt(db):
    # debt=3，apply_delta(+2, "refund") → 余额 0，debt=1，最新两条流水 reason 依次为 refund / debt_repay
def test_growth_not_reduced_by_clawback(db)
```

- [ ] **Step 2: 运行确认失败** — Run: `cd server && uv run pytest tests/test_flower_ledger.py -v`，Expected: FAIL（ImportError）
- [ ] **Step 3: 实现上述 Interfaces**
- [ ] **Step 4: 运行通过** — Run: `cd server && uv run pytest -q`，Expected: 全部 PASS
- [ ] **Step 5: Commit**

```bash
git add server/app/services/ledger.py server/app/services/flowers.py server/tests/test_flower_ledger.py
git commit -m "feat(server): idempotent flower awards, clawback and debt repayment"
```

---

### Task 3: 审核奖励改造（投稿奖励、驳回追回、停发旧奖励）

**Files:**
- Modify: `server/app/services/submissions.py`（`create_submission` 写 `upload_day`；`review_submission` 改发放；冻结用户不能投稿）
- Modify: `server/app/services/users.py`（停发 `signup_bonus`）、`server/app/services/events.py`（停发 `enroll_bonus`，`bonus` 恒 0）
- Modify: `server/app/rules.py`（删 `SIGNUP_BONUS / ENROLL_BONUS / APPROVAL_BONUS / ENROLL_BONUS_DAILY_LIMIT` 常量）
- Modify: `server/tests/conftest.py`（新增 `fund(db_or_client, headers, n)`，经 admin adjust 给用户加花）、`test_auth_me.py`、`test_events.py`、`test_shop.py`、`test_submissions.py`（新用户余额 0）
- Test: `server/tests/test_review_rewards.py`

**Interfaces:**
- Consumes: `award`, `claw_back`, `find_award`, `current_rules`, `china_day`
- Produces: `services/review_rewards.py: on_approved(db, sub: Submission) -> None`、`on_unapproved(db, sub: Submission) -> None`（都不 commit；Task 4、5 往 `on_approved` 里加步骤）

- [ ] **Step 1: 写失败测试**

```python
def test_new_user_starts_at_zero(client)                  # 登录后余额 0，流水为空
def test_enroll_gives_no_bonus(client)                    # bonus == 0，participant_count 仍 +1
def test_approve_awards_upload_reward(client)             # 通过后 +10，流水 reason upload_reward，文字「投稿奖励」
def test_upload_reward_daily_limit(client)                # 同一天 4 条通过 → 前 3 条各 +10，第 4 条 0
def test_upload_limit_by_upload_day_not_review_day(client, monkeypatch)
    # 第 1 天投 3 条，第 2 天审核通过 + 第 2 天新投 1 条再通过 → 4 条都得奖
def test_reject_after_approve_claws_back_and_frees_slot(client)
    # 3 条通过（30 朵），驳回其中 1 条 → 余额 20、该条 upload_rewarded False；同日第 4 条通过 → +10
def test_reapprove_awards_again(client)                   # 通过→驳回→再通过 → 余额回到 10，两条 upload_reward 流水
def test_daily_limit_lowered_midday(client, db)           # 已得 2 条后把 daily_limit 改成 1 → 第 3 条 0，不报错
def test_frozen_user_cannot_submit(client, db)            # 400「账号已被冻结，暂不能投稿」
```

- [ ] **Step 2: 运行确认失败** — Run: `cd server && uv run pytest tests/test_review_rewards.py -v`，Expected: FAIL
- [ ] **Step 3: 实现**
  - `on_approved`：锁作者；同 `user_id`、同 `upload_day`、`upload_rewarded=True` 的条数 < `daily_limit` 时，`award(..., "upload_reward", idem_key=f"upload:{sub.id}:{n}")`，n = 这条投稿已有的 `upload_reward` 流水数 + 1；成功则 `upload_rewarded = True`。
  - `on_unapproved`（只在状态从 approved 变为 rejected 时调用）：找这条投稿最近一笔 `upload_reward`，有则 `claw_back(note="投稿被驳回")`，`upload_rewarded = False`。
  - `review_submission`：删除旧的 `APPROVAL_BONUS` 分支，改调上面两个函数。
- [ ] **Step 4: 运行通过** — Run: `cd server && uv run pytest -q`，Expected: 全部 PASS
- [ ] **Step 5: Commit**

```bash
git add server/app/services/submissions.py server/app/services/review_rewards.py server/app/services/users.py server/app/services/events.py server/app/rules.py server/tests/
git commit -m "feat(server): upload reward on approval, clawback on rejection, retire old bonuses"
```

---

### Task 4: 连续创作打卡

**Files:**
- Create: `server/app/services/streaks.py`
- Modify: `server/app/services/review_rewards.py`（`on_approved` / `on_unapproved` 调用）
- Test: `server/tests/test_streaks.py`

**Interfaces:**
- Consumes: `award`, `streak_target`, `current_rules`
- Produces:
  - `add_creation_day(db, user: User, sub: Submission) -> None`：插入 `(user, sub.upload_day)`（已存在跳过），然后 `recompute_from(db, user, sub.upload_day)`
  - `remove_creation_day_if_empty(db, user: User, day: date) -> None`：当天已无其他 approved 投稿时删除该行，并 `recompute_from(db, user, day + 1)`
  - `recompute_from(db, user: User, day: date) -> None`：从 `day` 起沿连续日期向后，`streak_pos = 前一天的 pos + 1`（前一天不存在则 1）；对每一天，`target = streak_target(pos)`，`target > awarded` 时 `award(target - awarded, "streak_bonus", idem_key=f"streak:{user.id}:{day}:{target}", ref_type="submission", ref_id=row.submission_id)` 并令 `awarded = target`
  - `current_streak(db, user_id: int, today: date) -> int`：最后一个创作日是今天或昨天时，返回它的 `streak_pos`，否则 0

- [ ] **Step 1: 写失败测试**（用 monkeypatch 固定 `china_day` / `created_at` 模拟多天）

```python
def test_streak_ladder_seven_days(client)     # 连续 7 天各 1 条通过 → 打卡奖励合计 3+5+5+5+8+8+8+20 = 62
def test_second_cycle_restarts(client)        # 第 8 天 0，第 9 天 +3
def test_break_resets(client)                 # 1、2 天投，3 天空，4 天投 → 第 4 天 0
def test_two_approvals_same_day_count_once(client)
def test_late_review_backfills(client)        # 先审第 2 天（得 0，pos=1），再审第 1 天 → 第 2 天补发 +3
def test_reject_removes_day_without_clawback(client)
    # 第 1、2 天通过后驳回第 1 天 → creation_days 只剩第 2 天，pos=1，已发的 +3 不追回
def test_current_streak(db)                   # 最后一天是昨天 → 返回 pos；前天 → 0
```

- [ ] **Step 2: 运行确认失败** — Run: `cd server && uv run pytest tests/test_streaks.py -v`，Expected: FAIL
- [ ] **Step 3: 实现上述 Interfaces，并接入 `on_approved` / `on_unapproved`**
- [ ] **Step 4: 运行通过** — Run: `cd server && uv run pytest -q`，Expected: 全部 PASS
- [ ] **Step 5: Commit**

```bash
git add server/app/services/streaks.py server/app/services/review_rewards.py server/tests/test_streaks.py
git commit -m "feat(server): consecutive creation streak rewards"
```

---

### Task 5: 邀请好友

**Files:**
- Create: `server/app/services/invitations.py`
- Modify: `server/app/schemas.py`（`LoginIn.from_user_id: int | None = None`）、`server/app/routers/auth.py`、`server/app/services/users.py`（`get_or_create_user` 新建时绑定）、`server/app/services/review_rewards.py`
- Test: `server/tests/test_invitations.py`

**Interfaces:**
- Produces:
  - `bind_invitation(db, invitee: User, from_user_id: int | None) -> None`：只在新建用户时调用；邀请人存在、不是自己、没冻结才写 `pending` 记录
  - `reward_first_approval(db, sub: Submission) -> None`：投稿人有 `pending` 邀请，且这条是他第一条 approved 投稿 → 邀请人 `award(inviter, "invite_reward", idem_key=f"invite:{invitee_id}", ref_type="user", ref_id=invitee_id)`，新人 `award(invitee_first, "invitee_bonus", idem_key=f"invitee:{invitee_id}", ref_type="submission")`；状态 `rewarded`，写 `first_submission_id`、`rewarded_at`
  - `invalidate_invitation(db, invitee_id: int, reason: str) -> Invitation`：状态改 `invalid`，对上面两笔流水（如有）`claw_back`
  - `get_or_create_user(db, openid, unionid=None, from_user_id: int | None = None)`

- [ ] **Step 1: 写失败测试**

```python
def test_invite_binds_only_on_signup(client)        # 老用户带 from_user_id 再登录 → 无邀请记录
def test_invite_self_or_unknown_ignored(client)     # from_user_id = 不存在 / 刚好等于新用户 id → 无记录，登录 200
def test_invite_rewards_on_first_approval(client)   # 新人首投通过 → 邀请人 +20，新人 +10(+10 投稿奖励)，状态 rewarded
def test_invite_second_approval_no_extra(client)
def test_invalidate_invitation_claws_back(client, db)
```

- [ ] **Step 2: 运行确认失败** — Run: `cd server && uv run pytest tests/test_invitations.py -v`，Expected: FAIL
- [ ] **Step 3: 实现，并在 `on_approved` 末尾调用 `reward_first_approval`**
- [ ] **Step 4: 运行通过** — Run: `cd server && uv run pytest -q`，Expected: 全部 PASS
- [ ] **Step 5: Commit**

```bash
git add server/app/services/invitations.py server/app/schemas.py server/app/routers/auth.py server/app/services/users.py server/app/services/review_rewards.py server/tests/test_invitations.py
git commit -m "feat(server): invite binding and first-approval invite rewards"
```

---

### Task 6: 点赞、分享与排名

**Files:**
- Create: `server/app/services/likes.py`
- Modify: `server/app/routers/submissions.py`（新增 like，`/flowers` 改为下线提示，`/rankings` 改排序、过滤）、`server/app/routers/events.py`（`/events/{id}/submissions`）、`server/app/schemas.py`、`server/app/services/presenters.py`
- Delete: `server/tests/test_flowers.py`；删除 `send_flowers` 及 `FlowersIn/FlowersOut`
- Modify: `scripts/smoke_api.py`（送花段落改点赞，去掉注册/报名/审核旧奖励断言）
- Test: `server/tests/test_likes.py`

**Interfaces:**
- Consumes: `award`, `current_rules`, `china_day`, `lock_users`
- Produces:
  - `like_submission(db, user: User, submission_id: int, from_user_id: int | None) -> LikeResult`；`LikeResult` 是 dataclass `(already_liked: bool, like_count: int, liker_bonus: int, flower_balance: int)`
  - `liked_ids(db, user: User | None, submission_ids: list[int]) -> set[int]`
  - `rankable(stmt) -> stmt`：加上 `Submission.status == "approved"` 和作者 `frozen` 为 false 的条件，排名和赛事作品列表共用
  - `SubmissionOut` 新增 `like_count: int`、`liked: bool = False`、`rank: int | None = None`，`flower_count` = `like_count`；`RankingOut` 新增 `like_count`，`flower_count` = `like_count`
  - `POST /submissions/{id}/like` 请求 `LikeIn(from_user_id: int | None = None)`，响应 `LikeOut(already_liked, like_count, liker_bonus, flower_balance)`
- 报错文案：`不能给自己的作品点赞`、`作品审核通过后才能点赞`、`该作品暂不能点赞`（作者被冻结）、`本赛事已结束点赞`、`账号已被冻结，暂不能点赞`、`送花已升级为点赞，请更新小程序到最新版本`

- [ ] **Step 1: 写失败测试**

```python
def test_like_rewards_owner_and_counts(client)   # 作者 +1，like_count/event.like_count +1，liked True
def test_like_twice_is_idempotent(client)        # 第二次 already_liked True，作者余额只 +1
def test_cannot_like_own_or_pending(client)
def test_liker_reward_every_two_capped(client)   # 点 12 个作品 → liker_bonus 依次 0,1,0,1,...，第 11、12 次为 0，当日合计 5
def test_share_reward(client)                    # from=分享人 → 分享人 +1，流水 share_reward
def test_bad_sharer_ignored(client)              # from=点赞人自己 / 作者 / 999999 → 无分享奖励，200
def test_work_cap_owner_first(client, db)        # 把 work_cap 调成 3：前 3 个带 from 的赞 → 作者 3 朵、分享人 0；interaction_flowers == 3；like_count 继续增长
def test_voting_closed(client, db)               # voting_ends_at 设为过去 → 400 本赛事已结束点赞
def test_frozen_author_hidden_and_unlikeable(client, db)  # 作者 frozen → 400 该作品暂不能点赞，且不在 /rankings、/events/{id}/submissions
def test_burst_sets_risk_flag(client, db)        # burst_likes 调成 3 → 第 3 个赞后 risk_flag True
def test_event_ranking_order(client)             # /events/{id}/submissions 按 like_count desc, id asc，带 rank
def test_rankings_event_filter(client)           # /rankings?event_id= 只返回该赛事
def test_legacy_flowers_endpoint_and_alias(client)  # POST /flowers → 400 更新提示；作品与排名项里 flower_count == like_count
```

- [ ] **Step 2: 运行确认失败** — Run: `cd server && uv run pytest tests/test_likes.py -v`，Expected: FAIL
- [ ] **Step 3: 实现 `like_submission`**，顺序按 spec §5「点赞」1–7 步：校验 → `insert_ignore(Like)` → 确定 sharer → 锁 submission，计数 +1 → 锁作者（以及分享人、点赞人，按 id 升序）→ 作者奖励（`idem_key=f"like_owner:{like.id}:{like.generation}"`，`ref_type="like"`）→ 剩余额度发分享奖励（`like_share:...`）→ 点赞者奖励（`liker:{user.id}:{day}:{n // liker_every}`，`ref_type="like"`）→ 异常检测。截止时间比较前先用 `presenters.aware()` 归一化。
- [ ] **Step 4: 改路由、presenters、smoke 脚本**；`/events/{id}/submissions` 改为可选鉴权，带 `liked`。
- [ ] **Step 5: 运行通过** — Run: `cd server && uv run pytest -q`，Expected: 全部 PASS
- [ ] **Step 6: Commit**

```bash
git add server/app/services/likes.py server/app/services/submissions.py server/app/routers/submissions.py server/app/routers/events.py server/app/schemas.py server/app/services/presenters.py server/tests/test_likes.py server/tests/test_flowers.py scripts/smoke_api.py
git commit -m "feat(server): free likes with owner/liker/share rewards replace flower gifting"
```

---

### Task 7: 每日打卡、积分概况、邀请列表、规则查询

**Files:**
- Create: `server/app/services/checkins.py`、`server/app/services/flower_summary.py`
- Modify: `server/app/routers/me.py`、`server/app/routers/submissions.py`（`GET /flower-rules`，`/flowers/ledger` 加 `debt`）、`server/app/schemas.py`、`server/app/services/presenters.py`（`UserOut` 加 `flower_debt`、`frozen`）
- Modify: `server/app/services/orders.py`（有欠款不能下单）
- Modify: `docs/design.md`（业务规则表、对象、路由表按 spec §6 用户端全部更新）
- Test: `server/tests/test_checkin_summary.py`

**Interfaces:**
- Produces:
  - `checkin(db, user: User) -> int`（本次发的奖励数，重复为 0）；`POST /me/checkin` → `CheckinOut(bonus, flower_balance)`
  - `flower_summary(db, user: User) -> FlowerSummaryOut`，结构逐字按 spec §6 的 JSON
  - `GET /me/invitations?page=` → `Page[InvitationOut]`，`InvitationOut(invitee: AuthorOut-like {id, nickname, avatar_url}, status, created_at, rewarded_at)`
  - `GET /flower-rules` → `{"version": int, "rules": FlowerRules}`
  - `LedgerPage` 加 `debt: int`
- 报错文案：`账户有待处理的小红花欠款`

- [ ] **Step 1: 写失败测试**

```python
def test_checkin_once_per_day(client)           # 第一次 bonus 2，第二次 0；流水 checkin「每日打卡」
def test_checkin_next_day(client, monkeypatch)  # 换一天再打卡 → 2
def test_frozen_checkin_zero(client, db)
def test_summary_shape_and_values(client)       # 打卡 + 1 条通过 + 点 4 个赞 → today.checked_in True, uploads_rewarded 1, liker_flowers 2, streak.days 1, next_bonus 3
def test_my_invitations(client)
def test_public_rules(client)                   # version 1，rules.upload.amount 10
def test_ledger_shows_debt(client, db)
def test_order_blocked_with_debt(client, db)    # 有欠款 → 400 账户有待处理的小红花欠款
```

- [ ] **Step 2: 运行确认失败** — Run: `cd server && uv run pytest tests/test_checkin_summary.py -v`，Expected: FAIL
- [ ] **Step 3: 实现**；`checkin` 用 `insert_ignore(DailyCheckin)` 判断是不是第一次，`idem_key=f"checkin:{user.id}:{day}"`
- [ ] **Step 4: 更新 `docs/design.md` 用户端部分**
- [ ] **Step 5: 运行通过** — Run: `cd server && uv run pytest -q`，Expected: 全部 PASS
- [ ] **Step 6: Commit**

```bash
git add server/app/services/checkins.py server/app/services/flower_summary.py server/app/services/orders.py server/app/routers/me.py server/app/routers/submissions.py server/app/schemas.py server/app/services/presenters.py server/tests/test_checkin_summary.py docs/design.md
git commit -m "feat(server): daily check-in, flower summary, invitations and public rules"
```

---

### Task 8: 运营后台接口

**Files:**
- Create: `server/app/routers/admin_flowers.py`（规则、点赞、风控、冻结、邀请、欠款）
- Modify: `server/app/services/likes.py`（作废/恢复）、`server/app/routers/admin.py`（stats）、`server/app/main.py`（挂路由）、`server/app/schemas.py`
- Modify: `docs/design.md`（admin 路由表）
- Test: `server/tests/test_admin_flowers.py`

**Interfaces:**
- Consumes: `save_rules`, `claw_back`, `award`, `invalidate_invitation`, `CurrentAdmin`（取 admin id 写 `created_by`）
- Produces（逐字按 spec §6 运营后台表）：
  - `invalidate_likes(db, *, like_ids: list[int] | None, user_id: int | None, since: datetime | None, until: datetime | None, reason: str) -> tuple[int, int]`（作废数, 追回笔数）：只处理 `valid` 的；`like_count` 与 `event.like_count` 各减 1；追回 `like_owner:{id}:{gen}` 和 `like_share:{id}:{gen}`，并按追回金额减少 `interaction_flowers`
  - `restore_likes(db, like_ids: list[int], reason: str) -> int`：只处理 `invalid` 的；`generation += 1`，状态改回 `valid`，计数加回，再按当前上限重新发作者和分享奖励
  - `freeze_user(db, user_id, frozen: bool, reason: str | None) -> User`
  - `waive_debt(db, user_id, note: str) -> User`：`flower_debt = 0`，写一条 `delta = 0` 的 `admin_adjust` 流水，note 写成 `f"豁免欠款 {n} 朵：{note}"`
  - `StatsOut` 新增 `likes_today`、`risk_pending`；`flowers_today` = 今天所有 `delta > 0` 的流水之和
- 校验：`like_ids` 和 `user_id` 至少给一个，否则 400 `请指定要作废的点赞或用户`；一次最多 1000 条，否则 400 `单次最多处理 1000 条`

- [ ] **Step 1: 写失败测试**

```python
def test_rules_get_put_versions(client)       # PUT 后 GET version 2，versions 列表 2 条，created_by 1
def test_rules_put_rejects_bad(client)        # work_cap 1001 → 422
def test_rules_change_applies_to_new_awards(client)  # checkin.amount 改 5 → 新用户打卡 +5，流水 rule_version_id 2
def test_list_submission_likes(client)
def test_invalidate_by_ids_claws_back(client)        # 作者 -1、分享人 -1、like_count -1，返回 {invalidated:1, clawed_back:2}
def test_invalidate_by_user_range(client)
def test_invalidate_requires_target(client)          # 400 请指定要作废的点赞或用户
def test_restore_like_rewards_again(client)          # 恢复后作者再 +1，like_count 加回
def test_risk_list_and_clear(client, db)
def test_freeze_and_unfreeze(client)                 # 冻结后作品不进榜；解冻后恢复
def test_invalidate_invitation_endpoint(client)
def test_waive_debt(client, db)                      # 欠款归零，流水 delta 0，note 含「豁免欠款 3 朵」
def test_stats_new_fields(client)
def test_event_patch_like_count_and_voting_end(client)
```

- [ ] **Step 2: 运行确认失败** — Run: `cd server && uv run pytest tests/test_admin_flowers.py -v`，Expected: FAIL
- [ ] **Step 3: 实现上述 Interfaces 和路由**
- [ ] **Step 4: 更新 `docs/design.md` 的 admin 部分**
- [ ] **Step 5: 运行通过** — Run: `cd server && uv run pytest -q`，Expected: 全部 PASS
- [ ] **Step 6: Commit**

```bash
git add server/app/routers/admin_flowers.py server/app/services/likes.py server/app/routers/admin.py server/app/main.py server/app/schemas.py server/tests/test_admin_flowers.py docs/design.md
git commit -m "feat(server): admin APIs for flower rules, like review, freeze and debt"
```

---

### Task 9: 运营后台页面

**Files:**
- Modify: `server/admin/index.html`、`server/admin/app.js`、`server/admin/app.css`

**Interfaces:**
- Consumes: Task 8 的全部 admin 接口

内容（布局留给实现者，沿用现有页面风格）：
- 新增「积分规则」页：表单编辑 spec §2 各参数，保存时必填修改说明；下方列出历史版本。422 时在对应字段旁显示错误。
- 新增「风控复核」页：列出 `risk_flag` 作品（附最近一小时点赞数）；点开看点赞明细，可多选作废（必填原因）或恢复；可清除标记。
- 投稿详情：显示点赞数并链接到点赞明细。
- 用户详情：显示欠款和冻结状态；冻结/解冻按钮（填原因）；有欠款时显示「豁免欠款」按钮。
- 赛事编辑：字段 `flower_count` 改成 `like_count`，新增「点赞截止时间」（本地时间输入，提交时转成 ISO 并带上 +08:00）。
- 概览：新增「今日点赞」「待复核」两个指标。

- [ ] **Step 1: 实现页面**
- [ ] **Step 2: 手工验证**：用 `preview_start {name: "server"}` 打开 `http://127.0.0.1:8001/admin/`，用种子账号登录；依次完成以下操作，每步检查页面和 `read_console_messages` 没有报错：改一项规则并保存 → 历史版本出现第 2 版；给一个作品设置截止时间；对一个点赞做作废和恢复；冻结和解冻一个用户；豁免欠款
- [ ] **Step 3: Commit**

```bash
git add server/admin/index.html server/admin/app.js server/admin/app.css
git commit -m "feat(admin): flower rules, risk review, freeze and debt pages"
```

---

### Task 10: 小程序改造

**Files:**
- Modify: `miniprogram/app.js`（暂存启动参数 `from`；`onShow` 调用 `/me/checkin`）、`miniprogram/utils/auth.js`（登录时带 `from_user_id`）
- Modify: `miniprogram/pages/work/*`（送花改点赞、分享文案和路径）、`miniprogram/pages/flowers/*`（积分概况、规则弹窗、排名改「n 赞」、去掉行内送花）、`miniprogram/pages/event-detail/*`（排行榜显示「n 赞」、分享路径带 from）、`miniprogram/pages/works/*`（「已收到 n 个赞」）、`miniprogram/pages/home/home.js`、`miniprogram/pages/events/events.js`（分享路径带 from）
- Create: `miniprogram/utils/share.js`：`withFrom(path: string) -> string`（已登录时在路径后追加 `from=<用户 id>`）

文案：
- 点赞按钮：未赞「点赞支持」，已赞「已点赞」（置灰）；点赞成功 toast：有点赞者奖励时「点赞成功，+1 朵小红花」，否则「点赞成功」
- 作品页分享按钮「分享给亲友，请他们点赞」；分享标题 `${title}｜来给我点个赞吧`
- 每日打卡 toast：`今日打卡 +${bonus} 朵小红花`（`bonus > 0` 时才显示）
- 规则弹窗：逐字使用模型文档第八章 7 段文案，其中数字从 `/flower-rules` 填入
- 报错直接显示后端返回的 `detail`

- [ ] **Step 1: 实现 `utils/share.js` 和 `app.js` / `auth.js` 改动**
- [ ] **Step 2: 实现各页面改动**
- [ ] **Step 3: 手工验证**（微信开发者工具，模拟器使用本地 API）：新用户通过带 `from` 的作品分享链接进入 → 登录后在后台能看到邀请记录；点赞 → 按钮变「已点赞」、数字 +1；再进入页面仍显示已点赞；小红花页显示今日进度和连续天数；排名显示「n 赞」；切到后台再回来不会重复弹打卡提示
- [ ] **Step 4: Commit**

```bash
git add miniprogram/
git commit -m "feat(miniprogram): likes, share attribution, daily check-in and flower summary"
```
