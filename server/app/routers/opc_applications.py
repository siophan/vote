"""OPC onboarding. Each review and its identity grant commit together."""
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field, StringConstraints
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.deps import CurrentAdmin, CurrentUser, DB
from app.errors import bad_request, not_found
from app.models import AdminAccount, OpcApplication, Promoter, SmsDelivery, User, utcnow
from app.services import sms
from app.services.common import insert_ignore
from app.services.ledger import lock_user
from app.services.opc import generate_promoter_code

router = APIRouter()
Role = Literal["OPC_MANAGER", "CHANNEL_CENTER"]
Status = Literal["pending", "approved", "rejected"]
Region = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]


class ApplicationIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    type: Role
    real_name: str = Field(min_length=1, max_length=40)
    phone: str = Field(pattern=r"^1[3-9][0-9]{9}$")
    region: list[Region] = Field(min_length=3, max_length=3)
    community: str = Field(min_length=1, max_length=100)
    direction: Literal["社区服务", "文化活动", "健康养生", "邻里互助", "好物分享"]
    note: str = Field(default="", max_length=500)


class ReviewIn(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")
    action: Literal["approve", "reject"]
    reason: str = Field(default="", max_length=300)
    name: str | None = Field(default=None, min_length=1, max_length=80)
    channel_center_id: int | None = Field(default=None, gt=0)


def _latest(db: Session, user_id: int, role: str):
    return db.scalar(select(OpcApplication).where(
        OpcApplication.user_id == user_id, OpcApplication.type == role
    ).order_by(OpcApplication.id.desc()).limit(1))


def _summary(row):
    return dict(id=row.id, type=row.type, status=row.status, created_at=row.created_at,
                reviewed_at=row.reviewed_at, reason=row.reason, promoter_id=row.promoter_id)


def _details(row):
    return dict(_summary(row), user_id=row.user_id, real_name=row.real_name, phone=row.phone,
                region=row.region, community=row.community, direction=row.direction, note=row.note)


def dashboard_applications(db: Session, user_id: int) -> dict:
    return {role: _summary(row) for role in ("OPC_MANAGER", "CHANNEL_CENTER")
            if (row := _latest(db, user_id, role))}


def _check_role(db: Session, user: User, role: str):
    if user.deleted_at or user.frozen:
        raise bad_request("该账号已注销或被冻结，暂时无法开通")
    if db.scalar(select(Promoter.id).where(Promoter.user_id == user.id, Promoter.type == role)):
        raise HTTPException(409, "已有该身份，请到身份中心查看或联系客服")


def check_new_role(db: Session, user_id: int, role: str) -> None:
    # Same user lock for applications, manual grants, approval and account deletion.
    if not db.get(User, user_id):
        raise bad_request("关联用户不存在")
    user = lock_user(db, user_id)
    _check_role(db, user, role)
    latest = _latest(db, user_id, role)
    if latest and latest.status == "pending":
        raise HTTPException(409, "该身份已提交申请，请查看审核进度")


@router.post("/opc/applications")
def submit_application(data: ApplicationIn, user: CurrentUser, db: DB):
    check_new_role(db, user.id, data.type)
    row = OpcApplication(user_id=user.id, **data.model_dump())
    db.add(row)
    db.commit()
    return _summary(row)


@router.get("/me/opc/applications/{role}")
def my_application(role: Role, user: CurrentUser, db: DB):
    row = _latest(db, user.id, role)
    if not row:
        return {"application": None}
    if row.status == "pending":
        cfg = sms.config(db)
        scenes = [key for key in ("approved", "rejected") if sms.enabled(cfg, key)]
        notification = "both" if len(scenes) == 2 else next(iter(scenes), None)
    else:
        notification = db.scalar(select(SmsDelivery.status).where(SmsDelivery.application_id == row.id))
    return {"application": dict(_details(row), sms_status=notification)}


@router.get("/admin/opc/applications")
def applications(_: CurrentAdmin, db: DB, status: Status | None = None, type: Role | None = None,
                 offset: int = Query(0, ge=0), limit: int = Query(20, ge=1, le=100)):
    filters = []
    if type:
        filters.append(OpcApplication.type == type)
    counts = dict(db.execute(select(OpcApplication.status, func.count()).where(*filters)
                             .group_by(OpcApplication.status)).all())
    if status:
        filters.append(OpcApplication.status == status)
    stmt = (select(OpcApplication, User.nickname).join(User, User.id == OpcApplication.user_id)
            .where(*filters).order_by(OpcApplication.id.desc()).offset(offset).limit(limit))
    items = [dict(_summary(row), user_id=row.user_id, nickname=nickname,
                  phone=row.phone[:3] + "****" + row.phone[-4:], direction=row.direction,
                  city=row.region[1]) for row, nickname in db.execute(stmt)]
    return {"items": items, "counts": counts}


@router.get("/admin/opc/applications/{application_id}")
def application_detail(application_id: int, _: CurrentAdmin, db: DB):
    row = db.get(OpcApplication, application_id)
    if not row:
        raise not_found("申请记录不存在")
    reviewer = db.get(AdminAccount, row.reviewer_id) if row.reviewer_id else None
    promoter = db.get(Promoter, row.promoter_id) if row.promoter_id else None
    return dict(_details(row), nickname=db.get(User, row.user_id).nickname,
                reviewer=(reviewer.display_name or reviewer.username) if reviewer else None,
                promoter_name=promoter.name if promoter else None,
                invite_code=promoter.invite_code if promoter else None)


def validate_channel(db, role, user_id, channel_id, *, promoter_id=None):
    """Validate the final edge, including a change of the channel account itself."""
    if role == "CHANNEL_CENTER" and promoter_id and user_id:
        if db.scalar(select(Promoter.id).where(
            Promoter.channel_center_id == promoter_id, Promoter.user_id == user_id
        ).limit(1)):
            raise bad_request("该账号已是本渠道的主理人，不能兼任所属渠道")
    if channel_id is None:
        return
    channel = db.get(Promoter, channel_id, with_for_update=True, populate_existing=True)
    if (role != "OPC_MANAGER" or not channel or channel.type != "CHANNEL_CENTER"
            or channel.status != "ACTIVE" or (user_id is not None and channel.user_id == user_id)):
        raise bad_request("请选择其他账号下有效的渠道服务中心")


def _grant(db: Session, row: OpcApplication, user: User, data: ReviewIn) -> int:
    _check_role(db, user, row.type)
    validate_channel(db, row.type, user.id, data.channel_center_id)
    prefix = "OPC" if row.type == "OPC_MANAGER" else "CHN"
    for _ in range(5):
        stmt = insert_ignore(db, Promoter).values(
            name=data.name or user.nickname or f"{prefix}{user.id}", type=row.type,
            user_id=user.id, status="ACTIVE", invite_code=generate_promoter_code(prefix),
            channel_center_id=data.channel_center_id,
        ).on_conflict_do_nothing(index_elements=["invite_code"]).returning(Promoter.id)
        promoter_id = db.scalar(stmt)
        if promoter_id is not None:
            return promoter_id
    raise HTTPException(409, "专属码生成失败，请重试")


@router.post("/admin/opc/applications/{application_id}/review")
def review(application_id: int, data: ReviewIn, admin: CurrentAdmin, db: DB, tasks: BackgroundTasks):
    user_id = db.scalar(select(OpcApplication.user_id).where(OpcApplication.id == application_id))
    if user_id is None:
        raise not_found("申请记录不存在")
    user = lock_user(db, user_id)
    row = db.scalar(select(OpcApplication).where(OpcApplication.id == application_id)
                    .with_for_update().execution_options(populate_existing=True))
    if not row:
        raise not_found("申请记录不存在")
    if row.status != "pending":
        raise HTTPException(409, "该申请已审核，请刷新列表")
    if data.action == "reject":
        if not data.reason:
            raise bad_request("请填写驳回原因")
        row.reason = data.reason
        row.status = "rejected"
    else:
        row.promoter_id = _grant(db, row, user, data)
        row.status = "approved"
    row.reviewer_id = admin.id
    row.reviewed_at = utcnow()
    delivery = sms.enqueue(db, row)
    db.commit()
    if delivery:
        tasks.add_task(sms.dispatch, db.get_bind(), delivery.id)
    return dict(_summary(row), sms_queued=delivery is not None)
