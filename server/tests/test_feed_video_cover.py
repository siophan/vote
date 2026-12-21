from app.models import Submission
from tests.conftest import ADMIN, approve, login, submit

B = "/api/v1"
REAL = "export/UzFfAgtgekIEAQAAAAAA2iwoX6_wdgAAAAstQy6ubaLX4KH"


def test_feed_returns_playable_token_only(client, db):
    user = login(client)
    good = submit(client, user).json()["id"]
    legacy = submit(client, user).json()["id"]
    approve(client, good, feed_token=REAL)
    approve(client, legacy)
    # Rows saved before the check below may hold a pasted share link.
    db.get(Submission, legacy).feed_token = "token/https://weixin.qq.com/sph/AbCdEf"
    db.commit()
    tokens = {w["id"]: w["feed_token"] for w in client.get(B + "/works/feed").json()}
    assert tokens == {good: "token/" + REAL, legacy: None}


def test_review_and_patch_reject_share_links_as_token(client):
    user = login(client)
    sid = submit(client, user).json()["id"]
    for bad in ("https://weixin.qq.com/sph/AbCdEf", "token/https://weixin.qq.com/sph/AbCdEf",
                "weixin.qq.com/sph/AbCdEf", "HTTPS://channels.weixin.qq.com/x"):
        r = client.post(f"{B}/admin/submissions/{sid}/review", json={"action": "approve", "feed_token": bad},
                        headers=ADMIN)
        assert r.status_code == 400 and "播放凭证" in r.json()["detail"], (bad, r.text)
    approve(client, sid, feed_token=REAL)
    r = client.patch(f"{B}/admin/submissions/{sid}", json={"feed_token": "https://weixin.qq.com/sph/X"}, headers=ADMIN)
    assert r.status_code == 400
