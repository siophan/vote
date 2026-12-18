"""Standing zones: events open all year, outside the seasonal programme.

A zone event has no season and a row in `zone_entries`. The 大秧歌 zone (added 2026-12-03,
before seasons existed) keeps its ten events here.
"""
from sqlalchemy import select

from app.models import Event, SeasonEntry, ZoneEntry

YANGGE = "大秧歌"

ZONES: dict[str, dict] = {
    YANGGE: {"desc": "扭秧歌、民俗舞与节庆欢腾", "cover": "yangge.webp", "reward_text": "红绸太极扇 · 380 朵"},
}

# (title, desc, geo, status_text, emoji, cover, heat, participant_count, like_count, ai_allowed, video_status)
_YANGGE_ROWS = (
    ("东北大秧歌，扭出好日子", "穿上秧歌服扭一段东北大秧歌，把喜气和精气神拍下来。", "城市→社区组", "报名进行中", "💃", 111, 94, 777, 1160, True, "待提交视频号"),
    ("陕北秧歌腰鼓队", "腰鼓、秧歌一起上，记录黄土地上的豪迈与热闹。", "省市→城市赛", "持续招募", "🥁", 112, 90, 683, 980, True, "待提交视频号"),
    ("扇花手绢花绝活", "展示扇花、手绢花的拿手动作，慢放细节更出彩。", "城市→社区赛", "本月征集", "🎀", 113, 88, 625, 860, False, "支持视频号链接"),
    ("社区秧歌队风采", "带上老伙伴拍一段队伍合跳，展示整齐的队形与默契。", "城市→小区赛", "报名进行中", "👯", 114, 99, 878, 1240, True, "待提交视频号"),
    ("新春秧歌闹元宵", "春节、元宵的秧歌巡游与社火表演，留住最浓的年味。", "省市→区县赛", "节日预热", "🏮", 115, 97, 718, 1120, True, "待提交视频号"),
    ("秧歌服饰与妆容", "讲讲秧歌服、头花和妆容的讲究，展示自己的扮相。", "城市→社区赛", "作品征集中", "👘", 116, 88, 487, 720, True, "待提交视频号"),
    ("祖孙一起扭秧歌", "和孙辈一起学一段秧歌，留下跨越年龄的欢乐时刻。", "省市→城市赛", "本周开启", "🧒", 117, 97, 709, 1050, True, "支持视频号链接"),
    ("秧歌新编·原创队形", "把秧歌和新音乐、新队形结合，拍出原创编排。", "城市→区县赛", "即将开始", "✨", 118, 85, 633, 900, True, "待提交视频号"),
    ("锣鼓唢呐伴奏秀", "锣鼓、镲和唢呐为秧歌伴奏，展示热闹的乐队配合。", "省市→区县赛", "持续招募", "🎺", 119, 84, 576, 780, True, "待提交视频号"),
    ("高跷旱船民俗秀", "踩高跷、跑旱船、扭大头娃娃，展示传统民俗绝活。", "城市→社区组", "报名进行中", "🚣", 120, 88, 692, 940, False, "待提交视频号"),
)


def yangge_events() -> list[dict]:
    rows = []
    for pos, (title, desc, geo, status, emoji, cover, heat, people, likes, ai, video) in enumerate(_YANGGE_ROWS):
        rows.append(dict(
            title=title, desc=desc, geo=geo, status_text=status, emoji=emoji, icon_key="sparkle",
            cover=f"event-cover-{cover}.webp", heat=heat, participant_count=people, like_count=likes,
            reward_text=ZONES[YANGGE]["reward_text"], ai_allowed=ai,
            ai_label="AI辅助可选" if ai else "原声/实拍优先",
            track=f"{YANGGE} · {geo.replace('→', ' / ')}", video_status=video, featured=False, sort_order=pos,
        ))
    return rows


def zone_event(zone: str | None = None):
    """SQL filter: events that belong to a standing zone (or to the given one)."""
    entries = select(ZoneEntry.event_id)
    if zone:
        entries = entries.where(ZoneEntry.zone == zone)
    return Event.season_id.is_(None) & Event.id.in_(entries)


def open_all_year(db, event) -> bool:
    """Regular events and zone events take entries and votes with no open season."""
    return bool(event.is_regular or (event.season_id is None and db.get(ZoneEntry, event.id)))


def seed_zones(db) -> int:
    """Attach existing 大秧歌 events to the zone (matched by title, outside any
    season) and insert the missing ones, once: a later run (each deploy) must
    not recreate an event an operator renamed. Keeps live counters."""
    from app.services.common import claim_initial_seed

    already = db.scalar(select(ZoneEntry.event_id).limit(1)) is not None
    if not claim_initial_seed(db, "seed:zones", already_seeded=already):
        return 0
    created = 0
    for row in yangge_events():
        event = db.scalar(select(Event).where(Event.title == row["title"], Event.season_id.is_(None)).limit(1))
        if event is None:
            event = Event(**row)
            db.add(event)
            db.flush()
            created += 1
        if db.get(ZoneEntry, event.id) is None and db.get(SeasonEntry, event.id) is None:
            db.add(ZoneEntry(event_id=event.id, zone=YANGGE))
    db.flush()
    return created
