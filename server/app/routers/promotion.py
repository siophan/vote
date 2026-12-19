"""WeChat promotion codes and permission-scoped provenance reports."""
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Query, Response
from sqlalchemy import and_, func, or_, select

from app.deps import CurrentAdmin, DB
from app.models import CommissionLedger, Order, PromotionEvent, PromotionSource, Submission, Promoter, User, UserAttribution, utcnow
from app.services.opc import _aware
from app.services.promotion import unpack
from app.wechat import MiniApiError, mini_api

router = APIRouter(tags=["opc"])


@router.get("/opc/qr/{source}")
def promotion_image(source: str, db: DB, env: Literal["trial", "release"]):
    from app.routers.me import _cached_invite_qr, _invite_ready, _store_invite_qr
    ids = unpack(source)
    p = db.get(Promoter, ids[0]) if ids else None
    if not p or p.status != "ACTIVE":
        raise HTTPException(404, "推广码已失效")
    if ids[1]:
        sender = db.get(User, ids[1])
        if not sender or sender.deleted_at or sender.frozen:
            raise HTTPException(404, "分享已失效")
    if not _invite_ready():
        raise HTTPException(503, "本环境未开通微信出码，请使用好友转发")
    key = f"opc.{env}.{source}"
    cached = _cached_invite_qr(key)
    if cached is None:
        try:
            cached = mini_api().scene_image("s=" + source, env)
        except (httpx.HTTPError, MiniApiError, ValueError, AttributeError):
            raise HTTPException(502, "微信出码失败，请稍后重试") from None
        _store_invite_qr(key, *cached)
    return Response(content=cached[0], media_type=cached[1], headers={"Cache-Control": "no-store"})


def pending_count(db, pid):
    return db.scalar(select(func.count()).select_from(PromotionSource).where(PromotionSource.promoter_id == pid))


@router.post("/admin/opc/promoters/{pid}/sources/export")
@router.get("/admin/opc/promoters/{pid}/sources")
def detail(pid: int, db: DB, _: CurrentAdmin, view: Literal["users", "orders", "history"] = "users",
           offset: int = Query(default=0, ge=0), limit: int = Query(default=50, ge=1, le=500)):
    promoter = db.get(Promoter, pid)
    if not promoter:
        raise HTTPException(404, "推广角色不存在")
    a, s, o, l = UserAttribution, PromotionSource, Order, CommissionLedger
    now = utcnow()
    # Historical reported orders keep their original direct owner, not the channel
    # that received the remainder of a manager commission.
    orders = select(o.id, o.user_id, o.pay_amount, o.paid_at, o.status).outerjoin(
        l, l.order_id == o.id).where(o.paid_at.is_not(None), o.cash_total > 0, or_(
            o.source_promoter_id == pid,
            and_(o.source_captured_at.is_(None), or_(
                l.manager_id == pid, and_(l.manager_id.is_(None), l.channel_id == pid)))))
    users = select(User.id, User.nickname, User.deleted_at, a.source_origin, a.first_order_at, a.valid_until,
                   s.captured_at, s.origin).outerjoin(
        a, and_(a.user_id == User.id, a.owner_promoter_id == pid)).outerjoin(
        s, and_(s.user_id == User.id, s.promoter_id == pid)).where(or_(
            a.user_id.is_not(None), s.user_id.is_not(None)))
    history = select(PromotionEvent).where(PromotionEvent.promoter_id == pid)
    result = dict(history=db.scalar(select(func.count()).select_from(history.subquery())), orders=db.scalar(select(func.count()).select_from(orders.subquery())),
                  users=db.scalar(select(func.count()).select_from(users.subquery())), items=[])
    if view == "history":
        for event in db.scalars(history.order_by(PromotionEvent.id.desc()).limit(limit).offset(offset)):
            result["items"].append(dict(uid=event.user_id, origin=event.origin, action=event.action,
                                        at=_aware(event.occurred_at), order=event.order_id))
    elif view == "orders":
        for row in db.execute(orders.order_by(o.id.desc()).limit(limit).offset(offset)):
            result["items"].append(dict(order=row.id, uid=row.user_id, paid=_aware(row.paid_at),
                                        amount=row.pay_amount, status=row.status))
    else:
        last_capture = select(func.max(PromotionEvent.occurred_at)).where(
            PromotionEvent.promoter_id == pid, PromotionEvent.user_id == User.id,
            PromotionEvent.action == "captured"
        ).correlate(User).scalar_subquery()
        first_submit = select(func.min(Submission.created_at)).where(
            Submission.user_id == User.id,
            Submission.created_at >= func.coalesce(s.captured_at, last_capture, a.first_order_at)
        ).correlate(User, s, a).scalar_subquery()
        entries = users.add_columns(first_submit.label("participated"))
        for row in db.execute(entries.order_by(User.id.desc()).limit(limit).offset(offset)):
            active = row.valid_until and _aware(row.valid_until) >= now
            state = ("已注销" if row.deleted_at else "已生效" if active else
                     ("待首单" if promoter.status == "ACTIVE" else "已停用") if row.captured_at else "已过期")
            result["items"].append(dict(uid=row.id, name=(row.nickname[:1] + "**") if not row.deleted_at else "已注销",
                                        state=state, origin=row.origin or row.source_origin,
                                        start=_aware(row.captured_at or row.first_order_at),
                                        participated=_aware(row.participated) if row.participated else None,
                                        until=_aware(row.valid_until) if row.valid_until and not row.captured_at else None))
    return result
