from datetime import timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import select

from app.deps import CurrentAdmin, DB
from app.errors import bad_request, not_found
from app.models import SmsDelivery, utcnow
from app.services import sms

router = APIRouter(prefix="/admin/sms", tags=["sms"])
Variable = Annotated[str, StringConstraints(pattern=r"^[A-Za-z][A-Za-z0-9_]{0,31}$")]


class Template(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    enabled: bool
    template: str = Field(pattern=r"^(SMS_[0-9]{1,50})?$")
    variables: dict[Variable, Literal["name", "role", "status", "reason"]] = Field(max_length=4)


class SettingsIn(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    revision: int = Field(ge=0)
    enabled: bool
    sign: str = Field(max_length=60)
    approved: Template
    rejected: Template
    key_id: str = Field(default="", pattern=r"^([a-zA-Z0-9_-]{8,128})?$")
    secret: str = Field(default="", max_length=256, repr=False)
    clear_key: bool = False


class TestIn(BaseModel):
    phone: str = Field(pattern=r"^1[3-9][0-9]{9}$")
    scene: Literal["approved", "rejected"]
    revision: int
    confirm: Literal[True]


@router.get("")
def read_settings(_: CurrentAdmin, db: DB):
    return sms.public_config(sms.config(db))


@router.put("")
def save_settings(data: SettingsIn, _: CurrentAdmin, db: DB):
    setting = sms.config(db, lock=True)
    old = setting.value
    if data.revision != old["revision"]:
        raise HTTPException(409, "配置已更新，请刷新后重试")
    cfg = {**old, **data.model_dump(exclude={"key_id", "secret", "clear_key"}), "revision": data.revision+1}
    if data.clear_key:
        if data.enabled or data.key_id or data.secret:
            raise bad_request("请关闭自动发送并清空输入框后删除凭据")
        cfg.pop("credentials", None)
        cfg.pop("key_hint", None)
    elif data.key_id or data.secret:
        if not data.key_id or len(data.secret) < 12 or not data.secret.isascii() or not data.secret.isprintable():
            raise bad_request("请同时填写有效的 AccessKey ID 和 Secret")
        cfg.update(credentials=sms.seal(data.key_id, data.secret), key_hint="****"+data.key_id[-4:])
    if "reason" in data.approved.variables.values():
        raise bad_request("通过模板不能使用驳回原因")
    if data.enabled:
        sms.credentials(cfg)
        if not data.sign or not (data.approved.enabled or data.rejected.enabled):
            raise bad_request("请填写签名，至少启用一种审核通知")
        for template in (data.approved, data.rejected):
            if template.enabled and not template.template:
                raise bad_request("请填写已启用的模板 CODE")
    setting.value = cfg
    db.commit()
    return sms.public_config(cfg)


@router.get("/deliveries")
def deliveries(_: CurrentAdmin, db: DB, offset: int = Query(0, ge=0)):
    rows = db.scalars(select(SmsDelivery).order_by(SmsDelivery.id.desc()).offset(offset).limit(21)).all()
    return {"more": len(rows) > 20, "items": [
        dict(id=r.id, application_id=r.application_id, scene=r.scene, recipient=r.recipient,
             template=r.template, status=r.status, attempts=r.attempts, result=r.result,
             biz_id=r.biz_id, updated_at=r.updated_at) for r in rows[:20]
    ]}


@router.post("/test")
def send_test(data: TestIn, _: CurrentAdmin, db: DB):
    cfg = sms.config(db, lock=True).value
    if cfg["revision"] != data.revision:
        raise HTTPException(409, "请刷新后重试")
    sms.credentials(cfg)
    template = cfg[data.scene]["template"]
    if not cfg["sign"] or not template:
        raise bad_request("请先保存签名和对应的模板 CODE")
    recent = db.scalar(select(SmsDelivery.id).where(
        SmsDelivery.application_id.is_(None), SmsDelivery.created_at > utcnow()-timedelta(minutes=1)
    ).limit(1))
    if recent:
        raise HTTPException(429, "请间隔一分钟再发送测试短信")
    row = SmsDelivery(scene=data.scene, recipient=sms.mask(data.phone), template=template, status="queued")
    db.add(row)
    db.commit()
    sms.dispatch(db.get_bind(), row.id, test_phone=data.phone)
    db.refresh(row)
    return {"status": row.status, "result": row.result}


@router.post("/deliveries/{delivery_id}/retry")
def retry(delivery_id: int, attempts: int, tasks: BackgroundTasks, _: CurrentAdmin, db: DB):
    row = db.scalar(select(SmsDelivery).where(SmsDelivery.id == delivery_id).with_for_update())
    if not row:
        raise not_found("未找到发送记录")
    if not row.application_id or row.attempts != attempts or row.status not in ("failed", "queued"):
        raise HTTPException(409, "该记录不可重发，请刷新查看")
    if row.status == "queued" and row.updated_at.timestamp() > utcnow().timestamp()-60:
        raise HTTPException(409, "正在排队，请稍后刷新")
    cfg = sms.config(db)
    if not sms.enabled(cfg, row.scene):
        raise bad_request("请先开启对应通知")
    sms.credentials(cfg)
    row.status, row.result = "queued", None
    row.updated_at = utcnow()
    db.commit()
    tasks.add_task(sms.dispatch, db.get_bind(), row.id)
    return {"status": "queued"}
