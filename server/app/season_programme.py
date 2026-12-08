"""Initial programme. Subsequent changes belong to the operator."""
from datetime import date
from sqlalchemy import select, text
from app.models import AppSetting, Event, Season, SeasonEntry

PROGRAMME = (
    ("冬季暖心季", "2026-12-15", "2026-12-30", "category-family.webp"),
    ("新年开运季", "2027-01-01", "2027-01-15", "category-talent.webp"),
    ("辞旧迎新季", "2027-01-16", "2027-01-31", "category-culture.webp"),
    ("春节欢喜季", "2027-02-01", "2027-02-15", "category-food.webp"),
    ("元宵团圆季", "2027-02-16", "2027-02-28", "category-craft.webp"),
)


FIRST_ENTRIES = (
    ("冬日全家福专场","晒晒我的小幸福","category-family.webp","拍一段全家福或祖孙视频。","全家福相框礼盒 · 460 朵"),
    ("跨年才艺秀","我的高光时刻","category-talent.webp","用视频展示一段自己的才艺。","舞台麦克风支架 · 420 朵"),
    ("跨年金曲","记忆里的那首歌","category-culture.webp","唱一首老歌，讲讲歌里的故事。","暖心保温杯 · 440 朵"),
    ("冬至家宴","妈妈的拿手菜","category-food.webp","记录家宴里的拿手菜。","轻食食养礼盒 · 520 朵"),
    ("新年手作","指尖上的生活","category-craft.webp","分享自己的新年手工作品。","书法字帖套装 · 350 朵"),
)


def configure_first_period(db):
    for pos, (title,track,cover,desc,reward) in enumerate(FIRST_ENTRIES):
        event = db.scalar(select(Event).where(Event.season_id == 1, Event.title == title))
        if event is None:
            event = Event(season_id=1,title=title,cover=cover,track=track,desc=desc,reward_text=reward,
                          geo="全国",status_text="报名进行中",video_status="视频号投稿",ai_label="原声/实拍优先")
            db.add(event)
            db.flush()
        event.sort_order = pos
        if db.get(SeasonEntry,event.id) is None:
            db.add(SeasonEntry(event_id=event.id))
    db.flush()


def seed_seasons(db, *, upgrading=False):
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("LOCK TABLE seasons IN SHARE ROW EXCLUSIVE MODE"))
    if db.get(AppSetting, "season_programme_initialized"):
        return 0
    for number, (title, start, end, _) in enumerate(PROGRAMME, 1):
        season = db.get(Season, number)
        if season is None:
            db.add(Season(id=number,title=title,sort_order=number,starts_on=date.fromisoformat(start),ends_on=date.fromisoformat(end)))
        elif upgrading:
            if number == 3 and season.title == "辞旧迎春季":
                season.title = title
            season.sort_order = number
    db.flush()
    configure_first_period(db)
    db.add(AppSetting(key="season_programme_initialized",value=True))
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("""SELECT setval(pg_get_serial_sequence('seasons','id'),
                         greatest(max(id),nextval(pg_get_serial_sequence('seasons','id'))),true) FROM seasons"""))
    db.flush()
    return len(FIRST_ENTRIES)
