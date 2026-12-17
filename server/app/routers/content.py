"""Versioned operations content shared by the mini-program and management console."""
import json
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field, StringConstraints, ValidationError, model_validator
from sqlalchemy import select

from app.deps import CurrentAdmin, DB
from app.errors import bad_request
from app.models import AppSetting, Product
from app.services.storefront import Storefront, Guide, normalize, move_categories
from app.services.opc import Distribution, DEFAULT_RULES
from app.rules import LEVELS
from app.services.common import insert_ignore

router = APIRouter(tags=["content"])
DEFAULTS = json.loads((Path(__file__).resolve().parents[1] / "content_defaults.json").read_text(encoding="utf8"))
DEFAULTS["levels"] = {"items":[{"threshold":t,"name":n} for t,n in LEVELS]}
DEFAULTS.update(storefront=Storefront().model_dump(), guide=Guide().model_dump(), distribution=DEFAULT_RULES)
Key = Literal["storefront","guide","distribution","brand", "faq", "user", "privacy","levels","showcase","posters"]
Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]
EventTarget = Annotated[str, StringConstraints(pattern=r"^event_(submit|detail):[1-9][0-9]{0,8}$")]
Target = Literal["events", "mall", "submit", "home_events", "home_rewards", "services", "support"] | EventTarget


class Feature(BaseModel):
    title: Text
    detail: Text


class Banner(BaseModel):
    id: str = Field(pattern=r"^(community|sponsor|shop|custom-[a-z0-9]{1,32})$")
    image: str = Field(default="", max_length=500)
    name: Text
    kicker: Text
    line: Text
    prefix: str = Field(max_length=80)
    highlight: Text
    description: Text
    primary: Text
    secondary: Text
    primary_target: Target
    secondary_target: Target
    features: list[Feature] = Field(min_length=3, max_length=3)


class Brand(BaseModel):
    name: Text
    tagline: Text
    logo: Text
    endorsement: Text
    partners: Text
    sponsor: Text
    sponsor_caption: Text
    feed_limit: int = Field(ge=1, le=40)
    batch_size: int = Field(ge=1, le=10)
    banners: list[Banner] = Field(min_length=3, max_length=10)

    @model_validator(mode="after")
    def validate_slots(self):
        ids = {s.id for s in self.banners}
        if len(ids) != len(self.banners) or not {"community", "sponsor", "shop"} <= ids:
            raise ValueError("请保留三张基础轮播，轮播标识不能重复")
        if any(s.id.startswith("custom-") and not s.image.strip() for s in self.banners):
            raise ValueError("请上传新增轮播的背景图")
        if self.batch_size > self.feed_limit:
            raise ValueError("每批数量不能超过作品池")
        return self


class Question(BaseModel):
    q: Text
    a: Text


class FAQ(BaseModel):
    items: list[Question] = Field(max_length=60)


class Section(BaseModel):
    h: Text
    p: list[Text] = Field(min_length=1,max_length=80)


class Agreement(BaseModel):
    title: Text
    updated: Text
    intro: Text
    sections: list[Section] = Field(min_length=1,max_length=80)


class Level(BaseModel):
    name: str = Field(min_length=1,max_length=40)
    threshold: int = Field(ge=0,le=1000000000)


class Levels(BaseModel):
    items: list[Level] = Field(min_length=1,max_length=50)

    @model_validator(mode="after")
    def thresholds(self):
        points=[v.threshold for v in self.items]
        if points[0]!=0 or points!=sorted(set(points)):
            raise ValueError("第一档须从零开始，后续门槛须递增")
        return self


Cover = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500,
    pattern=r"^(?:upload:(?:events|content)/[0-9a-f]{64}\.webp|https://[^\s]+|[\w.-]+\.(?:png|jpe?g|webp))?$")]


class ShowcaseItem(BaseModel):
    title: Text
    desc: Text
    source: Text
    cover: Cover
    url: str = Field(default="", max_length=1000, pattern=r"^(?:https://[^\s]+)?$")


class Showcase(BaseModel):
    items: list[ShowcaseItem] = Field(max_length=40)


class PosterItem(BaseModel):
    label: str = Field(min_length=1, max_length=12)
    sub: str = Field(min_length=1, max_length=12)
    title: str = Field(min_length=1, max_length=50)
    text: str = Field(min_length=1, max_length=160)
    cover: Cover = ""


class Posters(BaseModel):
    items: list[PosterItem] = Field(min_length=3, max_length=3)


MODELS = dict(storefront=Storefront, guide=Guide, distribution=Distribution, levels=Levels,brand=Brand, faq=FAQ, user=Agreement, privacy=Agreement,
              showcase=Showcase, posters=Posters)


@router.get("/content/{name}")
def public_content(name: Key, db: DB, event_links: bool = False, yangge_links: bool = False):
    setting = db.get(AppSetting, "content:" + name)
    result = setting.value if setting else {"revision":0,"content":DEFAULTS[name]}
    if name == "distribution":
        raise bad_request("请在分润后台查看配置")
    if name == "storefront":
        from app.rules import asset_url
        cfg = normalize(result["content"])
        for key in ("cash_image", "flower_image"):
            cfg[key] = asset_url(cfg[key]) or ""
        ids = set(db.scalars(select(Product.id).where(Product.kind == "charity", Product.active.is_(True))))
        return dict(result, content=dict(cfg, projects=[p for p in cfg["projects"]
                    if cfg["charity_enabled"] and p["published"] and p["product_id"] in ids]))
    if name == "showcase":
        from app.rules import asset_url
        return dict(result, content={"items":[dict(i, coverUrl=asset_url(i["cover"])) for i in result["content"]["items"]]})
    if name == "brand":
        from app.rules import asset_url
        content = dict(result["content"])
        if content["logo"].startswith("upload:"):
            content["logo"] = asset_url(content["logo"])
        content["banners"] = [dict(b, image=asset_url(b.get("image")) or "") for b in content["banners"]]
        if any(b["id"] == "custom-yangge" for b in content["banners"]):
            from app.services.yangge import settings
            campaign = settings(db, public=False)
            if not campaign.published or (campaign.hide_legacy_banner and not yangge_links):
                content["banners"] = [b for b in content["banners"] if b["id"] != "custom-yangge"]
            elif yangge_links:
                for banner in content["banners"]:
                    if banner["id"] == "custom-yangge":
                        banner.update(primary_target="yangge_signup", secondary_target="yangge_center")
        # Older mini-programs treat unknown targets as a scroll to the home event list.
        if not event_links:
            for banner in content["banners"]:
                for field in ("primary_target", "secondary_target"):
                    target = banner.get(field) or ""
                    if target.startswith("event_submit:"):
                        banner[field] = "submit"
                    elif target.startswith("event_detail:"):
                        banner[field] = "events"
        return dict(result, content=content)
    return result


@router.get("/admin/content/{name}")
def editable_content(name: Key, db: DB, admin: CurrentAdmin):
    setting = db.get(AppSetting, "content:" + name)
    result = setting.value if setting else {"revision":0,"content":DEFAULTS[name]}
    if name == "storefront":
        return dict(result, content=normalize(result["content"]))
    if name == "brand":
        return dict(result, content=Brand.model_validate(result["content"]).model_dump())
    return result


class Update(BaseModel):
    revision: int = Field(ge=0)
    content: dict
    category_area: Literal["cash", "flower"] | None = None
    category_moves: dict[str, str] = Field(default_factory=dict)


@router.put("/admin/content/{name}")
def save_content(name: Key, data: Update, db: DB, admin: CurrentAdmin):
    try:
        value = MODELS[name].model_validate(data.content).model_dump()
    except ValidationError as e:
        if e.errors()[0]["type"] == "value_error":
            raise bad_request(str(e.errors()[0]["ctx"]["error"])) from None
        raise bad_request("请检查 " + ".".join(map(str,e.errors()[0]["loc"])) + " 字段及内容数量") from None
    if name == "storefront":
        for project in value["projects"]:
            product = db.get(Product, project["product_id"])
            if not product or product.kind != "charity":
                raise bad_request("请关联有效的公益商品 ID")
    key = "content:" + name
    db.execute(insert_ignore(db,AppSetting).values(key=key,value={"revision":0,"content":DEFAULTS[name]})
               .on_conflict_do_nothing(index_elements=["key"]))
    setting = db.scalar(select(AppSetting).where(AppSetting.key==key).with_for_update())
    before = setting.value
    if before["revision"] != data.revision:
        raise bad_request("其他管理员已保存，请刷新后重新编辑")
    if name == "storefront":
        # Old clients may not know both pages' banner fields.
        original = normalize(before["content"])
        value = {**original, **{k: v for k, v in value.items() if k in data.content}}
        if data.category_area:
            move_categories(db, data.category_area, original, value, data.category_moves)
    db.add(AppSetting(key=f"{key}:{data.revision}", value=before))
    setting.value = {"revision":data.revision+1,"content":value}
    db.commit()
    return setting.value


@router.get("/admin/content/{name}/versions")
def versions(name: Key, db: DB, admin: CurrentAdmin):
    rows = db.scalars(select(AppSetting).where(AppSetting.key.like(f"content:{name}:%")))
    return sorted([r.value for r in rows], key=lambda v:v["revision"],reverse=True)
