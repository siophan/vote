"""Copy the image assets the API references from the H5 prototype build
(ui/dist/assets/generated/) into server/static/assets/, shrunk for phones.

Each image is scaled down to what a 3x phone screen needs where it is shown (see
MAX_WIDTH; aspect ratio kept, never scaled up) and re-encoded as WebP at QUALITY.
A target whose mtime matches its source is up to date; --force redoes all of them.

Usage: uv run python scripts/sync_assets.py [--source DIR] [--force]
"""

import argparse
import os
import re
from pathlib import Path

from PIL import Image

SERVER_DIR = Path(__file__).resolve().parent.parent
DEFAULT_SOURCE = SERVER_DIR.parent / "ui" / "dist" / "assets" / "generated"
DEST = SERVER_DIR / "static" / "assets"

PATTERNS = [
    r"event-cover-\d+\.webp",
    r"theme-scene-\d+\.webp",
    r"category-[a-z-]+\.webp",
    r"reward-[a-z-]+\.webp",
]
NAMES = {
    "red-heart.webp",
    "sunset-talent.webp",
    "wellness.webp",
    "journey.webp",
    "warm-life.webp",
    "yangge.webp",
    "hero-community-v2.webp",
    "logo-linghua-li.webp",
    "icon-sprite.webp",
}

QUALITY = 75
# Largest width (px) by file-name prefix; others keep their width and are only re-encoded.
MAX_WIDTH = {
    "logo-": 384,  # shown as a small mark
    "icon-sprite": 1000,  # 5 columns; a badge is 68rpx wide, the sprite scales with it
    "reward-": 720,  # half-width product cards
    "category-": 900,  # category tiles and inspiration covers
}


def wanted(name: str) -> bool:
    return name in NAMES or any(re.fullmatch(p, name) for p in PATTERNS)


def max_width(name: str) -> int | None:
    return next((w for prefix, w in MAX_WIDTH.items() if name.startswith(prefix)), None)


def compress(src: Path, target: Path) -> None:
    with Image.open(src) as im:
        im.load()
        limit = max_width(src.name)
        if limit and im.width > limit:
            im = im.resize((limit, round(im.height * limit / im.width)), Image.Resampling.LANCZOS)
        tmp = target.with_suffix(".tmp")
        im.save(tmp, "WEBP", quality=QUALITY, method=6)
    tmp.replace(target)
    st = src.stat()
    os.utime(target, (st.st_atime, st.st_mtime))  # marks the target as made from this source


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--force", action="store_true", help="recompress every image")
    args = parser.parse_args()
    src: Path = args.source
    if not src.is_dir():
        raise SystemExit(f"source directory not found: {src}")
    DEST.mkdir(parents=True, exist_ok=True)
    done = skipped = before = after = 0
    for f in sorted(src.iterdir()):
        if not f.is_file() or not wanted(f.name):
            continue
        target = DEST / f.name
        if not args.force and target.exists() and int(target.stat().st_mtime) == int(f.stat().st_mtime):
            skipped += 1
            continue
        compress(f, target)
        done += 1
        before += f.stat().st_size
        after += target.stat().st_size
    missing = sorted(n for n in NAMES if not (DEST / n).exists())
    print(f"compressed {done} ({before // 1024} KB -> {after // 1024} KB), up-to-date {skipped}, dest {DEST}")
    if missing:
        print("WARNING missing:", ", ".join(missing))


if __name__ == "__main__":
    main()
