"""Persist optional art for Vault API secret cards (file browse + clipboard paste)."""

from __future__ import annotations

import io
import shutil
from pathlib import Path
from typing import Any

from vault.paths import card_images_dir

_ALLOWED = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
_MAX_BYTES = 4_000_000


def resolve_card_image_path(meta_or_path: Any) -> Path | None:
    """Return absolute path for a stored card_image filename (or absolute path)."""
    if meta_or_path is None:
        return None
    if isinstance(meta_or_path, dict):
        raw = str(meta_or_path.get("card_image") or "").strip()
    else:
        raw = str(meta_or_path or "").strip()
    if not raw:
        return None
    p = Path(raw)
    if not p.is_absolute():
        p = card_images_dir() / raw
    return p if p.is_file() else None


def save_card_image_bytes(secret_id: str, raw: bytes, *, suffix: str = ".png") -> str:
    """Write image bytes under card-images/; return relative filename for catalog."""
    sid = str(secret_id or "").strip()
    if not sid:
        raise ValueError("secret_id required")
    if not raw or len(raw) > _MAX_BYTES:
        raise ValueError("image_too_large" if raw and len(raw) > _MAX_BYTES else "empty_image")
    ext = suffix.lower() if suffix.startswith(".") else f".{suffix.lower()}"
    if ext not in _ALLOWED:
        ext = ".png"
    dest = card_images_dir() / f"{sid}{ext}"
    # Drop prior extensions for this secret.
    for old in card_images_dir().glob(f"{sid}.*"):
        if old.resolve() != dest.resolve():
            try:
                old.unlink()
            except OSError:
                pass
    dest.write_bytes(raw)
    return dest.name


def save_card_image_file(secret_id: str, src: Path) -> str:
    src = Path(src)
    if not src.is_file():
        raise ValueError("file_not_found")
    raw = src.read_bytes()
    return save_card_image_bytes(secret_id, raw, suffix=src.suffix or ".png")


def save_card_image_from_clipboard(secret_id: str) -> str | None:
    """Grab clipboard image via Pillow; return relative filename or None if no image."""
    try:
        from PIL import ImageGrab
    except ImportError as e:
        raise RuntimeError("pillow_required") from e
    grabbed = ImageGrab.grabclipboard()
    if grabbed is None:
        return None
    if isinstance(grabbed, list):
        for item in grabbed:
            p = Path(str(item))
            if p.suffix.lower() in _ALLOWED and p.is_file():
                return save_card_image_file(secret_id, p)
        return None
    buf = io.BytesIO()
    grabbed.save(buf, format="PNG")
    return save_card_image_bytes(secret_id, buf.getvalue(), suffix=".png")


def clear_card_image(secret_id: str) -> None:
    sid = str(secret_id or "").strip()
    if not sid:
        return
    for old in card_images_dir().glob(f"{sid}.*"):
        try:
            old.unlink()
        except OSError:
            pass


def copy_card_image_aside(src_name: str, new_secret_id: str) -> str | None:
    """Duplicate an image file onto a new secret id (edit-save as new)."""
    src = resolve_card_image_path(src_name)
    if not src:
        return None
    return save_card_image_file(new_secret_id, src)
