from datetime import UTC, date, datetime

import pytest
from pydantic import ValidationError

from app.rules import china_day
from app.services.flower_rules import (
    DEFAULT_RULES,
    FlowerRules,
    current_rules,
    save_rules,
    streak_target,
)


def deep_merge(base: dict, patch: dict) -> dict:
    out = dict(base)
    for k, v in patch.items():
        out[k] = deep_merge(out[k], v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def test_seed_has_default_rules(db):
    vid, rules = current_rules(db)
    assert vid == 1
    assert rules == DEFAULT_RULES
    assert rules.upload.amount == 10 and rules.like.work_cap == 100 and rules.checkin.amount == 2


def test_save_rules_creates_new_version(db):
    r = DEFAULT_RULES.model_copy(deep=True)
    r.checkin.amount = 3
    save_rules(db, r, "调高打卡", admin_id=1)
    db.commit()
    vid, cur = current_rules(db)
    assert vid == 2 and cur.checkin.amount == 3


@pytest.mark.parametrize("patch", [{"like": {"work_cap": 1001}}, {"upload": {"amount": -1}},
                                   {"upload": {"daily_limit": 0}}, {"like": {"liker_every": 0}},
                                   {"streak": {"day_bonus": {"2": -5}}}, {"streak": {"day_bonus": {"2": 1001}}},
                                   {"streak": {"day_bonus": {"x": 3}}}, {"streak": {"day_bonus": {"8": 3}}},
                                   {"streak": {"day_bonus": {"0": 3}}}])
def test_rules_validation(patch):
    data = deep_merge(DEFAULT_RULES.model_dump(), patch)
    with pytest.raises(ValidationError):
        FlowerRules.model_validate(data)


@pytest.mark.parametrize("pos,expected", [(1, 0), (2, 3), (3, 5), (5, 5), (6, 8), (7, 28), (8, 0), (9, 3), (14, 28)])
def test_streak_target(pos, expected):
    assert streak_target(pos, DEFAULT_RULES.streak) == expected


def test_china_day_boundary():
    assert china_day(datetime(2026, 12, 1, 15, 59, tzinfo=UTC)) == date(2026, 12, 1)
    assert china_day(datetime(2026, 12, 1, 16, 0, tzinfo=UTC)) == date(2026, 12, 2)
