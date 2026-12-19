"""Two independent pieces of share context, carried in one WeChat scene (<32 bytes)."""
from base64 import urlsafe_b64encode, urlsafe_b64decode
import hmac
import re
import struct

from sqlalchemy import select

from app.config import get_settings
from app.models import PromotionEvent, PromotionSource, Promoter, User, UserAttribution, utcnow
from app.services.ledger import lock_user
from app.services.opc import _aware, _beneficiary_user_ids, bind_user_attribution, anniversary


def ticket(owner_id: int, sender_id: int = 0) -> str:
    # Sender zero means a direct promoter code, never a competition invitation.
    raw = struct.pack(">II", owner_id, sender_id)
    tag = hmac.digest(get_settings().JWT_SECRET.encode(), b"opc:v2:" + raw, "sha256")[:12]
    return urlsafe_b64encode(raw + tag).decode().rstrip("=")


def unpack(token: str) -> tuple[int, int] | None:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{27}", token):
        return None
    ids = struct.unpack(">II", urlsafe_b64decode(token + "=")[:8])
    return ids if hmac.compare_digest(ticket(*ids), token) else None


def owner_at(db, uid, now):
    """Existing active term wins. A pending source can propagate before first payment."""
    attr = db.get(UserAttribution, uid)
    if attr and _aware(attr.valid_until) >= now:
        return attr.owner_promoter_id
    pending = db.get(PromotionSource, uid)
    if pending:
        p = db.get(Promoter, pending.promoter_id)
        if p and p.status == "ACTIVE" and uid not in _beneficiary_user_ids(db, p):
            return p.id
    return None


def share_source(db, user):
    if user.deleted_at or user.frozen:
        return None
    owner = owner_at(db, user.id, utcnow())
    if owner:
        p = db.get(Promoter, owner)
        if p and p.status == "ACTIVE" and user.id not in _beneficiary_user_ids(db, p):
            return ticket(owner, user.id)
    return None


def source_parts(db, token, code, inviter_id=None):
    """Return commercial target, personal inviter and origin. No owner lookup by inviter ID."""
    if token:
        parts = unpack(token)
        if not parts:
            return None, None, "invalid"
        owner, sender = parts
        if sender:
            user = db.get(User, sender)
            if not user or user.frozen or user.deleted_at:
                return None, None, "invalid"
        return db.get(Promoter, owner), sender or None, "share" if sender else "direct"
    if code:
        code = code.strip()
        promoter = db.scalar(select(Promoter).where(Promoter.invite_code == code))
        if promoter:
            return promoter, None, "code"
        inviter_id = db.scalar(select(User.id).where(User.invite_code == code))
    return None, inviter_id, "invite"


def resolve_entries(db, entries, source, code, from_user_id=None):
    """Keep the first valid commercial source and first verified sender independently."""
    candidates = [(e.source, e.invite_code) for e in entries] or [(source, code)]
    sender = from_user_id if not any(src or key for src, key in candidates) else None
    targets = []
    for src, key in candidates:
        for token, invite in ((src, None), (None, key)):
            if not (token or invite):
                continue
            p, friend, origin = source_parts(db, token, invite)
            if p and p.status == "ACTIVE":
                targets.append((p, origin))
            if not sender and friend:
                sender = friend
    return targets, sender


def capture_first(db, uid, targets):
    for promoter, origin in targets:
        state = capture(db, uid, promoter, origin)
        if state:
            return promoter, state
    return None, None


def capture(db, uid, promoter, origin):
    """First eligible source wins. No assignment to UserAttribution before payment."""
    user = lock_user(db, uid)
    if (not promoter or promoter.status != "ACTIVE" or user.frozen or user.deleted_at
            or uid in _beneficiary_user_ids(db, promoter)):
        return None
    now = utcnow()
    owner = owner_at(db, uid, now)
    if owner and owner != promoter.id:
        return "conflict"
    if not owner:
        source = db.get(PromotionSource, uid)
        if not source:
            source = PromotionSource(user_id=uid)
            db.add(source)
        source.captured_at = now
        source.promoter_id = promoter.id
        source.origin = origin
        db.add(PromotionEvent(user_id=uid, promoter_id=promoter.id, origin=origin,
                              action="captured", occurred_at=now))
        db.flush()
    attr = db.get(UserAttribution, uid)
    if attr and _aware(attr.valid_until) >= now:
        return "active"
    return "pending"


def checkout_source(db, uid, now, *, lock=False):
    """Use the same source and revision for confirmation and for the order snapshot."""
    pid = owner_at(db, uid, now)
    if not pid:
        return None, None
    p = db.get(Promoter, pid, populate_existing=True, with_for_update=lock)
    if not p or (lock and owner_at(db, uid, now) != pid):
        return None, None
    return p, f"{pid}:{_aware(p.updated_at).isoformat()}"


def snapshot(db, order):
    order.source_captured_at = utcnow()
    owner, version = checkout_source(db, order.user_id, order.source_captured_at, lock=True)
    order.source_promoter_id = owner.id if owner else None
    return version


def activate_payment(db, order):
    """Called under order lock, inside the payment transaction. Never move earlier orders."""
    if not order.source_captured_at or not order.source_promoter_id or not order.pay_amount:
        return
    uid = order.user_id
    lock_user(db, uid)
    owner = order.source_promoter_id
    p = db.get(Promoter, owner)
    source = db.get(PromotionSource, uid)
    current = db.get(UserAttribution, uid)
    now = _aware(order.paid_at or utcnow())
    if (not p or uid in _beneficiary_user_ids(db, p)
            or (current and _aware(current.valid_until) >= now and current.owner_promoter_id != owner)):
        order.source_promoter_id = None
        return
    if current and current.owner_promoter_id == owner and _aware(current.valid_until) >= now:
        if p.status == "ACTIVE":
            current.valid_until = max(_aware(current.valid_until), anniversary(now))
            current.last_activity_at = max(_aware(current.last_activity_at), now)
        return
    if not source or source.promoter_id != owner or p.status != "ACTIVE":
        order.source_promoter_id = None
        return
    bound = bind_user_attribution(db, uid, p.invite_code, now=now)
    if bound and bound.owner_promoter_id == owner:
        bound.source_origin = source.origin
        db.add(PromotionEvent(user_id=uid, promoter_id=owner, origin=source.origin,
                              action="activated", occurred_at=now, order_id=order.id))
        db.delete(source)
        db.flush()
    else:
        order.source_promoter_id = None
