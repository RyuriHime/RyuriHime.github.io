#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Local-only writing desk for the Hexo blog.

Run `pnpm run admin` and open http://127.0.0.1:4010. The server edits source
Markdown/YAML in place and can trigger a rebuild. It binds to loopback only and
is never copied into the generated public site.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import html
import json
import mimetypes
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import webbrowser

import yaml
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "source"
POSTS = SOURCE / "_posts"
ADMIN_UI = Path(__file__).resolve().parent / "admin_ui"
VENDOR = ROOT / "node_modules"
CONFIGS = [ROOT / "_config.yml", ROOT / "_config.butterfly.yml"]
PROFILE = SOURCE / "_data" / "profile.yml"
SITE_CONFIG = ROOT / "_config.yml"
THEME_CONFIG = ROOT / "_config.butterfly.yml"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".bmp"}
FM_RE = re.compile(r"^---\s*\r?\n(.*?)\r?\n---\s*\r?\n", re.S)

mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("font/woff2", ".woff2")


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def find_typora() -> Path | None:
    candidates: list[str] = []
    env = os.environ.get("TYPORA_EXE")
    if env:
        candidates.append(env)
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\Typora.exe",
        ) as key:
            candidates.insert(0, winreg.QueryValue(key, None))
    except OSError:
        pass
    home = Path.home()
    local = Path(os.environ.get("LOCALAPPDATA", ""))
    program_files = Path(os.environ.get("ProgramFiles", ""))
    candidates += [
        str(home / "Desktop" / "Typora" / "Typora.exe"),
        str(local / "Programs" / "Typora" / "Typora.exe"),
        str(program_files / "Typora" / "Typora.exe"),
    ]
    for candidate in candidates:
        try:
            path = Path(candidate)
            if path.is_file():
                return path
        except OSError:
            continue
    return None


def parse_front_matter(text: str) -> dict:
    match = FM_RE.match(text)
    if not match:
        return {}
    raw = match.group(1)
    try:
        loaded = yaml.safe_load(raw)
        if isinstance(loaded, dict):
            return loaded
    except Exception:
        pass
    fallback: dict = {}
    for line in raw.splitlines():
        m = re.match(r"^([A-Za-z0-9_-]+):\s*(.*)$", line)
        if m:
            fallback[m.group(1).lower()] = m.group(2).strip().strip("'\"")
    return fallback


def title_of(path: Path) -> str:
    try:
        fm = parse_front_matter(read_text(path))
    except OSError:
        return path.stem
    title = fm.get("title")
    if title is None:
        return path.stem
    text = str(title).strip()
    return text or path.stem


def rel(path: Path) -> str:
    return path.resolve().relative_to(ROOT).as_posix()


def resolve_allowed(relative: str) -> Path | None:
    candidate = (ROOT / relative).resolve()
    try:
        candidate.relative_to(ROOT)
    except ValueError:
        return None
    if candidate.suffix.lower() not in {".md", ".yml", ".yaml"}:
        return None
    if candidate in {p.resolve() for p in CONFIGS}:
        return candidate
    try:
        candidate.relative_to(SOURCE.resolve())
    except ValueError:
        return None
    return candidate


def list_files() -> dict:
    posts = []
    for path in POSTS.glob("*.md"):
        date = ""
        title = path.stem
        try:
            fm = parse_front_matter(read_text(path))
            if fm.get("title") is not None:
                title = str(fm.get("title")).strip() or path.stem
            raw_date = fm.get("date")
            if raw_date is not None:
                date = str(raw_date).strip()
        except OSError:
            pass
        posts.append({
            "path": rel(path),
            "title": title,
            "date": date,
            "mtime": datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
        })
    posts.sort(key=lambda item: (item["date"] or item["mtime"]), reverse=True)

    pages = []
    for path in sorted(SOURCE.glob("*/index.md")):
        if path.parent.name.startswith("_"):
            continue
        pages.append({"path": rel(path), "title": title_of(path)})

    return {
        "posts": posts,
        "pages": pages,
        "configs": [{"path": rel(path), "title": path.name} for path in CONFIGS if path.exists()],
        "profile": {"path": rel(PROFILE), "title": "关于页 · 个人资料"},
    }


PROFILE_DEFAULTS = {
    "title": "关于",
    "name": "RyuriHime",
    "tagline": "",
    "avatar": "/images/avatar.webp",
    "bio": "",
    "contacts": [],
}


def clean_contact(item, allow_menu: bool = True) -> dict | None:
    if not isinstance(item, dict):
        return None
    label = str(item.get("label", "")).strip()[:40]
    url = str(item.get("url", "")).strip()[:600]
    icon = re.sub(r"[^A-Za-z0-9 \-]", "", str(item.get("icon", ""))).strip()[:60]
    if not url:
        return None
    contact = {"label": label or "链接", "url": url, "icon": icon or "fas fa-link"}
    group = str(item.get("group", "")).strip()[:40]
    if group:
        contact["group"] = group
    if allow_menu:
        menu = [c for c in (clean_contact(x, False) for x in item.get("menu") or []) if c][:6]
        if menu:
            contact["menu"] = menu
    return contact


def read_profile() -> dict:
    data: dict = {}
    if PROFILE.exists():
        try:
            loaded = yaml.safe_load(read_text(PROFILE))
            if isinstance(loaded, dict):
                data = loaded
        except Exception:
            data = {}
    contacts = []
    for contact in (clean_contact(x) for x in data.get("contacts") or []):
        if not contact:
            continue
        menu = contact.pop("menu", [])
        contacts.append(contact)
        for child in menu:
            item = dict(child)
            item["group"] = contact["label"]
            contacts.append(item)
    return {
        "title": str(data.get("title") or PROFILE_DEFAULTS["title"]).strip(),
        "name": str(data.get("name") or PROFILE_DEFAULTS["name"]).strip(),
        "tagline": str(data.get("tagline") or "").strip(),
        "avatar": str(data.get("avatar") or PROFILE_DEFAULTS["avatar"]).strip(),
        "bio": str(data.get("bio") or "").strip("\n"),
        "contacts": contacts,
    }


def dump_profile(profile: dict) -> str:
    def q(value) -> str:
        return json.dumps(str(value or ""), ensure_ascii=False)

    lines = [
        f"title: {q(profile['title'])}",
        f"name: {q(profile['name'])}",
        f"tagline: {q(profile['tagline'])}",
        f"avatar: {q(profile['avatar'])}",
    ]
    bio = profile["bio"].strip("\n")
    if bio:
        lines.append("bio: |")
        for line in bio.splitlines():
            lines.append(f"  {line}" if line.strip() else "")
    else:
        lines.append("bio: ''")
    def contact_lines(contact: dict, indent: int) -> list[str]:
        pad = " " * indent
        lines = [
            f"{pad}- label: {q(contact['label'])}",
            f"{pad}  url: {q(contact['url'])}",
            f"{pad}  icon: {q(contact['icon'])}",
        ]
        menu = contact.get("menu") or []
        if menu:
            lines.append(f"{pad}  menu:")
            for child in menu:
                lines += contact_lines(child, indent + 4)
        return lines

    if profile["contacts"]:
        lines.append("contacts:")
        for contact in profile["contacts"]:
            lines += contact_lines(contact, 2)
    else:
        lines.append("contacts: []")
    return "\n".join(lines) + "\n"


def write_profile(payload: dict) -> dict:
    rows = [c for c in (clean_contact(x) for x in payload.get("contacts") or []) if c][:16]
    contacts: list[dict] = []
    children: list[dict] = []
    for row in rows:
        (children if row.get("group") else contacts).append(row)
    for child in children:
        group = child.pop("group", "")
        parent = next((top for top in contacts if top["label"] == group), None)
        if parent is not None:
            parent.setdefault("menu", []).append(child)
        else:
            contacts.append(child)
    profile = {
        "title": str(payload.get("title") or PROFILE_DEFAULTS["title"]).strip()[:40],
        "name": str(payload.get("name") or PROFILE_DEFAULTS["name"]).strip()[:60],
        "tagline": str(payload.get("tagline") or "").strip()[:120],
        "avatar": str(payload.get("avatar") or PROFILE_DEFAULTS["avatar"]).strip()[:300],
        "bio": str(payload.get("bio") or "")[:6000].strip("\n"),
        "contacts": contacts,
    }
    PROFILE.parent.mkdir(parents=True, exist_ok=True)
    PROFILE.write_text(dump_profile(profile), encoding="utf-8")
    return profile


def yaml_scalar(value) -> str:
    return json.dumps(str(value if value is not None else ""), ensure_ascii=False)


def _load_yaml(path: Path) -> dict:
    try:
        data = yaml.safe_load(read_text(path))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _find_key_line(lines: list[str], path: tuple[str, ...]) -> tuple[int | None, int]:
    stack: list[tuple[int, str]] = []
    for index, line in enumerate(lines):
        match = re.match(r"^(\s*)([A-Za-z0-9_\-]+):(?:\s*(.*))?$", line)
        if not match:
            continue
        indent = len(match.group(1))
        while stack and stack[-1][0] >= indent:
            stack.pop()
        current = [key for _, key in stack] + [match.group(2)]
        if current == list(path):
            return index, indent
        if not (match.group(3) or "").strip():
            stack.append((indent, match.group(2)))
    return None, 0


def _set_nested(text: str, path: tuple[str, ...], raw: str) -> str:
    lines = text.split("\n")
    index, indent = _find_key_line(lines, path)
    if index is None:
        return text
    lines[index] = " " * indent + f"{path[-1]}: {raw}"
    return "\n".join(lines)


def _set_top(text: str, key: str, value) -> str:
    pattern = re.compile(rf"^{re.escape(key)}:[^\n]*$", re.M)
    line = f"{key}: {yaml_scalar(value)}"
    if pattern.search(text):
        return pattern.sub(lambda match: line, text, count=1)
    return text.rstrip("\n") + "\n" + line + "\n"


def _set_menu(text: str, items: list) -> str:
    lines = text.split("\n")
    start = None
    for index, line in enumerate(lines):
        if re.match(r"^menu:\s*$", line):
            start = index
            break
    if start is None:
        return text
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or lines[end].startswith((" ", "\t"))):
        end += 1
    block = ["menu:"]
    for item in items:
        if not isinstance(item, dict):
            continue
        label = str(item.get("label", "")).strip()[:40]
        href = str(item.get("path", "")).strip()[:300]
        icon = str(item.get("icon", "")).strip()[:80]
        if not label or not href:
            continue
        value = f"{href} || {icon}" if icon else href
        block.append(f"  {yaml_scalar(label)}: {yaml_scalar(value)}")
    lines[start:end] = block
    return "\n".join(lines)


def read_site() -> dict:
    cfg = _load_yaml(SITE_CONFIG)
    theme = _load_yaml(THEME_CONFIG)
    footer = theme.get("footer") or {}
    aside = theme.get("aside") or {}
    author = aside.get("card_author") or {}
    notice = aside.get("card_announcement") or {}
    error_page = theme.get("error_404") or {}
    menu = theme.get("menu") or {}
    items = []
    for label, raw in menu.items():
        parts = [part.strip() for part in str(raw).split("||")]
        items.append({
            "label": str(label),
            "path": parts[0] if parts else "",
            "icon": parts[1] if len(parts) > 1 else "",
        })
    return {
        "title": str(cfg.get("title") or ""),
        "tabTitle": str(cfg.get("tab_title") or ""),
        "subtitle": str(cfg.get("subtitle") or ""),
        "description": str(cfg.get("description") or ""),
        "keywords": str(cfg.get("keywords") or ""),
        "author": str(cfg.get("author") or ""),
        "footer": str(footer.get("custom_text") or ""),
        "aside": str(author.get("description") or ""),
        "notice": str(notice.get("content") or ""),
        "noticeOn": bool(notice.get("enable")),
        "notFound": str(error_page.get("subtitle") or ""),
        "menu": items,
    }


def write_site(payload: dict) -> dict:
    limits = {"title": 80, "tab_title": 100, "subtitle": 120, "description": 200, "keywords": 200, "author": 60}
    site_text = read_text(SITE_CONFIG)
    for key, limit in limits.items():
        field = "tabTitle" if key == "tab_title" else key
        site_text = _set_top(site_text, key, str(payload.get(field, "")).strip()[:limit])
    SITE_CONFIG.write_text(site_text, encoding="utf-8")

    theme_text = read_text(THEME_CONFIG)
    theme_text = _set_nested(theme_text, ("footer", "custom_text"), yaml_scalar(str(payload.get("footer", "")).strip()[:200]))
    theme_text = _set_nested(theme_text, ("aside", "card_author", "description"), yaml_scalar(str(payload.get("aside", "")).strip()[:200]))
    theme_text = _set_nested(theme_text, ("aside", "card_announcement", "content"), yaml_scalar(str(payload.get("notice", "")).strip()[:600]))
    theme_text = _set_nested(theme_text, ("aside", "card_announcement", "enable"), "true" if payload.get("noticeOn") else "false")
    theme_text = _set_nested(theme_text, ("error_404", "subtitle"), yaml_scalar(str(payload.get("notFound", "")).strip()[:120]))
    menu_items = payload.get("menu")
    if isinstance(menu_items, list):
        theme_text = _set_menu(theme_text, menu_items)
    THEME_CONFIG.write_text(theme_text, encoding="utf-8")
    return read_site()


def assets_source() -> Path:
    candidates = [ROOT / "private-assets", ROOT.parent / "private-assets", ROOT.parent.parent / "private-assets"]
    for candidate in candidates:
        if candidate.is_dir():
            return candidate
    return candidates[1]


WALLPAPER_FILES = {
    "hero": "banner-main.webp",
    "hero-alt": "banner-alt.webp",
    "hero-mobile": "banner-mobile.webp",
    "reading": "reading-main.webp",
    "reading-mobile": "reading-mobile.webp",
}
POST_ASSET_KINDS = ("banner", "wallpaper")
UPLOAD_IMAGE_RE = re.compile(r"^data:image/(png|jpe?g|webp|gif|bmp);base64,(.+)$", re.S | re.I)
UPLOAD_MAX_BYTES = 25 * 1024 * 1024
UPLOAD_MAX_EDGE = 1920


def wallpaper_info() -> dict:
    source = assets_source()
    private = SOURCE / "assets" / "private"
    roles = {}
    for role, filename in WALLPAPER_FILES.items():
        output = private / filename
        stamp = int(output.stat().st_mtime) if output.is_file() else 0
        roles[role] = {
            "exists": output.is_file(),
            "url": f"/assets/private/{filename}?v={stamp}" if output.is_file() else "",
            "mtime": stamp,
        }
    hero = roles["hero"]
    return {
        "source": str(source),
        "exists": hero["exists"],
        "url": hero["url"],
        "mtime": hero["mtime"],
        "roles": roles,
    }


def decode_image(data_url: str) -> tuple[bytes, str]:
    match = re.match(r"^data:image/(png|jpe?g|webp);base64,(.+)$", str(data_url or ""), re.S | re.I)
    if not match:
        raise ValueError("只接受 PNG / JPEG / WebP 图片")
    try:
        raw = base64.b64decode(match.group(2), validate=False)
    except Exception as exc:
        raise ValueError(f"图片数据损坏：{exc}") from exc
    if len(raw) > 40 * 1024 * 1024:
        raise ValueError("图片太大（超过 40 MB），请先压缩")
    kind = match.group(1).lower()
    ext = ".jpg" if kind in ("jpeg", "jpg") else f".{kind}"
    return raw, ext


def wallpaper_role_of(path: Path) -> str | None:
    stem = path.stem.lower()
    for role in sorted(WALLPAPER_FILES, key=len, reverse=True):
        prefix = f"role-{role}"
        if stem == prefix or stem.startswith(prefix + "-") or stem.startswith(prefix + "_"):
            return role
    return None


def save_wallpaper(role: str, data_url: str, name: str = "") -> Path:
    role = str(role or "").strip()
    if role not in WALLPAPER_FILES:
        raise ValueError("未知的壁纸位置")
    raw, ext = decode_image(data_url)
    source = assets_source()
    walls = source / "wallpapers"
    walls.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    archive = walls / "_archive" / stamp
    for old in walls.iterdir():
        if old.is_file() and old.suffix.lower() in IMAGE_EXTS and wallpaper_role_of(old) == role:
            archive.mkdir(parents=True, exist_ok=True)
            shutil.move(str(old), str(archive / old.name))
    target = walls / f"role-{role}-{stamp}{ext}"
    target.write_bytes(raw)
    return target


def post_asset_key(path: Path) -> str:
    return "p" + hashlib.sha1(rel(path).encode("utf-8")).hexdigest()[:12]


def post_asset_info(path: Path) -> dict:
    key = post_asset_key(path)
    private = SOURCE / "assets" / "private" / "posts"
    payload = {"key": key}
    for kind in POST_ASSET_KINDS:
        output = private / f"{key}-{kind}.webp"
        stamp = int(output.stat().st_mtime) if output.is_file() else 0
        payload[kind] = {
            "exists": output.is_file(),
            "url": f"/assets/private/posts/{key}-{kind}.webp?v={stamp}" if output.is_file() else "",
            "mtime": stamp,
        }
    return payload


def save_post_asset(path: Path, kind: str, data_url: str) -> dict:
    kind = str(kind or "").strip()
    if kind not in POST_ASSET_KINDS:
        raise ValueError("未知的图片位置")
    raw, ext = decode_image(data_url)
    key = post_asset_key(path)
    folder = assets_source() / "posts" / key
    folder.mkdir(parents=True, exist_ok=True)
    for old in folder.glob(f"{kind}*"):
        if old.is_file():
            old.unlink()
    (folder / f"{kind}-cropped{ext}").write_bytes(raw)
    prepare_assets()
    obfuscate_assets()
    return post_asset_info(path)


def clear_post_asset(path: Path, kind: str) -> dict:
    kind = str(kind or "").strip()
    if kind not in POST_ASSET_KINDS:
        raise ValueError("未知的图片位置")
    folder = assets_source() / "posts" / post_asset_key(path)
    if folder.is_dir():
        for old in folder.glob(f"{kind}*"):
            if old.is_file():
                old.unlink()
    prepare_assets()
    obfuscate_assets()
    return post_asset_info(path)


def post_image_folder(doc_path: Path | None) -> str:
    if doc_path and doc_path.parent.resolve() == POSTS.resolve():
        stem = doc_path.stem
        num = re.match(r"^(\d{6,})-", stem)
        if num:
            return num.group(1)
        ascii_slug = re.sub(r"[^a-z0-9]+", "-", stem.lower()).strip("-")[:48].strip("-")
        if ascii_slug:
            return ascii_slug
        return post_asset_key(doc_path)
    if doc_path:
        parent_slug = re.sub(r"[^a-z0-9]+", "-", doc_path.parent.name.lower()).strip("-")[:32].strip("-")
        if parent_slug and parent_slug not in {"source", "_posts"}:
            return parent_slug
    return "misc"


def upload_post_image(doc_path: Path | None, filename: str, data_url: str) -> dict:
    from io import BytesIO
    from PIL import Image, ImageOps

    match = UPLOAD_IMAGE_RE.match(str(data_url or ""))
    if not match:
        raise ValueError("只接受 PNG / JPEG / WebP / GIF / BMP 图片")
    try:
        raw = base64.b64decode(match.group(2), validate=False)
    except Exception as exc:
        raise ValueError(f"图片数据损坏：{exc}") from exc
    if not raw:
        raise ValueError("图片内容为空")
    if len(raw) > UPLOAD_MAX_BYTES:
        raise ValueError("单张图片不能超过 25 MB")

    kind = match.group(1).lower()
    folder_name = post_image_folder(doc_path)
    target_dir = SOURCE / "images" / "posts" / folder_name
    target_dir.mkdir(parents=True, exist_ok=True)

    digest = hashlib.sha1(raw).hexdigest()[:8]
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    alt_stem = Path(str(filename or "image")).stem
    alt = re.sub(r"[\[\]\r\n]+", " ", alt_stem).strip()[:60] or "image"

    try:
        with Image.open(BytesIO(raw)) as im:
            is_animated_gif = kind == "gif" and bool(getattr(im, "is_animated", False))
            if is_animated_gif:
                width, height = im.size
                out_name = f"{stamp}-{digest}.gif"
                out_path = target_dir / out_name
                out_path.write_bytes(raw)
            else:
                im = ImageOps.exif_transpose(im)
                has_alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
                im = im.convert("RGBA" if has_alpha else "RGB")
                w, h = im.size
                longest = max(w, h)
                if longest > UPLOAD_MAX_EDGE:
                    scale = UPLOAD_MAX_EDGE / longest
                    im = im.resize(
                        (max(1, round(w * scale)), max(1, round(h * scale))),
                        Image.Resampling.LANCZOS,
                    )
                width, height = im.size
                out_name = f"{stamp}-{digest}.webp"
                out_path = target_dir / out_name
                im.save(out_path, "WEBP", quality=84, method=6)
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError(f"无法解析图片：{exc}") from exc

    out_bytes = out_path.stat().st_size
    return {
        "ok": True,
        "url": f"/images/posts/{folder_name}/{out_name}",
        "path": rel(out_path),
        "alt": alt,
        "width": width,
        "height": height,
        "bytes": out_bytes,
        "originalBytes": len(raw),
    }


def prepare_assets() -> tuple[int, str]:
    try:
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "prepare_private_assets.py")],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
    except Exception as exc:  # pragma: no cover
        return 1, f"{type(exc).__name__}: {exc}"
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or ""))[-6000:]


def obfuscate_assets() -> tuple[int, str]:
    try:
        proc = subprocess.run(
            [sys.executable, str(ROOT / "tools" / "obfuscate_wallpaper.py")],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
    except Exception as exc:  # pragma: no cover
        return 1, f"{type(exc).__name__}: {exc}"
    return proc.returncode, ((proc.stdout or "") + (proc.stderr or ""))[-6000:]


def slugify(title: str) -> str:
    value = re.sub(r'[\\/:*?"<>|\s]+', "-", title.strip().lower())
    value = re.sub(r"-+", "-", value).strip("-")
    return (value[:60] or "post").strip("-")


def create_post(payload: dict) -> Path:
    title = str(payload.get("title", "")).strip() or "未命名文章"
    category = str(payload.get("category", "")).strip()
    tags = [tag.strip() for tag in str(payload.get("tags", "")).split(",") if tag.strip()]
    now = datetime.now()
    date = str(payload.get("date", "")).strip() or now.strftime("%Y-%m-%d %H:%M:%S")
    safe_title = title.replace("'", "''")
    safe_category = category.replace("'", "''")
    safe_tags = [tag.replace("'", "''") for tag in tags]
    stem = f"{now:%Y-%m-%d}-{slugify(title)}"
    path = POSTS / f"{stem}.md"
    index = 2
    while path.exists():
        path = POSTS / f"{stem}-{index}.md"
        index += 1
    lines = [
        "---",
        f"title: '{safe_title}'",
        f"date: '{date}'",
    ]
    if category:
        lines += ["categories:", f"- '{safe_category}'"]
    if tags:
        lines += ["tags:"] + [f"- '{tag}'" for tag in safe_tags]
    lines += [
        "description: ''",
        "mathjax: true",
        "toc: true",
        "---",
        "",
        "在这里开始写。",
        "",
    ]
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def preview_html(markdown_text: str) -> str:
    body = FM_RE.sub("", markdown_text, count=1)
    try:
        import markdown  # type: ignore

        return markdown.markdown(body, extensions=["fenced_code", "tables", "sane_lists"])
    except Exception:
        return f"<pre>{html.escape(body)}</pre>"


def find_build_command() -> tuple[list[str] | None, dict[str, str]]:
    env = os.environ.copy()
    node_dir = Path(r"C:\Users\Ryuri\AppData\Local\Programs\nodejs")
    if node_dir.is_dir() and str(node_dir) not in env.get("PATH", ""):
        env["PATH"] = f"{node_dir}{os.pathsep}{env.get('PATH', '')}"

    pnpm = shutil.which("pnpm", path=env.get("PATH"))
    if pnpm:
        return [pnpm, "run", "build"], env

    npm = shutil.which("npm", path=env.get("PATH"))
    if not npm:
        candidate = node_dir / ("npm.cmd" if os.name == "nt" else "npm")
        if candidate.is_file():
            npm = str(candidate)
    if npm:
        return [npm, "run", "build"], env
    return None, env


def build_site() -> tuple[int, str]:
    cmd, env = find_build_command()
    if not cmd:
        return 1, "未找到可用的 pnpm 或 npm 命令，请确认 Node.js 已安装。"
    try:
        proc = subprocess.run(
            cmd,
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=180,
        )
    except Exception as exc:  # pragma: no cover - diagnostic path
        return 1, f"{type(exc).__name__}: {exc}"
    output = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, output[-6000:]


PUBLISH_BLOCKED_PREFIXES = (
    "public/",
    "node_modules/",
    "private-assets/",
    "source/assets/private/",
)


def run_git(args: list[str], timeout: int = 120) -> tuple[int, str]:
    """Run a local git command without opening an interactive prompt."""
    env = os.environ.copy()
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )
    except Exception as exc:
        return 1, f"{type(exc).__name__}: {exc}"
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def read_git_credential(target: str = "git:https://github.com") -> tuple[str, str] | None:
    """Read a generic credential already stored by Git Credential Manager."""
    if os.name != "nt":
        return None

    import ctypes
    from ctypes import wintypes

    class FILETIME(ctypes.Structure):
        _fields_ = [
            ("dwLowDateTime", wintypes.DWORD),
            ("dwHighDateTime", wintypes.DWORD),
        ]

    class CREDENTIAL(ctypes.Structure):
        _fields_ = [
            ("Flags", wintypes.DWORD),
            ("Type", wintypes.DWORD),
            ("TargetName", wintypes.LPWSTR),
            ("Comment", wintypes.LPWSTR),
            ("LastWritten", FILETIME),
            ("CredentialBlobSize", wintypes.DWORD),
            ("CredentialBlob", ctypes.POINTER(ctypes.c_byte)),
            ("Persist", wintypes.DWORD),
            ("AttributeCount", wintypes.DWORD),
            ("Attributes", ctypes.c_void_p),
            ("TargetAlias", wintypes.LPWSTR),
            ("UserName", wintypes.LPWSTR),
        ]

    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.CredReadW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        ctypes.POINTER(ctypes.POINTER(CREDENTIAL)),
    ]
    advapi32.CredReadW.restype = wintypes.BOOL
    advapi32.CredFree.argtypes = [ctypes.POINTER(CREDENTIAL)]
    advapi32.CredFree.restype = None

    credential_ptr = ctypes.POINTER(CREDENTIAL)()
    if not advapi32.CredReadW(target, 1, 0, ctypes.byref(credential_ptr)):
        return None
    try:
        credential = credential_ptr.contents
        size = int(credential.CredentialBlobSize)
        if size <= 0 or not credential.CredentialBlob:
            return None
        raw = ctypes.string_at(credential.CredentialBlob, size)
        password = raw.decode("utf-16-le", errors="ignore").rstrip("\x00")
        username = credential.UserName or "RyuriHime"
        if not password:
            return None
        return username, password
    finally:
        advapi32.CredFree(credential_ptr)


def run_git_push(args: list[str], timeout: int = 180) -> tuple[int, str]:
    """Push with the stored token through an ephemeral askpass helper."""
    credential = read_git_credential()
    if not credential:
        return 1, "没有找到已保存的 GitHub 凭据，无法自动发布"

    username, token = credential
    temp_dir = Path(tempfile.mkdtemp(prefix="ryuri-git-"))
    askpass_py = temp_dir / "askpass.py"
    askpass_py.write_text(
        "import os, sys\n"
        "prompt = ' '.join(sys.argv[1:]).lower()\n"
        "if 'username' in prompt:\n"
        "    print(os.environ.get('RYURI_GIT_USER', ''))\n"
        "else:\n"
        "    print(os.environ.get('RYURI_GIT_TOKEN', ''))\n",
        encoding="utf-8",
    )
    askpass = temp_dir / "askpass.cmd"
    askpass.write_text(
        f'@echo off\n"{sys.executable}" "{askpass_py}" %*\n',
        encoding="utf-8",
    )
    env = os.environ.copy()
    env["GIT_ASKPASS"] = str(askpass)
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GCM_INTERACTIVE"] = "never"
    env["RYURI_GIT_USER"] = username
    env["RYURI_GIT_TOKEN"] = token
    try:
        proc = subprocess.run(
            ["git", "-c", "credential.helper=", *args],
            cwd=ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
        )
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")
    except Exception as exc:
        return 1, f"{type(exc).__name__}: {exc}"
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)


def publish_site() -> dict:
    """Commit the current source changes and push them to GitHub."""
    code, output = run_git(["rev-parse", "--show-toplevel"])
    if code != 0:
        return {
            "ok": False,
            "published": False,
            "message": "当前目录不是 Git 仓库",
            "output": output[-4000:],
        }

    code, status = run_git(["status", "--porcelain"])
    if code != 0:
        return {
            "ok": False,
            "published": False,
            "message": "读取 Git 状态失败",
            "output": status[-4000:],
        }
    if not status.strip():
        return {
            "ok": True,
            "published": False,
            "message": "没有需要发布的改动",
            "output": "",
        }

    code, output = run_git(["add", "-A"])
    if code != 0:
        return {
            "ok": False,
            "published": False,
            "message": "暂存改动失败",
            "output": output[-6000:],
        }

    code, staged = run_git(["diff", "--cached", "--name-only"])
    if code != 0:
        return {
            "ok": False,
            "published": False,
            "message": "读取待提交文件失败",
            "output": staged[-6000:],
        }
    blocked = [
        path
        for path in staged.splitlines()
        if any(path == prefix.rstrip("/") or path.startswith(prefix) for prefix in PUBLISH_BLOCKED_PREFIXES)
    ]
    if blocked:
        run_git(["reset", "--", *blocked])
        return {
            "ok": False,
            "published": False,
            "message": "检测到不应发布的文件，已取消提交",
            "output": "\n".join(blocked),
        }

    message = "Publish from writing desk: " + datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    code, output = run_git(["commit", "-m", message])
    if code != 0:
        return {
            "ok": False,
            "published": False,
            "message": "提交失败",
            "output": output[-6000:],
        }

    code, commit = run_git(["rev-parse", "--short", "HEAD"])
    commit_hash = commit.strip() if code == 0 else ""
    code, push_output = run_git_push(["push", "origin", "HEAD:main"], timeout=180)
    if code != 0:
        return {
            "ok": False,
            "published": False,
            "commit": commit_hash,
            "message": "已在本地提交，但推送到 GitHub 失败",
            "output": push_output[-6000:],
        }

    return {
        "ok": True,
        "published": True,
        "commit": commit_hash,
        "message": "已推送到 GitHub",
        "output": push_output[-4000:],
    }


INDEX_HTML = """<!doctype html>
<html lang="zh-CN">
<head><meta charset="utf-8"><title>RyuriHime · 写作台</title></head>
<body style="font-family:system-ui,sans-serif;padding:40px;color:#332b3c">
  <h1>缺少写作台界面文件</h1>
  <p>未找到 <code>tools/admin_ui/index.html</code>，请确认仓库文件完整后重试。</p>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = "RyuriAdmin/1.0"

    def log_message(self, fmt, *args):  # quiet console
        pass

    def _json(self, payload: dict, status: int = 200):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        return json.loads(self.rfile.read(length).decode("utf-8") or "{}")

    def _send_file(self, target: Path):
        body = target.read_bytes()
        ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _static(self, path: str) -> bool:
        routes = [
            ("/admin-assets/ui/", ADMIN_UI),
            ("/admin-assets/vditor/", VENDOR / "vditor"),
            ("/images/", SOURCE / "images"),
            ("/assets/", SOURCE / "assets"),
            ("/css/", SOURCE / "css"),
            ("/js/", SOURCE / "js"),
            ("/private-assets.css", SOURCE),
        ]
        for prefix, base in routes:
            if prefix.endswith("/"):
                if not path.startswith(prefix):
                    continue
                relative = path[len(prefix):]
            else:
                if path != prefix:
                    continue
                relative = path.lstrip("/")
            if not relative or ".." in Path(relative).parts:
                continue
            target = (base / relative).resolve()
            try:
                target.relative_to(base.resolve())
            except ValueError:
                continue
            if target.is_file():
                self._send_file(target)
                return True
        if not path.startswith("/api/"):
            public = (ROOT / "public").resolve()
            target = (public / path.lstrip("/")).resolve()
            try:
                target.relative_to(public)
            except ValueError:
                return False
            if target.is_file():
                self._send_file(target)
                return True
        return False

    def do_GET(self):
        parsed = urlparse(self.path)
        if parsed.path in {"/", "/index.html"}:
            index = ADMIN_UI / "index.html"
            body = index.read_bytes() if index.is_file() else INDEX_HTML.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/api/files":
            self._json(list_files())
            return
        if parsed.path == "/api/file":
            path = parse_qs(parsed.query).get("path", [""])[0]
            target = resolve_allowed(path)
            if not target or not target.exists():
                self._json({"error": "文件不存在"}, 404)
                return
            self._json({"path": rel(target), "content": read_text(target), "mtime": target.stat().st_mtime})
            return
        if parsed.path == "/api/mtime":
            path = parse_qs(parsed.query).get("path", [""])[0]
            target = resolve_allowed(path)
            if not target or not target.exists():
                self._json({"error": "文件不存在"}, 404)
                return
            stat = target.stat()
            self._json({"mtime": stat.st_mtime, "size": stat.st_size})
            return
        if parsed.path == "/api/profile":
            self._json({"profile": read_profile()})
            return
        if parsed.path == "/api/site":
            self._json({"site": read_site()})
            return
        if parsed.path == "/api/wallpaper":
            self._json({"wallpaper": wallpaper_info()})
            return
        if parsed.path == "/api/post-asset":
            query = parse_qs(parsed.query)
            target = resolve_allowed((query.get("path") or [""])[0])
            if not target or not target.is_file() or target.parent.resolve() != POSTS.resolve():
                self._json({"error": "文章不存在"}, 404)
                return
            self._json({"asset": post_asset_info(target)})
            return
        if parsed.path == "/api/typora":
            exe = find_typora()
            self._json({"available": bool(exe), "path": str(exe) if exe else ""})
            return
        if self._static(parsed.path):
            return
        self._json({"error": "not found"}, 404)

    def do_POST(self):
        parsed = urlparse(self.path)
        try:
            payload = self._body()
            if parsed.path == "/api/file":
                target = resolve_allowed(str(payload.get("path", "")))
                if not target:
                    self._json({"error": "不允许的路径"}, 400)
                    return
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(str(payload.get("content", "")), encoding="utf-8")
                self._json({"ok": True, "path": rel(target), "mtime": target.stat().st_mtime})
                return
            if parsed.path == "/api/profile":
                self._json({"ok": True, "profile": write_profile(payload)})
                return
            if parsed.path == "/api/site":
                self._json({"ok": True, "site": write_site(payload)})
                return
            if parsed.path == "/api/wallpaper":
                saved = save_wallpaper(
                    str(payload.get("role", "hero")),
                    str(payload.get("data", "")),
                    str(payload.get("name", "")),
                )
                build_code, build_output = build_site()
                self._json({
                    "ok": build_code == 0,
                    "saved": str(saved),
                    "error": "" if build_code == 0 else "壁纸已保存，但重新构建失败",
                    "output": build_output,
                    "wallpaper": wallpaper_info(),
                })
                return
            if parsed.path == "/api/post-asset":
                target = resolve_allowed(str(payload.get("path", "")))
                if not target or not target.is_file() or target.parent.resolve() != POSTS.resolve():
                    self._json({"error": "文章不存在"}, 404)
                    return
                try:
                    if str(payload.get("action", "")) == "clear":
                        info = clear_post_asset(target, str(payload.get("kind", "")))
                    else:
                        info = save_post_asset(
                            target,
                            str(payload.get("kind", "")),
                            str(payload.get("data", "")),
                        )
                except ValueError as exc:
                    self._json({"error": str(exc)}, 400)
                    return
                self._json({"ok": True, "asset": info})
                return
            if parsed.path == "/api/upload-image":
                raw_path = str(payload.get("path", "")).strip()
                target = resolve_allowed(raw_path) if raw_path else None
                try:
                    result = upload_post_image(
                        target,
                        str(payload.get("name", "image.png")),
                        str(payload.get("data", "")),
                    )
                except ValueError as exc:
                    self._json({"error": str(exc)}, 400)
                    return
                self._json(result)
                return
            if parsed.path == "/api/new":
                path = create_post(payload)
                self._json({"ok": True, "path": rel(path)})
                return
            if parsed.path == "/api/open-typora":
                target = resolve_allowed(str(payload.get("path", "")))
                if not target or target.suffix.lower() != ".md" or not target.exists():
                    self._json({"error": "只能打开 Markdown 文章"}, 400)
                    return
                exe = find_typora()
                if not exe:
                    self._json({"error": "没有找到 Typora，可设置环境变量 TYPORA_EXE"}, 404)
                    return
                subprocess.Popen([str(exe), str(target)], cwd=str(ROOT))
                self._json({"ok": True})
                return
            if parsed.path == "/api/preview":
                self._json({"html": preview_html(str(payload.get("content", "")))})
                return
            if parsed.path == "/api/build":
                code, output = build_site()
                self._json({"ok": code == 0, "output": output})
                return
            if parsed.path == "/api/publish":
                build_code, build_output = build_site()
                if build_code != 0:
                    self._json({
                        "ok": False,
                        "stage": "build",
                        "published": False,
                        "message": "构建失败，未发布",
                        "output": build_output,
                    })
                    return
                result = publish_site()
                combined = "\n\n".join(
                    part for part in (build_output, str(result.get("output", ""))) if part
                )
                result.update({
                    "stage": "done" if result.get("ok") else "publish",
                    "build_output": build_output,
                    "output": combined[-6000:],
                })
                self._json(result)
                return
            if parsed.path == "/api/assets/prepare":
                build_code, build_output = build_site()
                self._json({
                    "ok": build_code == 0,
                    "output": build_output,
                    "wallpaper": wallpaper_info(),
                })
                return
        except Exception as exc:
            self._json({"error": f"{type(exc).__name__}: {exc}"}, 500)
            return
        self._json({"error": "not found"}, 404)


def port_open(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.2)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def serve_preview():
    if port_open(4000):
        print("[admin] preview already running at http://127.0.0.1:4000")
        return
    handler = lambda *a, **kw: __import__("http.server").server.SimpleHTTPRequestHandler(  # noqa: E731
        *a, directory=str(ROOT / "public"), **kw
    )
    httpd = ThreadingHTTPServer(("127.0.0.1", 4000), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    print("[admin] preview: http://127.0.0.1:4000")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=4010)
    ap.add_argument("--no-open", action="store_true")
    args = ap.parse_args()
    POSTS.mkdir(parents=True, exist_ok=True)
    serve_preview()
    httpd = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    url = f"http://127.0.0.1:{args.port}"
    print(f"[admin] writing desk: {url}")
    print("[admin] Ctrl+C to stop")
    if not args.no_open:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\n[admin] stopped")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
