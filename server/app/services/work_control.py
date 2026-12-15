from sqlalchemy import or_, select

from app.errors import bad_request
from app.models import Event, Submission, User, WorkControl, WorkPrize, utcnow
from app.services.seasons import visible_event


def blocked_ids():
    return select(WorkControl.work_id).where(or_(WorkControl.hidden, WorkControl.recycled)).correlate(None)


def visible_ids():
    return select(Event.id).where(visible_event()).correlate(None)


def public_filter():
    unavailable = select(User.id).where(or_(User.frozen, User.deleted_at.is_not(None))).correlate(None)
    return (Submission.status == "approved", Submission.user_id.not_in(unavailable),
            Submission.event_id.in_(visible_ids()), Submission.id.not_in(blocked_ids()))


def is_public(db, work_id):
    return db.scalar(select(Submission.id).where(Submission.id == work_id, *public_filter())) is not None


def decision(db, sub, expected=None):
    # Always take the submission row lock first, including for the first decision.
    c = db.get(WorkControl, sub.id, populate_existing=True)
    if not c:
        c = WorkControl(work_id=sub.id, revision=0, history=[])
        db.add(c)
    if expected is not None and c.revision != expected:
        raise bad_request("其他人已更新作品，请刷新后再操作")
    return c


def record(c, actor, action, note=""):
    c.revision += 1
    c.history = [*c.history, dict(at=utcnow().isoformat(), actor=actor.username,
                                 action=action, note=note, revision=c.revision)]


def withdraw_prize(db, work_id):
    prize = db.get(WorkPrize, work_id)
    if prize and prize.published_at:
        prize.published_at = None
        return "（同时撤下获奖公示）"
    return ""
