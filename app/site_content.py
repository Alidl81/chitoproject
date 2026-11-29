"""Editable copy for the public site. Only these text fields are published."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from app.config import settings

FIELDS = {
    "eyebrow": ("معرفی کوتاه بالای صفحه", 90),
    "hero_title": ("خط اول عنوان", 36),
    "hero_accent": ("خط دوم عنوان", 36),
    "intro": ("متن معرفی", 320),
    "services_intro": ("توضیح بخش خدمات", 240),
    "order_note": ("راهنمای پیگیری سفارش", 320),
    **{
        f"faq_{i}_{part}": (f"{label} {i}", limit)
        for i in range(1, 4)
        for part, label, limit in (("question", "سؤال", 120), ("answer", "پاسخ", 650))
    },
}

DEFAULTS = json.loads(
    Path(__file__).with_name("templates").joinpath("site_defaults.json").read_text(encoding="utf-8")
)


def _content_path() -> Path:
    return settings.uploads_dir / "site-content.json"


def read_site_content() -> dict[str, str]:
    try:
        overrides = json.loads(_content_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return DEFAULTS.copy()
    return {
        key: overrides.get(key, DEFAULTS[key])
        for key in FIELDS
    }


def save_site_content(values: dict[str, str]) -> None:
    overrides = {key: values[key] for key in FIELDS if values[key] != DEFAULTS[key]}
    path = _content_path()
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            json.dump(overrides, stream, ensure_ascii=False)
            stream.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
