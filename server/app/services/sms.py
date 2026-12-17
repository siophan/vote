"""Aliyun domestic SMS (SendSms, ACS3). Store decisions separately from delivery results."""
import base64
import hashlib
import hmac
import json
import logging
import re
import secrets
from urllib.parse import urlencode

import httpx
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.errors import bad_request
from app.models import AppSetting, OpcApplication, SmsDelivery, utcnow
from app.services.common import insert_ignore

KEY = "sms:aliyun"
HOST = "dysmsapi.aliyuncs.com"
DEFAULT = {
    "revision": 0, "enabled": False, "sign": "",
    "approved": {"enabled": False, "template": "", "variables": {}},
    "rejected": {"enabled": False, "template": "", "variables": {}},
}
log = logging.getLogger(__name__)


def config(db: Session, *, lock=False):
    if not lock:
        setting = db.get(AppSetting, KEY)
        return setting.value if setting else DEFAULT
    db.execute(insert_ignore(db, AppSetting).values(key=KEY, value=DEFAULT)
               .on_conflict_do_nothing(index_elements=["key"]))
    return db.scalar(select(AppSetting).where(AppSetting.key == KEY).with_for_update()
                     .execution_options(populate_existing=True))


def _cipher():
    settings = get_settings()
    key = settings.SMS_ENCRYPTION_KEY or settings.JWT_SECRET
    if len(key) < 32 or key == "please-change-me-to-a-long-random-string":
        raise bad_request("请先在服务端设置至少 32 位的随机 SMS_ENCRYPTION_KEY")
    derived = hmac.digest(key.encode(), b"linghuali:aliyun-sms:v1", "sha256")
    return Fernet(base64.urlsafe_b64encode(derived))


def seal(key_id, secret):
    return _cipher().encrypt(json.dumps([key_id, secret]).encode()).decode()


def credentials(cfg):
    if not cfg.get("credentials"):
        raise bad_request("请先配置阿里云 AccessKey")
    try:
        return json.loads(_cipher().decrypt(cfg["credentials"].encode()))
    except InvalidToken:
        raise bad_request("凭据解密失败，请重新填写并保存 AccessKey") from None


def public_config(cfg):
    return {**{key: cfg[key] for key in DEFAULT}, "has_key": bool(cfg.get("credentials")),
            "key_hint": cfg.get("key_hint", "")}


def enabled(cfg, scene):
    return cfg["enabled"] and cfg[scene]["enabled"]


def mask(phone):
    return phone[:3] + "****" + phone[-4:]


def send(cfg, scene, phone, values, out_id):
    key_id, secret = credentials(cfg)
    template = cfg[scene]
    params = {key: values[source] for key, source in template["variables"].items()}
    fields = {"PhoneNumbers": phone, "SignName": cfg["sign"], "TemplateCode": template["template"],
              "OutId": out_id}
    if params:
        fields["TemplateParam"] = json.dumps(params, ensure_ascii=False, separators=(",", ":"))
    # Put business fields in the form body so HTTP request logs never include the recipient.
    payload = urlencode(fields).encode()
    digest = hashlib.sha256(payload).hexdigest()
    headers = {
        "content-type": "application/x-www-form-urlencoded",
        "host": HOST,
        "x-acs-action": "SendSms",
        "x-acs-content-sha256": digest,
        "x-acs-date": utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
        "x-acs-signature-nonce": secrets.token_hex(16),
        "x-acs-version": "2017-05-25",
    }
    names = ";".join(sorted(headers))
    lines = "".join(f"{key}:{headers[key]}\n" for key in sorted(headers))
    canonical = f"POST\n/\n\n{lines}\n{names}\n{digest}"
    message = "ACS3-HMAC-SHA256\n" + hashlib.sha256(canonical.encode()).hexdigest()
    signature = hmac.digest(secret.encode(), message.encode(), "sha256").hex()
    headers["Authorization"] = (
        f"ACS3-HMAC-SHA256 Credential={key_id},SignedHeaders={names},Signature={signature}"
    )
    response = httpx.post(f"https://{HOST}/", headers=headers, content=payload, timeout=6.0)
    body = response.json()
    code = body.get("Code")
    if response.is_success and code == "OK":
        return "accepted", "OK", str(body.get("BizId") or "")[:128]
    # Only a definite refusal can be retried. Never log raw provider responses.
    if (response.status_code < 500 and isinstance(code, str) and code != "OK"
            and re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,127}", code)):
        return "failed", code, None
    return "unknown", "UNCONFIRMED", None


def enqueue(db, row):
    cfg = config(db)
    if not enabled(cfg, row.status):
        return None
    delivery = SmsDelivery(application_id=row.id, scene=row.status, recipient=mask(row.phone),
                           template=cfg[row.status]["template"], status="queued")
    db.add(delivery)
    return delivery


def dispatch(engine, delivery_id, *, test_phone=None):
    """Called after commit, using a fresh session. Never replay an ambiguous attempt."""
    try:
        with Session(engine, expire_on_commit=False) as db:
            claimed = db.execute(update(SmsDelivery).where(
                SmsDelivery.id == delivery_id, SmsDelivery.status == "queued"
            ).values(status="sending", attempts=SmsDelivery.attempts + 1))
            if not claimed.rowcount:
                return
            item = db.get(SmsDelivery, delivery_id)
            cfg = config(db)
            scene = item.scene
            if test_phone:
                phone = test_phone
                values = {"name": "测试用户", "role": "主理人", "reason": "请补充申请资料"}
            else:
                app = db.get(OpcApplication, item.application_id)
                if not app:
                    return
                newer = db.scalar(select(OpcApplication.id).where(
                    OpcApplication.user_id == app.user_id, OpcApplication.type == app.type,
                    OpcApplication.id > app.id).limit(1))
                if not enabled(cfg, scene) or newer or app.status != scene:
                    item.status, item.result = "skipped", "DISABLED_OR_SUPERSEDED"
                    db.commit()
                    return
                phone = app.phone
                values = {"name": app.real_name, "role": "主理人" if app.type == "OPC_MANAGER" else "渠道服务商",
                          "reason": " ".join((app.reason or "").split())}
            values["status"] = "已通过" if scene == "approved" else "已驳回"
            item.template = cfg[scene]["template"]
            db.commit()
            try:
                item.status, item.result, item.biz_id = send(
                    cfg, scene, phone, values, f"lh{item.id}-{item.attempts}"
                )
            except httpx.TimeoutException:
                item.status, item.result = "unknown", "TIMEOUT"
            except Exception:
                item.status, item.result = "unknown", "UNCONFIRMED"
            db.commit()
    except Exception:
        log.error("SMS delivery %s requires manual verification", delivery_id)
