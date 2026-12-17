"""Idempotent v2 data synchronization for local / production rollout:
- 5 seasons x 6 themes = 30 themed events + 2 standing regular events
- Service V3 (4 academy + 4 diet + 4 retreat), disabling legacy live items
- V9 finalized 3 banners in content:brand
- V9/V15 reward products & realistic cost_cents for OPC cash products
- Backfill user invite_code & ensure sample OPC channel/manager exist in local dev
"""

from __future__ import annotations

import copy
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import SessionLocal
from app.models import AppSetting, Event, Product, Promoter, Season, SeasonEntry, ServiceItem, User
from app.routers.content import DEFAULTS as CONTENT_DEFAULTS
from app.services.opc import ensure_user_invite_code

# 5 seasons x 6 themes = 30 themed events (strictly from 《龄花里赛事执行细化方案》)
SEASON_THEMES: dict[int, list[dict]] = {
    1: [
        {
            "title": "我家老宝贝的可爱日常",
            "track": "欢乐生活家 · 家庭欢乐",
            "cover": "event-cover-97.webp",
            "badge_image": "theme-badge-fortune.png",
            "desc": "记录老人可爱幽默、反差萌的瞬间，真实自然，家属更愿意分享。",
            "ai_label": "原声实拍优先",
            "reward_text": "全家福相框礼盒 · 460 朵",
            "topic_tag": "#龄花里欢乐生活家",
            "interactive_tag": "#我家老宝贝今天又整活了",
            "share_template": "记录一下我家老宝贝的可爱日常，看完不笑算我输。欢迎亲友来接龙晒自家老宝贝。",
            "heat": 94,
            "participant_count": 823,
            "like_count": 1287,
            "featured": True,
        },
        {
            "title": "跨年金曲",
            "track": "记忆里的那首歌 · 怀旧",
            "cover": "event-cover-03.webp",
            "badge_image": "theme-badge-song.png",
            "desc": "唱一首老歌，或晒一张老照片，讲讲知青、军旅、老街巷的往事。",
            "ai_label": "老歌 / 老照片",
            "reward_text": "暖心保温杯 · 440 朵",
            "topic_tag": "#龄花里记忆里的那首歌",
            "interactive_tag": "#这首歌一响就想起当年",
            "share_template": "这是我们这代人的记忆。转发给老同学、老战友，看看谁还记得当年。",
            "heat": 87,
            "participant_count": 472,
            "like_count": 745,
        },
        {
            "title": "跨年才艺秀",
            "track": "我的高光时刻 · 才艺",
            "cover": "event-cover-01.webp",
            "badge_image": "theme-badge-talent.png",
            "desc": "唱歌、戏曲、乐器、朗诵、广场舞皆可，60 秒内展示你的高光时刻。",
            "ai_label": "原声 / 实拍优先",
            "reward_text": "舞台麦克风支架 · 420 朵",
            "topic_tag": "#龄花里我的高光时刻",
            "interactive_tag": "#我的60秒高光时刻",
            "share_template": "活到老，精彩到老。这是我准备的节目，欢迎老伙伴们来看看、给点掌声。",
            "heat": 91,
            "participant_count": 658,
            "like_count": 986,
        },
        {
            "title": "新年手作",
            "track": "指尖上的绝活 · 手作",
            "cover": "event-cover-13.webp",
            "badge_image": "theme-badge-craft.png",
            "desc": "展示书法、剪纸、编织的手作过程与成品，让老手艺被更多人看见。",
            "ai_label": "作品过程记录",
            "reward_text": "书法字帖套装 · 350 朵",
            "topic_tag": "#龄花里指尖上的绝活",
            "interactive_tag": "#我练了一年的手艺",
            "share_template": "练了一年的手艺，拍给大家看看。喜欢就点个赞，欢迎老朋友一起交流。",
            "heat": 83,
            "participant_count": 389,
            "like_count": 604,
        },
        {
            "title": "冬至家宴",
            "track": "妈妈的拿手菜 · 美食",
            "cover": "event-cover-20.webp",
            "badge_image": "theme-badge-feast.png",
            "desc": "拍一道家常菜或冬至节气食养餐，边做边讲做法或家宴故事。",
            "ai_label": "家常美食记录",
            "reward_text": "轻食食养礼盒 · 520 朵",
            "topic_tag": "#龄花里妈妈的拿手菜",
            "interactive_tag": "#冬至这顿饭有故事",
            "share_template": "这道菜的做法转给老伴、儿女、老友，冬至照着做，暖身又暖心。",
            "heat": 89,
            "participant_count": 536,
            "like_count": 812,
        },
        {
            "title": "冬日全家福专场",
            "track": "晒晒我的小幸福 · 团圆主题",
            "cover": "event-cover-108.webp",
            "badge_image": "theme-badge-fortune.png",
            "desc": "拍一张团圆合影，让家人轮流出镜说祝福，把冬日幸福留下来。",
            "ai_label": "全家福 / 祖孙照",
            "reward_text": "全家福相框礼盒 · 460 朵",
            "topic_tag": "#龄花里晒晒我的小幸福",
            "interactive_tag": "#我家最上镜的老宝贝",
            "share_template": "一张全家福，一年好福气。我家作品上线啦，欢迎亲友来看看、送句祝福。",
            "heat": 90,
            "participant_count": 615,
            "like_count": 930,
        },
    ],
    2: [
        {"title": "我的养生小秘诀", "track": "欢乐生活家 · 健康养生", "cover": "wellness.webp",
         "desc": "分享一个自己坚持的养生小习惯，如晨起温水、饭后散步、拍打操等。",
         "ai_label": "实用养生分享", "reward_text": "暖心保温杯 · 440 朵",
         "topic_tag": "#龄花里欢乐生活家", "interactive_tag": "#我的养生小秘诀不花钱也管用",
         "share_template": "这个方法我坚持了很久，个人经验仅供参考，欢迎老伙伴一起交流。", "featured": True},
        {"title": "新年第一张全家福", "track": "晒晒我的小幸福 · 团圆", "cover": "category-family.webp",
         "desc": "拍新年第一张全家福或祖孙合影，可加一句新年愿望。",
         "ai_label": "全家福 / 祖孙照", "reward_text": "全家福相框礼盒 · 460 朵",
         "topic_tag": "#龄花里晒晒我的小幸福", "interactive_tag": "#2027第一张全家福",
         "share_template": "新年第一张全家福上线啦，点个赞，把福气转给全家。"},
        {"title": "新年才艺开门红", "track": "我的高光时刻 · 才艺", "cover": "category-talent.webp",
         "desc": "唱一段喜庆歌、跳一段广场舞、来一段乐器或戏曲，60 秒以内。",
         "ai_label": "原声实拍优先", "reward_text": "舞台麦克风支架 · 420 朵",
         "topic_tag": "#龄花里我的高光时刻", "interactive_tag": "#新年我先来一段",
         "share_template": "新年图个热闹，这是我准备的节目，欢迎亲友来看看、一起开门红。"},
        {"title": "新年红歌接力", "track": "记忆里的那首歌 · 怀旧", "cover": "category-culture.webp",
         "desc": "唱一首红歌或时代金曲，或晒老照片讲往事，30—60 秒。",
         "ai_label": "老歌 / 老照片", "reward_text": "暖心保温杯 · 440 朵",
         "topic_tag": "#龄花里记忆里的那首歌", "interactive_tag": "#这首歌我们一起唱",
         "share_template": "这是我们那代人的歌。欢迎老朋友来接一句，一起把好日子唱出来。"},
        {"title": "元旦家宴", "track": "妈妈的拿手菜 · 美食", "cover": "category-food.webp",
         "desc": "拍元旦家宴上的一道 C 位菜，附上做法或家里的故事。",
         "ai_label": "家常美食记录", "reward_text": "暖心保温杯 · 440 朵",
         "topic_tag": "#龄花里妈妈的拿手菜", "interactive_tag": "#元旦家宴C位菜",
         "share_template": "家的味道，节节有余。做法放在这里，欢迎亲友收藏。"},
        {"title": "新年民俗秀", "track": "秧歌扭起来 · 民俗", "cover": "yangge.webp",
         "desc": "拍一段秧歌、腰鼓、舞龙等民俗表演，突出地域特色与热闹氛围。",
         "ai_label": "民俗风采实拍", "reward_text": "书法字帖套装 · 350 朵",
         "topic_tag": "#龄花里秧歌扭起来", "interactive_tag": "#我们这儿的新年这么过",
         "share_template": "民俗才是年的味道。转发给老乡，看看咱们的热闹。"},
    ],
    3: [
        {"title": "老友记一起备年货", "track": "欢乐生活家 · 老友记", "cover": "warm-life.webp",
         "desc": "和一位老朋友一起备年货、逛年集、做年夜饭准备，突出真实互动。",
         "ai_label": "老友互动实拍", "reward_text": "全家福相框礼盒 · 460 朵",
         "topic_tag": "#龄花里欢乐生活家", "interactive_tag": "#和老朋友一起买年货",
         "share_template": "几十年的老朋友，一起买年货就是幸福。", "featured": True},
        {"title": "祖孙迎春", "track": "晒晒我的小幸福 · 祖孙", "cover": "category-family.webp",
         "desc": "祖孙一起写福字、贴窗花、包饺子，记录隔代亲情的互动与笑脸。",
         "ai_label": "祖孙同乐", "reward_text": "全家福相框礼盒 · 460 朵",
         "topic_tag": "#龄花里晒晒我的小幸福", "interactive_tag": "#我家迎春小帮手",
         "share_template": "祖孙同乐，迎春接福。转发这份可爱，一起沾沾喜气。"},
        {"title": "新春造型秀", "track": "我的高光时刻 · 穿搭", "cover": "category-fashion.webp",
         "desc": "银发穿搭、仪态、走秀展示，30—60 秒，突出精神面貌。",
         "ai_label": "银发风采", "reward_text": "舞台麦克风支架 · 420 朵",
         "topic_tag": "#龄花里我的高光时刻", "interactive_tag": "#过年我穿这一身",
         "share_template": "新衣服新气象，转发给姐妹们看看，祝大家新年都精神。"},
        {"title": "小年怀旧金曲", "track": "记忆里的那首歌 · 怀旧", "cover": "category-culture.webp",
         "desc": "唱一首怀旧金曲或晒老照片讲往事，共忆当年小年时光。",
         "ai_label": "老歌 / 老照片", "reward_text": "暖心保温杯 · 440 朵",
         "topic_tag": "#龄花里记忆里的那首歌", "interactive_tag": "#小年了想起当年",
         "share_template": "小年到，这首歌送给老朋友。欢迎转发给同龄人，一起忆当年。"},
        {"title": "年味备餐", "track": "妈妈的拿手菜 · 美食", "cover": "category-food.webp",
         "desc": "腊味、年货、祭灶糖果等年味备餐过程，附做法或小故事。",
         "ai_label": "年味美食", "reward_text": "暖心保温杯 · 440 朵",
         "topic_tag": "#龄花里妈妈的拿手菜", "interactive_tag": "#这个味道从小吃到大",
         "share_template": "年味就是家的味道。做法转给家里人，照着备起来。"},
        {"title": "写春联剪窗花", "track": "指尖上的绝活 · 手作", "cover": "category-craft.webp",
         "desc": "手写春联、剪窗花、做福字的过程与成品，展示传统年味与匠心。",
         "ai_label": "传统手作", "reward_text": "书法字帖套装 · 350 朵",
         "topic_tag": "#龄花里指尖上的绝活", "interactive_tag": "#手写春联才有年味",
         "share_template": "老手艺，新年味。转发给朋友，一起贴福气。"},
    ],
    4: [
        {"title": "我家春晚欢乐时刻", "track": "欢乐生活家 · 家庭春晚", "cover": "sunset-talent.webp",
         "desc": "拍家庭自办春晚的搞笑节目、即兴表演、孙辈主持与老人跳舞瞬间。",
         "ai_label": "家庭娱乐实拍", "reward_text": "全家福相框礼盒 · 460 朵",
         "topic_tag": "#龄花里欢乐生活家", "interactive_tag": "#我家春晚比电视还好看",
         "share_template": "这是我家自办春晚，节目不专业，快乐是真的。", "featured": True},
        {"title": "新春拜年", "track": "晒晒我的小幸福 · 拜年", "cover": "category-family.webp",
         "desc": "全家出镜说祝福，30—60 秒，可结合写福字、吃年夜饭等场景。",
         "ai_label": "全家拜年", "reward_text": "全家福相框礼盒 · 460 朵",
         "topic_tag": "#龄花里晒晒我的小幸福", "interactive_tag": "#我们全家给您拜年",
         "share_template": "新春快乐！这是我家准备的拜年视频，欢迎亲友收下祝福。"},
        {"title": "新春才艺大赏", "track": "我的高光时刻 · 才艺", "cover": "category-talent.webp",
         "desc": "唱歌、戏曲、乐器、舞蹈、太极等，60 秒以内，为春节聚会添热闹。",
         "ai_label": "原声实拍", "reward_text": "舞台麦克风支架 · 420 朵",
         "topic_tag": "#龄花里我的高光时刻", "interactive_tag": "#过年拿手好戏",
         "share_template": "过年图个热闹，这是我准备的节目，欢迎亲友来看看。"},
        {"title": "春晚金曲回忆", "track": "记忆里的那首歌 · 怀旧", "cover": "category-culture.webp",
         "desc": "唱一首历届春晚金曲或红色经典，或晒老照片讲那年春节的故事。",
         "ai_label": "时代金曲", "reward_text": "暖心保温杯 · 440 朵",
         "topic_tag": "#龄花里记忆里的那首歌", "interactive_tag": "#那年春晚的歌",
         "share_template": "一代人的春晚记忆。把这份年味传下去。"},
        {"title": "年夜饭", "track": "妈妈的拿手菜 · 美食", "cover": "category-food.webp",
         "desc": "拍年夜饭上的一道压轴拿手菜，从备料到上桌，30—60 秒。",
         "ai_label": "年夜饭压轴菜", "reward_text": "暖心保温杯 · 440 朵",
         "topic_tag": "#龄花里妈妈的拿手菜", "interactive_tag": "#年夜饭压轴菜",
         "share_template": "年夜饭，家的味道。做法放在这里，欢迎亲友收藏。"},
        {"title": "新春民俗巡游", "track": "秧歌扭起来 · 民俗", "cover": "yangge.webp",
         "desc": "拍春节秧歌、腰鼓、舞龙舞狮巡游活动，突出热闹氛围。",
         "ai_label": "民俗实拍", "reward_text": "书法字帖套装 · 350 朵",
         "topic_tag": "#龄花里秧歌扭起来", "interactive_tag": "#正月里来扭秧歌",
         "share_template": "民俗里的中国年。转发给老乡，一起沾沾年气。"},
    ],
    5: [
        {"title": "开春老友记结伴踏青", "track": "欢乐生活家 · 踏青出游", "cover": "journey.webp",
         "desc": "和老朋友一起逛公园、看花、短途踏青，突出结伴的快乐。",
         "ai_label": "结伴出游", "reward_text": "银龄出行包 · 860 朵",
         "topic_tag": "#龄花里欢乐生活家", "interactive_tag": "#春天和老朋友去看看",
         "share_template": "春天来了，约上老朋友一起出去走走。", "featured": True},
        {"title": "元宵团圆", "track": "晒晒我的小幸福 · 团圆", "cover": "category-family.webp",
         "desc": "全家吃汤圆、猜灯谜、赏月的短视频，30—60 秒。",
         "ai_label": "团圆瞬间", "reward_text": "全家福相框礼盒 · 460 朵",
         "topic_tag": "#龄花里晒晒我的小幸福", "interactive_tag": "#元宵圆家更圆",
         "share_template": "元宵节快乐！这是我家的团圆视频，欢迎亲友收下祝福。"},
        {"title": "开春银发秀", "track": "我的高光时刻 · 精气神", "cover": "category-talent.webp",
         "desc": "春日才艺与精神面貌展示，唱歌、乐器、太极、走秀均可。",
         "ai_label": "不服老风采", "reward_text": "舞台麦克风支架 · 420 朵",
         "topic_tag": "#龄花里我的高光时刻", "interactive_tag": "#开春秀出精气神",
         "share_template": "春回大地，银发也精彩。转发为不服老点赞。"},
        {"title": "元宵老歌会", "track": "记忆里的那首歌 · 老歌", "cover": "category-culture.webp",
         "desc": "唱一首老歌，或晒一张元宵老照片讲往事，30—60 秒。",
         "ai_label": "怀旧老歌", "reward_text": "暖心保温杯 · 440 朵",
         "topic_tag": "#龄花里记忆里的那首歌", "interactive_tag": "#那年元宵那首歌",
         "share_template": "老歌里有旧时光。转发给同龄人，一起回味。"},
        {"title": "元宵家宴", "track": "妈妈的拿手菜 · 美食", "cover": "category-food.webp",
         "desc": "做汤圆、节气家宴的过程，可结合雨水节气讲春季食养。",
         "ai_label": "春季食养", "reward_text": "暖心保温杯 · 440 朵",
         "topic_tag": "#龄花里妈妈的拿手菜", "interactive_tag": "#自己包的汤圆才是元宵味",
         "share_template": "汤圆做法转给家里人，春季食养也用得上。"},
        {"title": "春日健步太极", "track": "活力打卡 21 天 · 锻炼", "cover": "category-health.webp",
         "desc": "健步走、太极、八段锦等日常锻炼片段，展示坚持与活力。",
         "ai_label": "活力打卡", "reward_text": "暖心保温杯 · 440 朵",
         "topic_tag": "#龄花里活力打卡21天", "interactive_tag": "#春天动起来打卡第1天",
         "share_template": "我开始了春日打卡，欢迎老伙伴一起动起来。"},
    ],
}

REGULAR_EVENTS = [
    {
        "title": "大秧歌扭起来",
        "track": "常规赛事 · 民俗风采赛",
        "cover": "yangge.webp",
        "desc": "拍一段秧歌、腰鼓、舞龙舞狮或民俗队列表演，30—60 秒，可个人展示或社区队伍集体出镜。",
        "ai_label": "每半月一期 · 长期开放",
        "reward_text": "最佳民俗风采奖 · 小红花兑换",
        "topic_tag": "#龄花里大秧歌扭起来",
        "interactive_tag": "#我们这儿的秧歌最带劲",
        "share_template": "这是我们村的秧歌，转发给老乡看看，热闹热闹。",
        "heat": 92,
        "participant_count": 518,
        "like_count": 860,
    },
    {
        "title": "健身养生打卡",
        "track": "常规赛事 · 日常锻炼坚持赛",
        "cover": "wellness.webp",
        "desc": "太极拳、八段锦、五禽戏、健身气功、健步走、广场舞、柔力球、抖空竹皆可参与，30—60 秒。",
        "ai_label": "每半月一期 · 长期开放",
        "reward_text": "坚持之星奖 · 银龄健康之星证书",
        "topic_tag": "#龄花里健身养生打卡",
        "interactive_tag": "#今天你动起来了吗",
        "share_template": "我开始养生打卡了，欢迎老伙伴一起动起来，互相鼓励。",
        "heat": 90,
        "participant_count": 462,
        "like_count": 790,
    },
]

SERVICE_V3_ITEMS = [
    # 01 杏林学堂 (4 堂名师课)
    ("v3-academy-yu", "academy", "于教授讲药膳食养", 1, {
        "image": "category-food.webp",
        "badge": "领衔名师课",
        "summary": "吃对食材，就是最好的养生。于教授带您认识常见食材的性味与搭配。",
        "body": "本课由于教授主讲，从寒热温凉四性出发，手把手教您根据季节和自身体质挑选家常食材，吃出精气神。",
        "instructor": "于教授 · 药膳食养专家",
        "instructor_badge": "于",
        "duration": "12:36",
        "featured": True,
        "tags": ["食材性味", "体质搭配"],
        "state": "open",
    }),
    ("v3-academy-mao", "academy", "毛教授讲中医养生", 2, {
        "image": "wellness.webp",
        "badge": "名师讲堂",
        "summary": "顺应四时节气调养身心，毛教授用家常话讲清中医治未病的核心方法。",
        "body": "毛教授结合银龄常见作息与节气变化，讲解起居、情志与经络调养要点，简单好记、每天都能照着做。",
        "instructor": "毛教授 · 中医养生",
        "instructor_badge": "毛",
        "duration": "15:08",
        "featured": False,
        "tags": ["四时养生", "中医调理"],
        "state": "open",
    }),
    ("v3-academy-chen", "academy", "国学老师讲国学", 3, {
        "image": "category-culture.webp",
        "badge": "名师讲堂",
        "summary": "读经典、品人生，在诗词与传统家风里滋养晚年好心境。",
        "body": "陈老师带您精读经典名篇与传统家训，把传统文化里的豁达智慧融入日常生活。",
        "instructor": "陈老师 · 国学讲师",
        "instructor_badge": "陈",
        "duration": "10:42",
        "featured": False,
        "tags": ["国学经典", "养心修身"],
        "state": "open",
    }),
    ("v3-academy-li", "academy", "老师教养生功法", 4, {
        "image": "category-health.webp",
        "badge": "名师讲堂",
        "summary": "站着就能练的八段锦与经络拍打操，动作舒缓不伤膝盖。",
        "body": "李老师分解示范日常舒筋活络功法，配合呼吸节奏，每天 15 分钟帮助改善气血循环与睡眠质量。",
        "instructor": "李老师 · 功法教练",
        "instructor_badge": "李",
        "duration": "18:20",
        "featured": False,
        "tags": ["八段锦", "居家锻炼"],
        "state": "open",
    }),
    # 02 药膳食养 (4 道调理膳视频)
    ("v3-diet-yam", "diet", "山药枸杞排骨汤", 11, {
        "image": "reward-food-box.webp",
        "summary": "健脾养胃，温补不燥",
        "body": "精选铁棍山药、宁夏枸杞与肋排慢炖，少油少盐，健脾益气，适合秋冬季节全家日常调理。",
        "tags": ["健脾益气", "食材搭配"],
        "duration": "06:15",
        "state": "open",
    }),
    ("v3-diet-tremella", "diet", "红枣桂圆银耳羹", 12, {
        "image": "reward-herbal-tea.webp",
        "summary": "补血养颜，宁心安神",
        "body": "古田银耳小火熬出胶质，配去核红枣与桂圆肉，清甜温润，睡前小碗更助安神。",
        "tags": ["养血安神", "烹饪方法"],
        "duration": "05:40",
        "state": "open",
    }),
    ("v3-diet-lamb", "diet", "当归生姜羊肉汤", 13, {
        "image": "v9-event-winter-feast.jpg",
        "summary": "冬日温补，驱寒暖身",
        "body": "传承《金匮要略》经典温补食方，生姜去膻增温，适合手脚易凉的长辈冬日适量进补。",
        "tags": ["温阳散寒", "食材搭配"],
        "duration": "07:22",
        "state": "open",
    }),
    ("v3-diet-porridge", "diet", "莲子百合芡实粥", 14, {
        "image": "reward-grain-box.webp",
        "summary": "养心润肺，健脾祛湿",
        "body": "莲子去芯、干百合与芡实提前浸泡，与粳米同煮至绵软易消化，清晨一碗温润养胃。",
        "tags": ["养心健脾", "烹饪方法"],
        "duration": "05:58",
        "state": "open",
    }),
    # 03 康养游学 (4 处好基地)
    ("v3-retreat-hotspring", "retreat", "山林温泉康养基地", 21, {
        "image": "journey.webp",
        "category_label": "温泉疗养",
        "location": "浙江 · 青山绿水间",
        "summary": "依山傍水的森林温泉与中医理疗配套，节奏舒缓，全程无购物。",
        "body": "基地位于浙江生态山林，配备恒温养生泡池、药浴理疗室与营养药膳餐厅，适合银龄朋友慢游休养。",
        "tags": ["森林温泉", "药浴"],
        "state": "open",
    }),
    ("v3-retreat-watertown", "retreat", "江南水乡康养小镇", 22, {
        "image": "category-travel.webp",
        "category_label": "文化慢游",
        "location": "江苏 · 运河水乡",
        "summary": "枕水而居、晨练品茶，感受古镇慢生活与江南非遗文化。",
        "body": "精选无障碍适老化江南水乡康养驿站，每日安排早茶漫步、名师国学沙龙与评弹赏析。",
        "tags": ["古镇", "茶养"],
        "state": "open",
    }),
    ("v3-retreat-seaside", "retreat", "海滨康养度假村", 23, {
        "image": "warm-life.webp",
        "category_label": "海景疗养",
        "location": "海南 · 阳光海岸",
        "summary": "冬季避寒旅居优选，海风暖阳配海鲜药膳，结伴同行更安心。",
        "body": "地处阳光海岸线，气候温暖干燥，配备医护值守、海滨慢行步道与社区兴趣小组活动。",
        "tags": ["气候疗养", "海鲜膳"],
        "state": "open",
    }),
    ("v3-retreat-manor", "retreat", "田园康养庄园", 24, {
        "image": "category-family.webp",
        "category_label": "田园体验",
        "location": "云南 · 花海梯田",
        "summary": "四季花海、有机农耕与茶山漫步，拍出最美银龄旅拍作品。",
        "body": "坐落于四季如春的花海梯田旁，可体验轻农耕采摘、鲜花茶制作与康养旅拍。",
        "tags": ["花海", "农耕"],
        "state": "open",
    }),
]

V15_REWARD_PRODUCTS = [
    ("全家福相框礼盒", "冬日全家福专场 · 人气奖励定制相框", "暖心日用", "goods", 460, "v9-reward-photo-frame.png", True, 1),
    ("暖心保温杯 500ml", "跨年金曲专场 · 人气奖励冬季保暖", "暖心日用", "goods", 440, "v9-reward-thermos.png", True, 2),
    ("舞台麦克风支架", "跨年才艺秀 · 人气奖励唱出高光时刻", "暖心日用", "goods", 420, "v9-reward-mic-stand.png", True, 3),
    ("书法字帖套装 全套", "新年手作 · 书法赛事奖励含笔墨纸砚", "暖心日用", "goods", 350, "v9-reward-calligraphy.png", True, 4),
    ("社区公益包", "把一份心意送到需要的地方", "公益专区", "charity", 300, "category-public-welfare.webp", False, 20),
    ("爱心助老餐", "为社区独居老人送一顿热饭", "公益专区", "charity", 200, "reward-charity-meal.webp", False, 21),
]


def run_upgrade_v2_data(db: Session) -> dict:
    summary = {"events_upserted": 0, "regular_upserted": 0, "services_v3": 0, "live_disabled": 0, "products_updated": 0}

    # 1. Update brand banners in AppSetting to clean text-free 720x1120 photography backgrounds
    brand_row = db.get(AppSetting, "content:brand")
    v9_banners = copy.deepcopy(CONTENT_DEFAULTS["brand"]["banners"])
    v9_map = [("banner-bg-community.jpg", "媒体共建"), ("banner-bg-sponsor.jpg", "总冠名"), ("banner-bg-shop.jpg", "平价商城")]
    for b, (img, nm) in zip(v9_banners, v9_map):
        b["image"] = img
        b["name"] = nm
    if brand_row is None:
        content_obj = copy.deepcopy(CONTENT_DEFAULTS["brand"])
        content_obj["banners"] = v9_banners
        db.add(AppSetting(key="content:brand", value={"revision": 1, "content": content_obj}))
    else:
        raw = brand_row.value if isinstance(brand_row.value, dict) else {}
        if "content" in raw and isinstance(raw["content"], dict):
            content_obj = copy.deepcopy(raw["content"])
            rev = int(raw.get("revision", 0)) + 1
        else:
            content_obj = copy.deepcopy(CONTENT_DEFAULTS["brand"])
            rev = 1
        # Keep the published sequence and edits if operators have added slides.
        if not any(str(b.get("id", "")).startswith("custom-") for b in content_obj.get("banners", [])):
            content_obj["banners"] = v9_banners
            brand_row.value = {"revision": rev, "content": content_obj}

    # 2. Ensure V15 reward & charity products exist and cash products have realistic cost_cents
    reward_product_map: dict[str, Product] = {}
    for name, subtitle, cat, kind, price, image, featured, order_no in V15_REWARD_PRODUCTS:
        p = db.scalar(select(Product).where(Product.name == name))
        if p is None:
            p = Product(
                name=name,
                subtitle=subtitle,
                reward_desc=subtitle,
                category=cat,
                kind=kind,
                price=price,
                image=image,
                stock=999,
                featured=featured,
                active=True,
                storefront=(kind == "goods"),
                sort_order=order_no,
                cash_price=0,
                max_deduct_cash=0,
            )
            db.add(p)
            db.flush()
        else:
            p.subtitle = subtitle
            p.reward_desc = subtitle
            p.category = cat
            p.price = price
            p.image = image
            p.featured = featured
            p.active = True
            if kind == "goods":
                p.storefront = True
            p.sort_order = order_no
        reward_product_map[name] = p
        summary["products_updated"] += 1

    # Give existing cash products realistic cost/shipping so OPC commission calculations produce real net profit
    for cp in db.scalars(select(Product).where(Product.cash_price > 0)).all():
        if cp.cost_cents == 0:
            cp.cost_cents = int(cp.cash_price * 0.45)
        if cp.shipping_cost_cents == 0:
            cp.shipping_cost_cents = min(500, int(cp.cash_price * 0.08))

    # 3. Upsert 5 seasons x 6 themes = 30 themed events
    for season_id, entries in SEASON_THEMES.items():
        if db.get(Season, season_id) is None:
            continue
        for pos, cfg in enumerate(entries):
            titles = [cfg["title"]]
            if season_id == 1 and cfg["title"] == "冬日全家福专场":
                titles.append("冬日全家福")
            ev = db.scalar(select(Event).where(Event.season_id == season_id, Event.title.in_(titles)))
            if ev is None:
                ev = Event(
                    season_id=season_id,
                    title=cfg["title"],
                    geo="全国",
                    status_text="报名进行中",
                    video_status="视频号投稿",
                )
                db.add(ev)
                db.flush()
            ev.track = cfg["track"]
            ev.subtitle, ev.category = (part.strip() for part in ev.track.split("·", 1))
            ev.badge_image = cfg.get("badge_image", "")
            ev.cover = cfg["cover"]
            ev.desc = cfg["desc"]
            ev.ai_label = cfg["ai_label"]
            ev.reward_text = cfg["reward_text"]
            ev.topic_tag = cfg["topic_tag"]
            ev.interactive_tag = cfg["interactive_tag"]
            ev.share_template = cfg["share_template"]
            ev.sort_order = pos
            ev.featured = bool(cfg.get("featured", False))
            ev.is_regular = False
            if ev.heat == 0 and cfg.get("heat"):
                ev.heat = cfg["heat"]
            if ev.participant_count == 0 and cfg.get("participant_count"):
                ev.participant_count = cfg["participant_count"]
            if ev.like_count == 0 and cfg.get("like_count"):
                ev.like_count = cfg["like_count"]
            # Link signature reward product for Season 1
            for pname, pobj in reward_product_map.items():
                if pname.split(" ")[0] in cfg["reward_text"] and pobj.kind == "goods":
                    ev.reward_product_id = pobj.id
                    break
            if db.get(SeasonEntry, ev.id) is None:
                db.add(SeasonEntry(event_id=ev.id))
            summary["events_upserted"] += 1

    # Update Season 1 home_gifts to the 4 V9 signature rewards
    gift_ids = [reward_product_map[n].id for n in ("全家福相框礼盒", "暖心保温杯 500ml", "舞台麦克风支架", "书法字帖套装 全套")]
    hg = db.get(AppSetting, "home_gifts:1")
    if hg is None:
        db.add(AppSetting(key="home_gifts:1", value=gift_ids))
    else:
        hg.value = gift_ids

    # 4. Upsert 2 standing regular events
    for pos, cfg in enumerate(REGULAR_EVENTS):
        ev = db.scalar(select(Event).where(Event.is_regular.is_(True), Event.title == cfg["title"]))
        if ev is None:
            ev = Event(
                season_id=None,
                is_regular=True,
                title=cfg["title"],
                geo="全国",
                status_text="报名进行中",
                video_status="视频号投稿",
            )
            db.add(ev)
            db.flush()
        ev.track = cfg["track"]
        ev.cover = cfg["cover"]
        ev.desc = cfg["desc"]
        ev.ai_label = cfg["ai_label"]
        ev.reward_text = cfg["reward_text"]
        ev.topic_tag = cfg["topic_tag"]
        ev.interactive_tag = cfg["interactive_tag"]
        ev.share_template = cfg["share_template"]
        ev.sort_order = pos
        ev.heat = max(ev.heat, cfg["heat"])
        ev.participant_count = max(ev.participant_count, cfg["participant_count"])
        ev.like_count = max(ev.like_count, cfg["like_count"])
        summary["regular_upserted"] += 1

    # 5. Service V3: disable legacy live items & seed 12 V3 items
    for live_item in db.scalars(select(ServiceItem).where(ServiceItem.kind == "live", ServiceItem.active.is_(True))).all():
        live_item.active = False
        summary["live_disabled"] += 1

    for key, kind, title, sort_order, content in SERVICE_V3_ITEMS:
        row = db.scalar(select(ServiceItem).where(ServiceItem.demo_key == key))
        if row is None:
            db.add(ServiceItem(demo_key=key, kind=kind, title=title, content=content, active=True, sort_order=sort_order))
        else:
            row.kind = kind
            row.title = title
            row.content = content
            row.active = True
            row.sort_order = sort_order
        summary["services_v3"] += 1

    # 6. Backfill invite codes for existing users
    for u in db.scalars(select(User).where(User.invite_code.is_(None))).all():
        ensure_user_invite_code(db, u)

    # 7. Ensure demo OPC Channel Center & OPC Manager exist for immediate local verification
    ch = db.scalar(select(Promoter).where(Promoter.invite_code == "CHNHZ001"))
    if ch is None:
        ch = Promoter(name="杭州渠道服务中心", type="CHANNEL_CENTER", status="ACTIVE", invite_code="CHNHZ001")
        db.add(ch)
        db.flush()
    mgr = db.scalar(select(Promoter).where(Promoter.invite_code == "OPCHZ001"))
    if mgr is None:
        first_user = db.scalar(select(User).where(User.deleted_at.is_(None)).order_by(User.id).limit(1))
        mgr = Promoter(
            name="杭城社区主理人",
            type="OPC_MANAGER",
            status="ACTIVE",
            invite_code="OPCHZ001",
            channel_center_id=ch.id,
            user_id=first_user.id if first_user else None,
        )
        db.add(mgr)

    db.commit()
    return summary


if __name__ == "__main__":
    with SessionLocal() as db:
        res = run_upgrade_v2_data(db)
        print("UPGRADE_V2_DATA_OK:", res)
