"""End-to-end smoke test of the API, following the mini-program's call sequence.

Checks that every field the mini-program pages read is present. Requires a running
server with WECHAT_MOCK_LOGIN=true. Creates throwaway users (random dev_openid).

The cash mall section needs WECHAT_PAY_MODE=mock (skipped with a note in off mode or when
/shop/config is missing); it creates a throwaway cash product through the admin API and takes it
off the shelf again at the end.

Needs an operator console account (create one: `uv run python -m app.admin_cli create <name>`).

Usage: SMOKE_ADMIN_PASSWORD=... python3 scripts/smoke_api.py [--base http://127.0.0.1:8001/api/v1] [--admin-user NAME]
"""
import argparse
import json
import os
import random
import string
import sys
import urllib.error
import urllib.parse
import urllib.request

FIELDS = {
    "user": ["id", "nickname", "avatar_url", "city", "district", "community", "flower_balance", "growth_value",
             "level_name", "next_level_name", "next_level_value", "enrolled_count", "submission_count"],
    "event": ["id", "title", "category", "desc", "geo", "status_text", "emoji", "icon_key", "cover_url", "heat",
              "participant_count", "like_count", "flower_count", "voting_ends_at", "reward_text", "ai_allowed", "ai_label", "track", "video_status",
              "enrolled"],
    "submission": ["id", "event_id", "event_title", "title", "description", "video_url", "finder_user_name", "feed_id",
                   "feed_token", "status", "reject_reason", "like_count", "flower_count", "liked", "rank", "author",
                   "created_at"],
    "author": ["id", "nickname", "avatar_url", "city"],
    "ledger": ["id", "delta", "reason", "reason_text", "balance_after", "created_at"],
    "product": ["id", "name", "subtitle", "reward_desc", "category", "kind", "price", "image_url", "stock", "featured"],
    "order": ["id", "product", "quantity", "total_price", "status", "status_text", "address", "tracking_no",
              "created_at"],
    "cash_order": ["cash_total", "deduct_cash", "deduct_flowers", "pay_amount", "expire_at", "paid_at"],
    "ranking": ["rank", "submission_id", "author_id", "title", "event_title", "author_nickname", "author_avatar_url", "city",
                "like_count", "flower_count"],
    "like": ["already_liked", "like_count", "liker_bonus", "flower_balance"],
}

failures = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        failures.append(msg)


def has_fields(obj, kind):
    missing = [f for f in FIELDS[kind] if f not in obj]
    check(not missing, f"{kind} fields" + (f" missing {missing}" if missing else ""))


class Client:
    def __init__(self, base, token=None):
        self.base, self.token = base, token

    def call(self, method, path, body=None, expect=200):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + urllib.parse.quote(path, safe="/?=&"), data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if self.token:
            req.add_header("Authorization", "Bearer " + self.token)
        try:
            with urllib.request.urlopen(req) as res:
                status, payload = res.status, json.loads(res.read() or b"null")
        except urllib.error.HTTPError as err:
            status, payload = err.code, json.loads(err.read() or b"null")
        check(status == expect, f"{method} {path} -> {status} (want {expect})"
              + ("" if status == expect else f" {payload}"))
        if status != expect:
            sys.exit(f"Unexpected HTTP status for {method} {path}, stopping before dependent steps")
        return payload


def login(base, tag):
    openid = "smoke_" + tag + "_" + "".join(random.choices(string.ascii_lowercase, k=8))
    res = Client(base).call("POST", "/auth/login", {"code": "smoke", "dev_openid": openid})
    has_fields(res["user"], "user")
    return Client(base, res["token"]), res["user"]


def probe(base, path):
    """GET without recording a failure: (status, payload), or (None, None) when unreachable."""
    try:
        with urllib.request.urlopen(base + path) as res:
            return res.status, json.loads(res.read() or b"null")
    except urllib.error.HTTPError as err:
        return err.code, None
    except urllib.error.URLError:
        return None, None


def cash_mall(base, admin):
    status, shop = probe(base, "/shop/config")
    if status != 200 or not isinstance(shop, dict) or "flower_rate" not in shop:
        print(f"  skip /shop/config unavailable ({status}): cash mall section not run")
        return
    if not shop.get("cash_pay_enabled"):
        print("  skip cash sales disabled (WECHAT_PAY_MODE=off): cash mall section not run")
        return
    rate = shop["flower_rate"]
    check(isinstance(rate, int) and 1 <= rate <= 10000, f"flower_rate {rate}")
    # price 50.00 yuan, flowers may cover up to 10.00 yuan
    cash_price, max_deduct = 5000, 1000
    name = "smoke现金商品" + "".join(random.choices(string.ascii_lowercase, k=6))
    created = admin.call("POST", "/admin/products", {
        "name": name, "category": "暖心日用", "kind": "goods", "price": 0,
        "cash_price": cash_price, "max_deduct_cash": max_deduct, "stock": 5})
    product_id = created["id"]
    try:
        carl, carl_user = login(base, "carl")
        address = {"name": "张桂香", "phone": "13800000000", "province": "浙江省", "city": "杭州市",
                   "district": "西湖区", "detail": "翠苑一区 1 幢"}
        flowers = 3 * rate  # worth 3.00 yuan
        admin.call("POST", f"/admin/users/{carl_user['id']}/flowers", {"delta": flowers, "note": "smoke 现金抵扣"})
        carl.call("POST", "/orders", {"product_id": product_id, "quantity": 2, "address": address}, expect=400)
        carl.call("POST", "/orders", {"product_id": product_id}, expect=400)  # needs an address
        quote = carl.call("POST", "/orders/quote", {"product_id": product_id, "use_flowers": True})
        check(quote["deduct_cash"] == 300 and quote["deduct_flowers"] == flowers
              and quote["pay_amount"] == cash_price - 300, f"quote {quote}")
        checkout = {"product_id": product_id, "address": address, "use_flowers": True, "expected_quote": quote}
        stale = dict(quote, pay_amount=quote["pay_amount"] - 1)
        carl.call("POST", "/orders", dict(checkout, expected_quote=stale), expect=409)
        order = carl.call("POST", "/orders", checkout)
        has_fields(order, "order")
        has_fields(order, "cash_order")
        check(order["status"] == "pending_payment" and order["pay_amount"] == cash_price - 300, f"pending {order}")
        check(carl.call("GET", "/me")["flower_balance"] == 0, "flowers deducted at order time")
        carl.call("POST", "/orders", checkout, expect=400)  # one pending each
        params = carl.call("POST", f"/orders/{order['id']}/pay")
        check(params["mock"] is True, f"pay params are mock {params}")
        paid = carl.call("POST", f"/pay/mock/{order['id']}/succeed")
        check(paid["status"] == "pending_shipment" and paid["paid_at"], f"paid -> {paid['status']}")
        cancelled = carl.call("POST", f"/orders/{order['id']}/cancel")
        check(cancelled["status"] == "refunded", f"cancel refunds a paid order -> {cancelled['status']}")
        check(carl.call("GET", "/me")["flower_balance"] == flowers, "flowers returned after refund")
        reasons = {e["reason"] for e in carl.call("GET", "/flowers/ledger")["items"]}
        check({"cash_deduct", "refund"} <= reasons, f"cash ledger reasons {sorted(reasons)}")
    finally:
        admin.call("PATCH", f"/admin/products/{product_id}", {"active": False})


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:8001/api/v1")
    ap.add_argument("--admin-user", default="admin")
    args = ap.parse_args()
    base = args.base
    password = os.environ.get("SMOKE_ADMIN_PASSWORD")
    if not password:
        sys.exit("set SMOKE_ADMIN_PASSWORD to the password of --admin-user")

    print("[admin login]")
    Client(base).call("POST", "/admin/auth/login", {"username": args.admin_user, "password": password + "-wrong"},
                      expect=401)
    session = Client(base).call("POST", "/admin/auth/login", {"username": args.admin_user, "password": password})
    admin = Client(base, session["token"])
    check(admin.call("GET", "/admin/me")["username"] == args.admin_user, "admin /me")

    print("[public catalog]")
    anon = Client(base)
    anon.call("GET", "/health")
    calendar = anon.call("GET", "/seasons")
    seasons = calendar.get("seasons", [])
    regular = calendar.get("regular_events", [])
    check(bool(seasons), f"published seasons: {len(seasons)}")
    check(all(e["is_regular"] for e in regular), f"regular events: {len(regular)}")
    items = [e for e in calendar.get("events", []) + regular if e.get("registration_open")]
    if not items:
        sys.exit("No event currently accepts registration. Open a test event in the isolated database.")
    has_fields(items[0], "event")
    special_status, special = probe(base, "/yangge")
    if special_status == 404:
        print("  skip unpublished yangge campaign")
    else:
        check(special_status == 200 and len((special or {}).get("periods", [])) == 4, "independent yangge schedule")
    products = anon.call("GET", "/products?storefront=true")
    check(bool(products), "storefront offers")
    if products:
        has_fields(products[0], "product")
    if not items[0].get("cover_url"):
        sys.exit("Missing cover for the first open event")
    req = urllib.request.Request(items[0]["cover_url"], method="HEAD")
    try:
        with urllib.request.urlopen(req) as r:
            check(r.status == 200, "event cover image served")
    except urllib.error.HTTPError as e:
        check(False, f"event cover image served ({e.code})")

    print("[author: enroll + submit]")
    alice, alice_user = login(base, "alice")
    alice.call("PATCH", "/me", {"nickname": "桂香阿姨", "city": "杭州市", "district": "西湖区", "community": "翠苑一区"})
    event_id = items[0]["id"]
    first = alice.call("POST", f"/events/{event_id}/enroll")
    check(first["first_time"] is True, "first enroll")
    again = alice.call("POST", f"/events/{event_id}/enroll")
    check(again["first_time"] is False and again["bonus"] == 0, "re-enroll is not a first time")
    check(alice.call("GET", f"/events/{event_id}")["enrolled"] is True, "event.enrolled true for author")
    alice.call("POST", "/submissions", {"event_id": event_id, "title": "x", "video_url": "https://example.com/v"}, expect=400)
    link = "https://weixin.qq.com/sph/smoke" + "".join(random.choices(string.ascii_letters, k=10))
    sub = alice.call("POST", "/submissions", {"event_id": event_id, "title": "二胡《赛马》", "description": "老周的二胡",
                                              "video_url": link})
    has_fields(sub, "submission")
    has_fields(sub["author"], "author")
    check(sub["status"] == "pending", "submission pending")
    other_event = items[1]["id"] if len(items) > 1 else event_id
    alice.call("POST", "/submissions", {"event_id": other_event, "title": "同一条", "video_url": link}, expect=400)
    check(len(alice.call("GET", "/me/submissions")) == 1, "me/submissions lists it (duplicate video blocked)")
    check(len(alice.call("GET", "/me/enrollments")) >= 1, "me/enrollments")

    print("[admin review]")
    Client(base).call("GET", "/admin/submissions?status=pending", expect=401)
    pend = admin.call("GET", "/admin/submissions?status=pending")
    check(any(s["id"] == sub["id"] for s in pend["items"]), "pending list has submission")
    admin.call("POST", f"/admin/submissions/{sub['id']}/review", {"action": "approve"}, expect=400)  # needs 视频号 info
    approved = admin.call("POST", f"/admin/submissions/{sub['id']}/review",
                          {"action": "approve", "finder_user_name": "sphTest", "feed_id": "export/" + link[-10:],
                           "feed_token": "smoke-" + link[-10:]})
    check(approved["status"] == "approved", "approved")

    print("[fans: like]")
    bob, bob_user = login(base, "bob")
    carol, _ = login(base, "carol")
    bob.call("POST", f"/submissions/{sub['id']}/flowers", {"count": 5}, expect=400)  # gifting retired
    alice.call("POST", f"/submissions/{sub['id']}/like", {}, expect=400)  # own work
    author_before = alice.call("GET", "/me")["flower_balance"]
    liked = bob.call("POST", f"/submissions/{sub['id']}/like", {})
    has_fields(liked, "like")
    check(liked["already_liked"] is False and liked["like_count"] == 1, f"first like -> {liked}")
    again = bob.call("POST", f"/submissions/{sub['id']}/like", {})
    check(again["already_liked"] is True and again["like_count"] == 1, f"repeat like is a no-op -> {again}")
    shared = carol.call("POST", f"/submissions/{sub['id']}/like", {"from_user_id": bob_user["id"]})
    check(shared["like_count"] == 2, f"like via share link -> {shared}")
    check(alice.call("GET", "/me")["flower_balance"] > author_before, "author rewarded for likes")
    check(bob.call("GET", f"/submissions/{sub['id']}")["liked"] is True, "submission.liked for liker")
    works = anon.call("GET", f"/events/{event_id}/submissions")
    mine = [w for w in works["items"] if w["id"] == sub["id"]]
    check(len(mine) == 1 and mine[0]["like_count"] == 2 and mine[0]["rank"] >= 1, "approved work ranked on event")
    ranks = anon.call("GET", "/rankings?city=杭州市&limit=20")
    check(any(r["submission_id"] == sub["id"] for r in ranks), "rankings by city include work")
    if ranks:
        has_fields(ranks[0], "ranking")
    by_event = anon.call("GET", f"/rankings?event_id={event_id}&limit=100")
    check(all(r["event_title"] == items[0]["title"] for r in by_event), "rankings filtered by event")

    print("[mall]")
    all_products = anon.call("GET", "/products")
    available = [p for p in all_products if p["stock"] > 0 and p["price"] > 0 and not p["cash_price"]]
    goods = min((p for p in available if p["kind"] == "goods"), key=lambda p: p["price"], default=None)
    charity = next((p for p in available if p["kind"] == "charity"), None)
    if not goods or not charity:
        sys.exit("Need one stocked flower product and one active charity project in the test database")
    address = {"name": "张桂香", "phone": "13800000000", "province": "浙江省", "city": "杭州市",
               "district": "西湖区", "detail": "翠苑一区 1 幢"}
    earned = alice.call("GET", "/me")["flower_balance"]
    check(earned < goods["price"], f"likes alone do not buy goods ({earned})")
    alice.call("POST", "/orders", {"product_id": goods["id"], "address": address}, expect=400)  # earned < price
    # top up to one short of goods + charity: both fit separately, a second goods order does not
    bal = goods["price"] + charity["price"] - 1
    admin.call("POST", f"/admin/users/{alice_user['id']}/flowers", {"delta": bal - earned, "note": "smoke 充值"})
    check(alice.call("GET", "/me")["flower_balance"] == bal, f"balance after top-up {bal}")
    alice.call("POST", "/orders", {"product_id": goods["id"]}, expect=400)  # goods needs address
    order = alice.call("POST", "/orders", {"product_id": goods["id"], "address": address})
    has_fields(order, "order")
    check(order["status"] == "pending_shipment", "goods order pending_shipment")
    check(alice.call("GET", "/me")["flower_balance"] == bal - goods["price"], "redeem deducted")
    cancelled = alice.call("POST", f"/orders/{order['id']}/cancel")
    check(cancelled["status"] == "cancelled", "cancelled")
    check(alice.call("GET", "/me")["flower_balance"] == bal, "refund restored balance")
    alice.call("POST", f"/orders/{order['id']}/cancel", expect=400)
    donation = {"product_id": charity["id"], "expected_price": charity["price"], "request_id": "smoke-donation"}
    alice.call("POST", "/orders", dict(donation, expected_price=charity["price"] + 1), expect=409)
    order2 = alice.call("POST", "/orders", donation)
    check(alice.call("POST", "/orders", donation)["id"] == order2["id"], "one order per donation")
    check(order2["status"] == "completed" and order2["address"] is None, "charity order completed")
    order3 = alice.call("POST", "/orders", {"product_id": goods["id"], "address": address}, expect=400)  # price - 1 left
    check(len(alice.call("GET", "/me/orders")) == 2, "me/orders lists 2")
    shipped = admin.call("POST", f"/admin/orders/{order2['id']}/ship", {"tracking_no": "SF123"}, expect=400)

    print("[cash mall]")
    cash_mall(base, admin)

    print("[admin console APIs]")
    stats = admin.call("GET", "/admin/stats")
    check(set(stats) >= {"pending_submissions", "pending_shipments", "users_today", "flowers_today",
                          "likes_today", "risk_pending", "refund_abnormal"}, f"stats {stats}")
    found = admin.call("GET", f"/admin/users?q={alice_user['id']}")
    check(any(u["id"] == alice_user["id"] for u in found["items"]), "admin user search by id")
    adj = admin.call("POST", f"/admin/users/{alice_user['id']}/flowers", {"delta": 5, "note": "smoke 补发"})
    check(adj["flower_balance"] == bal - charity["price"] + 5, "admin adjust +5")
    check(admin.call("GET", f"/admin/events?q={items[0]['title']}")["total"] >= 1, "admin events search")
    page = urllib.request.urlopen(base.replace("/api/v1", "") + "/admin/")
    check(page.status == 200 and b"app.js" in page.read(), "admin console served at /admin/")

    print("[ledger]")
    ledger = alice.call("GET", "/flowers/ledger?page=1&page_size=30")
    check("balance" in ledger and "total" in ledger, "ledger envelope")
    if not ledger.get("items"):
        sys.exit("Expected ledger entries after orders and adjustments")
    has_fields(ledger["items"][0], "ledger")
    reasons = {e["reason"] for e in ledger["items"]}
    check({"upload_reward", "like_received", "redeem", "refund", "admin_adjust"} <= reasons,
          f"ledger reasons {sorted(reasons)}")

    print()
    if failures:
        print(f"{len(failures)} FAILED")
        sys.exit(1)
    print("ALL OK")


if __name__ == "__main__":
    main()
