"""Validate and normalize uploaded images before writing any public files."""
from io import BytesIO
from pathlib import Path
import re
from urllib.parse import urljoin
from tempfile import NamedTemporaryFile

from PIL import Image, ImageOps

from app.config import get_settings
from app.errors import bad_request
from app.rules import asset_url


def member_cover_name(ref: str | None) -> str | None:
    match = re.fullmatch(r"upload:submissions/([0-9]+-[0-9a-f]{32}\.webp)", ref or "")
    return match[1] if match else None


def work_cover_url(work) -> str | None:
    name = member_cover_name(work.cover_url)
    if not name:
        return asset_url(work.cover_url)
    if work.status != "approved":
        return None
    return urljoin(get_settings().UPLOAD_BASE_URL, f"/api/v1/submissions/{work.id}/cover/{name}")


def encode_image(file, *, lossless: bool = False) -> bytes:
    limit = 8 * 1024 * 1024
    raw = file.read(limit + 1)
    if len(raw) > limit:
        raise bad_request("图片不能超过 8 MB")
    try:
        with Image.open(BytesIO(raw), formats=("JPEG", "PNG", "WEBP")) as image:
            if image.width * image.height > 24_000_000:
                raise bad_request("图片不能超过 2400 万像素")
            image.thumbnail((1600, 1600))
            normalized = ImageOps.exif_transpose(image).convert("RGBA")
            normalized.info.clear()
            encoded = BytesIO()
            normalized.save(encoded, format="WEBP", lossless=lossless, quality=85)
            return encoded.getvalue()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        raise bad_request("请选择有效的 JPG、PNG 或 WebP 图片") from None


def write_image(target: Path, content: bytes) -> None:
    target.parent.mkdir(exist_ok=True, parents=True)
    with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
        temp_path = Path(tmp.name)
    try:
        temp_path.write_bytes(content)
        temp_path.chmod(0o644)
        temp_path.replace(target)
    finally:
        temp_path.unlink(missing_ok=True)
