from datetime import timedelta

from app.models import PlaybackError, utcnow
from tests.conftest import ADMIN, approve, login, submit


DESK = "/api/v1/admin/work-desk"
REPORT = dict(environment="release", platform="ios", code="1416106",
              app_version="1.0.4", wechat_version="8.0.63")


def test_anonymous_playback_reports_are_admin_only_and_bounded(client, db):
    key = submit(client, login(client)).json()["id"]
    work = f"/api/v1/submissions/{key}"
    url = work + "/playback-error"
    detail = f"{DESK}/{key}"
    assert client.post(url, json=REPORT).status_code == 404
    approve(client, key)
    before = client.get(detail, headers=ADMIN).json()
    assert before["playback_errors"] == []
    assert client.post(url, json=REPORT).status_code == 204
    assert client.get(detail).status_code in (401, 403)
    assert "playback_errors" not in client.get(work).json()
    after = client.get(detail, headers=ADMIN).json()
    reports = after.pop("playback_errors")
    before.pop("playback_errors")
    assert before == after
    assert len(reports) == 1 and reports[0]["at"]
    assert reports[0] == dict(REPORT, at=reports[0]["at"])
    assert client.post(url, json=REPORT).status_code == 204
    assert client.get(detail, headers=ADMIN).json()["playback_errors"] == reports
    recent = DESK + "?status=playback"
    assert client.get(recent, headers=ADMIN).json()["total"] == 1
    row = db.get(PlaybackError, (key, "release", "ios"))
    row.reported_at = utcnow() - timedelta(days=2)
    db.commit()
    assert client.get(recent, headers=ADMIN).json()["total"] == 0
    assert client.post(url, json=dict(REPORT, code="-7")).status_code == 204
    assert client.post(url, json=dict(REPORT, environment="trial", code="unknown")).status_code == 204
    assert client.post(url, json=dict(REPORT, platform="android", code="missing_token")).status_code == 204
    reports = client.get(detail, headers=ADMIN).json()["playback_errors"]
    assert len(reports) == 3 and {r["code"] for r in reports} == {"-7", "unknown", "missing_token"}
    assert client.get(recent, headers=ADMIN).json()["total"] == 1
    assert client.post("/api/v1/admin/works/batch", headers=ADMIN, json={
        "items": [dict(id=key, revision=after["revision"])], "action": "hide", "note": "暂停展示"
    }).is_success
    assert client.post(url, json=REPORT).status_code == 404


def test_diagnostic_rejects_unstructured_or_private_data(client):
    key = submit(client, login(client)).json()["id"]
    approve(client, key)
    for change in [dict(code="token/secret"), dict(message="raw"), dict(feed_token="private"),
                   dict(platform="ipad user"), dict(environment="bad"), dict(code="01234567890"),
                   dict(wechat_version="username"), dict(app_version="https://example.org")]:
        response = client.post(f"/api/v1/submissions/{key}/playback-error", json={**REPORT, **change})
        assert response.status_code == 400
    assert client.get(f"{DESK}/{key}", headers=ADMIN).json()["playback_errors"] == []
