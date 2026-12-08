from tests.conftest import login


def test_only_five_periods_and_no_categories(client):
    assert client.get("/api/v1/categories").json() == []
    assert client.get("/api/v1/events/summary").json()["category_count"] == 0
    page = client.get("/api/v1/events").json()
    assert page["total"] == 5
    seasons = client.get("/api/v1/seasons").json()["seasons"]
    assert [s["title"] for s in seasons] == ["冬季暖心季","新年开运季","辞旧迎新季","春节欢喜季","元宵团圆季"]
    assert [len(s["entries"]) for s in seasons] == [5,0,0,0,0]
    assert [e["title"] for e in page["items"]] == ["冬日全家福专场","跨年才艺秀","跨年金曲","冬至家宴","新年手作"]
    assert client.get("/api/v1/events",params={"category":"才艺"}).json()["total"] == 0


def test_event_detail_and_404(client):
    eid = client.get("/api/v1/events").json()["items"][0]["id"]
    assert client.get(f"/api/v1/events/{eid}").json()["title"] == "冬日全家福专场"
    r = client.get("/api/v1/events/99999")
    assert r.status_code == 404
    assert r.json() == {"detail": "赛事不存在"}


def test_enroll_gives_no_bonus(client):
    h = login(client)
    before = client.get("/api/v1/events/1").json()["participant_count"]
    r = client.post("/api/v1/events/1/enroll", headers=h).json()
    assert r == {"enrolled": True, "first_time": True, "bonus": 0, "participant_count": before + 1,
                 "flower_balance": 0}
    r = client.post("/api/v1/events/1/enroll", headers=h).json()
    assert r == {"enrolled": True, "first_time": False, "bonus": 0, "participant_count": before + 1,
                 "flower_balance": 0}

    me = client.get("/api/v1/me", headers=h).json()
    assert me["growth_value"] == 0 and me["enrolled_count"] == 1
    assert client.get("/api/v1/events/1", headers=h).json()["enrolled"] is True
    assert client.get("/api/v1/events/1").json()["enrolled"] is False
    enrollments = client.get("/api/v1/me/enrollments", headers=h).json()
    assert [e["id"] for e in enrollments] == [1]
    assert enrollments[0]["enrolled"] is True
    ledger = client.get("/api/v1/flowers/ledger", headers=h).json()
    assert ledger["items"] == []


def test_enroll_requires_auth_and_existing_event(client):
    assert client.post("/api/v1/events/1/enroll").status_code == 401
    h = login(client)
    assert client.post("/api/v1/events/99999/enroll", headers=h).status_code == 404


def test_enroll_many_events_counts_participants_without_flowers(client):
    h = login(client)
    before = {i: client.get(f"/api/v1/events/{i}").json()["participant_count"] for i in (1, 2, 3, 4)}
    bonuses = [client.post(f"/api/v1/events/{i}/enroll", headers=h).json()["bonus"] for i in (1, 2, 3, 4)]
    assert bonuses == [0, 0, 0, 0]
    for i in (1, 2, 3, 4):  # every first enrollment still counts as a participant
        assert client.get(f"/api/v1/events/{i}").json()["participant_count"] == before[i] + 1
    me = client.get("/api/v1/me", headers=h).json()
    assert me["flower_balance"] == 0 and me["growth_value"] == 0 and me["enrolled_count"] == 4
