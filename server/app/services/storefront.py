from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.errors import bad_request
from sqlalchemy import select

from app.models import AppSetting, Product

CASH_DEFAULTS = ["新品上架", "日用百货", "居家好物", "节日礼盒", "健康养生", "药膳食养", "有机食品", "非遗好物"]
OLD_CASH = ["精选好物", "日用百货", "药膳养生", "适老用品", "节气礼盒"]
CASH_GROUPS = {"药膳养生": "药膳食养", "适老用品": "健康养生", "节气礼盒": "节日礼盒", "居家日用": "居家好物"}
FLOWER_GROUPS = {"好物兑换": "暖心日用", "日用百货": "暖心日用", "药膳养生": "食养好物", "节气礼盒": "食养好物"}
BannerImage = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500,
    pattern=r"^(?:upload:products/[0-9a-f]{64}\.webp|https://[^\s]+|[\w.-]+\.(?:png|jpe?g|webp))?$")]


Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=40)]
Copy = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)]


class CharityNews(BaseModel):
    product_id: int = Field(gt=0)
    progress: str = Field(max_length=300)
    result: str = Field(max_length=500)
    published: bool


class Storefront(BaseModel):
    title: Name = "小红花商城"
    flower_headline: Name = "小红花换好礼"
    flower_caption: Name = "小红花换真东西"
    flower_image: BannerImage = ""
    cash_caption: Name = "源头直供 · 平价好物"
    cash_badge: Name = "源头直供"
    cash_image: BannerImage = ""
    tip: Copy = "参赛通过，点赞互动，每日打卡都能攒花"
    flower_enabled: bool = True
    flower_title: Name = "好物兑换"
    flower_categories: list[Name] = ["暖心日用", "食养好物"]
    cash_enabled: bool = True
    cash_title: Name = "龄花优选"
    cash_headline: Copy = "为银龄，建一个更懂他们的商城"
    cash_description: Copy = "好货从源头直达 · 物美价优 · 看得懂 · 买得放心"
    cash_categories: list[Name] = CASH_DEFAULTS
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


def normalize(raw):
    """Apply split-page defaults only to untouched fields from the old combined editor."""
    data = dict(raw)
    if "cash_caption" not in data:
        if data.get("cash_categories") == OLD_CASH:
            data.pop("cash_categories")
        if data.get("cash_description") == "好货从源头直达 · 平价微利 · 不与优惠券叠加 · 运费全免":
            data.pop("cash_description")
    return Storefront.model_validate(data).model_dump()


def category_for(cfg, product):
    if product.kind == "charity":
        return "公益专区"
    categories = cfg["cash_categories" if product.cash_price else "flower_categories"]
    group = product.category
    aliases = CASH_GROUPS if product.cash_price else FLOWER_GROUPS
    return group if group in categories else aliases.get(group, group)


def move_categories(db, area, before, after, moves):
    key = area + "_categories"
    old, new = set(before[key]), set(after[key])
    if set(moves) - old or set(moves.values()) - new:
        raise bad_request("分类已变更，请刷新后重试")
    if area == "cash" and ("新品上架" in moves or "新品上架" in moves.values()):
        raise bad_request("新品上架由商品的新品开关控制")
    stmt = select(Product).where(Product.kind == "goods",
        Product.cash_price > 0 if area == "cash" else Product.cash_price == 0)
    for product in db.scalars(stmt.order_by(Product.id).with_for_update()):
        group = category_for(before, product)
        if group in moves:
            product.category = moves[group]
        elif group in old - new and group != "新品上架":
            raise bad_request(f"「{group}」仍有关联商品，请先调整商品分类")


def config(db):
    row = db.get(AppSetting, "content:storefront")
    return normalize(row.value["content"]) if row else Storefront().model_dump()


def enabled(cfg, product):
    key = "charity" if product.kind == "charity" else "cash" if product.cash_price else "flower"
    return cfg[key + "_enabled"]


def require_enabled(db, product):
    if not enabled(config(db), product):
        raise bad_request("该商城专区暂未开放")
