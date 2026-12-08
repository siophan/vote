from app.models import AppSetting
from app.rules import LEVELS


def member_levels(db):
    setting = db.get(AppSetting, "content:levels")
    if not setting:
        return LEVELS
    return [(v["threshold"], v["name"]) for v in setting.value["content"]["items"]]
