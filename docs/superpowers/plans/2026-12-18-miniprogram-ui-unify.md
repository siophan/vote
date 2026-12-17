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

（Task 0 Step 4 填写）
