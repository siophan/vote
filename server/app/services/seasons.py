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


def validate_deadlines(registration, voting, period):
    fallback = season_cutoff(period) if period else None
    registration = registration or fallback
    voting = voting or fallback
    if registration:
        registration = registration.replace(tzinfo=registration.tzinfo or UTC)
    if voting:
        voting = voting.replace(tzinfo=voting.tzinfo or UTC)
    if period:
        opens = datetime.combine(period.starts_on, time.min, CHINA_TZ)
        if registration <= opens or voting <= opens:
            raise bad_request("报名和投票截止时间必须晚于赛期开赛时间")
    if registration and voting and registration > voting:
        raise bad_request("报名截止不能晚于投票截止")


def registration_deadline(event):
    # Even a legacy manual voting stop or a year-round event with no
    # registration date must stop accepting entries when voting ends.
    dates = [dt.replace(tzinfo=dt.tzinfo or UTC)
             for dt in (event.registration_ends_at, event.voting_ends_at) if dt]
    deadline = min(dates, default=None)
    if event.season_id and deadline and deadline >= season_cutoff(event.season):
        # The calendar supplies the inclusive last day for inherited cutoffs.
        return None if not event.registration_ends_at else season_cutoff(event.season)
    return deadline


def check_registration(db, event):
    deadline = registration_deadline(event)
    if deadline and deadline <= datetime.now(UTC):
        raise bad_request("报名已经截止")
    if event.season_id is not None:
        status = season_status(db.get(Season, event.season_id))
        if status != "进行中":
            raise bad_request("赛期尚未开始" if status == "即将开始" else "赛期已结束")
