from datetime import UTC, datetime, time, timedelta
from sqlalchemy import select
from app.errors import bad_request
from app.models import AppSetting, Season, Event, SeasonEntry
from app.season_programme import PROGRAMME
from app.rules import CHINA_TZ, china_day



def season_covers(db):
    covers = {period_id: period[3] for period_id, period in enumerate(PROGRAMME, 1)}
    for key, value in db.execute(select(AppSetting.key, AppSetting.value).where(AppSetting.key.startswith("season-cover:"))):
        covers[int(key.split(":")[1])] = value
    return covers


def default_honor(event):
    if event.season and event.season.title == "冬季暖心季" and event.topic_tag == "#龄花里晒晒我的小幸福":
        return "幸福之家"
    return ""


def entry_groups(event):
    if event.entry_groups:
        return event.entry_groups
    return [event.geo or "全国"]


def season_status(season):
    if season.publication == "archived":
        return "已结束"
    today = china_day()
    if today < season.starts_on:
        return "即将开始"
    return "已结束" if today > season.ends_on else "进行中"


def configured_event(*, published=True):
    periods = select(Season.id).where(Season.publication != "retired")
    if published:
        periods = periods.where(Season.publication != "draft")
    return (Event.season_id.in_(periods) & Event.id.in_(select(SeasonEntry.event_id))) | Event.is_regular.is_(True)


def visible_event():
    from app.zones import zone_event
    return configured_event() | zone_event()


def season_cutoff(season):
    return datetime.combine(season.ends_on + timedelta(days=1), time.min, CHINA_TZ)


def voting_cutoff(event):
    if event.voting_ends_at:
        end = event.voting_ends_at
        return end.replace(tzinfo=end.tzinfo or UTC)
    return season_cutoff(event.season) if event.season else None


def check_registration(db, event):
    if event.registration_ends_at and event.registration_ends_at.replace(tzinfo=event.registration_ends_at.tzinfo or UTC) <= datetime.now(UTC):
        raise bad_request("报名已经截止")
    if event.season_id is not None:
        status = season_status(db.get(Season, event.season_id))
        if status != "进行中":
            raise bad_request("赛期尚未开始" if status == "即将开始" else "赛期已结束")
