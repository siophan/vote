import hashlib
import hmac
import json
from urllib.parse import parse_qs

import httpx
import pytest

from app.models import AdminAccount, AppSetting, SmsDelivery
from app.services import sms
from tests.conftest import ADMIN, login
from tests.test_opc_applications import API, DATA, SUBMIT, check

PATH = API + "/admin/sms"
LOG = PATH + "/deliveries"
CONFIG = dict(
    revision=0, enabled=True, sign="测试平台", key_id="TEST_KEY_ID_1122", secret="test-key-for-fixture-only",
    approved=dict(enabled=True, template="SMS_123456", variables={"role": "role"}),
    rejected=dict(enabled=True, template="SMS_234567", variables={"why": "reason"}),
)


@pytest.fixture(autouse=True)
def calls(monkeypatch):
    sent = []

    def capture(url, *, headers, content, timeout):
        assert url == "https://dysmsapi.aliyuncs.com/"
        sent.append((headers, content))
        return httpx.Response(200, json={"Code":"OK", "BizId":"biz-test"})

    monkeypatch.setattr(sms.httpx, "post", capture)
    return sent


def save(client, **extra):
    res = client.put(PATH, headers=ADMIN, json=CONFIG | extra)
    assert res.status_code == 200, res.text
    return res.json()


def test_settings(client, db):
    assert not client.get(PATH, headers=ADMIN).json()["enabled"]
    assert client.get(PATH).status_code == 401
    for change in [dict(sign=" "), dict(secret=""), dict(key_id=""),
                   dict(approved=dict(enabled=True, template="bad", variables={})),
                   dict(approved=dict(enabled=True, template="SMS_123", variables={"why":"reason"}))]:
        assert client.put(PATH, headers=ADMIN, json=CONFIG | change).status_code == 400
    cfg = save(client)
    assert cfg["key_hint"] == "****1122"
    for key in ("key_id", "secret"):
        assert CONFIG[key] not in json.dumps(cfg)
        assert CONFIG[key] not in json.dumps(db.get(AppSetting, sms.KEY).value)
    assert client.put(PATH, headers=ADMIN, json=CONFIG).status_code == 409
    assert save(client, revision=1, key_id="", secret="")["has_key"]
    assert not save(client, revision=2, key_id="", secret="", clear_key=True, enabled=False)["has_key"]
    account = db.get(AdminAccount, 1)
    account.role = "commerce"
    db.commit()
    assert client.get(PATH, headers=ADMIN).status_code == 403
    assert client.get(LOG, headers=ADMIN).status_code == 403
    assert client.put(PATH, headers=ADMIN, json=CONFIG).status_code == 403


def test_approval(client, db, calls):
    save(client)
    user = login(client)
    row = client.post(SUBMIT, json=DATA, headers=user).json()
    progress = API+"/me/opc/applications/OPC_MANAGER"
    assert client.get(progress, headers=user).json()["application"]["sms_status"] == "both"
    assert check(client, row, action="approve").json()["sms_queued"]
    assert client.get(progress, headers=user).json()["application"]["sms_status"] == "accepted"
    assert check(client, row, action="approve").status_code == 409
    entry = client.get(LOG, headers=ADMIN).json()["items"][0]
    assert entry["status"] == "accepted" and entry["biz_id"] == "biz-test"
    assert entry["recipient"] == "130****0000"
    assert client.post(f"{LOG}/{entry['id']}/retry?attempts=1", headers=ADMIN).status_code == 409
    sms.dispatch(db.get_bind(), entry["id"])
    assert len(calls) == 1
    headers, payload = calls[0]
    params = parse_qs(payload.decode())
    assert params["PhoneNumbers"] == [DATA["phone"]]
    assert params["TemplateCode"] == ["SMS_123456"]
    assert json.loads(params["TemplateParam"][0]) == {"role":"主理人"}
    assert headers["x-acs-content-sha256"] == hashlib.sha256(payload).hexdigest()
    auth = headers.pop("Authorization")
    signed = ";".join(sorted(headers))
    canonical = "POST\n/\n\n" + "".join(k+":"+headers[k]+"\n" for k in sorted(headers))
    canonical += "\n" + signed + "\n" + hashlib.sha256(payload).hexdigest()
    msg = "ACS3-HMAC-SHA256\n"+hashlib.sha256(canonical.encode()).hexdigest()
    assert auth.endswith(hmac.new(CONFIG["secret"].encode(), msg.encode(), "sha256").hexdigest())


def test_rejected_retry(client, db, calls, monkeypatch):
    save(client)
    user = login(client)
    row = client.post(SUBMIT, json=DATA, headers=user).json()
    def refusal(*args, **kwargs):
        return httpx.Response(400, json={"Code":"isv.SMS_SIGNATURE_ILLEGAL", "Message":DATA["phone"]})
    with monkeypatch.context() as m:
        m.setattr(sms.httpx, "post", refusal)
        assert check(client, row, action="reject", reason="缺资料").status_code == 200
    entry = client.get(LOG, headers=ADMIN).json()["items"][0]
    assert DATA["phone"] not in json.dumps(entry)
    assert entry["status"] == "failed"
    retry = f"{LOG}/{entry['id']}/retry?attempts=1"
    assert client.post(retry, headers=ADMIN).is_success
    assert client.post(retry, headers=ADMIN).status_code == 409
    assert len(calls) == 1
    params = parse_qs(calls[0][1].decode())
    assert json.loads(params["TemplateParam"][0]) == {"why":"缺资料"}
    assert db.get(SmsDelivery, entry["id"]).attempts == 2


def test_timeout_preserves_grant(client, calls, monkeypatch):
    save(client, rejected=dict(enabled=False, template="", variables={}))
    user = login(client)
    row = client.post(SUBMIT, json=DATA, headers=user).json()
    assert not check(client, row, action="reject", reason="请补充").json()["sms_queued"]
    assert not calls
    def timeout(*args, **kwargs):
        raise httpx.ReadTimeout("no response")
    monkeypatch.setattr(sms.httpx, "post", timeout)
    row = client.post(SUBMIT, json=DATA, headers=user).json()
    assert check(client, row, action="approve").status_code == 200
    assert client.get(API+"/me/opc", headers=user).json()["is_manager"]
    entry = client.get(LOG, headers=ADMIN).json()["items"][0]
    assert entry["status"] == "unknown"
    assert client.post(f"{LOG}/{entry['id']}/retry?attempts=1", headers=ADMIN).status_code == 409


def test_explicit_test_only(client, calls):
    save(client, enabled=False)
    data = dict(phone=DATA["phone"], scene="approved", revision=1)
    assert client.post(PATH+"/test", headers=ADMIN, json=data).status_code == 400
    data["confirm"] = True
    assert client.post(PATH+"/test", headers=ADMIN, json=data).json()["status"] == "accepted"
    assert client.post(PATH+"/test", headers=ADMIN, json=data).status_code == 429
    assert len(calls) == 1
