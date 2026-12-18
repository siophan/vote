"""End-to-end tests for v2 upgrades:
- OPC commission model (all 7 invariants, PDF §9 numeric assertions, attribution, refund reversal, monthly tiers)
- Standing regular events & 'platform_find' submissions
- Service V3 (academy / diet / retreat, excluding live)
- Invite poster API & QR PNG generation
- Order confirm receipt
"""

from decimal import Decimal

from app.models import CommissionLedger, Event, Order, Product, Promoter, ServiceItem, User, utcnow
from app.services.opc import calc_commission, prev_month_str, resolve_tier, settle_monthly_tiers
from tests.conftest import cash_quote, ADMIN, login


def test_opc_tier_boundaries():
    assert resolve_tier(0) == 1
    assert resolve_tier(Decimal("49999.99")) == 1
    assert resolve_tier(50000) == 2
    assert resolve_tier(Decimal("149999.99")) == 2
    assert resolve_tier(150000) == 3
    assert resolve_tier(300000) == 4
    assert resolve_tier(500000) == 5
    assert resolve_tier(1200000) == 5


def test_opc_pdf_section9_and_invariants():
    # Exact PDF §9 table for N = 1000
    expected = [
        ("MANAGER", 1, Decimal("400.00"), Decimal("50.00"), Decimal("300.00"), Decimal("250.00")),
        ("MANAGER", 2, Decimal("400.00"), Decimal("50.00"), Decimal("350.00"), Decimal("200.00")),
        ("MANAGER", 3, Decimal("400.00"), Decimal("50.00"), Decimal("400.00"), Decimal("150.00")),
        ("MANAGER", 4, Decimal("400.00"), Decimal("50.00"), Decimal("450.00"), Decimal("100.00")),
        ("MANAGER", 5, Decimal("400.00"), Decimal("50.00"), Decimal("470.00"), Decimal("80.00")),
        ("CHANNEL_SELF", None, Decimal("400.00"), Decimal("50.00"), Decimal("0.00"), Decimal("550.00")),
    ]
    for src, tier, plat, risk, mgr, ch in expected:
        bd = calc_commission(Decimal("1000"), src, tier)
        assert (bd.platform_amt, bd.risk_amt, bd.manager_amt, bd.channel_amt) == (plat, risk, mgr, ch)
        assert bd.platform_amt + bd.risk_amt + bd.pool_amt == Decimal("1000.00")
        assert bd.manager_amt + bd.channel_amt == bd.pool_amt

    # Rounding edge cases: zero drift guaranteed
    for val in (Decimal("0.01"), Decimal("0.03"), Decimal("33.33"), Decimal("99.99"), Decimal("1234.57")):
        for tier in (1, 2, 3, 4, 5):
            bd = calc_commission(val, "MANAGER", tier)
            assert bd.platform_amt + bd.risk_amt + bd.pool_amt == val
            assert bd.manager_amt + bd.channel_amt == bd.pool_amt
            assert bd.manager_amt >= 0 and bd.channel_amt >= 0

    # Non-positive N -> all zeros
    z = calc_commission(Decimal("0"), "MANAGER", 1)
    assert z.platform_amt == z.risk_amt == z.manager_amt == z.channel_amt == Decimal("0.00")


def test_opc_end_to_end_order_pay_refund_and_hold(client, db):
    # 1. Admin creates channel center & OPC manager linked to a user
    mgr_headers = login(client, "opc_mgr_u")
    mgr_user = client.get("/api/v1/me", headers=mgr_headers).json()
    ch = client.post("/api/v1/admin/opc/promoters", headers=ADMIN, json={
        "name": "杭州渠道中心", "type": "CHANNEL_CENTER", "invite_code": "CHTEST01"
    }).json()
    mgr = client.post("/api/v1/admin/opc/promoters", headers=ADMIN, json={
        "name": "王主理人", "type": "OPC_MANAGER", "user_id": mgr_user["id"],
        "channel_center_id": ch["id"], "invite_code": "OPCTEST01"
    }).json()

    # 2. Cash product with cost & shipping so net profit = 100.00 yuan (10000 cents)
    prod = Product(
        name="OPC测试礼盒", category="节气礼盒", kind="goods", price=0,
        cash_price=20000, max_deduct_cash=4000, storefront=True, stock=10,
        cost_cents=9000, shipping_cost_cents=1000, active=True,
    )
    db.add(prod)
    db.commit()
    db.refresh(prod)

    # 3. Consumer signs up via manager's invite_code -> locks 12-month attribution
    r_login = client.post("/api/v1/auth/login", json={"dev_openid": "opc_buyer_1", "invite_code": "OPCTEST01"})
    assert r_login.status_code == 200
    buyer_headers = {"Authorization": f"Bearer {r_login.json()['token']}"}

    # Place cash order & pay (mock pay immediately succeeds via sync)
    ord_resp = client.post("/api/v1/orders", headers=buyer_headers, json={
        "expected_quote": cash_quote(client, buyer_headers, prod.id, False),
        "product_id": prod.id, "quantity": 1, "use_flowers": False,
        "address": {"name": "张阿姨", "phone": "13800001111", "detail": "文三路1号"}
    })
    assert ord_resp.status_code == 200
    order_id = ord_resp.json()["id"]
    assert client.post(f"/api/v1/orders/{order_id}/pay", headers=buyer_headers).status_code == 200
    assert client.post(f"/api/v1/pay/mock/{order_id}/succeed", headers=buyer_headers).json()["status"] == "pending_shipment"

    # Verify ledger: N = 100.00, tier 1 => platform 40, risk 5, manager 30, channel 25
    ledgers = client.get("/api/v1/admin/opc/ledgers", headers=ADMIN).json()["items"]
    assert len(ledgers) == 1
    led = ledgers[0]
    assert led["order_id"] == order_id
    assert led["source_type"] == "MANAGER"
    assert led["tier_snapshot"] == 1
    assert led["net_profit"] == "100.00"
    assert led["platform_amt"] == "40.00"
    assert led["risk_amt"] == "5.00"
    assert led["manager_amt"] == "30.00"
    assert led["channel_amt"] == "25.00"
    assert led["status"] == "settled"

    # Verify manager's mini-program OPC dashboard
    dash = client.get("/api/v1/me/opc", headers=mgr_headers).json()
    assert dash["is_manager"] is True
    assert dash["manager"]["settled_commission"] == "30.00"
    assert dash["manager"]["attributed_users"] == 1

    # 4. Refund order -> commission ledger reversed
    ref = client.post(f"/api/v1/admin/orders/{order_id}/refund", headers=ADMIN)
    assert ref.status_code == 200
    led_after = db.query(CommissionLedger).filter_by(order_id=order_id).one()
    assert led_after.status == "reversed"
    assert led_after.reversed_at is not None

    # 5. Unattributed buyer -> CHANNEL_SELF with "平台待分配"
    u2_headers = login(client, "opc_buyer_unattr")
    o2 = client.post("/api/v1/orders", headers=u2_headers, json={
        "expected_quote": cash_quote(client, u2_headers, prod.id, False),
        "product_id": prod.id, "quantity": 1, "use_flowers": False,
        "address": {"name": "李伯伯", "phone": "13900002222", "detail": "西湖路2号"}
    }).json()["id"]
    client.post(f"/api/v1/orders/{o2}/pay", headers=u2_headers)
    client.post(f"/api/v1/pay/mock/{o2}/succeed", headers=u2_headers)
    led2 = db.query(CommissionLedger).filter_by(order_id=o2).one()
    assert led2.source_type == "CHANNEL_SELF"
    assert led2.manager_amt == Decimal("0.00")
    assert led2.channel_amt == Decimal("55.00")
    assert led2.channel_account_label == "平台待分配"

    # 6. Monthly tier settlement endpoint works cleanly
    # (only a finished month can be settled)
    st = client.post("/api/v1/admin/opc/settle-monthly-tiers", headers=ADMIN,
                     json={"stat_month": prev_month_str(utcnow())})
    assert st.status_code == 200
    assert st.json()["count"] >= 1


def test_regular_event_and_platform_find_submission(client, db):
    reg = Event(
        title="大秧歌扭起来", season_id=None, is_regular=True, geo="全国",
        status_text="报名进行中", topic_tag="#龄花里大秧歌扭起来",
    )
    db.add(reg)
    db.commit()
    db.refresh(reg)

    cal = client.get("/api/v1/seasons").json()
    assert any(e["id"] == reg.id and e["is_regular"] for e in cal["regular_events"])

    headers = login(client, "platform_find_user")
    # Submit via platform_find without video_url
    res = client.post("/api/v1/submissions", headers=headers, json={
        "event_id": reg.id,
        "title": "我们村的大秧歌",
        "submit_mode": "platform_find",
        "finder_nickname": "东北张大爷",
    })
    assert res.status_code == 200
    sub = res.json()
    assert sub["submit_mode"] == "platform_find"
    assert sub["finder_nickname"] == "东北张大爷"
    assert sub["video_url"] == ""

    # Admin attaches video_url + feed_token and approves
    rev = client.post(f"/api/v1/admin/submissions/{sub['id']}/review", headers=ADMIN, json={
        "action": "approve",
        "video_url": "https://channels.weixin.qq.com/video/regularYangge001",
        "feed_token": "tok_yangge_001",
    })
    assert rev.status_code == 200
    assert rev.json()["status"] == "approved"

    # Another user can view & like the regular event's approved work
    h2 = login(client, "liker_regular")
    detail = client.get(f"/api/v1/submissions/{sub['id']}", headers=h2).json()
    assert detail["event_available"] is True and detail["voting_enabled"] is True
    like = client.post(f"/api/v1/submissions/{sub['id']}/like", headers=h2)
    assert like.status_code == 200 and like.json()["like_count"] == 1


def test_invite_code_image_uses_member_scene_and_refreshes_expired_token(client, monkeypatch, tmp_path):
    import json
    import httpx
    from app.routers import me
    from app.wechat import MiniApi
    monkeypatch.setattr(me, "INVITE_QR_DIR", tmp_path / "invite-qr")

    user = login(client, "inviter_test")
    requests = []
    def respond(request):
        data = json.loads(request.content)
        requests.append(data)
        if "grant_type" in data:
            return httpx.Response(200, json={"access_token": "stub", "expires_in": 7200})
        if len(requests) == 2:
            return httpx.Response(200, json={"errcode": 42001})
        return httpx.Response(200, content=b"\xff\xd8\xffmock")

    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        api = MiniApi("test", "test", http=http)
        monkeypatch.setattr(me, "_invite_ready", lambda: True)
        monkeypatch.setattr(me, "mini_api", lambda: api)
        poster = client.get("/api/v1/me/invite-poster", headers=user).json()
        assert client.get("/api/v1/me/invite-qr.png?code=unknown").status_code == 404
        path = "/api/v1/me/invite-qr.png?code=" + poster["invite_code"]
        assert poster["qr_url"].endswith(path)
        assert client.get(path).headers["content-type"] == "image/jpeg"
        assert client.get(path).is_success and len(requests) == 4
        assert requests[2]["force_refresh"]
        assert requests[3]["scene"] == "i=" + poster["invite_code"]
        assert requests[3]["page"] == "pages/home/home"
        assert requests[3]["check_path"] is False and requests[3]["env_version"] == "release"


def test_gallery_and_poster_publication(client):
    for key, count in (("showcase", 6), ("posters", 3)):
        url = "/api/v1/admin/content/" + key
        payload = client.get(url, headers=ADMIN).json()
        assert len(payload["content"]["items"]) == count
        payload["content"]["items"][0].update(cover="https://assets.test/chosen.jpg",title="已更新")
        assert client.put(url, headers=ADMIN, json=payload).is_success
    assert client.get("/api/v1/content/showcase").json()["content"]["items"][0]["coverUrl"].endswith("chosen.jpg")
    poster = client.get("/api/v1/me/invite-poster", headers=login(client,"styled")).json()
    assert poster["styles"][0]["custom_cover"].endswith("chosen.jpg")
    assert poster["styles"][0]["title"] == "已更新"


def test_service_v3_and_invite_poster_and_confirm_receipt(client, db):
    # Service V3 returns 3 modules and omits live
    db.add_all([
        ServiceItem(kind="academy", title="于教授讲药膳食养", content={"instructor": "于教授", "duration": "12:36"}, active=True),
        ServiceItem(kind="diet", title="山药枸杞排骨汤", content={"duration": "06:15"}, active=True),
        ServiceItem(kind="retreat", title="山林温泉康养基地", content={"location": "浙江"}, active=True),
        ServiceItem(kind="live", title="旧直播", content={"state": "live"}, active=True),
    ])
    db.commit()
    v3 = client.get("/api/v1/services/v3").json()
    assert len(v3["academy"]) == 1 and len(v3["diet"]) == 1 and len(v3["retreat"]) == 1
    assert "live" not in v3

    # Mock login must not generate a simulated scan code.
    headers = login(client, "poster_user")
    u = client.get("/api/v1/me", headers=headers).json()
    p = client.get("/api/v1/me/invite-poster", headers=headers)
    assert p.status_code == 200
    body = p.json()
    assert body["invite_code"] and len(body["styles"]) == 3
    qr = client.get(f"/api/v1/me/invite-qr.png?code={body['invite_code']}")
    assert not body["qr_url"] and qr.status_code == 503

    # Confirm receipt on shipped order
    prod = db.query(Product).filter_by(cash_price=0, kind="goods", active=True).first()
    u_row = db.get(User, u["id"])
    u_row.flower_balance = 5000
    db.commit()
    o = client.post("/api/v1/orders", headers=headers, json={
        "product_id": prod.id, "quantity": 1,
        "address": {"name": "王阿姨", "phone": "13800000000", "detail": "西湖区1号"}
    }).json()
    order_row = db.get(Order, o["id"])
    order_row.status = "shipped"
    db.commit()
    conf = client.post(f"/api/v1/orders/{o['id']}/confirm", headers=headers)
    assert conf.status_code == 200
    assert conf.json()["status"] == "completed"
    assert conf.json()["completed_at"] is not None


def test_v2_data_sets_banner_photos_without_a_saved_brand(db):
    from app.models import AppSetting
    from app.upgrade_v2_data import run_upgrade_v2_data
    assert db.get(AppSetting, "content:brand") is None
    run_upgrade_v2_data(db)
    banners = db.get(AppSetting, "content:brand").value["content"]["banners"]
    assert [b["image"] for b in banners] == ["banner-bg-community.jpg", "banner-bg-sponsor.jpg", "banner-bg-shop.jpg"]


def test_rollout_v2_basics_only_adds(db):
    from sqlalchemy import select
    from app.models import AppSetting, Season, SeasonEntry
    from app.rollout_v2_basics import run
    from app.upgrade_v2_data import SEASON_THEMES

    user = User(openid="rollout_u", nickname="u")
    db.add(user)
    db.flush()
    before = {e.id: (e.title, e.heat, e.participant_count, e.like_count, e.cover, e.sort_order, e.reward_text)
              for e in db.scalars(select(Event))}
    products = {p.id: (p.price, p.image, p.active) for p in db.scalars(select(Product))}
    gifts = db.get(AppSetting, "home_gifts:1")
    gifts = gifts and gifts.value

    summary = run(db)
    db.commit()

    banners = db.get(AppSetting, "content:brand").value["content"]["banners"]
    assert [b["image"] for b in banners] == ["banner-bg-community.jpg", "banner-bg-sponsor.jpg", "banner-bg-shop.jpg"]
    assert db.get(User, user.id).invite_code
    after = {e.id: e for e in db.scalars(select(Event))}
    assert all((after[i].title, after[i].heat, after[i].participant_count, after[i].like_count, after[i].cover,
                after[i].sort_order, after[i].reward_text) == row for i, row in before.items())
    assert {p.id: (p.price, p.image, p.active) for p in db.scalars(select(Product))} == products
    assert (db.get(AppSetting, "home_gifts:1") and db.get(AppSetting, "home_gifts:1").value) == gifts
    added = [after[i] for _, i, _, _ in summary["events_added"]]
    assert added and all(e.heat == e.participant_count == e.like_count == 0 and not e.is_regular for e in added)
    for e in added:
        assert db.get(SeasonEntry, e.id)
        if e.reward_product:
            assert e.reward_text.endswith(f" · {e.reward_product.price} 朵")
    for season_id, themes in SEASON_THEMES.items():
        if db.get(Season, season_id):
            titles = {e.title for e in after.values() if e.season_id == season_id and db.get(SeasonEntry, e.id)}
            assert {t["title"] for t in themes} - {"冬日全家福专场"} <= titles

    again = run(db)
    assert again["events_added"] == [] and again["invite_codes"] == 0 and again["brand"] == "kept"


def test_rollout_v2_basics_keeps_contests_removed_in_the_admin(db):
    from sqlalchemy import func, select
    from app.models import SeasonEntry
    from app.rollout_v2_basics import run

    first = run(db)
    db.commit()
    _, removed_id, title, _ = first["events_added"][0]
    db.delete(db.get(SeasonEntry, removed_id))  # what the admin's 移除主题赛 does: the event row stays
    db.commit()
    events = db.scalar(select(func.count(Event.id)))

    again = run(db)
    db.commit()
    assert again["events_added"] == []
    assert db.scalar(select(func.count(Event.id))) == events
    assert db.get(SeasonEntry, removed_id) is None
    assert db.scalar(select(func.count(Event.id)).where(Event.title == title)) == 1


def test_rollout_v2_services_are_plain_items(client, db):
    from app.models import ServiceItem
    from app.rollout_v2_basics import add_services

    added = add_services(db)
    db.commit()
    assert len(added) == 12 and add_services(db) == []
    rows = {r["title"]: r for r in client.get("/api/v1/services").json()}
    yu = rows["于教授讲药膳食养"]
    assert yu["demo"] is False and yu["image_url"].endswith("/service-yu.jpg")
    assert rows["田园康养庄园"]["image_url"].endswith("/service-manor.jpg")
    assert all(i.demo_key is None for i in db.query(ServiceItem))


def test_rollout_v2_regular_events(client, db):
    from app.rollout_v2_basics import add_regular_events

    added = add_regular_events(db)
    db.commit()
    assert [t for _, t in added] == ["大秧歌扭起来", "健身养生打卡"] and add_regular_events(db) == []
    regular = client.get("/api/v1/seasons").json()["regular_events"]
    assert {e["title"] for e in regular} >= {"大秧歌扭起来", "健身养生打卡"}
    assert all(e["heat"] == e["participant_count"] == 0 for e in regular if e["title"] in {"大秧歌扭起来", "健身养生打卡"})
    zone = {z["name"]: z["count"] for z in client.get("/api/v1/zones").json()["zones"]}
    events = client.get("/api/v1/events?limit=100").json()
    assert zone and events["total"] >= 2


def _opc_buyer(db, openid):
    u = User(openid=openid, nickname="b", city="", district="", community="", flower_balance=0, growth_value=0)
    db.add(u)
    db.flush()
    return u


def _paid_order(db, user, when, yuan):
    from app.services.opc import record_order_commission

    prod = db.query(Product).first()
    order = Order(user_id=user.id, product_id=prod.id, quantity=1, unit_price=0, total_price=0,
                  status="completed", cash_total=yuan * 100, pay_amount=yuan * 100, created_at=when)
    db.add(order)
    db.flush()
    record_order_commission(db, order)
    db.flush()
    return order


def test_opc_month_gmv_skips_orders_before_binding(db):
    from datetime import UTC, datetime

    from app.services.opc import bind_user_attribution, promoter_month_gmv

    p = Promoter(name="主理人", type="OPC_MANAGER", status="ACTIVE", invite_code="OPCGMV01")
    db.add(p)
    u = _opc_buyer(db, "gmv_buyer")
    _paid_order(db, u, datetime(2025, 12, 3, 4, tzinfo=UTC), 60_000)  # not attributed yet
    bind_user_attribution(db, u.id, "OPCGMV01", now=datetime(2025, 12, 20, tzinfo=UTC))
    _paid_order(db, u, datetime(2025, 12, 21, 4, tzinfo=UTC), 300)
    db.flush()
    assert promoter_month_gmv(db, p.id, "2025-12") == Decimal("300.00")
    [tier] = [t for t in settle_monthly_tiers(db, "2025-12") if t.promoter_id == p.id]
    assert tier.attributed_gmv == Decimal("300.00") and tier.tier == 1


def test_opc_month_gmv_stays_with_the_promoter_of_the_order(db):
    from datetime import UTC, datetime

    from app.services.opc import bind_user_attribution, promoter_month_gmv

    old = Promoter(name="老主理人", type="OPC_MANAGER", status="ACTIVE", invite_code="OPCGMV02")
    new = Promoter(name="新主理人", type="OPC_MANAGER", status="ACTIVE", invite_code="OPCGMV03")
    db.add_all([old, new])
    u = _opc_buyer(db, "gmv_rebinder")
    bind_user_attribution(db, u.id, "OPCGMV02", now=datetime(2025, 11, 1, tzinfo=UTC))
    _paid_order(db, u, datetime(2025, 11, 10, 4, tzinfo=UTC), 500)
    # the attribution lapses (no activity for 12 months), then the user binds another promoter
    bind_user_attribution(db, u.id, "OPCGMV03", now=datetime(2026, 12, 1, tzinfo=UTC))
    _paid_order(db, u, datetime(2026, 12, 2, 4, tzinfo=UTC), 200)
    db.flush()
    assert promoter_month_gmv(db, old.id, "2025-11") == Decimal("500.00")
    assert promoter_month_gmv(db, new.id, "2025-11") == Decimal("0.00")
    assert promoter_month_gmv(db, new.id, "2026-12") == Decimal("200.00")
    assert promoter_month_gmv(db, old.id, "2026-12") == Decimal("0.00")


def test_invite_code_image_is_cached_on_disk(client, monkeypatch, tmp_path):
    """docs/bugs.md #10: a public URL must not call WeChat on every hit, not even
    after a restart (a fresh MiniApi has an empty in-memory cache)."""
    from app.routers import me

    calls = []

    class Api:
        def invite_image(self, code):
            calls.append(code)
            return b"\x89PNG\r\n\x1a\nmock", "image/png"

    monkeypatch.setattr(me, "INVITE_QR_DIR", tmp_path / "invite-qr")
    monkeypatch.setattr(me, "_invite_ready", lambda: True)
    monkeypatch.setattr(me, "mini_api", lambda: Api())
    user = login(client, "cached_inviter")
    code = client.get("/api/v1/me/invite-poster", headers=user).json()["invite_code"]
    path = "/api/v1/me/invite-qr.png?code=" + code
    for _ in range(3):
        r = client.get(path)
        assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert calls == [code]
    assert (tmp_path / "invite-qr" / (code + ".png")).read_bytes().endswith(b"mock")

    # a frozen user's code is refused before the cache is consulted
    uid = client.get("/api/v1/me", headers=user).json()["id"]
    assert client.post(f"/api/v1/admin/users/{uid}/freeze", json={"frozen": True, "reason": "x"}, headers=ADMIN).is_success
    assert client.get(path).status_code == 404
