from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import User
from app.services.common import insert_ignore


def get_or_create_user(db: Session, openid: str, unionid: str | None = None) -> tuple[User, bool]:
    """Return (user, created). `created` is True only for the request that
    actually inserted the row."""
    stmt = (
        insert_ignore(db, User)
        .values(openid=openid, unionid=unionid, nickname="银龄生活家", city="",
                district="", community="", flower_balance=0, growth_value=0)
        .on_conflict_do_nothing(index_elements=["openid"])
        .returning(User.id)
    )
    new_id = db.execute(stmt).scalar_one_or_none()
    if new_id is not None:
        db.commit()
        return db.get(User, new_id), True
    db.commit()
    user = db.scalars(select(User).where(User.openid == openid)).one()
    return user, False
