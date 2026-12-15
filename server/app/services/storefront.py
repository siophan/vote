from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.errors import bad_request
from app.models import AppSetting

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Copy = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]


class CharityNews(BaseModel):
    product_id: int = Field(gt=0)
    progress: str = Field(max_length=300)
    result: str = Field(max_length=500)
    published: bool


class Storefront(BaseModel):
    title: Name = "小红花商城"
    tip: Copy = "参赛通过，点赞互动，每日打卡都能攒花"
    flower_enabled: bool = True
    flower_title: Name = "好物兑换"
    flower_categories: list[Name] = ["暖心日用", "食养好物"]
    cash_enabled: bool = True
    cash_title: Name = "龄花优选"
    cash_headline: Copy = "为银龄，建一个更懂他们的商城"
    cash_description: Copy = "好货从源头直达 · 平价微利 · 不与优惠券叠加 · 运费全免"
    cash_categories: list[Name] = ["精选好物", "日用百货", "药膳养生", "适老用品", "节气礼盒"]
    charity_enabled: bool = True
    charity_tip: Copy = "让每一朵花都有温度"
    projects: list[CharityNews] = []

    @model_validator(mode="after")
    def validate_groups(self):
        for names in (self.flower_categories, self.cash_categories):
            if not 1 <= len(names) <= 40 or len(set(names)) != len(names) or set(names) & {"全部", "公益专区"}:
                raise ValueError("分类请填写 1 至 40 个不重复名称，全部和公益专区为保留名称")
        if len({p.product_id for p in self.projects}) != len(self.projects):
            raise ValueError("同一公益项目只可配置一次")
        return self


class Guide(BaseModel):
    help_title: Copy = "不会报名，请找客服帮忙"
    help_detail: Copy = "不会拍、不会传，工作人员一步步帮您"
    hint: Copy = "不下载、不剪辑也能参加"
    shoot: Copy = "拍视频"
    shoot_detail: Copy = "用手机拍一段 30—60 秒{主题}视频，发到"
    copy_step: Copy = "复制链接"
    copy_detail: Copy = "在视频右上角「···」里点"
    send: Copy = "粘贴提交"
    send_detail: Copy = "回到本页，把链接"
    send_end: Copy = "提交，等待审核"
    share_default: Copy = "{作品}｜来看看我的参赛作品"


def config(db):
    row = db.get(AppSetting, "content:storefront")
    return row.value["content"] if row else Storefront().model_dump()


def enabled(cfg, product):
    key = "charity" if product.kind == "charity" else "cash" if product.cash_price else "flower"
    return cfg[key + "_enabled"]


def require_enabled(db, product):
    if not enabled(config(db), product):
        raise bad_request("该商城专区暂未开放")
