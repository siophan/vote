import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import FlowerLedger, User
from app.services import flowers
from app.services.flowers import award, claw_back, find_award
from app.services.ledger import apply_delta, lock_user


def _user(db, openid="u1", balance=0, debt=0, frozen=False) -> User:
    u = User(openid=openid, flower_balance=balance, flower_debt=debt, frozen=frozen)
    db.add(u)
    db.commit()
    return lock_user(db, u.id)


def _entries(db, user_id) -> list[FlowerLedger]:
    return list(db.scalars(select(FlowerLedger).where(FlowerLedger.user_id == user_id).order_by(FlowerLedger.id)))


def test_award_is_idempotent(db):
    u = _user(db)
    first = award(db, u, 5, "checkin", idem_key="checkin:1:2026-12-01", ref_type="user", ref_id=u.id,
                  rule_version_id=1)
    second = award(db, u, 5, "checkin", idem_key="checkin:1:2026-12-01", ref_type="user", ref_id=u.id,
                   rule_version_id=1)
    db.commit()
    assert first is not None and second is None
    assert first.idem_key == "checkin:1:2026-12-01" and first.rule_version_id == 1
    assert find_award(db, "checkin:1:2026-12-01").id == first.id
    assert find_award(db, "checkin:1:2026-12-02") is None
    db.refresh(u)
    assert u.flower_balance == 5 and u.growth_value == 5
    assert len(_entries(db, u.id)) == 1


def test_award_skips_frozen_and_zero(db):
    frozen = _user(db, "frozen", frozen=True)
    assert award(db, frozen, 5, "checkin", idem_key="k1", ref_type="user", ref_id=frozen.id,
                 rule_version_id=1) is None
    ok = _user(db, "ok")
    assert award(db, ok, 0, "checkin", idem_key="k2", ref_type="user", ref_id=ok.id, rule_version_id=1) is None
    assert award(db, ok, -3, "checkin", idem_key="k3", ref_type="user", ref_id=ok.id, rule_version_id=1) is None
    db.commit()
    assert _entries(db, frozen.id) == [] and _entries(db, ok.id) == []
    assert frozen.flower_balance == 0 and ok.flower_balance == 0


def test_award_conflict_keeps_outer_txn(db, monkeypatch):
    u = _user(db)
    apply_delta(db, u, 4, "checkin", idem_key="dup", rule_version_id=1)
    monkeypatch.setattr(flowers, "find_award", lambda db, key: None)
    assert award(db, u, 4, "checkin", idem_key="dup", ref_type="user", ref_id=u.id, rule_version_id=1) is None
    # The outer transaction is still usable: write another row and commit.
    other = _user(db, "other")
    apply_delta(db, other, 7, "admin_adjust")
    db.commit()
    db.refresh(u)
    assert u.flower_balance == 4 and u.growth_value == 0
    assert [e.idem_key for e in _entries(db, u.id)] == ["dup"]
    assert db.get(User, other.id).flower_balance == 7


def test_award_other_integrity_error_propagates(db):
    # rule_version_id 9999 does not exist: an FK failure (SQLite has
    # foreign_keys=ON in conftest), not an idem_key conflict.
    u = _user(db)
    with pytest.raises(IntegrityError):
        award(db, u, 5, "checkin", idem_key="fk-bad", ref_type="user", ref_id=u.id, rule_version_id=9999)
    db.rollback()
    assert find_award(db, "fk-bad") is None
    assert db.get(User, u.id).flower_balance == 0


def test_claw_back_full_and_debt(db):
    u = _user(db)
    entry = award(db, u, 8, "like_received", idem_key="like_owner:1:1", ref_type="like", ref_id=1,
                  rule_version_id=1)
    apply_delta(db, u, -3, "redeem")
    assert u.flower_balance == 5
    assert claw_back(db, entry, "刷赞") == 8
    db.commit()
    db.refresh(u)
    assert u.flower_balance == 0 and u.flower_debt == 3
    cb = _entries(db, u.id)[-1]
    assert (cb.reason, cb.delta, cb.ref_type, cb.ref_id) == ("clawback", -5, "ledger", entry.id)
    assert cb.idem_key == f"claw:{entry.id}" and cb.note == "刷赞" and cb.balance_after == 0


def test_claw_back_twice_noop(db):
    u = _user(db)
    entry = award(db, u, 8, "like_received", idem_key="like_owner:1:1", ref_type="like", ref_id=1,
                  rule_version_id=1)
    apply_delta(db, u, -6, "redeem")
    assert claw_back(db, entry, "刷赞") == 8
    assert (u.flower_balance, u.flower_debt) == (0, 6)
    assert claw_back(db, entry, "刷赞") == 0
    db.commit()
    db.refresh(u)
    assert (u.flower_balance, u.flower_debt) == (0, 6)
    assert sum(e.reason == "clawback" for e in _entries(db, u.id)) == 1


def test_positive_delta_repays_debt(db):
    u = _user(db, debt=3)
    main = apply_delta(db, u, 2, "refund")
    db.commit()
    db.refresh(u)
    assert u.flower_balance == 0 and u.flower_debt == 1
    *_, a, b = _entries(db, u.id)
    assert (a.reason, a.delta, a.balance_after) == ("refund", 2, 2)
    assert (b.reason, b.delta, b.balance_after, b.ref_type, b.ref_id) == ("debt_repay", -2, 0, "ledger", main.id)
    assert main.id == a.id


def test_award_repays_debt_partially(db):
    u = _user(db, debt=3)
    award(db, u, 10, "upload_reward", idem_key="upload:1:1", ref_type="submission", ref_id=1, rule_version_id=1)
    db.commit()
    db.refresh(u)
    assert (u.flower_balance, u.flower_debt, u.growth_value) == (7, 0, 10)
    assert [(e.reason, e.delta) for e in _entries(db, u.id)] == [("upload_reward", 10), ("debt_repay", -3)]


def test_growth_not_reduced_by_clawback(db):
    u = _user(db)
    entry = award(db, u, 8, "like_received", idem_key="like_owner:1:1", ref_type="like", ref_id=1,
                  rule_version_id=1)
    assert u.growth_value == 8
    claw_back(db, entry, "刷赞")
    db.commit()
    db.refresh(u)
    assert u.growth_value == 8 and u.flower_balance == 0
