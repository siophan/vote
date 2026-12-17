# 小程序 UI 统一 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 33 个页面、tabBar、components、templates 改用 `app.wxss` 里的同一套颜色/字号/间距规范，默认字号放大，大字模式覆盖全站，顺带修掉不合理的布局。

**Architecture:** 规范全部是 `page {}` 上的 CSS 变量，`.large` 覆盖字号变量即得大字模式；每页根节点带 `large` 类。一个仓库内的检查脚本 `scripts/check_ui_tokens.js` 当作「测试」：它扫 wxss/wxml，找出写死的色值、写死的字号、px 字号。每页改完用 `miniprogram-automator` 在本机开发者工具里截默认档 + 大字档两张图，按设计说明的「布局标准」检查。

**Tech Stack:** 原生微信小程序（WXML/WXSS/JS），Node（检查脚本、automator），本机后端 `launch.json` 的 `server`。

**Spec:** `docs/superpowers/specs/2026-12-18-miniprogram-ui-unify-design.md`

## Global Constraints

- 只改 wxss / wxml 的 class 与结构；JS 只允许：接入大字设置（`prefs`）、`confirmColor` 改色。不改接口、跳转、数据绑定、文案（唯一例外：大字开关说明改为「放大全部页面文字」）。
- 颜色只能用规范变量：`--ink #33291F`、`--muted #6E5F50`、`--brand #E8632C`、`--brand-deep #B5461A`、`--brand-soft #FFF0E8`、`--olive #2F9E74`、`--olive-dark #227A59`、`--olive-soft #E9F6F0`、`--gold #8A6A16`、`--gold-soft #FBF4DF`、`--danger #B23A2A`、`--price #B3271E`、`--cream #F7F3EC`、`--paper #FFFFFF`、`--paper-warm #FFFAF2`、`--line #ECE3D6`、秧歌专用 `--yangge-red #C8102E`。`#fff` / `#ffffff` 和 `rgba()` 允许直接写；豁免区域见 `scripts/ui_token_exempt.json`。
- 字号只能用 `var(--fs-xs|sm|md|lg|xl|2xl|3xl)` 或 `calc(var(--fs-…) * k)`；默认 24/26/30/32/38/46/56rpx，大字 28/30/34/38/44/52/64rpx。单位一律 rpx。
- 白字小于等于 26rpx 时底色用 `--brand-deep`；`--brand` 只做加粗、≥30rpx 文字的底。
- 页面左右边距 32rpx；区块间 40rpx；标题到内容 20rpx；卡片内边距 28rpx、间距 20rpx；圆角 `--radius-lg 32rpx` / `--radius-md 24rpx` / `--radius-sm 16rpx`；按钮高 96rpx / 小号 76rpx；输入框高 96rpx；列表行 ≥112rpx；点击区高 ≥72rpx。
- `5337879`、`f6297a5`、`1646445` 调大过的位置，新默认字号不低于现值。
- 媒体共建条、协议勾选、登录页、注销入口保持可见。
- 截图放 `/private/tmp/claude-501/s/858245128233/scratchpad/shots/`，不进 git。

## Review Focus

1. 大字档下长赛事名 / 长商品名 / 长昵称：关键信息不被截断，长描述至少两行 —— 每页截图检查时用本地库里最长的标题核对（Task 2 起每个页面任务的截图步骤）。
2. 游客（未登录）状态下的我的、商城、赛事详情：登录卡和按钮布局正常 —— Task 2、3 截图分别截游客和已登录两种。
3. 空列表（无订单、无作品、无报名）：`.empty` 显示正常、不塌陷 —— Task 4 截图用一个新 mock 用户（`dev_openid=ui_empty`）。
4. iPhone 底部安全区 + 自定义 tabBar：最后一张卡片不被遮挡 —— 截图脚本用 iPhone 14 尺寸，每个 Tab 页滚到底再截一张。
5. 在无障碍设置切换大字后返回其他页面：立即生效，不用重启 —— Task 1 Step 6 的手动核对。

---

### Task 0: 截图工具与改前基线

**Files:**
- Create: `/private/tmp/claude-501/s/858245128233/scratchpad/shot/shoot.js`（不进 git）

**Interfaces:**
- Produces: `node shoot.js <outDir> [--large] [--pages a,b,c] [--guest]`。对每个页面执行 `reLaunch`，等待 1.5s 后截一张 `<name>.png`。Tab 页额外滚到底，再截一张 `<name>-bottom.png`。`--large` 先往 storage 写 `accessibility_<uid>.large_text=true`（Task 1 之后才生效）。`--guest` 清掉 token。页面清单写在脚本里：33 个页面路径，需要参数的页面从本地接口取第一条数据的 id（event-detail、work、yangge/detail 等）。

- [ ] **Step 1:** 确认用户已在开发者工具里扫码登录（`cli islogin` 输出 `{"login":true}`），本地后端在 8001 端口。
- [ ] **Step 2:** 写 `shoot.js`：用 `automator.launch({ cliPath, projectPath: miniprogram })` 打开项目，用 mock 登录拿 token 写进 storage，然后逐页截图。
- [ ] **Step 3:** 运行 `node shoot.js shots/before` 和 `node shoot.js shots/before-guest --guest --pages mine,mall,event-detail`。预期：每个页面都有 png，没有空白页。
- [ ] **Step 4:** 逐张看基线图，按设计说明「布局标准」1–6 条，把每页的具体问题追加到本计划末尾的「各页布局问题清单」。每条写清页面、位置、问题和改法。

### Task 1: 全局规范、检查脚本、大字模式机制、tabBar

**Files:**
- Create: `scripts/check_ui_tokens.js`, `scripts/ui_token_exempt.json`
- Create: `miniprogram/utils/large-text.js`
- Modify: `miniprogram/app.wxss`, `miniprogram/custom-tab-bar/index.{wxss,wxml,js}`, `miniprogram/pages/accessibility/index.wxml:3`, `miniprogram/utils/ui.js:17,33`, `miniprogram/utils/pay.js:27`, `miniprogram/pages/work/work.js:94`

**Interfaces:**
- Produces:
  - `node scripts/check_ui_tokens.js [paths...]`：不带参数时扫 `miniprogram/` 下全部 wxss/wxml；有违规就退出码 1，每条输出 `file:line  kind  text`。kind 有三种：`color`（`#xxx` / `#xxxxxx`，不在豁免表里，且不是 `#fff` / `#ffffff`）、`font-size`（值不含 `var(--fs-`）、`px-font`（字号用了 px 单位）。另外检查 wxml 里 `style=` 内写的 color / font-size。`app.wxss` 的 `page {}` 变量定义块跳过。
  - `scripts/ui_token_exempt.json`：`{ "<相对 miniprogram 的文件>": ["#a3121a", ...] }`，按文件豁免指定色值。初始内容：首页横幅的老年日报红、金色和 market-stamp 渐变色；服务页各分类配色。Task 2 实际改到这两页时再补全。
  - `utils/large-text.js`：`module.exports = { mixin }`。`mixin` 是一个对象，含 `onShow()`，执行 `this.setData({ largeText: !!access.read().large_text })`。页面写 `Page(Object.assign({}, largeText.mixin, {...}))`；页面自己有 `onShow` 的，在自己的 `onShow` 开头调用 `largeText.mixin.onShow.call(this)`。根节点写 `class="page … {{largeText ? 'large' : ''}}"`。
  - `app.wxss` 的标准类：`.page`（替代 page-wrap / v-page / ref-page，带 `.with-tab` 和 `.plain` 两个变体）、`.sec-head` + `.sec-title` + `.sec-more`、`.card` / `.card-warm` / `.card-hero`、`.btn` 系列（保留现有类名）、`.tag` 系列（ok / wait / bad / gold）、`.row` + `.row-main` + `.row-title` + `.row-sub` + `.row-end`、`.field` / `.field-label` / `.input` / `.textarea` / `.picker-box`、`.chip`（选中态底色用 `--brand-deep`）、`.empty`、`.loading-more`、`.rank-item`、`.list-card`（保留，改成新规范）。

- [ ] **Step 1: 写检查脚本和豁免表**，然后运行 `node scripts/check_ui_tokens.js`。预期 FAIL：列出数百条违规（这是改前的基数，把条数记下来）。
- [ ] **Step 2: 改写 `app.wxss`**：`page {}` 放颜色、字号、间距、圆角、`--shadow` 变量；`.large {}` 覆盖 7 个字号变量；标准类全部用变量。旧的 `v-*` 类先留着（Task 6 删）。正文行高 1.6，标题 1.3。
- [ ] **Step 3: tabBar**：px 换成 rpx，字号用 `--fs-xs`，选中色用 `--brand-deep`，三种变体（默认 / compact / storefront）的文字都不小于 `--fs-xs`。在 `pageLifetimes.show` 里读取 `access.read().large_text`，根节点加 `large` 类。
- [ ] **Step 4: 写 `utils/large-text.js`**；`confirmColor` 四处改成 `'#B5461A'`；把无障碍设置里大字开关的说明改为「放大全部页面文字」；无障碍设置页接入 mixin。
- [ ] **Step 5:** 运行 `node scripts/check_ui_tokens.js miniprogram/app.wxss miniprogram/custom-tab-bar miniprogram/pages/accessibility`。预期 PASS（0 条）。
- [ ] **Step 6:** 在开发者工具里打开无障碍设置，切换大字后回到首页，看 tabBar 文字是否立即变大（Review Focus 5）。截默认档和大字档两张图，确认二级页（订单、账本）用到公共类后没有明显错乱。
- [ ] **Step 7: Commit** `feat(miniprogram): global design tokens, large-text mixin and token check`

### Task 2: 五个 Tab 页

**Files:**
- Modify: `miniprogram/pages/{home,events,mall,services,mine}/*.{wxml,wxss,js}`（含 `events/competition.wxss`、`mall/store.wxss`、`mine/member.wxss`）、`miniprogram/templates/discovery.wxml`、`miniprogram/components/{brand-bar,icon-badge}/*`、`scripts/ui_token_exempt.json`

**Interfaces:**
- Consumes: Task 1 的标准类、`largeText.mixin`、检查脚本。

每个页面按同一个流程，一页一提交：

- [ ] **Step 1:** 运行 `node scripts/check_ui_tokens.js miniprogram/pages/<page>`，记下违规数。
- [ ] **Step 2:** 接入 mixin，根节点换成 `.page` 加 `large` 类；能套标准类的结构换成标准类，删掉页面里同类的重复样式；剩下的页面专属样式把色值、字号换成变量，px 换 rpx；删掉旧的 `.large .xx` 规则（mine）。首页横幅字号用 `calc(var(--fs-3xl) * k)`，保证不低于 `5337879` 时的值。豁免色值写进豁免表。
- [ ] **Step 3:** 修复清单里这一页列出的布局问题。
- [ ] **Step 4:** 运行检查脚本只扫这一页，预期 0 条。
- [ ] **Step 5:** 运行 `node shoot.js shots/after --pages <page>` 和 `node shoot.js shots/after-large --large --pages <page>`。mine、mall 再加 `--guest` 各截一张。对照「布局标准」和 Review Focus 1、2、4 检查，不合格就回到 Step 2。
- [ ] **Step 6:** 在开发者工具里把这一页的主要按钮点一遍，确认跳转正常。
- [ ] **Step 7: Commit** `feat(<page>): adopt shared design tokens and larger type`

### Task 3: 主链路页面

**Files:** `miniprogram/pages/{catalog,event-detail,submit,work,flowers,flower-rules,flower-mall,checkout,login,agreement}/*`

- [ ] 每个页面执行一遍 Task 2 的 Step 1–7。event-detail 截游客图。login 和 agreement 只统一样式，协议勾选框和协议链接的位置、文字都不动。

### Task 4: 二级页

**Files:** `miniprogram/pages/{works,orders,ledger,profile,service-info,order-services,support,invite-poster,opc}/*`（opc 含 index、apply、progress、nav）

- [ ] 每个页面执行一遍 Task 2 的 Step 1–7。support、order-services 删掉旧的 `.large .xx` 规则。works、orders、ledger 用 mock 用户 `ui_empty` 再截一张空状态（Review Focus 3）。invite-poster 只改页面外层，海报画布绘制逻辑不动。

### Task 5: 秧歌分包

**Files:** `miniprogram/pages/yangge/*`（index、list、detail、signup、seasons、rank，以及 common.wxss、header/tabs/player 模板）

- [ ] 每个页面执行一遍 Task 2 的 Step 1–7。在 `common.wxss` 里把 `#C8102E` / `#E0431E` / `#F0742E` 收成 `--yangge-red` 加一个浅色变体，只用于头图、徽章、主按钮；`#8A7A68` 换成 `--muted`。detail、rank、seasons 的新默认字号不低于 `f6297a5`、`1646445` 时的值。

### Task 6: 清理与全量验收

**Files:** `miniprogram/app.wxss`，以及检查脚本报出的任何文件

- [ ] **Step 1:** 删掉 `app.wxss` 里已经没有引用的旧类，包括 `v-*`、`page-wrap`、`section-title`、`mini-card`、`profile-card`。先用 `grep -rn "<类名>" miniprogram --include=*.wxml` 确认零引用再删。
- [ ] **Step 2:** 运行 `node scripts/check_ui_tokens.js`，预期全仓 0 条。
- [ ] **Step 3:** 运行 `node shoot.js shots/final` 和 `node shoot.js shots/final-large --large`，全量截图，逐页和 `shots/before` 对比。
- [ ] **Step 4:** 合并 main 上的新提交（如果有），解决冲突后重跑 Step 2。
- [ ] **Step 5: Commit** `chore(miniprogram): remove unused legacy styles`，然后交给用户在开发者工具里整体过一遍。

## 各页布局问题清单

基线截图：`/private/tmp/claude-501/s/858245128233/scratchpad/shots/before/`（已登录）与 `shots/before-guest/`（游客：mine、mall、event-detail），由 eb62a84 截出。模拟器为 375×667（无底部安全区），截图 536px 宽，1 图片像素 ≈ 1.4rpx（72rpx ≈ 51px）。下面只列具体位置的问题；全站字号偏小由全局规范统一处理，不逐条列出。

#### custom-tab-bar
- [compact / storefront 变体] 商城、小红花规则、小红花商城、秧歌各页的 tabBar 文字明显小于首页等页面（约 18rpx），同一个 tabBar 三种字号 → 三个变体统一用 `--fs-xs`，只保留高度差异 (标准 5)
- [非 Tab 页] 小红花商城、小红花规则、订单与客服、客服、邀请海报、秧歌页也挂 tabBar，选中项各不相同（小红花商城选中「我的」、秧歌选中「赛事」）→ 保持现有选中逻辑不动，只确认这些页面底部留位与 Tab 页一致，最后一张卡不被遮挡 (标准 6)

#### pages/accessibility/index
- [下方链接组] 「用户协议 ›」「隐私政策 ›」的箭头紧贴文字，而「退出登录」「注销账号」没有箭头，同一组四行样式不一致 → 统一用 `.row`，箭头放到 `.row-end` 右对齐；注销账号保持可见 (标准 5)

#### pages/home/home
- [正在发生 两列赛事卡] 每张卡里有标题、状态、两个数据标签、一个标签、三行描述、兑换框、点赞数、按钮，一张卡约 1.5 屏高；现在默认字号下标题已折两行、「报名进行中 ·」与「12/30截止」断开、「可兑换 全家福相框礼盒 · 460 朵」断词换行，字放大后会到三行以上 → 改单列卡（图在上或左图右文），描述限两行 (标准 4)
- [正在发生 卡片按钮] 两列卡高度靠内容撑开，描述行数不同就会让「参加赛事」按钮高低不齐 → 改单列后此问题随之消失；若保留两列，按钮贴底对齐 (标准 4)
- [横幅底部三个小卡] 「权威主办 / 品牌加持 / 荣誉激励」小卡宽约 145px，副标题「媒体共建 · 全程可信」已占满一行，大字后会溢出固定高度的小卡 → 小卡去掉固定高度，副标题允许两行、不截断；文案不动，只换布局 (标准 1)
- [你可以从这里开始] 区块标题没有左侧橙色竖条，和「最新上传」「正在发生」「参加赛事，赢取好礼」不一致 → 统一用 `.sec-head` (标准 5)
- [参加赛事，赢取好礼] 「查看商城 ›」掉在标题下一行、与副标题同行，和「正在发生」的「查看全部 ›」位置不一致 → `.sec-more` 与标题同行右对齐，副标题另起一行 (标准 5)
- [最新上传 空状态] 「暂无已审核作品」直接浮在页面上没有卡片，而「我的」「赛事」的同类空态（暂无上榜作品）是白卡，全站空状态样式不一 → 统一用 `.empty` (标准 5)
- [页面底部] 滚到底时最后一行商品卡的下边框几乎贴着 tabBar 上边线（home-6.png 里相距约 2px，≈1pt），没有留白 → 底部留位按 tabBar 高度 + 安全区 + 40rpx 统一处理 (标准 6)

#### pages/events/events
- [三步说明 3 列卡] 「拍 30—60 秒竖屏视频」「作品页转发复制链接」已折行，「接」字单独成行；字放大后 3 列放不下 → 改成竖排三行（序号 + 标题 + 说明的 `.row`），或两行文字固定居中且不出现单字成行 (标准 4)
- [全部赛程 右侧「预约」「进行中」胶囊] 高约 38–42px（≈53–59rpx），低于 72rpx → 加大胶囊高度或扩大点击区 (标准 3)
- [常规赛事卡「去参赛 ›」] 高约 48px（≈67rpx），略低于 72rpx → 按小号按钮 76rpx (标准 3)
- [人气排行榜 / 热门作品 空态] 前者是白卡、后者无卡，同页同类空态不一致 → 统一 `.empty` (标准 5)
- [全部赛程 行] 每行左序号、中间三行说明、右胶囊；大字后中间说明会被压窄到每行 8–9 字 → 胶囊不缩（flex-shrink:0），说明区允许多行，行高不固定 (标准 1)

#### pages/mall/mall
- [分类标签 两行四列] 标签是固定宽度网格，「药膳食养」「非遗好物」已填满标签，大字后会溢出 → 改成横向滚动单行（同小红花商城 `reward-scroll`），或三列 (标准 1)
- [商品卡价格行] 「¥59 ¥89 可用小红花抵现 20%」挤在一行，抵现标签字号约 15rpx；放大后价格行放不下，价格（关键信息）会被挤压 → 抵现标签单独一行放在价格下方，价格行只放现价和划线价 (标准 2)
- [商品卡标题] 标题单行截断（如「东北五常大米 5kg 新米」已到边）→ 标题允许两行，图片高度固定，按钮贴底对齐 (标准 4)
- [游客] 游客与登录态画面相同，无额外问题。

#### pages/services/services
- [杏林学堂 3 列课程卡] 标题「毛教授讲中医养生」已占满卡宽，副标题「毛教授 · 中医养生」同样；大字后截断 → 改两列，或横向滚动的卡片列表 (标准 4)
- [药膳食养 列表行] 行内右下角同时放两个小标签和时长胶囊，标签字约 18rpx；大字后标签与时长会挤在一起 → 标签区允许换行，时长放到标题行右侧 (标准 1)
- [康养游学 两列卡] 标题「山林温泉康养基地」已占满一行，大字后会折行，两张卡高低不齐 → 固定图片高度，标题允许两行并给标题区最小高度 (标准 4)
- [页面底部] 页脚「花样银龄，乐在龄里 · 龄花里」颜色很浅；不影响布局，换色时用 `--muted` 即可。

#### pages/mine/mine
- [头卡 身份行] 「银龄会员 · 已加入 23 天 · 杭州」在名字下方折行、「· 杭州」单独一行；右侧小红花徽章占位，大字后名字和身份行会被压到每行 5–6 字 → 小红花徽章移到头卡第二行或进度条上方右侧，名字区占满宽度 (标准 1)
- [头卡 小红花徽章] 「100 / 小红花 ›」徽章内数字和文字挤在约 120×60px 的框里，大字后数字（关键信息）可能被截 → 徽章去掉固定宽高，按内容撑开 (标准 2)
- [兑奖 / 订单两条横幅按钮] 「去兑奖 ›」「进入 ›」高约 42px（≈59rpx）→ 小号按钮 76rpx (标准 3)
- [作品榜单 全国/同城切换] 切换胶囊高约 36px（≈50rpx）→ 提到 72rpx 以上 (标准 3)
- [区块标题右侧] 「收支明细 ›」（可点）与「每天零点重新计算」「按点赞排序」（不可点说明）颜色字号一样，分不出哪个能点 → 可点的用 `.sec-more`（`--brand-deep`），说明文字用 `--muted` (标准 5)
- [游客] 头卡显示「登录 / 注册」，没有明确的登录按钮，整张头卡可点但看不出来 → 不改结构，确认头卡点击区覆盖整卡；数值「—」占位正常 (标准 3)

#### pages/catalog/catalog
- [页面标题区] 「赛事中心」「赛期分类」「视频号精选入口」三个标题都没有 `.sec-head` 竖条，和赛事页、首页不一致 → 统一 `.sec-head`（页面大标题「赛事中心」可保留为页面标题样式）(标准 5)
- [赛期分类 两列图片卡] 卡片固定高度，文字压在图片底部；第一张「12/15—12/30 · 6 个子分类」已折两行，大字后标题和日期会顶出卡片 → 卡片按图片比例给最小高度，文字区允许两行，或改成单列横卡 (标准 1)
- [视频号精选 行内底部] 来源「中国老年人才网 · 视频号案例」与「复制来源 / 查看赛期」挤在一行，来源已折两行 → 来源单独一行，操作链接另起一行右对齐 (标准 1)
- [「复制来源」「查看赛期」] 只有文字大小的点击区（≈30px）→ 加内边距到 72rpx 高 (标准 3)

#### pages/event-detail/event-detail
- [参赛只需三步 3 列卡] 同赛事页，「作品页转发复制链接」折行后「接」单独成行 → 改竖排三行 (标准 4)
- [大家都在晒 空态] 无卡片的空态，与下方「参赛奖励」卡片风格不一 → `.empty` (标准 5)
- [按钮下说明] 「投稿审核通过可得小红花 · 优秀作品有机会在《老年日报》展播」已占满一行且贴近两侧边缘 → 左右按 32rpx 边距，允许两行居中 (标准 1)
- [游客] 与登录态相同，「立即报名投稿」按钮正常。

#### pages/submit/submit
- [头图「选择赛事 >」] 小胶囊高约 34px（≈48rpx）→ 提到 72rpx 点击区 (标准 3)
- [客服帮忙卡] 说明「不会拍、不会传，工作人员一步步帮您」已折行、「您」单独成行；右侧「立即咨询 ›」按钮占宽，大字后说明被压到每行 6–7 字 → 说明区 flex:1 允许两行，按钮不缩；或按钮下移到说明下方 (标准 1)
- [「一键粘贴」「不会复制链接？让平台帮找 ›」] 只有文字大小的点击区 → 加内边距到 72rpx (标准 3)
- [参赛组别] 「全国」是选择项但外观和输入框一样、没有箭头 → 用 `.picker-box`，右侧加 › (标准 5)

#### pages/work/work
- [点赞按钮] 「本赛事已结束点赞」是白底白卡、浅灰字，外面又套了一层卡片（卡中卡），几乎看不清 → 去掉外层卡，禁用态用 `.btn` 的 disabled 样式（`--line` 底、`--muted` 字）(标准 5)
- [链接行「复制」] 点击区只有文字大小 → 加内边距到 72rpx (标准 3)
- [视频区] 开发者工具里显示「视频加载失败：channel-video:fail」，属于工具环境，不是布局问题。

#### pages/flowers/flowers
- 只是转跳到「我的」的空页（onLoad 里 switchTab），基线截图只拍到过场空白；无需改布局。

#### pages/flower-rules/index
- [区块标题] 「1 小红花是什么」用数字方块 + 右侧细线，和全站 `.sec-head`（竖条）不一致 → 统一为 `.sec-head`，数字可保留在标题前 (标准 5)
- [怎么攒小红花 行] 右侧奖励值「+10 朵/条」「+20 朵/人」与左侧两行说明同一行；大字后说明变窄、奖励值可能被挤折行 → 奖励值 flex-shrink:0、不换行 (标准 2)
- [tabBar] 用的是 compact 变体，见 custom-tab-bar。

#### pages/flower-mall/flower-mall
- [横幅「规则 ›」] 小胶囊高约 30px（≈42rpx）→ 72rpx 点击区 (标准 3)
- [分类横滑] 「公益专区」在右边缘被截一半，没有右侧留白 → 滚动容器末尾加 32rpx 右内边距 (标准 1)
- [商品卡] 公益商品多一行说明，普通商品没有，同一行两张卡高度靠内容；目前同类在同一行所以对齐，但大字后标题折行会让按钮高低不齐 → 按钮贴底对齐 (标准 4)

#### pages/checkout/checkout
- 本地后端现金支付未开通，进入即弹「暂时还不能购买」，页面只剩「正在加载…」，基线拍不到结算页内容。改样式后需在支付 mock 打开的环境里另行核对。

#### pages/login/login
- 布局正常。协议勾选框直径约 26px（≈36rpx），点击区需覆盖整行勾选文字（不改文字与位置）(标准 3)

#### pages/agreement/agreement
- 布局正常，正文约 30rpx，无问题。

#### pages/works/works
- [空状态] 「还没有投稿作品」+「去投稿」小按钮高约 50px（≈70rpx）→ 按钮用小号 76rpx (标准 3)

#### pages/orders/orders
- [状态标签行] 五个标签排一行，「售后/退款」贴到右边缘没有边距，标签高约 46px（≈64rpx）；大字后放不下 → 改成横向滚动（右侧留 32rpx），标签高度 ≥72rpx (标准 1、3)
- [空状态按钮] 「去商城看看」高约 50px → 小号按钮 76rpx (标准 3)

#### pages/ledger/ledger
- [空账本] 没有记录时页面只有余额卡，没有任何空状态提示（wxml 里没有空态节点）→ 加一个 `.empty` 节点，文字为「暂无记录」，沿用小程序现有的「暂无…」写法（主控裁定 R5）(标准 5)

#### pages/profile/profile
- [头像] 头像占位是约 260×125px 的横向圆角矩形，不像头像 → 改成正方形/圆形（如 160rpx）(标准 5)
- [字段标签] 「昵称」「所在城市与区县…」标签约 22rpx 且加粗灰色，与其他表单页（投稿、OPC 申请）的标签样式不一 → 统一 `.field-label` (标准 5)

#### pages/service-info/index
- [学堂详情（id=1）] 底部「设计稿演示内容」是灰色小字，无布局问题。
- [康养游学详情（id=9，service-info-trip）] 「同行人数 1 人 ›」是一行纯文字、点击区只有文字高 → 改成 `.picker-box`（高 96rpx） (标准 3、5)

#### pages/order-services/order-services
- [我的服务 4 列图标格] 「渠道服务商」「设置与适老化」已占满格宽，大字后会截断或折行不齐 → 改 3 列，或标题允许两行并统一格高 (标准 4)
- [订单中心 4 列] 「售后/退款」同理 → 与上面同一方案 (标准 4)
- 「退出登录」入口保持可见。

#### pages/support/support
- [两张二维码卡] 「一对一 · 工作日 9:00—20:00」贴满卡宽、左右没有内边距 → 卡片内边距 28rpx，允许两行 (标准 1)
- [客服邮箱行] 用的是时钟图标，图标不动（不换素材），仅记录。

#### pages/invite-poster/index
- [「发给好友」按钮] 半宽按钮靠左单独一行，右侧空着（原本是两个按钮并排，小程序码不可用时只剩一个）→ 只剩一个按钮时占满整行 (标准 5)
- 海报画布绘制逻辑不动。

#### pages/opc/index
- [头卡标题] 「OPC 社区主理人中心」被右侧星章挤到折行，「心」单独成行 → 星章缩小或标题区占满宽、星章绝对定位到右上 (标准 1)
- [规则条] 「净利润三分法 · 平台40% · 风险池5% · 渠道55%」单行胶囊已到边，大字后溢出 → 允许换行，去掉胶囊固定高度 (标准 1)
- [三格数据] 「累计已结算分润」「本月归属成交额」已占满格宽 → 允许两行，格子等高 (标准 4)
- [「复制码」] 高约 34px（≈48rpx）→ 72rpx 点击区 (标准 3)
- [分润表标题] 「五档分润表（按名下归属用户月成交额 G 核定）」折行后「定）」单独一行 → 文案不动，只换布局：标题允许自然折行（去掉固定高度、行高 1.3），避免括号后半截单独成行时可适当缩小标题左右留白，不拆分、不改写这句文字 (标准 1)
- [分润表] 金额列「¥500000+」与百分比列在大字后可能折行 → 数字列不换行（white-space:nowrap），必要时缩小列间距 (标准 2)

#### pages/opc/apply
- [底部协议说明] 「《主理人服务协议》」「《隐私政策》」链接只有文字高 → 加内边距；文字和位置不动 (标准 3)
- 表单输入框约 98rpx、服务方向标签约 73rpx，符合标准。

#### pages/opc/progress
- 空状态卡 + 「填写入驻申请」按钮（≈76rpx），无问题。

#### pages/yangge/index
- [顶部横幅] 左侧「60天主题赛事 ›」胶囊与右侧两行「秧歌迎新年 · 即将开启 / 12.19 群力音乐长廊启动」并排，已贴近；大字后重叠 → 改上下两行：胶囊在上，说明在下 (标准 1)
- [三步说明 3 列] 同赛事页 → 竖排三行 (标准 4)
- [区块标题行] 「60天主题赛事」+「每半月一赛期 · 共4期」+「查看全部 ›」挤在一行，大字后放不下 → 副标题另起一行 (标准 1)
- [两列赛事卡「看详情 ›」] 高约 38px（≈53rpx）→ 小号按钮 76rpx，两列按钮贴底对齐 (标准 3、4)

#### pages/yangge/list
- [赛期条] 「第1期 冰雪启幕 · 12.19–1.2 即将开启 ｜ 第2期 1.3 开启」单行已到边 → 允许两行，或在「｜」处把当前期和下一期分成上下两行显示；文案不动，只换布局 (标准 1)
- [「查看赛事 ›」「浏览全部 4 个赛期 ›」] 只有文字大小的点击区 → 加内边距到 72rpx (标准 3)

#### pages/yangge/detail
- [赛期进度标题行] 「赛期进度 第1期 / 共4期」与右侧「即将开启 · 剩余 15 天」同一行，大字后重叠；剩余天数是关键信息 → 状态另起一行或标题行允许换行 (标准 1、2)
- [三格奖项] 「60天终极大奖」已占满格宽 → 允许两行，格子等高 (标准 4)
- [本期作品「人气优先 ›」] 灰色，与「查看全部 ›」（秧歌红）不一致 → 统一 `.sec-more` (标准 5)
- [底部固定操作条] 「了解规则 / 查看赛期 ›」固定在 tabBar 上方，页面底部留位需同时算上操作条和 tabBar，大字后操作条变高要重新核对 (标准 6)

#### pages/yangge/signup
- [参赛赛期条] 「参赛赛期：60天主题赛事 · 第1期」与右侧「每半月一期 · 共4期 ›」同一行，已贴近 → 右侧说明另起一行；文案不动，只换布局 (标准 1)
- [「选择赛事 ›」「立即咨询 ›」] 高约 34–38px → 72rpx / 小号按钮 76rpx (标准 3)
- [客服帮忙卡] 同 submit 页：说明区被按钮压窄 → 说明 flex:1 允许两行 (标准 1)

#### pages/yangge/seasons
- [赛事时间轴 4 列] 每列「12.19–1.02」+「冰雪启幕」，大字后 4 列放不下 → 日期与名称各占一行且允许缩小间距，或改两行两列 (标准 4)
- [时间轴标题行] 「赛事时间轴 每半月一赛期」与右侧「60天 · 12.19 — 2.16」同一行 → 右侧说明另起一行 (标准 1)
- [赛期卡「预约提醒 ›」] 高约 44px（≈62rpx）→ 小号按钮 76rpx (标准 3)

#### pages/yangge/rank
- [期别标签行] 五个标签一行，「60天总榜」已撑满，标签高约 46px（≈64rpx）；大字后溢出 → 横向滚动，高度 ≥72rpx (标准 1、3)
- [空状态卡] 「暂无上榜作品」白卡紧贴上方期别标签卡，两张卡边框几乎相接（约 0–2px），其他页面卡片之间都有间距 → 两卡之间留 20rpx (标准 5)
