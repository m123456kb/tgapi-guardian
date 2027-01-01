# main.py — 面板主程序：接码面板、账号管理、Mini App 与守护进程入口
import asyncio
import hmac
import uuid
import re
import os
import json
import shutil
import sqlite3
import threading
import time
import secrets
import zipfile
import io
import base64
import random
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from html import escape as html_escape
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import parse_qs, urlparse, quote
from telethon import TelegramClient, events, functions
from telethon.errors import SessionPasswordNeededError

import tg_proxy
import guardian  # TG Guardian merged monitor (v0.6.0-panel.1, step 1)
import bot as guard_bot  # TG Guardian bot frontend (step 2, in-process)
import push

push.sessions_dir_fn = lambda: SESSIONS_DIR

ADMIN_PASSWORD = os.environ.get("TGAPI_ADMIN_PASSWORD", "admin123")
SERVER_PORT = int(os.environ.get("PORT", "8000"))
SESSIONS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sessions")
# Panel/PWA icon lives in icon.png next to this file (it used to be
# ~1940 lines of base64 inline, which made the source look like
# obfuscated gibberish). A missing file is a packaging error: fail
# loudly at startup instead of serving a broken icon.
_ICON_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.png")
try:
    with open(_ICON_PATH, "rb") as _f:
        ICON_PNG_BYTES = _f.read()
except OSError as _exc:
    raise SystemExit(
        "缺少 icon.png（面板图标文件，应与 main.py 同目录）：%s" % _exc)
MANIFEST_BYTES = json.dumps({
    "name": "TG JMA \u9762\u677f",
    "short_name": "TG JMA",
    "start_url": "/admin",
    "scope": "/",
    "display": "standalone",
    "background_color": "#0b0d12",
    "theme_color": "#0b0d12",
    "icons": [
        {"src": "/icon-192.png?v=3", "sizes": "192x192", "type": "image/png"},
        {"src": "/icon-512.png?v=3", "sizes": "512x512", "type": "image/png", "purpose": "any"},
    ],
}, ensure_ascii=False).encode("utf-8")
DEFAULT_API_ID = 2040
DEFAULT_API_HASH = "b18441a1ff607e10a989891a5462e627"
PLATFORM_API = {
    "android": (6, "eb06d4abfb49dc3eeb1aeb98ae0f581e"),
    "ios": (10840, "33c45224029d59cb3ad0c16576128f81"),
    "desktop": (2040, "b18441a1ff607e10a989891a5462e627"),
    "desktop_windows": (2040, "b18441a1ff607e10a989891a5462e627"),
    "desktop_linux": (2040, "b18441a1ff607e10a989891a5462e627"),
    "macos": (2834, "68875f756c9b437a8b916ca3de215815"),
    "nagram": (11535358, "33d372962fadb01df47e6ceed4e33cd6"),
    "nicegram": (94575, "a3406de8d171bb422bb6ddf3bbd800e2"),
    "custom": None
}
PLATFORM_OPTIONS = (
    ("android", "Android"),
    ("ios", "iOS"),
    ("desktop", "桌面版"),
    ("desktop_windows", "桌面版（Windows）"),
    ("desktop_linux", "桌面版（Linux）"),
    ("macos", "macOS"),
    ("nagram", "Nagram"),
    ("nicegram", "Nicegram"),
    ("custom", "自定义")
)
OFFICIAL_PLATFORMS = {"android", "ios", "desktop", "desktop_windows", "desktop_linux", "macos"}
PLATFORM_DEVICE_MAP = {
    "android": ["android"],
    "nagram": ["android"],
    "ios": ["ios"],
    "nicegram": ["ios"],
    "macos": ["macos"],
    "desktop_windows": ["desktop_windows"],
    "desktop_linux": ["desktop_linux"],
    "desktop": ["desktop_windows", "desktop_linux"],
    "custom": ["random", "desktop_windows", "desktop_linux", "macos", "android", "ios"]
}
DEVICE_POOL = {
    "desktop_windows": [
        {"device_model": "Desktop", "system_version": "Windows 10", "app_version": "5.10.1 x64", "lang_pack": "tdesktop", "system_lang_code": "en-US"},
        {"device_model": "Desktop", "system_version": "Windows 11", "app_version": "5.10.1 x64", "lang_pack": "tdesktop", "system_lang_code": "en-US"},
        {"device_model": "Desktop", "system_version": "Windows 11", "app_version": "5.11.1 x64", "lang_pack": "tdesktop", "system_lang_code": "en-GB"},
        {"device_model": "Desktop", "system_version": "Windows 10", "app_version": "5.9.2 x64", "lang_pack": "tdesktop", "system_lang_code": "de-DE"},
    ],
    "desktop_linux": [
        {"device_model": "Desktop", "system_version": "Ubuntu 24.04 LTS", "app_version": "5.10.1 x64", "lang_pack": "tdesktop", "system_lang_code": "en-US"},
        {"device_model": "Desktop", "system_version": "Linux Mint 21.3", "app_version": "5.10.1 x64", "lang_pack": "tdesktop", "system_lang_code": "en-US"},
        {"device_model": "Desktop", "system_version": "Fedora Linux 40", "app_version": "5.11.1 x64", "lang_pack": "tdesktop", "system_lang_code": "en-US"},
        {"device_model": "Desktop", "system_version": "Arch Linux", "app_version": "5.11.1 x64", "lang_pack": "tdesktop", "system_lang_code": "en-US"},
        {"device_model": "Desktop", "system_version": "Debian GNU/Linux 12", "app_version": "5.9.2 x64", "lang_pack": "tdesktop", "system_lang_code": "fr-FR"},
    ],
    "macos": [
        {"device_model": "MacBookPro18,1", "system_version": "macOS 14.6.1 23G93", "app_version": "11.2.1", "lang_pack": "macos", "system_lang_code": "en-US"},
        {"device_model": "MacBookAir10,1", "system_version": "macOS 13.7 22H19", "app_version": "11.2.1", "lang_pack": "macos", "system_lang_code": "en-US"},
        {"device_model": "Macmini9,1", "system_version": "macOS 15.3.1 24D70", "app_version": "11.2.1", "lang_pack": "macos", "system_lang_code": "en-US"},
        {"device_model": "MacBookPro17,1", "system_version": "macOS 12.7.6 21H1320", "app_version": "11.1.0", "lang_pack": "macos", "system_lang_code": "en-GB"},
    ],
    "android": [
        {"device_model": "samsung SM-S918B", "system_version": "SDK 34", "app_version": "11.2.1 (250924198)", "lang_pack": "android", "system_lang_code": "en-US"},
        {"device_model": "samsung SM-A546B", "system_version": "SDK 34", "app_version": "11.2.1 (250924198)", "lang_pack": "android", "system_lang_code": "en-US"},
        {"device_model": "samsung SM-G990B", "system_version": "SDK 33", "app_version": "11.1.0 (250324198)", "lang_pack": "android", "system_lang_code": "en-GB"},
        {"device_model": "samsung SM-M536B", "system_version": "SDK 33", "app_version": "11.2.1 (250924198)", "lang_pack": "android", "system_lang_code": "es-ES"},
        {"device_model": "Xiaomi 23049RAD8G", "system_version": "SDK 33", "app_version": "11.2.1 (250924198)", "lang_pack": "android", "system_lang_code": "en-US"},
        {"device_model": "Xiaomi 2201117TG", "system_version": "SDK 33", "app_version": "11.1.0 (250324198)", "lang_pack": "android", "system_lang_code": "en-US"},
        {"device_model": "Xiaomi M2012K11G", "system_version": "SDK 32", "app_version": "11.0.2 (249824198)", "lang_pack": "android", "system_lang_code": "en-US"},
        {"device_model": "Xiaomi 23127PN0CC", "system_version": "SDK 34", "app_version": "11.2.1 (250924198)", "lang_pack": "android", "system_lang_code": "zh-CN"},
        {"device_model": "Google Pixel 7", "system_version": "SDK 34", "app_version": "11.2.1 (250924198)", "lang_pack": "android", "system_lang_code": "en-US"},
        {"device_model": "Google Pixel 8 Pro", "system_version": "SDK 35", "app_version": "11.2.1 (250924198)", "lang_pack": "android", "system_lang_code": "en-US"},
        {"device_model": "Google Pixel 6a", "system_version": "SDK 33", "app_version": "11.1.0 (250324198)", "lang_pack": "android", "system_lang_code": "de-DE"},
        {"device_model": "OnePlus CPH2447", "system_version": "SDK 34", "app_version": "11.2.1 (250924198)", "lang_pack": "android", "system_lang_code": "en-US"},
        {"device_model": "OnePlus NE2215", "system_version": "SDK 33", "app_version": "11.1.0 (250324198)", "lang_pack": "android", "system_lang_code": "en-US"},
        {"device_model": "OPPO CPH2343", "system_version": "SDK 33", "app_version": "11.2.1 (250924198)", "lang_pack": "android", "system_lang_code": "en-US"},
        {"device_model": "vivo V2170", "system_version": "SDK 33", "app_version": "11.1.0 (250324198)", "lang_pack": "android", "system_lang_code": "en-US"},
        {"device_model": "realme RMX3031", "system_version": "SDK 32", "app_version": "11.0.2 (249824198)", "lang_pack": "android", "system_lang_code": "en-US"},
        {"device_model": "motorola XT2143-1", "system_version": "SDK 32", "app_version": "11.0.2 (249824198)", "lang_pack": "android", "system_lang_code": "en-US"},
        {"device_model": "HUAWEI ALS-L29", "system_version": "SDK 31", "app_version": "10.9.0 (246824198)", "lang_pack": "android", "system_lang_code": "en-US"},
    ],
    "ios": [
        {"device_model": "iPhone 14,5", "system_version": "iOS 18.3.1 22D72", "app_version": "11.2.1", "lang_pack": "ios", "system_lang_code": "en-US"},
        {"device_model": "iPhone 15,3", "system_version": "iOS 18.3.1 22D72", "app_version": "11.2.1", "lang_pack": "ios", "system_lang_code": "en-US"},
        {"device_model": "iPhone 16,2", "system_version": "iOS 18.3.1 22D72", "app_version": "11.2.1", "lang_pack": "ios", "system_lang_code": "en-GB"},
        {"device_model": "iPhone 17,1", "system_version": "iOS 18.3.1 22D72", "app_version": "11.2.1", "lang_pack": "ios", "system_lang_code": "en-US"},
        {"device_model": "iPhone 13,2", "system_version": "iOS 17.6.1 21G93", "app_version": "11.1.0", "lang_pack": "ios", "system_lang_code": "en-US"},
        {"device_model": "iPhone 12,2", "system_version": "iOS 16.6.1 20G81", "app_version": "11.0.2", "lang_pack": "ios", "system_lang_code": "en-US"},
        {"device_model": "iPhone 14,7", "system_version": "iOS 17.4.1 21E236", "app_version": "11.2.1", "lang_pack": "ios", "system_lang_code": "fr-FR"},
        {"device_model": "iPad 13,1", "system_version": "iOS 17.5.1 21F90", "app_version": "11.2.1", "lang_pack": "ios", "system_lang_code": "en-US"},
    ],
}
DEVICE_POOL_OPTIONS = (
    ("random", "全部随机"),
    ("desktop_windows", "桌面版（Windows）"),
    ("desktop_linux", "桌面版（Linux）"),
    ("macos", "macOS"),
    ("android", "Android"),
    ("ios", "iOS"),
)
DEFAULT_DEVICE = {
    "device_model": "Desktop",
    "system_version": "Windows 10",
    "app_version": "5.10.1 x64",
    "lang_pack": "tdesktop",
    "system_lang_code": "en-US",
}
REVOKE_WARNING = "警告：此操作将注销并作废所选账号在本面板中保存的会话。其他设备上的会话不受影响。本地会话文件将被删除，此操作无法撤销。确定继续吗？"
KICK_WARNING = "警告：此操作将终止除本面板保存的会话之外的所有其他 Telegram 会话。确定继续吗？"
CALLING_CODES = tuple(sorted({
    "1", "7",
    "20", "27", "30", "31", "32", "33", "34", "36", "39",
    "40", "41", "43", "44", "45", "46", "47", "48", "49",
    "51", "52", "53", "54", "55", "56", "57", "58",
    "60", "61", "62", "63", "64", "65", "66",
    "81", "82", "84", "86", "90", "91", "92", "93", "94", "95", "98",
    "211", "212", "213", "216", "218", "220", "221", "222", "223", "224", "225",
    "226", "227", "228", "229", "230", "231", "232", "233", "234", "235", "236",
    "237", "238", "239", "240", "241", "242", "243", "244", "245", "246", "248",
    "249", "250", "251", "252", "253", "254", "255", "256", "257", "258", "260",
    "261", "262", "263", "264", "265", "266", "267", "268", "269",
    "290", "291", "297", "298", "299",
    "350", "351", "352", "353", "354", "355", "356", "357", "358", "359",
    "370", "371", "372", "373", "374", "375", "376", "377", "378", "380",
    "381", "382", "383", "385", "386", "387", "389",
    "420", "421", "423",
    "500", "501", "502", "503", "504", "505", "506", "507", "508", "509",
    "590", "591", "592", "593", "594", "595", "596", "597", "598", "599",
    "670", "672", "673", "674", "675", "676", "677", "678", "679",
    "680", "681", "682", "683", "685", "686", "687", "688", "689",
    "690", "691", "692",
    "850", "852", "853", "855", "856", "880", "886",
    "960", "961", "962", "963", "964", "965", "966", "967", "968",
    "970", "971", "972", "973", "974", "975", "976", "977",
    "992", "993", "994", "995", "996", "998"
}, key=lambda item: (-len(item), item)))
SETTINGS_PATH = os.path.join(SESSIONS_DIR, "settings.json")
os.makedirs(SESSIONS_DIR, exist_ok=True)

# ---------------------------------------------------------------------------
# Mini App panel admins (TGID allow-list).
#
# The full panel is also available as a Telegram Mini App at GET /app.
# Access is gated by Telegram user id (TGID): the bot owner (OWNER_ID) is
# always an admin; the user adds further TGIDs from the dashboard
# (授权管理 section). Each authorized TGID has a scope: "own" sees only
# accounts they added (meta added_by), "all" sees every account. The
# list is a plain JSON file under
# the persistent sessions volume, so it survives restarts and redeploys.
# ---------------------------------------------------------------------------
PANEL_ADMINS_PATH = os.path.join(SESSIONS_DIR, "panel_admins.json")


PANEL_ADMIN_SCOPES = ("own", "all")


def _normalize_panel_admins(data):
    """Normalize panel_admins.json content to [{"tgid", "scope", "quota"}].

    Legacy format (a plain list of TGIDs / numeric strings) means the
    admin could see every account, so it migrates to scope "all" and
    nobody's existing access changes. Dict entries keep their scope
    ("own" = only accounts they added, "all" = every account); an
    unknown scope falls back to "own" (the narrower one). Deduped by
    TGID (first entry wins) and sorted by TGID."""
    if not isinstance(data, list):
        return []
    out = []
    seen = set()
    for value in data:
        scope = "all"
        quota = 0
        sustain = True
        if isinstance(value, dict):
            scope = str(value.get("scope", "own") or "own").strip().lower()
            if scope not in PANEL_ADMIN_SCOPES:
                scope = "own"
            try:
                quota = int(value.get("quota") or 0)
            except (TypeError, ValueError):
                quota = 0
            quota = max(0, min(999, quota))
            sustain = value.get("sustain", True) is not False
            value = value.get("tgid")
        try:
            tgid = int(value)
        except (TypeError, ValueError):
            continue
        if tgid <= 0 or tgid in seen:
            continue
        seen.add(tgid)
        out.append({"tgid": tgid, "scope": scope, "quota": quota,
                    "sustain": sustain})
    out.sort(key=lambda e: e["tgid"])
    return out


def _load_panel_admins():
    """Return [{"tgid", "scope", "quota"}] for the extra panel admins.

    Read fresh on every call so a scope change in 授权管理 takes
    effect on the very next request, without kicking live sessions.
    Missing/corrupt file -> []."""
    try:
        with open(PANEL_ADMINS_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    return _normalize_panel_admins(data)


def _save_panel_admins(admins):
    """Persist the admin list atomically as [{"tgid", "scope", "quota"}].

    Accepts the normalized dict form; bare TGIDs are treated as
    scope "all" (the legacy meaning)."""
    clean = _normalize_panel_admins(list(admins))
    tmp = PANEL_ADMINS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(clean, fh, ensure_ascii=False)
    os.replace(tmp, PANEL_ADMINS_PATH)


def _panel_owner_id():
    """The bot owner's TGID (int), from the running Bot or the env."""
    owner = ""
    try:
        backend = guardian.BACKEND
        if backend is not None and getattr(backend, "bot", None) is not None:
            owner = backend.bot.owner_id or ""
    except Exception:
        owner = ""
    if not owner:
        owner = os.environ.get("OWNER_ID", "") or ""
    try:
        return int(str(owner).strip())
    except (TypeError, ValueError):
        return 0


def _panel_admin_scope(tgid):
    """Scope ("own"/"all") for an authorized TGID, else None.

    The owner is always "all"."""
    try:
        tgid = int(tgid)
    except (TypeError, ValueError):
        return None
    if not tgid:
        return None
    if tgid == _panel_owner_id():
        return "all"
    for entry in _load_panel_admins():
        if entry["tgid"] == tgid:
            return entry["scope"]
    return None


def _is_panel_admin(tgid):
    """True when tgid is the owner or an authorized TGID."""
    return _panel_admin_scope(tgid) is not None


def _panel_admin_quota(tgid):
    """Account quota for an authorized TGID (0 = unlimited).

    The owner and password login are never limited; legacy entries
    without a quota read as unlimited so nobody is cut off by the
    upgrade."""
    try:
        tgid = int(tgid)
    except (TypeError, ValueError):
        return 0
    if not tgid or tgid == _panel_owner_id():
        return 0
    for entry in _load_panel_admins():
        if entry["tgid"] == tgid:
            return int(entry.get("quota") or 0)
    return 0


def _sustain_allowed(tgid):
    """Whether this viewer may control sustained Flood protection.

    Owner/password always may; authorized users per their 权限管理
    toggle (default on, legacy entries read as on)."""
    try:
        tgid = int(tgid)
    except (TypeError, ValueError):
        return False
    if tgid == 0 or tgid == _panel_owner_id():
        return True
    for entry in _load_panel_admins():
        if entry["tgid"] == tgid:
            return entry.get("sustain", True) is not False
    return False


def _quota_used(tgid):
    """How many panel accounts this TGID has added (added_by)."""
    try:
        tgid = int(tgid)
    except (TypeError, ValueError):
        return 0
    if not tgid:
        return 0
    return sum(1 for m in list_accounts()
               if _account_added_by(m) == tgid)


def _quota_block(tgid, new_phones):
    """(used, quota) when adding new_phones would exceed the quota,
    else None. Phones already in the panel (re-login / re-import)
    do not consume quota."""
    quota = _panel_admin_quota(tgid)
    if not quota:
        return None
    existing = {stored_phone_digits(str(m.get("phone", "") or ""))
                for m in list_accounts()}
    fresh = {stored_phone_digits(str(ph or "")) for ph in new_phones}
    fresh.discard("")
    fresh -= existing
    used = _quota_used(tgid)
    if used + len(fresh) > quota:
        return used, quota
    return None


def _viewer_scope(viewer_tgid):
    """Account-visibility scope for a panel viewer.

    viewer_tgid: None = internal render (everything, the pre-authz
    behaviour used by direct function calls), 0 = password login,
    the owner TGID, or an authorized TGID. Password login and the
    owner always see everything; an authorized TGID sees per its
    授权管理 scope; anything else sees nothing (None)."""
    if viewer_tgid is None:
        return "all"
    try:
        viewer_tgid = int(viewer_tgid)
    except (TypeError, ValueError):
        return None
    if viewer_tgid == 0:
        return "all"
    return _panel_admin_scope(viewer_tgid)


def _account_added_by(meta):
    """TGID that added a panel account (0 = owner / legacy account).

    Accounts added before added_by existed have no field and count
    as owner-added, so an "own"-scope user never sees them."""
    try:
        return int((meta or {}).get("added_by") or 0)
    except (TypeError, ValueError):
        return 0


def _meta_visible_to(viewer_tgid, meta):
    """True when the viewer may see/operate this panel account."""
    scope = _viewer_scope(viewer_tgid)
    if scope == "all":
        return True
    if scope != "own":
        return False
    return _account_added_by(meta) == int(viewer_tgid)


def _visible_metas(viewer_tgid, metas):
    return [m for m in metas if _meta_visible_to(viewer_tgid, m)]


def _account_id_visible_to(viewer_tgid, account_id):
    if _viewer_scope(viewer_tgid) == "all":
        return True
    if not is_safe_account_id(account_id or ""):
        return False
    meta = load_meta(account_id)
    return meta is not None and _meta_visible_to(viewer_tgid, meta)


def _phone_visible_to(viewer_tgid, phone):
    """Visibility for a guarded phone. A guarded account with no
    panel meta counts as owner-added (legacy), so "own"-scope users
    cannot see or act on it."""
    if _viewer_scope(viewer_tgid) == "all":
        return True
    digits = stored_phone_digits(phone)
    if not digits:
        return False
    account_id = find_account_id_by_phone(digits)
    if not account_id:
        return False
    return _account_id_visible_to(viewer_tgid, account_id)


def _filter_account_ids(viewer_tgid, account_ids):
    return [a for a in account_ids if _account_id_visible_to(viewer_tgid, a)]


# Account display order (drag-to-sort). The dashboard list and the
# guard tab list keep INDEPENDENT orders (user decision 2026-12-20):
# dragging on one surface never moves the other. Both persist
# server-side in sessions/account_order.json as
# {"dashboard": [...], "guard": [...], "sync": bool} (phone digits,
# the one key
# panel accounts, guarded accounts and bot registry entries share),
# so the Mini App and the web panel agree on each surface. The bot's
# account lists follow the dashboard order. A legacy plain-list file
# (from the brief shared-order round) seeds BOTH surfaces, so an
# order the user already arranged survives the split; the first save
# on either surface rewrites the file in split format, carrying the
# other surface's inherited order across untouched. Phones missing
# from a surface's list (new accounts) sort after the listed ones,
# keeping their relative order; each surface materializes its list
# from its current render order on first use so a later-added
# account lands last instead of jumping to the front (the legacy
# created_at-desc order on the dashboard). Double-tapping a drag
# handle toggles "sync" (default off, owner/all only): turning it on
# aligns the other surface to the tapped surface's order, and while
# it is on every drag save writes both surfaces; turning it off
# freezes both orders as they are and they evolve independently
# again.
_ORDER_SURFACES = ("dashboard", "guard")


def _account_order_path():
    return os.path.join(SESSIONS_DIR, "account_order.json")


def _clean_order_list(items):
    out = []
    for item in items or []:
        digits = stored_phone_digits(str(item or ""))
        if digits and digits not in out:
            out.append(digits)
    return out


def _load_account_orders():
    """{surface: [phones] or None}. None = that surface has no saved
    order yet (never materialized); a legacy plain-list file counts
    as both surfaces' order."""
    orders = {surface: None for surface in _ORDER_SURFACES}
    path = _account_order_path()
    if not os.path.exists(path):
        return orders
    with file_lock:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return orders
    if isinstance(data, list):
        legacy = _clean_order_list(data)
        return {surface: list(legacy) for surface in _ORDER_SURFACES}
    if isinstance(data, dict):
        for surface in _ORDER_SURFACES:
            if isinstance(data.get(surface), list):
                orders[surface] = _clean_order_list(data[surface])
    return orders


def _load_account_order(surface="dashboard"):
    """One surface's saved phone order, or None when that surface
    has no order saved yet."""
    return _load_account_orders().get(surface)


def _load_order_sync():
    """Whether dashboard/guard order sync is on (default off; a
    legacy plain-list file is always off)."""
    path = _account_order_path()
    if not os.path.exists(path):
        return False
    with file_lock:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return False
    return isinstance(data, dict) and data.get("sync") is True


def _write_account_orders(orders, sync=None):
    if sync is None:
        sync = _load_order_sync()
    payload = {surface: _clean_order_list(orders.get(surface))
               for surface in _ORDER_SURFACES
               if orders.get(surface) is not None}
    payload["sync"] = bool(sync)
    path = _account_order_path()
    with file_lock:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    return payload


def _save_account_order(phones, surface="dashboard"):
    """Save one surface's order; the other surface keeps whatever it
    had (including a legacy shared order it inherited)."""
    if surface not in _ORDER_SURFACES:
        surface = "dashboard"
    with file_lock:
        orders = _load_account_orders()
        orders[surface] = _clean_order_list(phones)
        _write_account_orders(orders)
    return orders[surface]


# Custom shortcut entries on dashboard account cards (max 3 per
# account, chosen from the nav pages). Stored server-side in
# sessions/custom_entries.json {phone_digits: [entry_key]}. Saving
# while order-sync is on applies the same set to every account on
# the dashboard; with sync off it touches only that account.
CUSTOM_ENTRIES = (
    ("accounts", "账号", "/admin/accounts"),
    ("download", "会话下载", "/admin/session_download_page"),
    ("phone", "手机号", "/admin/phone_edit"),
    ("twofa", "2FA", "/admin/twofa_edit"),
    ("tags", "标签", "/admin/tags"),
    ("guard", "反登录", "/admin/guard?account={phone}"),
)
_CUSTOM_ENTRY_MAP = {k: (label, href) for k, label, href in CUSTOM_ENTRIES}


def _custom_entries_path():
    return os.path.join(SESSIONS_DIR, "custom_entries.json")


def _load_custom_entries():
    path = _custom_entries_path()
    if not os.path.exists(path):
        return {}
    with file_lock:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return {}
    if not isinstance(data, dict):
        return {}
    out = {}
    for phone, keys in data.items():
        digits = stored_phone_digits(str(phone or ""))
        if digits and isinstance(keys, list):
            clean = [k for k in keys if k in _CUSTOM_ENTRY_MAP][:3]
            if clean:
                out[digits] = clean
    return out


def _save_custom_entries(phone, keys, all_phones):
    """Save one account's entries; order-sync on = same set for all
    dashboard accounts. Returns True when synced to all."""
    keys = [k for k in (keys or []) if k in _CUSTOM_ENTRY_MAP][:3]
    # de-dup, keep chosen order
    seen = []
    for k in keys:
        if k not in seen:
            seen.append(k)
    keys = seen
    with file_lock:
        data = _load_custom_entries()
        sync = _load_order_sync()
        targets = list(all_phones) if sync else [phone]
        for ph in targets:
            if keys:
                data[ph] = list(keys)
            else:
                data.pop(ph, None)
        path = _custom_entries_path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)
    return sync


def _ordered_phones(phones, surface="dashboard"):
    """`phones` in that surface's saved order; unlisted phones keep
    input order last."""
    order = _load_account_order(surface) or []
    rank = {ph: i for i, ph in enumerate(order)}
    return sorted(phones, key=lambda ph: (0, rank[ph]) if ph in rank else (1, 0))


def _sort_by_account_order(items, phone_of, surface="dashboard"):
    order = _load_account_order(surface) or []
    if not order:
        return list(items)
    rank = {ph: i for i, ph in enumerate(order)}

    def key(item):
        ph = stored_phone_digits(str(phone_of(item) or ""))
        return (0, rank[ph]) if ph in rank else (1, 0)

    return sorted(items, key=key)


def _materialize_guard_order(snap_accounts):
    """Freeze the guard surface's current render order on first use
    (the guard twin of list_accounts materializing the dashboard
    order), from the FULL snapshot so accounts invisible to the
    current viewer keep their places too."""
    phones = [stored_phone_digits(str(a.get("phone", "") or ""))
              for a in snap_accounts or []]
    phones = [ph for ph in phones if ph]
    if phones and _load_account_order("guard") is None:
        with file_lock:
            if _load_account_order("guard") is None:
                _save_account_order(phones, "guard")


def _align_order(source_order, target_full, movable=None):
    """`target_full` reordered to follow `source_order` for the
    movable phones: they keep the exact slots they already occupy
    on the target surface but are refilled in source relative order,
    so target-only phones (and, when `movable` is restricted,
    phones the dragger cannot see) never change position."""
    target_set = set(target_full)
    refill = [ph for ph in source_order
              if ph in target_set and (movable is None or ph in movable)]
    refill_set = set(refill)
    it = iter(refill)
    return [next(it) if ph in refill_set else ph for ph in target_full]

def _push_sub_visible(sub, added_by):
    """Whether a Web Push subscription may hear about an account
    added by `added_by`. Subscriptions store the subscriber TGID
    (0 = password login); legacy subscriptions without one count as
    the owner's. Owner/password and "all"-scope subscribers hear
    everything; "own"-scope only their own accounts."""
    try:
        tgid = int((sub or {}).get("tgid") or 0)
    except (TypeError, ValueError):
        tgid = 0
    return _meta_visible_to(tgid, {"added_by": added_by})

main_loop = asyncio.new_event_loop()
clients = {}
pending_logins = {}
client_locks = {}
file_lock = threading.RLock()
# token -> tgid (0 = password login). Minted by _mint_admin_session,
# revoked by _revoke_admin_sessions_of (on admin removal).
admin_sessions = {}
admin_sessions_lock = threading.Lock()
ADMIN_SESSION_TTL = 2592000  # 与 cookie Max-Age 一致：30 天


def _admin_sessions_file():
    return os.path.join(SESSIONS_DIR, "admin_sessions.json")


def _save_admin_sessions_locked():
    # 部署重启不清登录状态：会话落盘到 sessions 卷（与账号会话同级
    # 敏感，文件权限 600）。调用方须持有 admin_sessions_lock。
    try:
        os.makedirs(SESSIONS_DIR, exist_ok=True)
        tmp = _admin_sessions_file() + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(admin_sessions, fh)
        os.chmod(tmp, 0o600)
        os.replace(tmp, _admin_sessions_file())
    except Exception:
        pass


def _load_admin_sessions():
    try:
        with open(_admin_sessions_file(), encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return
    if not isinstance(data, dict):
        return
    now = time.time()
    with admin_sessions_lock:
        for token, entry in data.items():
            if isinstance(entry, dict):
                tgid, exp = entry.get("tgid"), entry.get("exp") or 0
            else:
                tgid, exp = entry, now + ADMIN_SESSION_TTL
            try:
                if exp > now:
                    admin_sessions[str(token)] = {
                        "tgid": int(tgid), "exp": float(exp)}
            except (TypeError, ValueError):
                continue


_load_admin_sessions()

# Password-login throttle: per-IP failure timestamps. 10 failures
# inside 10 minutes locks that IP out until the window slides past.
# Keyed by the last X-Forwarded-For hop (the one the platform edge
# appended) falling back to the socket peer.
_login_failures = {}
_login_failures_lock = threading.Lock()
LOGIN_FAIL_LIMIT = 10
LOGIN_FAIL_WINDOW = 600


def _login_throttle_wait(ip, now=None):
    """Seconds the IP must still wait before another password try
    (0 = allowed). Prunes expired failures as a side effect."""
    now = time.time() if now is None else now
    with _login_failures_lock:
        fails = [t for t in _login_failures.get(ip, [])
                 if now - t < LOGIN_FAIL_WINDOW]
        if fails:
            _login_failures[ip] = fails
        else:
            _login_failures.pop(ip, None)
        if len(fails) < LOGIN_FAIL_LIMIT:
            return 0
        return max(1, int(LOGIN_FAIL_WINDOW - (now - fails[0])) + 1)


def _login_record_failure(ip, now=None):
    now = time.time() if now is None else now
    with _login_failures_lock:
        fails = [t for t in _login_failures.get(ip, [])
                 if now - t < LOGIN_FAIL_WINDOW]
        fails.append(now)
        _login_failures[ip] = fails


def _login_clear_failures(ip):
    with _login_failures_lock:
        _login_failures.pop(ip, None)


def _mint_admin_session(tgid):
    """Mint an admin session token for tgid (0 = password login).
    Keeps at most 10 live tokens per identity so re-opening /app
    does not leak sessions forever."""
    token = secrets.token_urlsafe(32)
    with admin_sessions_lock:
        mine = [t for t, v in admin_sessions.items()
                if isinstance(v, dict) and v.get("tgid") == tgid]
        for t in mine[:-9]:
            admin_sessions.pop(t, None)
        admin_sessions[token] = {"tgid": tgid,
                                 "exp": time.time() + ADMIN_SESSION_TTL}
        _save_admin_sessions_locked()
    return token


def _revoke_admin_sessions_of(tgid):
    """Drop every live admin session belonging to tgid (on removal)."""
    with admin_sessions_lock:
        for t in [t for t, v in admin_sessions.items()
                  if isinstance(v, dict) and v.get("tgid") == tgid]:
            admin_sessions.pop(t, None)
        _save_admin_sessions_locked()
ACCOUNT_STATUS_CACHE = {}
ACCOUNT_STATUS_TTL = 30
PHONE_DETECT_JOB = {"running": False, "announce": False, "total": 0, "done": 0, "changed": 0, "current": ""}
PHONE_DETECT_LOCK = threading.Lock()
BANNED_EXCEPTION_NAMES = {
    "UserDeactivatedBanError",
    "UserDeactivatedError",
    "PhoneNumberBannedError",
    "AuthKeyUnregisteredError",
    "SessionRevokedError",
    "UserBannedInChannelError",
    "ChannelPrivateError",
    "AuthKeyDuplicatedError",
}
COMMON_STYLE = """
:root{color-scheme:light dark;--bg:#f5f7fb;--panel:#ffffff;--panel2:#f1f4f8;--input:#ffffff;--text:#151922;--muted:#687386;--line:#dce2ea;--accent:#3478f6;--danger:#d94b5b;--success:#1aa56b;--sidebar:#ffffff;--warn:#b26a00}
@media(prefers-color-scheme:dark){:root{--bg:#0b0d12;--panel:#121722;--panel2:#181e2b;--input:#0e121b;--text:#f4f7fb;--muted:#9099aa;--line:#293143;--accent:#6ea8fe;--danger:#ff6b6b;--success:#48d597;--sidebar:#0e1118;--warn:#ffb454}}
*{box-sizing:border-box}html,body{margin:0;padding:0;min-height:100%;overscroll-behavior-x:none;background:var(--bg);color:var(--text);font-family:Inter,system-ui,-apple-system,"Segoe UI",Arial,sans-serif}body{min-height:100vh}body:not(.admin){padding-top:max(env(safe-area-inset-top,0px),var(--tg-safe-area-inset-top,0px),var(--tg-content-safe-area-inset-top,0px))}body.admin{padding:0;padding-top:max(env(safe-area-inset-top,0px),var(--tg-safe-area-inset-top,0px),var(--tg-content-safe-area-inset-top,0px));display:block}.container{width:100%;max-width:460px;margin:0 auto;padding:24px}.container.wide{max-width:none;padding:0}.card{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:20px}h1{font-size:22px;margin:0 0 20px}h2{font-size:15px;margin:0 0 14px}.label{font-size:11px;text-transform:uppercase;letter-spacing:.12em;color:var(--muted);margin:0 0 7px;font-weight:700}.value{border:1px solid var(--line);background:var(--panel2);border-radius:10px;padding:11px;min-height:44px;display:flex;align-items:center;justify-content:center;word-break:break-all;font-family:ui-monospace,monospace}.status{font-size:13px;color:var(--muted);text-align:center;margin:8px 0}.status.error{color:var(--danger);font-weight:700}.status.ok{color:var(--success);font-weight:700}.status.warn{color:var(--warn);font-weight:700}.warn{font-size:12px;color:var(--warn);background:var(--panel2);border:1px solid var(--line);border-radius:9px;padding:9px 11px;margin:0 0 12px}.actions,.item-actions{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.item-actions button{padding:11px 10px;font-size:13px;white-space:nowrap;display:inline-flex;align-items:center;justify-content:center}.button,button,input[type="submit"]{appearance:none;border:1px solid var(--line);background:var(--panel2);color:var(--text);border-radius:9px;padding:9px 13px;font-size:13px;font-weight:650;text-decoration:none;cursor:pointer;transition:.15s}.button:hover,button:hover{border-color:var(--accent);transform:translateY(-1px)}.button.primary,button.primary{background:var(--accent);color:#fff;border-color:var(--accent)}.button.danger,button.danger{color:var(--danger);background:transparent;border-color:var(--danger)}.input,input[type="text"],input[type="password"],input[type="file"],input[type="number"],select{width:100%;border:1px solid var(--line);border-radius:9px;padding:10px 11px;font-size:13px;background:var(--input);color:var(--text);margin:0 0 12px}input:focus,select:focus{outline:none;border-color:var(--accent);box-shadow:0 0 0 3px color-mix(in srgb,var(--accent) 16%,transparent)}form{margin:0}.row{display:grid;grid-template-columns:1fr 1fr;gap:12px}.small{font-size:12px;color:var(--muted);word-break:break-all}.inline-form{display:inline-flex}.tag-form{display:flex;gap:8px;align-items:center;flex-wrap:wrap}.tag-form input{margin:0;flex:1;min-width:130px}.row-actions{display:flex;gap:8px;align-items:center}.row-actions input{margin:0;flex:1;min-width:120px}.dashboard{display:block;min-height:100vh}.sidebar{border-right:1px solid var(--line);background:var(--sidebar);padding:22px 14px;position:sticky;top:0;height:100vh}.brand{padding:8px 12px 24px;font-weight:800;font-size:20px;letter-spacing:.08em}.brand small{display:block;color:var(--muted);font-size:10px;letter-spacing:.14em;margin-top:5px}.push-switch{float:right;margin-top:2px}html.tg-mini .push-switch,html.tg-mini .push-label,html.tg-mini .sidebar-bottom{display:none!important}html.nav-collapsed nav.nav,html.nav-collapsed .sidebar-bottom{display:none!important}html.push-on .push-switch .slider{background:var(--success)}html.push-on .push-switch .slider:before{transform:translateX(19px)}.push-label{float:right;margin:3px 8px 0 0;font-size:12px;color:var(--muted);font-weight:600}.nav-label{color:var(--muted);font-size:10px;font-weight:800;letter-spacing:.14em;padding:10px 12px}.nav-item{display:flex;align-items:center;gap:10px;padding:11px 12px;border-radius:9px;color:var(--muted);text-decoration:none;font-size:13px;margin:3px 0}.nav-item.active{background:var(--panel2);color:var(--text)}@media(hover:hover){.nav-item:hover{background:var(--panel2);color:var(--text)}}.sidebar-bottom{position:absolute;bottom:20px;left:14px;right:14px}
.dock{width:min(80vw,400px);justify-content:space-between;position:fixed;left:50%;transform:translateX(-50%);bottom:env(safe-area-inset-bottom,0px);z-index:90;display:flex;gap:2px;background:color-mix(in srgb,var(--panel) 88%,transparent);backdrop-filter:blur(18px);-webkit-backdrop-filter:blur(18px);border:1px solid var(--line);border-radius:999px;padding:6px;box-shadow:0 12px 34px rgba(0,0,0,.22)}
.dock a{flex:1;display:flex;flex-direction:column;align-items:center;gap:2px;min-width:64px;padding:7px 10px;border-radius:999px;color:var(--muted);text-decoration:none;font-size:11px;font-weight:650;-webkit-touch-callout:none;user-select:none;-webkit-user-select:none}
.dock a svg{width:22px;height:22px}
.dock a.active{background:var(--panel2);color:var(--accent)}
.main{padding-bottom:110px!important}
.dock-sheet{position:fixed;inset:0;z-index:95;background:rgba(0,0,0,.35);display:flex;align-items:flex-end;justify-content:center}
.dock-sheet .box{background:var(--panel);width:100%;max-width:460px;border-radius:22px 22px 0 0;padding:18px}
.dock-sheet h3{margin:0 0 12px;font-size:15px}
html.tg-mini .push-panel,html.tg-mini .logout-panel{display:none!important}
.dock-opt{text-decoration:none;border-bottom:0;display:flex;justify-content:space-between;align-items:center;width:100%;padding:12px;border:0;background:transparent;color:var(--text);font-size:14px;cursor:pointer;box-shadow:none;border-radius:0}
.main{padding:28px;max-width:1450px;width:100%;margin:0 auto}.topbar{display:flex;justify-content:space-between;align-items:center;margin-bottom:26px}.topbar h1{margin:0;font-size:25px}.subtitle{font-size:13px;color:var(--muted);margin-top:5px}.live{display:flex;align-items:center;gap:8px;color:var(--success);font-size:12px;font-weight:700;flex-shrink:0;white-space:nowrap}.dot{width:8px;height:8px;border-radius:50%;background:var(--success);box-shadow:0 0 12px var(--success)}.stats{display:grid;grid-template-columns:minmax(180px,320px);gap:14px;margin-bottom:18px}.stat{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:18px}.stat-value{font-size:28px;font-weight:800;margin-top:8px}.admin-grid{display:grid;grid-template-columns:minmax(320px,1fr) minmax(320px,1fr);gap:16px;margin-bottom:18px}.panel{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:18px}.panel-head{display:flex;justify-content:space-between;align-items:center;margin-bottom:16px}.panel-title{font-size:15px;font-weight:800}.panel-desc{font-size:12px;color:var(--muted);margin-top:4px}.accounts-head{display:flex;justify-content:space-between;align-items:center;margin:22px 0 12px}.pending-empty{display:flex;align-items:center;justify-content:space-between;gap:10px;width:320px;max-width:100%;border:1px solid var(--line);background:var(--panel);border-radius:14px;padding:12px 16px;margin-bottom:18px}.accounts-list{display:grid;grid-template-columns:1fr;gap:12px}.item{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:16px;word-break:break-all}.item-top{display:flex;justify-content:space-between;gap:12px;align-items:flex-start}.item-phone{font-size:16px;font-weight:800}.item-code{font-family:ui-monospace,monospace;background:var(--panel2);border:1px solid var(--line);border-radius:9px;padding:9px 10px;margin:13px 0}.account-meta{display:grid;grid-template-columns:1fr 1fr;gap:7px;margin:10px 0 14px}.account-meta .small{background:var(--panel2);border-radius:7px;padding:7px}.switch-row{display:flex;align-items:center;justify-content:space-between;gap:12px;border-top:1px solid var(--line);padding-top:13px;margin-top:12px}.switch{position:relative;display:inline-block;width:42px;height:23px}.switch input{opacity:0;width:0;height:0}.slider{position:absolute;inset:0;background:#8b95a7;border-radius:20px;cursor:pointer}.slider:before{content:"";position:absolute;width:17px;height:17px;left:3px;top:3px;background:#fff;border-radius:50%;transition:.2s}.switch input:checked+.slider,html.push-on #push-switch+.slider{background:var(--success)}.switch input:checked+.slider:before,html.push-on #push-switch+.slider:before{transform:translateX(19px)}@media(max-width:900px){.dashboard{grid-template-columns:1fr;align-content:start}.sidebar{position:static;height:auto;align-self:start;border-right:0;border-bottom:1px solid var(--line);padding:10px 12px;display:block}.brand{padding:5px 10px 10px}.brand small,.nav-label{display:none}.nav{display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:5px}.nav-item{white-space:normal;justify-content:center;text-align:center;margin:0;padding:10px 8px}.sidebar-bottom{position:static;margin-top:5px}.sidebar-bottom .nav-item{width:100%}.main{padding:18px}.stats,.admin-grid{grid-template-columns:1fr}.pending-empty{width:100%}.accounts-list{grid-template-columns:1fr}}.form-panel{max-width:900px}.bulk-panel{margin:18px 0}.bulk-list{display:grid;grid-template-columns:repeat(auto-fit,minmax(230px,1fr));gap:8px}.bulk-option{display:flex;align-items:center;gap:9px;border:1px solid var(--line);background:var(--panel2);padding:10px;border-radius:9px;font-size:13px}.bulk-option input{width:auto;margin:0}.bulk-actions{display:flex;gap:8px;flex-wrap:wrap;margin-top:12px}@media(max-width:640px){.topbar{align-items:flex-start;gap:10px}.row{grid-template-columns:1fr}.account-meta{grid-template-columns:1fr}.item-top{flex-direction:column}.topbar h1{font-size:21px}}.admin-grid .form-panel{max-width:none}.accounts-toolbar{display:flex;justify-content:space-between;gap:12px;flex-wrap:wrap;align-items:center;margin:0 0 16px}.code-filters{display:flex;flex-wrap:wrap;gap:8px;margin:0 0 16px}.code-chip{display:inline-flex;align-items:center;gap:6px;border:1px solid var(--line);background:var(--panel);color:var(--text);border-radius:999px;padding:7px 12px;font-size:12px;font-weight:650;text-decoration:none}.code-chip:hover,.code-chip.active{border-color:var(--text)}.code-chip .n{color:var(--muted)}.accounts-toolbar .button,.accounts-toolbar button,.item-actions .button,.item-actions button,.item-actions .button.danger,.item-actions button.danger,.accounts-toolbar .button.primary,.accounts-toolbar button.primary{background:var(--panel);color:var(--text);border-color:var(--line)}.random-field{display:flex;gap:8px;align-items:stretch;flex-wrap:wrap}.random-field input{box-sizing:border-box;padding:9px 11px}.random-field input[type="number"]{width:96px;margin:0}.item-check{display:flex;align-items:flex-start;gap:12px}.item-check >input{width:auto;margin:6px 0 0}.tag-list,.download-list{display:flex;flex-direction:column;gap:8px}.tag-row{display:grid;grid-template-columns:minmax(140px,240px) minmax(0,1fr);gap:10px;align-items:center;border:1px solid var(--line);background:var(--panel2);border-radius:9px;padding:10px}.tag-row input{margin:0}.select-all-row{display:flex;align-items:center;gap:8px;font-size:13px;font-weight:650}.select-all-row input{width:auto;margin:0}@media(max-width:640px){.tag-row{grid-template-columns:1fr}.accounts-toolbar{align-items:flex-start}.row-actions{flex-direction:column;align-items:stretch}}@media(max-width:900px){input,select,textarea{font-size:16px!important}}.dash-accounts-title-row{display:flex;align-items:center;gap:2px}.dash-accounts-title{font-size:15px;font-weight:800;line-height:1}.dash-tool{appearance:none;border:0;background:transparent;color:var(--text);padding:8px 6px;margin:0;display:inline-flex;align-items:center;justify-content:center;cursor:pointer;border-radius:0;box-shadow:none;line-height:0}.dash-tool:hover,.dash-tool:focus,.dash-tool:active{border:0;background:transparent;box-shadow:none;transform:none;outline:none}.dash-tool svg{display:block}.dash-eye-open[hidden],.dash-eye-off[hidden]{display:none!important}.authz-add-form{display:grid;grid-template-columns:1fr 1fr;gap:8px;align-items:start}.authz-add-form>.authz-add-tgid{grid-column:1/-1}.authz-add-form>.authz-scope{width:auto}.authz-add-form>.authz-add-btn{grid-column:1/-1;width:100%}.authz-add-form>input{margin:0;width:100%;min-width:0}.authz-add-form>.button{justify-self:start}.authz-scope{position:relative;width:76px}.authz-scope-btn{width:100%;display:flex;align-items:center;justify-content:center;gap:4px;text-align:center;margin:0;padding:9px 10px}.authz-scope-menu{position:absolute;top:calc(100% + 6px);right:0;width:220px;max-width:80vw;z-index:40;background:var(--panel);border:1px solid var(--line);border-radius:10px;box-shadow:0 12px 32px rgba(0,0,0,.18);padding:6px}.authz-scope-menu[hidden]{display:none!important}.authz-scope-menu.up{top:auto;bottom:calc(100% + 6px);box-shadow:0 -12px 32px rgba(0,0,0,.18)}.authz-scope-option{width:100%;display:flex;align-items:center;justify-content:space-between;gap:8px;border:0;background:transparent;color:var(--text);text-align:left;padding:10px;border-radius:8px;font-size:13px;cursor:pointer;box-shadow:none}.authz-scope-option:hover{background:var(--panel2);transform:none;border:0}.authz-scope-check{visibility:hidden;color:var(--accent);font-weight:800}.authz-scope-option[aria-selected="true"] .authz-scope-check{visibility:visible}.dash-account,.guard-account{position:relative;padding-right:52px}.drag-handle{position:absolute;right:6px;top:50%;transform:translateY(-50%);width:38px;height:52px;display:flex;align-items:center;justify-content:center;color:var(--muted);cursor:grab;touch-action:none;user-select:none;-webkit-user-select:none;-webkit-touch-callout:none;border-radius:10px}.drag-handle:active{cursor:grabbing;color:var(--text)}.drag-handle:focus{outline:none;color:var(--text)}.drag-handle.sync-on{color:var(--accent)}.drag-handle.sync-on:after{content:"";position:absolute;top:7px;right:7px;width:6px;height:6px;border-radius:50%;background:var(--accent)}.dragging{box-shadow:0 14px 34px rgba(0,0,0,.22);opacity:.96}.drag-toast{position:fixed;left:50%;bottom:28px;transform:translateX(-50%);z-index:99;background:var(--text);color:var(--bg);font-size:13px;font-weight:650;padding:10px 16px;border-radius:999px;box-shadow:0 10px 28px rgba(0,0,0,.25);white-space:nowrap}
"""
GETCODE_TEMPLATE = ("""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="TG JMA">
<meta name="theme-color" content="#0b0d12"><meta name="color-scheme" content="light dark"><style>html{background:#f5f7fb;color-scheme:light dark}@media(prefers-color-scheme:dark){html{background:#0b0d12}}html.nav-collapsed nav.nav,html.nav-collapsed .sidebar-bottom{display:none!important}html.detail .sidebar{display:none!important}</style><script>try{if(location.search.indexOf("account=")>=0)document.documentElement.classList.add("detail");var ck=document.cookie;if(localStorage.getItem("tgNavCollapsed")==="1"||ck.indexOf("tgNavCollapsed=1")>=0)document.documentElement.classList.add("nav-collapsed");if(localStorage.getItem("tgPushOn")==="1"||ck.indexOf("tgPushOn=1")>=0)document.documentElement.classList.add("push-on");if(sessionStorage.getItem("tgMini")==="1")document.documentElement.classList.add("tg-mini")}catch(e){}</script>
<link rel="apple-touch-icon" href="/apple-touch-icon.png?v=3">
<link rel="icon" type="image/png" href="/icon-192.png?v=3">
<link rel="manifest" href="/manifest.webmanifest?v=3">
<title>Telegram 验证码</title>
<style>""" + COMMON_STYLE + """</style>
</head>
<body>
<div class="container">
<div class="card">
<a class="button" href="/admin" style="display:inline-block;margin-bottom:14px">← 返回仪表盘</a>
<h1>Telegram 验证码</h1>
<div class="label">验证码</div>
<div class="value">__CODE__</div>
<div class="label">两步验证密码</div>
<div class="value">__2FA__</div>
<div class="__SESSION_CLASS__">__SESSION_STATUS__</div>
<div class="__STATUS_CLASS__">__STATUS__</div>
<div class="actions">
<a class="button" href="/getcode/__ID__">刷新</a>
__DOWNLOAD_BUTTON__
</div>
</div>
</div>
<script>(function(){try{if(sessionStorage.getItem("tgMini")!=="1")return}catch(e){return}function ap(){var tg=window.Telegram&&Telegram.WebApp;var top=0;if(tg){try{if(tg.contentSafeAreaInset&&tg.contentSafeAreaInset.top)top=Math.max(top,tg.contentSafeAreaInset.top);}catch(e){}try{if(tg.safeAreaInset&&tg.safeAreaInset.top)top=Math.max(top,tg.safeAreaInset.top);}catch(e){}}if(top<120)top=120;var v=top+"px";if(document.body.style.paddingTop!==v)document.body.style.paddingTop=v;}function init(){var tg=window.Telegram&&Telegram.WebApp;if(!tg)return;try{if(!(history.state&&typeof history.state.tgD==="number"))history.replaceState({tgD:0},"",location.href);}catch(e){}ap();try{tg.onEvent("viewportChanged",ap);}catch(e){}}var s=document.createElement("script");s.src="https://telegram.org/js/telegram-web-app.js";s.onload=init;document.head.appendChild(s);})();</script></body>
</html>
""")
SIMPLE_TEMPLATE = ("""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes">
<meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent">
<meta name="apple-mobile-web-app-title" content="TG JMA">
<meta name="theme-color" content="#0b0d12"><meta name="color-scheme" content="light dark"><style>html{background:#f5f7fb;color-scheme:light dark}@media(prefers-color-scheme:dark){html{background:#0b0d12}}</style>
<link rel="apple-touch-icon" href="/apple-touch-icon.png?v=3">
<link rel="icon" type="image/png" href="/icon-192.png?v=3">
<link rel="manifest" href="/manifest.webmanifest?v=3">
<title>__TITLE__</title>
<style>""" + COMMON_STYLE + """</style>
</head>
<body>
<div class="container">
<div class="card">
<h1>__TITLE__</h1>
__BODY__
</div>
</div>
<script>(function(){try{if(sessionStorage.getItem("tgMini")!=="1")return}catch(e){return}function ap(){var tg=window.Telegram&&Telegram.WebApp;var top=0;if(tg){try{if(tg.contentSafeAreaInset&&tg.contentSafeAreaInset.top)top=Math.max(top,tg.contentSafeAreaInset.top);}catch(e){}try{if(tg.safeAreaInset&&tg.safeAreaInset.top)top=Math.max(top,tg.safeAreaInset.top);}catch(e){}}if(top<120)top=120;var v=top+"px";if(document.body.style.paddingTop!==v)document.body.style.paddingTop=v;}function init(){var tg=window.Telegram&&Telegram.WebApp;if(!tg)return;try{if(!(history.state&&typeof history.state.tgD==="number"))history.replaceState({tgD:0},"",location.href);}catch(e){}ap();try{tg.onEvent("viewportChanged",ap);}catch(e){}}var s=document.createElement("script");s.src="https://telegram.org/js/telegram-web-app.js";s.onload=init;document.head.appendChild(s);})();</script></body>
</html>
""")
ADMIN_TEMPLATE = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"><meta name="apple-mobile-web-app-capable" content="yes"><meta name="mobile-web-app-capable" content="yes"><meta name="apple-mobile-web-app-status-bar-style" content="black-translucent"><meta name="apple-mobile-web-app-title" content="TG JMA"><meta name="theme-color" content="#0b0d12"><meta name="color-scheme" content="light dark"><style>html{background:#f5f7fb;color-scheme:light dark}@media(prefers-color-scheme:dark){html{background:#0b0d12}}</style><link rel="apple-touch-icon" href="/apple-touch-icon.png?v=3"><link rel="icon" type="image/png" href="/icon-192.png?v=3"><link rel="manifest" href="/manifest.webmanifest?v=3"><title>__TITLE__ · TGAPI</title><style>__STYLE__</style>__NAV_BACK__</head><body class="admin"><div class="dashboard"><main class="main">__CONTENT__</main></div>__SCRIPT__<script>(function(){function ap(c){document.documentElement.classList.toggle("nav-collapsed",!!c);var n=document.querySelector("nav.nav"),b=document.querySelector(".sidebar-bottom"),t=document.getElementById("nav-toggle");if(n)n.style.display=c?"none":"";if(b){var mini=false;try{mini=sessionStorage.getItem("tgMini")==="1"}catch(e){}b.style.display=(c||mini)?"none":"";}var ch=document.getElementById("nav-chev");if(ch)ch.style.transform=c?"":"rotate(180deg)";}var c=false;try{c=localStorage.getItem("tgNavCollapsed")==="1"}catch(e){}ap(c);var t=document.getElementById("nav-toggle");if(t)t.addEventListener("click",function(){c=!c;try{localStorage.setItem("tgNavCollapsed",c?"1":"0");document.cookie="tgNavCollapsed="+(c?"1":"0")+";path=/;max-age=31536000"}catch(e){}ap(c);});})();</script>
<script>
(function(){
var PAGES={dash:["仪表盘","/admin",'<circle cx="12" cy="12" r="9"/><path d="M12 7v5l3 2"/>'],accounts:["账号","/admin/accounts",'<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4 4-6 8-6s8 2 8 6"/>'],add:["添加账号","/admin/add_account",'<circle cx="12" cy="12" r="9"/><path d="M12 8v8M8 12h8"/>'],download:["会话下载","/admin/session_download_page",'<path d="M12 4v11m0 0l-4-4m4 4l4-4"/><path d="M5 20h14"/>'],phone:["手机号","/admin/phone_edit",'<rect x="7" y="3" width="10" height="18" rx="2"/><path d="M11 18h2"/>'],twofa:["2FA","/admin/twofa_edit",'<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>'],tags:["标签","/admin/tags",'<path d="M4 4h7l9 9-7 7-9-9z"/><circle cx="8" cy="8" r="1.5"/>'],guard:["反登录","/admin/guard",'<path d="M12 3l7 3v6c0 4-3 7-7 9-4-2-7-5-7-9V6z"/>'],settings:["设置","/admin/settings",'<circle cx="12" cy="12" r="3"/><path d="M19 12a7 7 0 0 0-.1-1.2l2-1.6-2-3.4-2.4 1a7 7 0 0 0-2-1.2L14 3h-4l-.5 2.6a7 7 0 0 0-2 1.2l-2.4-1-2 3.4 2 1.6A7 7 0 0 0 5 12c0 .4 0 .8.1 1.2l-2 1.6 2 3.4 2.4-1a7 7 0 0 0 2 1.2L10 21h4l.5-2.6a7 7 0 0 0 2-1.2l2.4 1 2-3.4-2-1.6c.1-.4.1-.8.1-1.2z"/>']};
function load(){try{var a=JSON.parse(localStorage.getItem("tgDock")||"null");if(Array.isArray(a)&&a.length===4&&a.indexOf("settings")>=0)return a}catch(e){}return["dash","accounts","guard","settings"]}
function save(a){try{localStorage.setItem("tgDock",JSON.stringify(a))}catch(e){}}
if(document.querySelector(".dock"))return;var dock=document.createElement("nav");dock.className="dock";
function render(){
 var items=load();dock.innerHTML="";
 items.forEach(function(k,i){
  var p=PAGES[k];if(!p)return;
  var a=document.createElement("a");a.href=p[1];
  if(location.pathname===p[1])a.className="active";
  a.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'+p[2]+'</svg><span>'+p[0]+'</span>';
  var timer=null;
  a.addEventListener("touchstart",function(){timer=setTimeout(function(){customize(i)},550)},{passive:true});
  a.addEventListener("touchend",function(){clearTimeout(timer)});
  a.addEventListener("touchmove",function(){clearTimeout(timer)},{passive:true});
  a.addEventListener("contextmenu",function(e){e.preventDefault();customize(i)});
  dock.appendChild(a);
 });
}
function customize(idx){
 var items=load();var cur=items[idx];
 var sheet=document.createElement("div");sheet.className="dock-sheet";
 var html='<div class="box"><h3>自定义 Dock 栏</h3>';
 Object.keys(PAGES).forEach(function(k){
  var used=items.indexOf(k)>=0;
  html+='<button class="dock-opt" data-k="'+k+'"><span>'+PAGES[k][0]+'</span><span>'+(k===cur?"当前":used?"已在栏里":"")+'</span></button>';
 });
 html+='<button class="dock-opt" data-k="__close"><span>取消</span></button></div>';
 sheet.innerHTML=html;
 sheet.addEventListener("click",function(e){
  if(e.target===sheet){sheet.remove();return}
  var b=e.target.closest(".dock-opt");if(!b)return;
  var k=b.getAttribute("data-k");
  if(k==="__close"){sheet.remove();return}
  if(cur==="settings"&&k!=="settings"){
    var j=items.indexOf(k);
    if(j>=0){items[j]="settings";items[idx]=k}
    save(items);sheet.remove();render();return;
  }
  if(k==="settings"){sheet.remove();return}
  var j=items.indexOf(k);
  if(j>=0){items[j]=cur;items[idx]=k}else{items[idx]=k}
  save(items);sheet.remove();render();
 });
 document.body.appendChild(sheet);
}
render();document.body.appendChild(dock);
// hideDockInSettings
window.__dockFilter=function(){if(location.pathname==="/admin/settings"){var items=load();var hrefs=items.map(function(k){return PAGES[k][1]});document.querySelectorAll(".dock-opt").forEach(function(a){if(hrefs.indexOf(a.getAttribute("href"))>=0)a.style.display="none"})}};window.__dockFilter();

document.addEventListener("focusin",function(e){if(e.target.matches&&e.target.matches("input,textarea,select"))dock.style.display="none"});document.addEventListener("focusout",function(){setTimeout(function(){dock.style.display=""},50)});window.__dockHi=function(h){dock.querySelectorAll("a").forEach(function(x){x.classList.toggle("active",x.getAttribute("href")===h)})};dock.addEventListener("touchstart",function(e){var a=e.target.closest&&e.target.closest("a");if(a){window.__dockHiUntil=Date.now()+1500;window.__dockHi(a.getAttribute("href"))}});setInterval(function(){if(location.pathname==="/admin/settings"){var hrefs=load().map(function(k){return PAGES[k][1]});document.querySelectorAll("a.dock-opt").forEach(function(a){a.style.display=hrefs.indexOf(a.getAttribute("href"))>=0?"none":""})}if(Date.now()<(window.__dockHiUntil||0))return;var as=dock.querySelectorAll("a");for(var i=0;i<as.length;i++){var h=as[i].getAttribute("href");as[i].classList.toggle("active",location.pathname===h)}},400);
})();
</script>
</body></html>"""
LOGIN_PANEL = """<section class="panel form-panel"><div class="panel-head"><div><div class="panel-title">账号登录</div><div class="panel-desc">选择 API 平台，输入手机号，然后验证 Telegram 登录验证码。</div></div></div><form method="post" action="/admin/send_code"><div class="row"><div><div class="label">手机号</div><input type="text" name="phone" required></div><div><div class="label">API 平台</div><select class="platform-select" name="platform" onchange="updatePlatformInfo(this)">__PLATFORM_OPTIONS__</select><div class="small platform-info"></div></div></div><div class="row custom-api-fields"><div><div class="label">API_ID</div><input type="text" name="api_id" value="__API_ID_VALUE__" placeholder="自定义 API_ID"></div><div><div class="label">API_HASH</div><input type="text" name="api_hash" value="__API_HASH_VALUE__" placeholder="Custom API_HASH"></div></div>__API_NOTE__<div class="row"><div><div class="label">设备信息</div><select name="device_pool">__DEVICE_POOL_OPTIONS__</select></div><div><div class="label">标签</div><input type="text" name="tag" placeholder="可选"></div></div><div class="actions"><button class="primary" type="submit">发送验证码</button></div></form></section>"""
IMPORT_PANEL = """<section class="panel form-panel"><div class="panel-head"><div><div class="panel-title">导入会话</div><div class="panel-desc">上传 ZIP 压缩包。每个以手机号命名的文件夹中必须包含一个 .session 文件和一个包含有效 API 凭据与设备信息的 .json 文件。</div></div></div><form method="post" action="/admin/import_session" enctype="multipart/form-data"><div class="label">ZIP 压缩包</div><input type="file" name="session_file" accept=".zip" required><div class="label">标签</div><input type="text" name="tag" placeholder="可选"><div class="actions"><button class="primary" type="submit">上传并导入</button></div></form></section>"""
ADD_ACCOUNT_CONTENT = """<div class="topbar"><div><h1>添加账号</h1><div class="subtitle">创建本地 Telethon 会话，或导入已有的会话文件夹压缩包。</div></div><div class="live"><span class="dot"></span> 服务器在线</div></div><div class="admin-grid">__LOGIN_PANEL____IMPORT_PANEL__</div>"""
COPY_SCRIPT = """<script>
function copyText(text, done) {
function fallback() {
var ta = document.createElement("textarea");
ta.value = text;
document.body.appendChild(ta);
ta.select();
var ok = false;
try { ok = document.execCommand("copy"); } catch (e) {}
document.body.removeChild(ta);
if (done) done(ok);
}
if (navigator.clipboard && navigator.clipboard.writeText) {
navigator.clipboard.writeText(text).then(function() { if (done) done(true); }, fallback);
return;
}
fallback();
}
</script>"""
ACCOUNTS_SCRIPT = """<script>
var REVOKE_WARNING = "__REVOKE_WARNING__";
var KICK_WARNING = "__KICK_WARNING__";
function pageOrigin() {
try {
return window.location.origin || "";
} catch (e) {
return "";
}
}
function applyPageOrigin(key) {
var origin = pageOrigin();
if (!key || !origin) {
return key;
}
var marker = "/getcode/";
var pathIdx = key.indexOf(marker);
if (pathIdx < 0) {
return key;
}
var prefix = key.slice(0, pathIdx);
var sep = prefix.lastIndexOf("--");
if (sep >= 0) {
return prefix.slice(0, sep + 2) + origin + key.slice(pathIdx);
}
return origin + key.slice(pathIdx);
}
function rewriteKeyAttributes() {
var nodes = document.querySelectorAll("[data-key], [data-copy]");
for (var i = 0; i < nodes.length; i++) {
var key = nodes[i].getAttribute("data-key");
var copy = nodes[i].getAttribute("data-copy");
if (key) {
nodes[i].setAttribute("data-key", applyPageOrigin(key));
}
if (copy) {
nodes[i].setAttribute("data-copy", applyPageOrigin(copy));
}
}
var hidden = document.getElementById("page-origin");
if (hidden) {
hidden.value = pageOrigin();
}
}
function selectedAccountBoxes() {
return Array.prototype.slice.call(document.querySelectorAll("#account-items input[name=\\"account_ids\\"]:checked"));
}
function showKeysModal(text) {
var old = document.getElementById("keys-modal");
if (old) { old.remove(); }
var wrap = document.createElement("div");
wrap.id = "keys-modal";
wrap.style.cssText = "position:fixed;inset:0;z-index:99999;background:rgba(0,0,0,.55);display:flex;align-items:center;justify-content:center;padding:20px;box-sizing:border-box;";
var card = document.createElement("div");
card.style.cssText = "background:var(--card,#fff);color:var(--text,#111);border-radius:16px;padding:18px;width:100%;max-width:520px;box-sizing:border-box;";
var title = document.createElement("div");
title.textContent = "所选账号的密钥";
title.style.cssText = "font-weight:700;font-size:17px;margin-bottom:12px;";
var ta = document.createElement("textarea");
ta.readOnly = true;
ta.value = text;
ta.rows = Math.min(10, Math.max(3, text.split("\\n").length));
ta.style.cssText = "width:100%;box-sizing:border-box;font-family:monospace;font-size:13px;padding:10px;border-radius:10px;border:1px solid rgba(128,128,128,.4);background:transparent;color:inherit;";
var row = document.createElement("div");
row.style.cssText = "display:flex;gap:10px;margin-top:14px;";
var copyBtn = document.createElement("button");
copyBtn.type = "button";
copyBtn.textContent = "复制全部";
copyBtn.style.cssText = "flex:1;padding:12px;border:none;border-radius:10px;background:#0ea5e9;color:#fff;font-size:15px;";
copyBtn.onclick = function() {
copyText(text, function(ok) { copyBtn.textContent = ok ? "已复制" : "复制失败，长按文本手动复制"; });
};
var closeBtn = document.createElement("button");
closeBtn.type = "button";
closeBtn.textContent = "关闭";
closeBtn.style.cssText = "flex:1;padding:12px;border:none;border-radius:10px;background:rgba(128,128,128,.25);color:inherit;font-size:15px;";
closeBtn.onclick = function() { wrap.remove(); };
row.appendChild(copyBtn);
row.appendChild(closeBtn);
card.appendChild(title);
card.appendChild(ta);
card.appendChild(row);
wrap.appendChild(card);
wrap.addEventListener("click", function(e) { if (e.target === wrap) { wrap.remove(); } });
document.body.appendChild(wrap);
}

// TG-style confirm: Mini App uses Telegram's native dialog; browser/PWA
// gets a hand-drawn copy (big radius, grey pill cancel, blue pill ok)
// instead of Safari's confirm(). Async everywhere: tgConfirm(msg, cb).

function tgAlert(msg) {
var tg = window.Telegram && Telegram.WebApp;
var mini = false;
try { mini = sessionStorage.getItem("tgMini") === "1"; } catch (e) {}
if (mini && tg && tg.showAlert) { try { tg.showAlert(msg); return; } catch (e) {} }
var wrap = document.createElement("div");
wrap.style.cssText = "position:fixed;inset:0;z-index:200;background:rgba(0,0,0,.35);display:flex;align-items:center;justify-content:center;padding:24px";
var card = document.createElement("div");
card.style.cssText = "background:var(--panel);color:var(--text);border-radius:28px;max-width:340px;width:100%;padding:22px;box-shadow:0 18px 50px rgba(0,0,0,.28)";
var text = document.createElement("div");
text.style.cssText = "font-size:15px;line-height:1.55;white-space:pre-wrap;word-break:break-word";
text.textContent = msg;
var row = document.createElement("div");
row.style.cssText = "display:flex;justify-content:flex-end;margin-top:20px";
var ok = document.createElement("button");
ok.type = "button"; ok.textContent = "关闭";
ok.style.cssText = "border:0;background:#2481cc;color:#fff;font-weight:700;border-radius:999px;padding:10px 22px;font-size:14px;cursor:pointer;box-shadow:none";
ok.onclick = function() { wrap.remove(); };
wrap.onclick = function(e) { if (e.target === wrap) wrap.remove(); };
row.appendChild(ok); card.appendChild(text); card.appendChild(row); wrap.appendChild(card);
document.body.appendChild(wrap);
}
function tgConfirm(msg, cb) {
var tg = window.Telegram && Telegram.WebApp;
var mini = false;
try { mini = sessionStorage.getItem("tgMini") === "1"; } catch (e) {}
if (mini && tg && tg.showConfirm) {
try { tg.showConfirm(msg, function(ok) { cb(!!ok); }); return; } catch (e) {}
}
var old = document.getElementById("tg-confirm-wrap");
if (old) { old.remove(); }
var wrap = document.createElement("div");
wrap.id = "tg-confirm-wrap";
wrap.style.cssText = "position:fixed;inset:0;background:rgba(0,0,0,.35);z-index:9999;display:flex;align-items:center;justify-content:center;padding:16px;box-sizing:border-box";
var card = document.createElement("div");
card.style.cssText = "background:var(--panel,#fff);color:var(--text,#111);border-radius:28px;padding:22px;width:100%;max-width:340px;box-sizing:border-box;box-shadow:0 12px 40px rgba(0,0,0,.25)";
var text = document.createElement("div");
text.textContent = msg;
text.style.cssText = "font-size:17px;line-height:1.45;margin-bottom:20px;white-space:pre-wrap;word-break:break-word";
var row = document.createElement("div");
row.style.cssText = "display:flex;gap:10px";
var cancel = document.createElement("button");
cancel.type = "button";
cancel.textContent = "取消";
cancel.style.cssText = "flex:1;border:0;border-radius:999px;padding:14px 0;font-size:17px;background:var(--panel2,#f0f0f0);color:var(--text,#111);cursor:pointer";
var ok = document.createElement("button");
ok.type = "button";
ok.textContent = "确定";
ok.style.cssText = "flex:1;border:0;border-radius:999px;padding:14px 0;font-size:17px;font-weight:600;background:#2481cc;color:#fff;cursor:pointer";
function done(v) { wrap.remove(); cb(v); }
cancel.addEventListener("click", function() { done(false); });
ok.addEventListener("click", function() { done(true); });
wrap.addEventListener("click", function(e) { if (e.target === wrap) { done(false); } });
row.appendChild(cancel);
row.appendChild(ok);
card.appendChild(text);
card.appendChild(row);
wrap.appendChild(card);
document.body.appendChild(wrap);
}
function copySelectedKeys() {
var boxes = selectedAccountBoxes();
var lines = [];
for (var i = 0; i < boxes.length; i++) {
var key = applyPageOrigin(boxes[i].getAttribute("data-key"));
if (key) {
lines.push(key);
}
}
if (!lines.length) {
tgAlert("请先勾选账号。");
return;
}
tgConfirm("复制所选 " + lines.length + " 个账号的密钥？", function(yes) {
if (!yes) { return; }
copyText(lines.join("\\n"), function(ok) {
tgAlert(ok ? "已复制所选账号的密钥。" : "复制失败，请长按手动复制。");
});
});
}
function randomSelect() {
var input = document.getElementById("random-count");
var n = parseInt(input && input.value ? input.value : "0", 10);
var boxes = document.querySelectorAll("#account-items input[name=\\"account_ids\\"]");
if (!boxes.length) {
return;
}
if (isNaN(n) || n <= 0) {
tgAlert("请先在「数量」里输入要随机选几个账号。");
if (input) { input.focus(); }
return;
}
if (n > boxes.length) {
n = boxes.length;
}
var idx = [];
for (var i = 0; i < boxes.length; i++) {
boxes[i].checked = false;
idx.push(i);
}
for (var i = idx.length - 1; i > 0; i--) {
var j = Math.floor(Math.random() * (i + 1));
var tmp = idx[i];
idx[i] = idx[j];
idx[j] = tmp;
}
for (var i = 0; i < n; i++) {
boxes[idx[i]].checked = true;
}
}
function toggleAll(src) {
var boxes = document.querySelectorAll("#account-items input[name=\\"account_ids\\"]");
for (var i = 0; i < boxes.length; i++) {
boxes[i].checked = src.checked;
}
}
function toggleDownloadAll(src) {
var boxes = document.querySelectorAll("#download-settings-form input[name=\\"account_ids\\"]");
for (var i = 0; i < boxes.length; i++) {
boxes[i].checked = src.checked;
}
}
document.addEventListener("DOMContentLoaded", function() {
rewriteKeyAttributes();
});
// Bulk confirm must cancel the submit itself: returning confirm() from
// an addEventListener handler is ignored, so cancelling kick/revoke
// still submitted and landed on the dashboard (and would have run the
// action). Delegated + capture phase + bound once, so it also survives
// morph swaps that replace #bulk-form without refiring DOMContentLoaded.
if (!window.__bulkConfirmBound) {
window.__bulkConfirmBound = 1;
document.addEventListener("submit", function(ev) {
var form = ev.target;
if (form) {
if (form.id !== "bulk-form") {
return;
}
var submitter = ev.submitter;
var action = "";
if (submitter && submitter.getAttribute("formaction")) {
action = submitter.getAttribute("formaction");
} else {
action = form.getAttribute("action") || "";
}
// No selection: prompt in place, never submit to the error page.
// kick_all is exempt (it acts on every visible account by design).
// This runs before any confirm/prompt below, so cancelling or an
// empty selection can never reach the server.
if (action.indexOf("/admin/kick_all") < 0 && !selectedAccountBoxes().length) {
tgAlert("请先勾选账号。");
ev.preventDefault();
ev.stopPropagation();
return;
}
var bulkMsg = "";
if (action.indexOf("/admin/revoke_selected") >= 0) { bulkMsg = REVOKE_WARNING; }
else if (action.indexOf("/admin/kick_selected") >= 0 || action.indexOf("/admin/kick_all") >= 0) { bulkMsg = KICK_WARNING; }
else if (action.indexOf("/admin/delete_selected") >= 0) { bulkMsg = "删除所选账号及其本地会话文件？"; }
if (bulkMsg) {
if (form.__tgConfirmed) { form.__tgConfirmed = false; return; }
ev.preventDefault();
ev.stopPropagation();
tgConfirm(bulkMsg, function(yes) {
if (yes) { form.__tgConfirmed = true; form.requestSubmit(submitter || undefined); }
});
return;
}
if (action.indexOf("/admin/download_keys") >= 0 || action.indexOf("/admin/download_sessions_zip") >= 0) {
// Confirm first, then fetch. Never navigate: the Mini App webview
// renders a blob/text download as a stuck plain-text page. Keys are
// shown in a modal (copy from there); the zip goes to the iOS share
// sheet (save to Files) when available, blob download elsewhere.
ev.preventDefault();
ev.stopPropagation();
var isKeys = action.indexOf("/admin/download_keys") >= 0;
var count = selectedAccountBoxes().length;
tgConfirm("下载所选 " + count + (isKeys ? " 个账号的密钥？" : " 个账号的会话？"), function(yes) {
if (!yes) { return; }
var fd = new FormData(form);
fetch(action, {method: "POST", credentials: "same-origin", body: new URLSearchParams(fd)}).then(function(r) {
if (!r.ok) { throw new Error("download failed"); }
var name = isKeys ? "keys.txt" : "sessions.zip";
var disp = r.headers.get("Content-Disposition") || "";
var m = disp.match(/filename="?([^";]+)"?/);
if (m) { name = m[1]; }
if (isKeys) {
return r.text().then(function(text) { showKeysModal(text); });
}
return r.blob().then(function(blob) {
var file = null;
try { file = new File([blob], name, {type: blob.type || "application/zip"}); } catch (e) {}
if (file && navigator.canShare && navigator.canShare({files: [file]})) {
return navigator.share({files: [file], title: name});
}
var url = URL.createObjectURL(blob);
var a = document.createElement("a");
a.href = url;
a.download = name;
document.body.appendChild(a);
a.click();
document.body.removeChild(a);
setTimeout(function() { URL.revokeObjectURL(url); }, 4000);
});
}).catch(function(err) {
if (err && err.name === "AbortError") { return; }
tgAlert("下载失败，请重试。");
});
});
return;
}
}
}, true);
}
// Universal confirm for single-account/destructive forms: inline
// onsubmit="return confirm(...)" depends on handler order vs the
// fetch interceptors (PWA/Mini App); a delegated capture handler that
// preventDefault()+stopPropagation() on cancel is unambiguous on
// every surface and survives morph swaps. Forms carry data-confirm.
if (!window.__dataConfirmBound) {
window.__dataConfirmBound = 1;
document.addEventListener("submit", function(ev) {
var form = ev.target;
if (!form || !form.getAttribute) {
return;
}
var msg = (ev.submitter && ev.submitter.getAttribute("data-confirm")) || form.getAttribute("data-confirm");
if (msg) {
if (form.__tgConfirmed) { form.__tgConfirmed = false; }
else {
ev.preventDefault();
ev.stopPropagation();
tgConfirm(msg, function(yes) {
if (yes) { form.__tgConfirmed = true; form.requestSubmit(ev.submitter || undefined); }
});
return;
}
}
// 2FA bulk form (has bulk_new): no checked account -> prompt in
// place instead of the server error page. The per-account form has
// no bulk_new input and is untouched.
if ((form.getAttribute("action") || "").indexOf("/admin/save_twofa") >= 0
&& form.querySelector('input[name="bulk_new"]')
&& !form.querySelector('input[name="twofa_ids"]:checked')) {
tgAlert("请先勾选账号。");
ev.preventDefault();
ev.stopPropagation();
}
}, true);
}
</script>"""
PLATFORM_SCRIPT = """<script>
var PLATFORM_DATA = __PLATFORM_DATA__;
var PLATFORM_DEVICE_MAP = __PLATFORM_DEVICE_MAP__;
var DEVICE_LABELS = __DEVICE_LABELS__;
var OFFICIAL_PLATFORMS = ["android", "ios", "desktop", "desktop_windows", "desktop_linux", "macos"];
function platformText(value) {
if (value === "custom") {
return "自定义 API 凭据。";
}
var item = PLATFORM_DATA[value];
if (!item) {
return "";
}
var text = "API_ID: " + item[0] + " | API_HASH: " + item[1];
if (OFFICIAL_PLATFORMS.indexOf(value) >= 0) {
text += " | 警告：官方 API ID 被许多工具共享，可能导致账号被封禁。";
} else if (value === "nagram" || value === "nicegram") {
text += " | 第三方客户端 API。";
}
return text;
}
function updateDevicePoolOptions(form, platform) {
var devSel = form.querySelector('select[name="device_pool"]');
if (!devSel) {
return;
}
var allowed = PLATFORM_DEVICE_MAP[platform] || PLATFORM_DEVICE_MAP["custom"];
var current = devSel.value;
devSel.innerHTML = "";
for (var i = 0; i < allowed.length; i++) {
var key = allowed[i];
var opt = document.createElement("option");
opt.value = key;
opt.textContent = DEVICE_LABELS[key] || key;
devSel.appendChild(opt);
}
if (allowed.indexOf(current) >= 0) {
devSel.value = current;
} else {
devSel.value = allowed[0];
}
}
function updatePlatformInfo(sel) {
var form = sel.form;
if (!form) {
return;
}
var info = form.querySelector(".platform-info");
var fields = form.querySelectorAll(".custom-api-fields input");
var custom = sel.value === "custom";
if (info) {
info.textContent = platformText(sel.value);
if (OFFICIAL_PLATFORMS.indexOf(sel.value) >= 0) {
info.style.color = "var(--warn)";
} else {
info.style.color = "";
}
}
for (var i = 0; i < fields.length; i++) {
fields[i].disabled = !custom;
fields[i].required = custom;
if (!custom) {
fields[i].value = "";
}
}
updateDevicePoolOptions(form, sel.value);
}
document.addEventListener("DOMContentLoaded", function() {
var selects = document.querySelectorAll("select.platform-select");
for (var i = 0; i < selects.length; i++) {
updatePlatformInfo(selects[i]);
}
});
</script>"""
PHONE_SCRIPT = """<script>
var detectReloaded = false;
function pollDetect() {
fetch("/admin/phone_detect_status").then(function(r) {
return r.json();
}).then(function(st) {
var box = document.getElementById("detect-box");
var bar = document.getElementById("detect-bar");
var label = document.getElementById("detect-label");
if (!box || !bar || !label) {
if (window.__phoneDetectTimer) { clearInterval(window.__phoneDetectTimer); window.__phoneDetectTimer = null; }
return;
}
if (st.running) {
box.style.display = "block";
var pct = st.total > 0 ? Math.floor(st.done * 100 / st.total) : 0;
bar.style.width = pct + "%";
label.textContent = "进度：" + st.done + " / " + st.total + "（变更：" + st.changed + "）" + (st.current ? " 当前：" + st.current : "");
} else if (st.finished) {
box.style.display = "block";
bar.style.width = "100%";
label.textContent = "已完成：" + st.done + " / " + st.total + "（变更：" + st.changed + "）";
if (!detectReloaded) {
detectReloaded = true;
setTimeout(function() { window.location.reload(); }, 900);
}
} else {
box.style.display = "none";
}
}).catch(function() {});
}
// Start immediately: Mini App/PWA morph swaps never refire
// DOMContentLoaded, so a DOMContentLoaded-only poll left the page
// stuck on "检测已开始" with no progress or completion.
pollDetect();
if (!window.__phoneDetectTimer) {
window.__phoneDetectTimer = setInterval(pollDetect, 1000);
}
</script>"""


def load_settings():
    settings = {
        "platform": "desktop",
        "api_id": "",
        "api_hash": ""
    }
    changed = False
    try:
        with file_lock:
            with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
        if isinstance(data, dict):
            settings.update(data)
    except Exception:
        pass
    settings["platform"] = str(settings.get("platform", "desktop") or "desktop").lower()
    if settings["platform"] not in PLATFORM_API:
        settings["platform"] = "desktop"
        changed = True
    settings["api_id"] = str(settings.get("api_id", "") or "")
    settings["api_hash"] = str(settings.get("api_hash", "") or "")
    if settings["platform"] != "custom":
        if settings["api_id"] or settings["api_hash"]:
            settings["api_id"] = ""
            settings["api_hash"] = ""
            changed = True
    if changed:
        save_settings(settings)
    return settings


def save_settings(settings):
    platform = str(settings.get("platform", "desktop") or "desktop").lower()
    if platform not in PLATFORM_API:
        platform = "desktop"
    api_id = str(settings.get("api_id", "") or "").strip()
    api_hash = str(settings.get("api_hash", "") or "").strip()
    if platform != "custom":
        api_id = ""
        api_hash = ""
    clean = {
        "platform": platform,
        "api_id": api_id,
        "api_hash": api_hash
    }
    with file_lock:
        tmp = SETTINGS_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(clean, f, ensure_ascii=False, indent=2)
        os.replace(tmp, SETTINGS_PATH)


def remember_credentials(platform, api_id_raw, api_hash_raw):
    platform = str(platform or "").strip().lower()
    settings = load_settings()
    settings["platform"] = platform
    if platform == "custom":
        settings["api_id"] = str(api_id_raw or "").strip()
        settings["api_hash"] = str(api_hash_raw or "").strip()
    else:
        settings["api_id"] = ""
        settings["api_hash"] = ""
    save_settings(settings)


def platform_options_html(selected):
    options = ""
    for value, label in PLATFORM_OPTIONS:
        selected_attr = " selected" if value == selected else ""
        options += f'<option value="{value}"{selected_attr}>{label}</option>'
    return options


def device_pool_options(selected, platform="custom"):
    allowed = PLATFORM_DEVICE_MAP.get(platform, PLATFORM_DEVICE_MAP["custom"])
    options = ""
    for value, label in DEVICE_POOL_OPTIONS:
        if value not in allowed:
            continue
        selected_attr = " selected" if value == selected else ""
        options += f'<option value="{value}"{selected_attr}>{label}</option>'
    return options


def pick_device(pool_key, platform="custom"):
    allowed = PLATFORM_DEVICE_MAP.get(platform, PLATFORM_DEVICE_MAP["custom"])
    key = str(pool_key or "").strip().lower()
    if key not in allowed:
        key = allowed[0]
    if key in DEVICE_POOL:
        return dict(random.choice(DEVICE_POOL[key]))
    all_profiles = []
    for profiles in DEVICE_POOL.values():
        all_profiles.extend(profiles)
    return dict(random.choice(all_profiles))


def normalize_device(raw):
    if not isinstance(raw, dict):
        return None
    device = {}
    for field in ("device_model", "system_version", "app_version", "lang_pack", "system_lang_code"):
        value = str(raw.get(field, "") or "").strip()
        if value:
            device[field] = value
    if not device:
        return None
    return device


def resolve_platform_by_api_id(api_id):
    for key, val in PLATFORM_API.items():
        if val is not None and val[0] == api_id:
            return key
    return "custom"


def parse_credentials_with_platform(platform_raw, api_id_raw, api_hash_raw):
    platform = str(platform_raw or "").strip().lower()
    if platform not in PLATFORM_API:
        platform = "desktop"
    api_id_raw = str(api_id_raw or "").strip()
    api_hash_raw = str(api_hash_raw or "").strip()
    if api_id_raw and api_hash_raw:
        try:
            api_id = int(api_id_raw)
        except Exception:
            return None, None, platform, "API_ID 无效。"
        return api_id, api_hash_raw, platform, None
    if api_id_raw or api_hash_raw:
        return None, None, platform, "API_ID 和 API_HASH 必须同时为空或同时填写。"
    if platform == "custom":
        # 配置了自定义 API 时留空默认使用机器主人的 API（数值不回填
        # 给授权用户）；没配置才要求填写。
        settings = load_settings()
        if (settings.get("platform") == "custom"
                and settings.get("api_id") and settings.get("api_hash")):
            try:
                return (int(settings["api_id"]),
                        str(settings["api_hash"]), platform, None)
            except (TypeError, ValueError):
                pass
        return None, None, platform, "自定义平台必须填写 API_ID 和 API_HASH。"
    api_id, api_hash = PLATFORM_API[platform]
    return api_id, api_hash, platform, None


def simple_page(title, body):
    return SIMPLE_TEMPLATE.replace("__TITLE__", html_escape(title)).replace("__BODY__", body)


def message_page(title, message):
    body = f'''<p>{html_escape(message)}</p><div class="actions"><a class="button" href="/admin">返回</a></div>'''
    return simple_page(title, body)


def get_status_display(status):
    if status == "ok":
        return "账号正常", "status ok"
    if status == "banned":
        return "账号已被冻结 / 封禁", "status error"
    if status == "deleted":
        return "账号已注销", "status error"
    if status == "flood":
        return "请求过于频繁，请稍后再试", "status warn"
    if status == "no_session":
        return "会话不可用", "status error"
    if status == "timeout":
        return "状态检测超时", "status warn"
    return "账号状态未知", "status warn"


async def check_account_status(account_id, client):
    now = time.time()
    cached = ACCOUNT_STATUS_CACHE.get(account_id)
    if cached and now - cached[0] < ACCOUNT_STATUS_TTL:
        return cached[1]
    status = "unknown"
    try:
        me = await client.get_me()
        if getattr(me, "deleted", False):
            status = "deleted"
        else:
            status = "ok"
    except Exception as e:
        name = type(e).__name__
        if name in BANNED_EXCEPTION_NAMES:
            status = "banned"
        elif name == "FloodWaitError":
            status = "flood"
        else:
            status = "error"
    ACCOUNT_STATUS_CACHE[account_id] = (now, status)
    return status


def is_safe_account_id(value):
    return bool(re.fullmatch(r"[A-Za-z0-9_-]+", value or ""))


def is_uuid(value):
    return bool(
        re.fullmatch(
            r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
            value or "",
            re.IGNORECASE
        )
    )


def session_path(account_id):
    return os.path.join(SESSIONS_DIR, f"{account_id}.session")


def session_base(account_id):
    return os.path.join(SESSIONS_DIR, account_id)


def meta_path(account_id):
    return os.path.join(SESSIONS_DIR, f"{account_id}.meta.json")


def remove_session_files(base):
    for path in (base + ".session", base + ".session-journal",
                 base + ".session-wal", base + ".session-shm"):
        try:
            os.remove(path)
        except Exception:
            pass


def cleanup_temporary_sessions():
    if not os.path.isdir(SESSIONS_DIR):
        return
    for name in os.listdir(SESSIONS_DIR):
        if (name.startswith("_tmp_") or name.startswith("_import_")) and (
            name.endswith(".session") or name.endswith(".session-journal")
            or name.endswith(".session-wal") or name.endswith(".session-shm")
        ):
            try:
                os.remove(os.path.join(SESSIONS_DIR, name))
            except Exception:
                pass


def load_meta(account_id):
    path = meta_path(account_id)
    if not os.path.exists(path):
        return None
    with file_lock:
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception:
            return None
    if not isinstance(data, dict):
        return None
    data.setdefault("phone", "")
    data.setdefault("api_id", DEFAULT_API_ID)
    data.setdefault("api_hash", DEFAULT_API_HASH)
    data.setdefault("api_platform", "")
    data.setdefault("password_2fa", "")
    data.setdefault("latest_code", "")
    data.setdefault("latest_code_ts", 0)
    data.setdefault("tag", "")
    if data.get("tag") == "主账号":  # legacy seed label: no tag
        data["tag"] = ""
    data.setdefault("created_at", 0)
    data.setdefault("last_login_at", 0)
    data.setdefault("device", None)
    data.setdefault("allow_session_download", True)
    data["allow_session_download"] = bool(data.get("allow_session_download", True))
    try:
        data["added_by"] = int(data.get("added_by") or 0)
    except (TypeError, ValueError):
        data["added_by"] = 0
    data["id"] = account_id
    return data


def save_meta(account_id, meta):
    meta = dict(meta)
    meta.pop("id", None)
    clean = {
        "phone": str(meta.get("phone", "")),
        "api_id": meta.get("api_id", DEFAULT_API_ID),
        "api_hash": str(meta.get("api_hash", DEFAULT_API_HASH)),
        "api_platform": str(meta.get("api_platform", "")),
        "password_2fa": str(meta.get("password_2fa", "")),
        "latest_code": str(meta.get("latest_code", "")),
        "latest_code_ts": meta.get("latest_code_ts", 0),
        "tag": str(meta.get("tag", "")),
        "created_at": meta.get("created_at", 0),
        "last_login_at": meta.get("last_login_at", 0),
        "device": normalize_device(meta.get("device")),
        "allow_session_download": bool(meta.get("allow_session_download", True)),
        "added_by": meta.get("added_by", 0)
    }
    try:
        clean["api_id"] = int(clean["api_id"] or DEFAULT_API_ID)
    except Exception:
        clean["api_id"] = DEFAULT_API_ID
    try:
        clean["latest_code_ts"] = float(clean["latest_code_ts"] or 0)
    except Exception:
        clean["latest_code_ts"] = 0
    try:
        clean["added_by"] = int(clean["added_by"] or 0)
    except Exception:
        clean["added_by"] = 0
    try:
        clean["created_at"] = float(clean["created_at"] or 0)
    except Exception:
        clean["created_at"] = 0
    try:
        clean["last_login_at"] = float(clean["last_login_at"] or 0)
    except Exception:
        clean["last_login_at"] = 0
    path = meta_path(account_id)
    with file_lock:
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(clean, f, ensure_ascii=False, indent=2)
        os.replace(tmp, path)


def update_meta(account_id, **fields):
    meta = load_meta(account_id)
    if meta is None:
        return None
    old_phone = stored_phone_digits(str(meta.get("phone", "") or ""))
    meta.update(fields)
    save_meta(account_id, meta)
    new_phone = stored_phone_digits(str(meta.get("phone", "") or ""))
    if old_phone and new_phone and old_phone != new_phone:
        # Keep both surfaces' drag-sort positions across a
        # phone-number change.
        with file_lock:
            orders = _load_account_orders()
            changed = False
            for surface in _ORDER_SURFACES:
                order = orders.get(surface)
                if order and old_phone in order:
                    orders[surface] = [
                        new_phone if ph == old_phone else ph
                        for ph in order]
                    changed = True
            if changed:
                _write_account_orders(orders)
    return meta


def migrate_legacy_sessions():
    if not os.path.isdir(SESSIONS_DIR):
        return
    for name in os.listdir(SESSIONS_DIR):
        if not name.endswith(".session"):
            continue
        account_id = name[:-8]
        if account_id.startswith("_tmp_") or account_id.startswith("_import_"):
            continue
        if not is_safe_account_id(account_id):
            continue
        if is_uuid(account_id):
            continue
        new_id = str(uuid.uuid4())
        try:
            shutil.move(session_path(account_id), session_path(new_id))
        except Exception:
            continue
        old_meta = meta_path(account_id)
        if os.path.exists(old_meta):
            try:
                shutil.move(old_meta, meta_path(new_id))
            except Exception:
                pass
        else:
            save_meta(new_id, {
                "phone": account_id,
                "api_id": DEFAULT_API_ID,
                "api_hash": DEFAULT_API_HASH,
                "api_platform": "",
                "password_2fa": "",
                "latest_code": "",
                "latest_code_ts": 0,
                "tag": "",
                "created_at": 0,
                "last_login_at": 0,
                "device": None,
                "allow_session_download": True
            })
        remove_session_files(session_base(account_id))


def list_accounts():
    records = []
    if not os.path.isdir(SESSIONS_DIR):
        return []
    for name in sorted(os.listdir(SESSIONS_DIR)):
        if not name.endswith(".session"):
            continue
        account_id = name[:-8]
        if account_id.startswith("_tmp_") or account_id.startswith("_import_"):
            continue
        if not is_safe_account_id(account_id):
            continue
        meta = load_meta(account_id)
        if meta is None:
            meta = {
                "phone": "",
                "api_id": DEFAULT_API_ID,
                "api_hash": DEFAULT_API_HASH,
                "api_platform": "",
                "password_2fa": "",
                "latest_code": "",
                "latest_code_ts": 0,
                "tag": "",
                "created_at": 0,
                "last_login_at": 0,
                "device": None,
                "allow_session_download": True
            }
            save_meta(account_id, meta)
            meta["id"] = account_id
        sort_ts = 0
        try:
            sort_ts = float(meta.get("created_at", 0) or 0)
        except Exception:
            sort_ts = 0
        if sort_ts <= 0:
            try:
                sort_ts = os.path.getmtime(session_path(account_id))
            except Exception:
                sort_ts = 0
        records.append((sort_ts, meta))
    records.sort(key=lambda item: item[0], reverse=True)
    metas = [item[1] for item in records]
    if metas and _load_account_order() is None:
        # First use after drag-sort shipped: freeze the current order
        # so accounts added later (not in the file) sort last.
        with file_lock:
            if _load_account_order() is None:
                _save_account_order(
                    [stored_phone_digits(str(m.get("phone", "") or ""))
                     for m in metas])
    return _sort_by_account_order(metas, lambda m: m.get("phone", ""))


def _account_ids_by_phone(phone):
    """All panel account_ids whose meta phone matches, newest first.

    Duplicate metas for one phone happen after delete/re-add races and
    orphan-session recovery (old dead session file + fresh login). The
    old code returned os.listdir()'s first match — arbitrary order — so
    the guardian could adopt the dead duplicate and the panel showed
    会话未授权 while the fresh login was fine. Newest = max(created_at,
    last_login_at, session mtime)."""
    phone = stored_phone_digits(phone)
    if not phone or not os.path.isdir(SESSIONS_DIR):
        return []
    out = []
    for name in os.listdir(SESSIONS_DIR):
        if not name.endswith(".session"):
            continue
        account_id = name[:-8]
        if account_id.startswith("_tmp_") or account_id.startswith("_import_"):
            continue
        if not is_safe_account_id(account_id):
            continue
        meta = load_meta(account_id)
        if not meta or stored_phone_digits(meta.get("phone", "")) != phone:
            continue
        ts = 0.0
        for key in ("created_at", "last_login_at"):
            try:
                ts = max(ts, float(meta.get(key, 0) or 0))
            except Exception:
                pass
        try:
            ts = max(ts, os.path.getmtime(session_path(account_id)))
        except Exception:
            pass
        out.append((ts, account_id))
    out.sort(reverse=True)
    return [account_id for _ts, account_id in out]


def find_account_id_by_phone(phone):
    ids = _account_ids_by_phone(phone)
    return ids[0] if ids else None


def delete_account(account_id):
    ACCOUNT_STATUS_CACHE.pop(account_id, None)
    with file_lock:
        for path in (
            session_path(account_id),
            session_path(account_id) + "-journal",
            session_path(account_id) + "-wal",
            session_path(account_id) + "-shm",
            meta_path(account_id)
        ):
            try:
                os.remove(path)
            except Exception:
                pass


def get_client_lock(account_id):
    if account_id not in client_locks:
        client_locks[account_id] = asyncio.Lock()
    return client_locks[account_id]


def create_client(base, api_id, api_hash, device=None):
    profile = normalize_device(device) or dict(DEFAULT_DEVICE)
    client = TelegramClient(
        base,
        api_id,
        api_hash,
        device_model=profile.get("device_model", "Desktop"),
        system_version=profile.get("system_version", "Windows 10"),
        app_version=profile.get("app_version", "5.10.1 x64"),
        lang_code="en",
        system_lang_code=profile.get("system_lang_code", "en-US"),
        proxy=tg_proxy.telethon_proxy()
    )
    try:
        client._init_request.lang_pack = profile.get("lang_pack", "tdesktop")
    except Exception:
        pass
    return client


def get_credentials(meta):
    api_id = DEFAULT_API_ID
    api_hash = DEFAULT_API_HASH
    if meta:
        try:
            api_id = int(meta.get("api_id") or DEFAULT_API_ID)
        except Exception:
            api_id = DEFAULT_API_ID
        api_hash = str(meta.get("api_hash") or DEFAULT_API_HASH)
    return api_id, api_hash


async def ensure_client(account_id):
    async with get_client_lock(account_id):
        return await _ensure_client_locked(account_id)


async def _ensure_client_locked(account_id):
    """ensure_client body; caller must hold get_client_lock.

    Split out because guardian_preclean_panel_account already
    holds that lock while cleaning old sessions: calling the
    public ensure_client there re-acquired the same
    non-reentrant asyncio.Lock and deadlocked the whole
    onboard flow (Mini App stuck on 验证码发送中, no logs,
    2026-12-29). Never call ensure_client under the lock."""
    if account_id in clients:
        client = clients[account_id]
        try:
            if client.is_connected() and await client.is_user_authorized():
                return client
        except Exception:
            pass
        clients.pop(account_id, None)
        try:
            await client.disconnect()
        except Exception:
            pass
    if not os.path.exists(session_path(account_id)):
        print("ensure_client {0}: no session file".format(
            str(account_id)[:8]))
        return None
    meta = load_meta(account_id)
    api_id, api_hash = get_credentials(meta)
    client = create_client(session_base(account_id), api_id, api_hash, (meta or {}).get("device"))
    try:
        await client.connect()
        if not await client.is_user_authorized():
            # Silent None here hid why adoption kept failing
            # (2026-12-29): always log the reason.
            print("ensure_client {0}: session not authorized".format(
                str(account_id)[:8]))
            await client.disconnect()
            return None
        clients[account_id] = client
        update_meta(account_id, last_login_at=time.time())

        @client.on(events.NewMessage)
        async def handler(event):
            try:
                if event.chat_id in (777000, 42777, 424000, 42400, 33300, 22222):
                    text = event.message.message or ""
                    match = re.search(r"\b(\d{5,6})\b", text)
                    if match:
                        update_meta(
                            account_id,
                            latest_code=match.group(1),
                            latest_code_ts=time.time()
                        )
                        try:
                            _ph = stored_phone_digits(str((meta or {}).get("phone", "") or ""))
                            if _ph and _ph not in guardian.ACCOUNTS:
                                # Guarded accounts get their push from
                                # the guardian itself; this covers the
                                # panel-only accounts. Never the code
                                # digits, only that a code arrived.
                                _label = display_phone(meta)
                                _added_by = _account_added_by(meta)
                                threading.Thread(
                                    target=push.send_push,
                                    kwargs={"title": "TG JMA",
                                            "body": "{0}：收到新的登录验证码，请打开面板查看".format(_label),
                                            "tag": "panel-code", "url": "/admin",
                                            "_filter": (lambda sub, ab=_added_by:
                                                        _push_sub_visible(sub, ab))},
                                    daemon=True,
                                ).start()
                        except Exception:
                            pass
            except Exception:
                pass

        main_loop.create_task(client.run_until_disconnected())

        async def monitor_disconnect():
            try:
                await client.disconnected
            except Exception:
                pass
            clients.pop(account_id, None)

        main_loop.create_task(monitor_disconnect())
        return client
    except Exception as exc:
        print("ensure_client {0}: {1}: {2}".format(
            str(account_id)[:8], type(exc).__name__, exc))
        try:
            await client.disconnect()
        except Exception:
            pass
        return None


async def detect_job(account_ids):
    for account_id in account_ids:
        meta = load_meta(account_id)
        if meta is None:
            with PHONE_DETECT_LOCK:
                PHONE_DETECT_JOB["done"] += 1
            continue
        with PHONE_DETECT_LOCK:
            PHONE_DETECT_JOB["current"] = display_phone(meta)
        client = await ensure_client(account_id)
        if client is not None:
            try:
                me = await client.get_me()
                actual = stored_phone_digits(getattr(me, "phone", "") or "")
                stored = stored_phone_digits(meta.get("phone", ""))
                if actual and actual != stored:
                    update_meta(account_id, phone=actual)
                    with PHONE_DETECT_LOCK:
                        PHONE_DETECT_JOB["changed"] += 1
            except Exception:
                pass
        with PHONE_DETECT_LOCK:
            PHONE_DETECT_JOB["done"] += 1
    with PHONE_DETECT_LOCK:
        PHONE_DETECT_JOB["running"] = False
        PHONE_DETECT_JOB["announce"] = True
        PHONE_DETECT_JOB["current"] = ""


KEEPALIVE_PATH = os.path.join(SESSIONS_DIR, "keepalive.json")
KEEPALIVE_DUE_SECONDS = 25 * 24 * 3600
KEEPALIVE_FIRST_DELAY = 600
KEEPALIVE_CYCLE_SECONDS = 24 * 3600


def load_keepalive_state():
    try:
        with file_lock:
            with open(KEEPALIVE_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
    except Exception:
        return {}
    if not isinstance(data, dict):
        return {}
    state = {}
    for key, value in data.items():
        try:
            state[str(key)] = float(value or 0)
        except Exception:
            state[str(key)] = 0
    return state


def save_keepalive_state(state):
    with file_lock:
        tmp = KEEPALIVE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(tmp, KEEPALIVE_PATH)


async def keepalive_one(account_id):
    lock = get_client_lock(account_id)
    async with lock:
        existing = clients.get(account_id)
        if existing is not None:
            try:
                if existing.is_connected() and await existing.is_user_authorized():
                    await existing.get_me()
                    return True
            except Exception:
                pass
            return False
        if not os.path.exists(session_path(account_id)):
            return False
        meta = load_meta(account_id)
        api_id, api_hash = get_credentials(meta)
        client = create_client(session_base(account_id), api_id, api_hash, (meta or {}).get("device"))
        try:
            await client.connect()
            if not await client.is_user_authorized():
                return False
            await client.get_me()
            return True
        finally:
            try:
                await client.disconnect()
            except Exception:
                pass


def keepalive_cycle():
    state = load_keepalive_state()
    now = time.time()
    for meta in list_accounts():
        account_id = str(meta.get("id", ""))
        if not is_safe_account_id(account_id):
            continue
        last = state.get(account_id, 0)
        if now - last < KEEPALIVE_DUE_SECONDS:
            continue
        try:
            future = asyncio.run_coroutine_threadsafe(keepalive_one(account_id), main_loop)
            ok = future.result(timeout=120)
        except Exception as e:
            print("Keepalive failed for {0}: {1}".format(account_id, e))
            continue
        if ok:
            state[account_id] = time.time()
            try:
                save_keepalive_state(state)
            except Exception as e:
                print("Keepalive state save failed: {0}".format(e))
            print("Keepalive ok for {0}".format(account_id))
        else:
            print("Keepalive skipped (not authorized) for {0}".format(account_id))


def keepalive_worker():
    time.sleep(KEEPALIVE_FIRST_DELAY)
    while True:
        try:
            keepalive_cycle()
        except Exception as e:
            print("Keepalive cycle failed: {0}".format(e))
        time.sleep(KEEPALIVE_CYCLE_SECONDS)


def parse_multipart(body, content_type):
    fields = {}
    files = {}
    if not body or not content_type or "boundary=" not in content_type:
        return fields, files
    boundary = content_type.split("boundary=")[-1].strip().strip('"')
    if not boundary:
        return fields, files
    delimiter = b"--" + boundary.encode("utf-8")
    parts = body.split(delimiter)
    for part in parts:
        if not part:
            continue
        part = part.lstrip(b"\r\n")
        if part.startswith(b"--"):
            continue
        if part.endswith(b"\r\n"):
            part = part[:-2]
        if b"\r\n\r\n" not in part:
            continue
        header_blob, content = part.split(b"\r\n\r\n", 1)
        headers = {}
        for line in header_blob.split(b"\r\n"):
            if b":" in line:
                k, v = line.split(b":", 1)
                headers[k.strip().lower().decode("latin-1", "ignore")] = v.strip().decode("latin-1", "ignore")
        disp = headers.get("content-disposition", "")
        if 'name="' not in disp:
            continue
        try:
            name = disp.split('name="')[1].split('"')[0]
        except Exception:
            continue
        if 'filename="' in disp:
            try:
                filename = disp.split('filename="')[1].split('"')[0]
            except Exception:
                filename = ""
            files[name] = {
                "filename": filename,
                "content": content
            }
        else:
            fields[name] = content.decode("utf-8", "ignore")
    return fields, files


def get_first(container, key, default=""):
    value = container.get(key, default)
    if isinstance(value, list):
        return value[0] if value else default
    if value is None:
        return default
    return value


def normalize_phone_input(phone):
    return str(phone or "").strip().replace(" ", "").replace("-", "")


def stored_phone_digits(phone):
    raw = str(phone or "").strip()
    if raw.startswith("+"):
        raw = raw[1:]
    raw = raw.replace(" ", "").replace("-", "")
    return "".join(ch for ch in raw if ch.isdigit())


def phone_calling_code(phone):
    raw = stored_phone_digits(phone)
    if not raw:
        return ""
    for code in CALLING_CODES:
        if raw.startswith(code) and len(raw) > len(code):
            return code
    return raw[:1] if raw else ""


def calling_code_counts(accounts):
    counts = {}
    for meta in accounts:
        code = phone_calling_code(meta.get("phone", ""))
        if code:
            counts[code] = counts.get(code, 0) + 1
    return counts


def format_phone_dashed(phone):
    raw = stored_phone_digits(phone)
    if not raw:
        return ""
    for code in CALLING_CODES:
        if raw.startswith(code) and len(raw) > len(code):
            return "+" + code + "-" + raw[len(code):]
    return "+" + raw


def display_phone(meta):
    phone = format_phone_dashed((meta or {}).get("phone", ""))
    if phone:
        return phone
    return str((meta or {}).get("phone", "") or (meta or {}).get("id", ""))


def mask_display_phone(meta):
    """Desensitized display phone: country code + first 3 + **** +
    last 4 of the subscriber number (+86-177****1195). Short numbers
    keep only their last 4 visible."""
    digits = stored_phone_digits((meta or {}).get("phone", ""))
    if not digits:
        return display_phone(meta)
    for code in CALLING_CODES:
        if digits.startswith(code) and len(digits) > len(code):
            sub = digits[len(code):]
            if len(sub) > 7:
                return "+" + code + "-" + sub[:3] + "****" + sub[-4:]
            if len(sub) > 4:
                return "+" + code + "-****" + sub[-4:]
            return "+" + code + "-****"
    if len(digits) > 7:
        return "+" + digits[:3] + "****" + digits[-4:]
    return "+****" + digits[-4:]


def phone_folder_name(meta):
    digits = stored_phone_digits((meta or {}).get("phone", ""))
    if digits:
        return "+" + digits
    return str((meta or {}).get("id", "account"))


# All user-visible times render in Asia/Taipei (Amendment 6): the
# server runs UTC, so time.localtime() showed UTC times (e.g. 上次检查
# 12-07 14:48 while the user's phone said 22:50). Storage stays UTC
# ISO strings; only DISPLAY converts, here, in one place.
DISPLAY_TZ = os.environ.get("DISPLAY_TZ", "Asia/Taipei")
_DISPLAY_TZINFO = ZoneInfo(DISPLAY_TZ)


def fmt_time_taipei(value, fmt="%m-%d %H:%M"):
    """ISO UTC string or epoch seconds -> display time in Asia/Taipei.

    Accepts an ISO timestamp (a naive value is treated as UTC) or epoch
    seconds (int/float). Returns "" for an empty value and the raw
    string when it cannot be parsed. No hand-rolled +8: the conversion
    goes through zoneinfo.
    """
    dt = None
    if isinstance(value, (int, float)):
        try:
            dt = datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return ""
    else:
        s = str(value or "").strip()
        if not s:
            return ""
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return s
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(_DISPLAY_TZINFO).strftime(fmt)


def fmt_ts(ts):
    try:
        value = float(ts or 0)
    except Exception:
        value = 0
    if value <= 0:
        value = time.time()
    return fmt_time_taipei(value, "%Y-%m-%d %H:%M:%S")


def build_account_json(meta, account_id):
    profile = normalize_device((meta or {}).get("device")) or dict(DEFAULT_DEVICE)
    api_id, api_hash = get_credentials(meta)
    digits = stored_phone_digits((meta or {}).get("phone", ""))
    phone_plus = "+" + digits if digits else ""
    twofa = str((meta or {}).get("password_2fa", "") or "")
    return {
        "phone": phone_plus,
        "twofa": twofa,
        "password": twofa,
        "app_id": api_id,
        "app_hash": api_hash,
        "api_id": api_id,
        "api_hash": api_hash,
        "device_model": profile.get("device_model", "Desktop"),
        "app_version": profile.get("app_version", "5.10.1 x64"),
        "system_lang_code": profile.get("system_lang_code", "en-US"),
        "system_version": profile.get("system_version", "Windows 10"),
        "sdk": profile.get("system_version", "Windows 10"),
        "lang_pack": profile.get("lang_pack", "tdesktop"),
        "session_file": phone_plus,
        "id": account_id,
        "uuid": account_id,
        "created_at": fmt_ts((meta or {}).get("created_at", 0)),
        "last_login_at": fmt_ts((meta or {}).get("last_login_at", 0))
    }


def account_zip_bytes(meta, account_id):
    path = session_path(account_id)
    with open(path, "rb") as f:
        session_data = f.read()
    folder = phone_folder_name(meta)
    json_data = json.dumps(build_account_json(meta, account_id), ensure_ascii=False, indent=2).encode("utf-8")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(folder + ".session", session_data)
        zf.writestr(folder + ".json", json_data)
    return buf.getvalue(), folder + ".zip"


def build_sessions_zip(account_ids):
    buf = io.BytesIO()
    used_names = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for account_id in account_ids:
            meta = load_meta(account_id)
            path = session_path(account_id)
            if meta is None or not os.path.isfile(path):
                continue
            folder = phone_folder_name(meta)
            final_folder = folder
            n = 1
            while final_folder in used_names:
                n += 1
                final_folder = folder + "-{0}".format(n)
            used_names.add(final_folder)
            with open(path, "rb") as f:
                session_data = f.read()
            json_data = json.dumps(build_account_json(meta, account_id), ensure_ascii=False, indent=2).encode("utf-8")
            zf.writestr(final_folder + "/" + folder + ".session", session_data)
            zf.writestr(final_folder + "/" + folder + ".json", json_data)
    return buf.getvalue()


def parse_import_json(raw):
    try:
        data = json.loads(raw.decode("utf-8", "ignore"))
    except Exception:
        return None
    if not isinstance(data, dict):
        return None
    digits = stored_phone_digits(data.get("phone", ""))
    if not digits:
        return None
    try:
        api_id = int(data.get("api_id") or data.get("app_id") or 0)
    except Exception:
        api_id = 0
    api_hash = str(data.get("api_hash") or data.get("app_hash") or "").strip()
    if not api_id or not api_hash:
        return None
    twofa = str(data.get("twofa") or data.get("password") or "")
    device = normalize_device({
        "device_model": data.get("device_model") or data.get("device"),
        "system_version": data.get("system_version") or data.get("sdk"),
        "app_version": data.get("app_version"),
        "lang_pack": data.get("lang_pack"),
        "system_lang_code": data.get("system_lang_code") or data.get("lang_code"),
    })
    if not device:
        return None
    return {
        "phone": digits,
        "password_2fa": twofa,
        "api_id": api_id,
        "api_hash": api_hash,
        "device": device
    }


def build_import_entries(upload_name, file_content):
    if not (upload_name.lower().endswith(".zip") or file_content.startswith(b"PK")):
        return None, "请上传包含以手机号命名的文件夹（内含 .session 和 .json 文件）的 ZIP 压缩包。"
    try:
        buf = io.BytesIO(file_content)
        with zipfile.ZipFile(buf, "r") as zf:
            infos = zf.infolist()
            groups = {}
            for info in infos:
                if info.is_dir():
                    continue
                full = info.filename.replace("\\", "/")
                base = os.path.basename(full)
                if not base or base.startswith(".") or base.startswith("__"):
                    continue
                lower = base.lower()
                if not (lower.endswith(".session") or lower.endswith(".json")):
                    continue
                directory = full[: -len(base)].strip("/")
                group = groups.setdefault(directory, {"session": None, "json": None, "session_name": "", "json_name": ""})
                if lower.endswith(".session"):
                    group["session"] = zf.read(info)
                    group["session_name"] = base
                else:
                    group["json"] = zf.read(info)
                    group["json_name"] = base
    except Exception as e:
        return None, "无效的 ZIP 文件：{0}".format(str(e))
    entries = []
    for directory in sorted(groups.keys()):
        group = groups[directory]
        label = directory or group["session_name"] or group["json_name"]
        if group["session"] is None:
            entries.append({"name": label, "content": None, "parsed": None, "error": "缺少 .session 文件"})
            continue
        if group["json"] is None:
            entries.append({"name": label, "content": group["session"], "parsed": None, "error": "缺少 .json 文件"})
            continue
        parsed = parse_import_json(group["json"])
        if parsed is None:
            entries.append({"name": label, "content": group["session"], "parsed": None, "error": ".json 内容无效（缺少手机号、api_id、api_hash 或设备信息）"})
            continue
        if not group["session"].startswith(b"SQLite format 3"):
            entries.append({"name": label, "content": group["session"], "parsed": None, "error": "不是 Telethon 会话文件"})
            continue
        entries.append({"name": label, "content": group["session"], "parsed": parsed, "error": None})
    if not entries:
        return None, "压缩包中未找到 .session 与 .json 配对文件。"
    return entries, None


async def import_authorized_session(file_content, phone_input, pwd_input, tag_input, api_id, api_hash, platform, device, added_by=0):
    tmp_base = os.path.join(SESSIONS_DIR, "_import_{0}".format(uuid.uuid4().hex))
    try:
        with open(tmp_base + ".session", "wb") as f:
            f.write(file_content)
    except Exception as e:
        return {"ok": False, "error": "写入文件失败：{0}".format(str(e))}
    client = create_client(tmp_base, api_id, api_hash, device)
    try:
        await client.connect()
        if not await client.is_user_authorized():
            raise Exception("会话无效或未授权")
        client.session.save()
        me = await client.get_me()
        real_phone = getattr(me, "phone", "") or phone_input
        await client.disconnect()
    except Exception as e:
        try:
            await client.disconnect()
        except Exception:
            pass
        remove_session_files(tmp_base)
        return {"ok": False, "error": "导入失败：{0}".format(str(e))}
    clean_phone = stored_phone_digits(real_phone)
    existing_id = find_account_id_by_phone(clean_phone)
    account_id = existing_id or str(uuid.uuid4())
    if not is_safe_account_id(account_id):
        account_id = str(uuid.uuid4())
    old_meta = load_meta(account_id)
    if old_meta is not None and not _meta_visible_to(added_by, old_meta):
        # Re-importing over an account outside the importer's scope
        # would hijack it; refuse without naming the owner.
        remove_session_files(tmp_base)
        return {"ok": False, "error": "该账号已存在，无法导入。"}
    created_at = 0
    if old_meta:
        try:
            created_at = float(old_meta.get("created_at", 0) or 0)
        except Exception:
            created_at = 0
    if not created_at:
        try:
            if os.path.exists(session_path(account_id)):
                created_at = os.path.getmtime(session_path(account_id))
        except Exception:
            created_at = 0
    if not created_at:
        created_at = time.time()
    old_client = clients.pop(account_id, None)
    if old_client:
        try:
            await old_client.disconnect()
        except Exception:
            pass
    delete_account(account_id)
    try:
        shutil.move(tmp_base + ".session", session_path(account_id))
    except Exception as e:
        remove_session_files(tmp_base)
        return {"ok": False, "error": "移动会话文件失败：{0}".format(str(e))}
    remove_session_files(tmp_base)
    save_meta(account_id, {
        "phone": clean_phone,
        "api_id": api_id,
        "api_hash": api_hash,
        "api_platform": platform,
        "password_2fa": pwd_input or str((old_meta or {}).get("password_2fa", "") or ""),
        "latest_code": "",
        "latest_code_ts": 0,
        "tag": tag_input,
        "created_at": created_at,
        "last_login_at": time.time(),
        "device": device,
        "allow_session_download": True,
        "added_by": _account_added_by(old_meta) if old_meta else added_by
    })
    return {"ok": True, "phone": clean_phone, "id": account_id}


def card_key_line(phone, base_url, account_id):
    digits = stored_phone_digits(phone)
    if digits:
        return "+{0}--{1}/getcode/{2}".format(digits, base_url, account_id)
    return "{0}/getcode/{1}".format(base_url, account_id)


def sanitize_base_url(raw):
    raw = str(raw or "").strip().rstrip("/")
    parsed = urlparse(raw)
    if parsed.scheme not in ("http", "https"):
        return ""
    if not parsed.netloc:
        return ""
    return parsed.scheme + "://" + parsed.netloc


def header_first(value):
    return str(value or "").split(",")[0].strip()


def is_local_host(host):
    name = str(host or "").split(":")[0].strip().lower().strip("[]")
    return name in ("localhost", "127.0.0.1", "0.0.0.0", "::1", "")


def posted_account_ids(data):
    account_ids = data.get("account_ids", [])
    if not isinstance(account_ids, list):
        account_ids = [account_ids]
    result = []
    seen = set()
    for account_id in account_ids:
        account_id = str(account_id).strip()
        if account_id in seen:
            continue
        if is_safe_account_id(account_id) and os.path.exists(session_path(account_id)):
            result.append(account_id)
            seen.add(account_id)
    return result


PUSH_SCRIPT = """<script>
async function pushVapidKey() {
  try {
    const r = await fetch("/api/push/vapid-key");
    if (!r.ok) return null;
    const j = await r.json();
    return j.public_key || null;
  } catch (e) { return null; }
}
function urlB64ToU8(s) {
  s = s.replace(/-/g, "+").replace(/_/g, "/");
  while (s.length % 4) s += "=";
  const b = atob(s);
  const a = new Uint8Array(b.length);
  for (let i = 0; i < b.length; i++) a[i] = b.charCodeAt(i);
  return a;
}
function pushButtons(sub) {
  const en = document.getElementById("push-enable-btn");
  const dis = document.getElementById("push-disable-btn");
  if (en) en.style.display = sub ? "none" : "";
  if (dis) dis.style.display = sub ? "" : "none";
  const sw = document.getElementById("push-switch");
  if (sw) sw.checked = !!sub;
  try { localStorage.setItem("tgPushOn", sub ? "1" : "0"); document.cookie = "tgPushOn=" + (sub ? "1" : "0") + ";path=/;max-age=31536000"; } catch (e) {}
  document.documentElement.classList.toggle("push-on", !!sub);
}
async function togglePushSwitch(el) {
  if (el.checked) { await enablePush(el); } else { await disablePush(el); }
  await pushState();
}
async function pushState() {
  const el = document.getElementById("push-status");
  const sw = document.getElementById("push-switch");
  function setStatus(t) { if (el) el.textContent = t; }
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
    setStatus("当前浏览器不支持推送通知。");
    pushButtons(false);
    if (sw) sw.disabled = true;
    return;
  }
  const isIOS = /iPhone|iPad|iPod/.test(navigator.userAgent);
  const standalone = window.navigator.standalone === true ||
    window.matchMedia("(display-mode: standalone)").matches;
  if (isIOS && !standalone) {
    setStatus("iPhone 上请先把面板添加到主屏幕，再从主屏幕打开后开启推送。");
    pushButtons(false);
    if (sw) sw.disabled = true;
    return;
  }
  if (Notification.permission === "denied") {
    setStatus("已被拒绝，请在浏览器设置里重新允许。");
    pushButtons(false);
    return;
  }
  try {
    const reg = await navigator.serviceWorker.getRegistration();
    const sub = reg ? await reg.pushManager.getSubscription() : null;
    setStatus(sub ? "已开启" : "未开启");
    pushButtons(!!sub);
  } catch (e) {
    setStatus("未开启");
    pushButtons(false);
  }
}
async function enablePush(btn) {
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
    tgAlert("当前浏览器不支持推送通知。");
    return;
  }
  const key = await pushVapidKey();
  if (!key) { tgAlert("获取推送密钥失败，请重试。"); return; }
  const perm = await Notification.requestPermission();
  if (perm !== "granted") {
    await pushState();
    tgAlert("需要允许通知才能开启推送。");
    return;
  }
  if (btn) btn.disabled = true;
  try {
    const reg = await navigator.serviceWorker.register("/sw.js");
    const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: urlB64ToU8(key) });
    const r = await fetch("/api/push/subscribe", { method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({ subscription: sub.toJSON() }) });
    const j = await r.json();
    if (!j.ok) throw new Error("subscribe failed");
    await pushState();
  } catch (e) { tgAlert("开启推送失败，请重试。"); }
  if (btn) btn.disabled = false;
}
async function disablePush(btn) {
  try {
    const reg = await navigator.serviceWorker.getRegistration();
    const sub = reg ? await reg.pushManager.getSubscription() : null;
    if (sub) {
      await fetch("/api/push/unsubscribe", { method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({ endpoint: sub.endpoint }) });
      await sub.unsubscribe();
    }
    await pushState();
  } catch (e) { tgAlert("关闭推送失败，请重试。"); }
}
if ("serviceWorker" in navigator) { navigator.serviceWorker.register("/sw.js").catch(function () {}); }
document.addEventListener("DOMContentLoaded", pushState);
</script>"""


GUARD_SCROLL_SCRIPT = """<script>
(function(){function save(e){var f=e&&e.target;if(f&&f.action&&f.action.indexOf("/admin/guard/decision")>=0)return;try{sessionStorage.setItem("guardScrollY",String(window.scrollY));}catch(e){}}
function restore(e){try{if(location.search.indexOf("account=")>=0)return;var y=sessionStorage.getItem("guardScrollY");if(y===null)return;sessionStorage.removeItem("guardScrollY");if(e&&e.persisted)return;window.scrollTo(0,parseInt(y,10)||0);}catch(err){}}
window.addEventListener("submit",save);
window.addEventListener("click",function(e){var a=e.target&&e.target.closest?e.target.closest("a"):null;if(a&&a.href&&a.href.indexOf("/admin/guard?account=")>=0){try{sessionStorage.setItem("guardScrollY",String(window.scrollY));}catch(err){}}});
window.addEventListener("pageshow",restore);})();
</script>"""


GUARD_DECISION_SCRIPT = """<script>
document.addEventListener("submit",function(e){var f=e.target;if(!f||!f.action||f.action.indexOf("/admin/guard/decision")<0)return;e.preventDefault();var btns=f.querySelectorAll("button");var b=e.submitter||f.querySelector("button[type=submit]");var t=b?b.textContent:"";for(var i=0;i<btns.length;i++){btns[i].disabled=true;}if(b)b.textContent="处理中…";fetch(f.action,{method:"POST",body:new FormData(f),credentials:"same-origin"}).catch(function(){});setTimeout(function(){for(var i=0;i<btns.length;i++){btns[i].disabled=false;}if(b&&b.textContent==="处理中…")b.textContent=t;},5000);});
</script>"""


NAV_BACK_SCRIPT = """<script>
(function(){
try{if(sessionStorage.getItem("tgMini")==="1")return;}catch(e){}
// 历史整形:只记本页后面有几条历史(d),不记路径。
// 一级=仪表盘(d0),二级=侧边栏各页(d1),三级=从二级点进去的详情页(d2)。
// 前进时按层级 push/replace/回退再替换,保证返回时上一条就是上一级,无需再跳转。
// 旧的上一级重定向守卫、边缘侧滑拦截都已拿掉(见 Claude 2026-12-09 回复)。
var DETAIL={"/admin/guard":"account"};      // 二级页:打开详情页用的 query 参数名
var NEXT="tgNext",PEND="tgPend";
var STRICT=true; // true:详情页点侧边栏先退回再替换(返回正确,短暂空白); false:就地替换(无空白,但返回会回到列表)
var BG=(window.matchMedia&&matchMedia("(prefers-color-scheme: dark)").matches)?"#0b0d12":"#f5f7fb"; // 页面底色跟随深浅色,防暗色闪白
function put(k,v){try{sessionStorage.setItem(k,JSON.stringify(v));}catch(e){}}
function take(k){try{var v=sessionStorage.getItem(k);sessionStorage.removeItem(k);return v?JSON.parse(v):null;}catch(e){return null;}}
function mine(u){var p=u.pathname;return u.origin===location.origin&&(p==="/admin"||p.indexOf("/admin/")===0)&&p.indexOf("/admin/log")!==0;}
function lv(u){var p=u.pathname.replace(/[/]+$/,"");
if(p==="/admin")return 1;
if(p.split("/").length>3||(DETAIL[p]&&u.searchParams.has(DETAIL[p])))return 3;
return 2;}
// d = 本条后面有几条历史(存在 history.state,前进/后退/刷新都保留)
var c=lv(new URL(location.href)),n=take(NEXT);
var d=history.state&&typeof history.state.d==="number"?history.state.d:(n&&Date.now()-n.t<10000?n.d:c);
history.replaceState({d:d},"");
function go(u){
if(!mine(u)){location.replace(u.href);return;}
var t=lv(u);
if(t===1){location.replace(u.href);return;}
if(t>c){put(NEXT,{d:d+1,t:Date.now()});location.assign(u.href);return;}
var slot=Math.min(t-1,d);
if(!STRICT&&t>1)slot=d;
var k=d-slot;
if(!k){put(NEXT,{d:slot,t:Date.now()});location.replace(u.href);return;}
put(PEND,{u:u.href,slot:slot,t:Date.now()});history.go(-k);}
function pend(fresh){
var p=null;try{p=JSON.parse(sessionStorage.getItem(PEND));}catch(e){}
if(!p)return;
if(Date.now()-p.t>30000){try{sessionStorage.removeItem(PEND);}catch(e){}return;}
if(d!==p.slot)return;                                                           // 还在要离开的那页
try{sessionStorage.removeItem(PEND);}catch(e){}
if(p.u===location.href){if(!fresh)location.reload();return;}                   // 落到的就是目标本身:直接显示,不藏不换
var st=document.createElement("style"); // 中转页不画出来,只留底色
st.textContent="html{background:"+BG+"}body{display:none}";
(document.head||document.documentElement).appendChild(st);
put(NEXT,{d:p.slot,t:Date.now()});location.replace(p.u);}
pend(true); // 新加载:在 <head> 里同步跑,画出来之前就跳走
window.addEventListener("pageshow",function(e){if(e.persisted)pend(false);}); // 从缓存恢复时才靠它
// 挂在 window(不是 document):在页面上其他 click/submit 处理之后跑
window.addEventListener("click",function(e){
if(e.defaultPrevented||e.button||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
var a=e.target.closest&&e.target.closest("a[href]");
if(!a||a.hasAttribute("download")||(a.target&&a.target!=="_self")||a.getAttribute("href").charAt(0)==="#")return;
var u=new URL(a.href);
if(!mine(u)||u.hash)return;
e.preventDefault();if(a.closest(".dock,.dock-opt")){fetch(u.href,{credentials:"same-origin",cache:"no-store"}).then(function(r){return r.text()}).then(function(h){if(!morphSwap(h,u.href,0,false))go(u);else{c=lv(u);history.pushState({d:d},"",u.href);if(window.__dockHi)window.__dockHi(u.pathname)}}).catch(function(){go(u)});return;}go(u);});
var busy=false;
// Save without flash: morph only changed top-level blocks of <main>
// (document.open/write blanked the whole screen on PWA). Unchanged
// sections, inputs and focus stay untouched; scroll is preserved.
// Morph is same-page only: a cross-page target (different pathname, or
// a different guard account detail) replaces <main> in one assignment,
// so retained blocks from the old page never overlap the new page for
// a frame during the switch.
function pageKey(u){return u.pathname+"?"+(u.pathname==="/admin/guard"?(u.searchParams.get("account")||""):"");}
function morphSwap(html,url,y,samePage){
var doc=new DOMParser().parseFromString(html,"text/html");
var nm=doc.querySelector("main.main"),cm=document.querySelector("main.main");
if(!nm||!cm)return false;
var ae=document.activeElement,fid=ae&&ae.id?ae.id:"";
var co=Array.prototype.slice.call(cm.children),no=Array.prototype.slice.call(nm.children);
if(!samePage||co.length!==no.length){cm.innerHTML=nm.innerHTML;}
else{for(var i=0;i<no.length;i++){if(co[i].outerHTML!==no[i].outerHTML)co[i].outerHTML=no[i].outerHTML;}}
var nn=doc.querySelector("nav.nav"),cn=document.querySelector("nav.nav");
if(nn&&cn&&cn.innerHTML!==nn.innerHTML)cn.innerHTML=nn.innerHTML;
document.title=doc.title;
try{history.replaceState({d:d},"",url);}catch(e){}
if(Math.abs((window.scrollY||0)-y)>1)window.scrollTo(0,y);
cm.querySelectorAll("[data-authz-bound],[data-authz-tools-bound],[data-dash-bound],[data-drag-bound],[data-guard-bound]").forEach(function(e){e.removeAttribute("data-authz-bound");e.removeAttribute("data-authz-tools-bound");e.removeAttribute("data-dash-bound");e.removeAttribute("data-drag-bound");e.removeAttribute("data-guard-bound")});var sc=doc.querySelectorAll("body script");
for(var j=0;j<sc.length;j++){var t=sc[j].textContent;if(t.indexOf("__dockFilter")>=0||t.indexOf("function tgConfirm")>=0||t.indexOf("function tgSwap")>=0||t.indexOf("tgMini")>=0||t.indexOf("function morphSwap")>=0)continue;var ns=document.createElement("script");ns.textContent=t;document.body.appendChild(ns);ns.remove();}
if(window.__dockFilter)window.__dockFilter();if(window.pushState)pushState();if(fid){var fe=document.getElementById(fid);if(fe&&document.activeElement!==fe)try{fe.focus({preventScroll:true})}catch(e){}}
return true;}
function send(f,b){
var u=new URL((b&&b.getAttribute("formaction"))||f.getAttribute("action")||location.href,location.href);
var m=((b&&b.getAttribute("formmethod"))||f.getAttribute("method")||"get").toLowerCase();
if(!mine(u)||(m!=="get"&&m!=="post"))return false;
if(u.pathname==="/admin/download_keys"||u.pathname==="/admin/download_sessions_zip")return false; // file download: native submit, fetch would swallow it
var fd=new FormData(f);if(b&&b.name)fd.append(b.name,b.value);
if(m==="get"){u.search=new URLSearchParams(fd).toString();go(u);return true;}
if(busy)return true;busy=true;
var y=window.scrollY||0;
fetch(u.href,{method:"POST",credentials:"same-origin",
body:(f.getAttribute("enctype")||"").indexOf("multipart")>=0?fd:new URLSearchParams(fd)})
.then(function(r){var target=r.url||location.href;
if(!r.ok&&!r.redirected){busy=false;tgAlert("Request failed ("+r.status+")");return;}
return r.text().then(function(h){busy=false;
var t=new URL(target,location.href);
// Redirect to a different level (e.g. delete -> list): real nav keeps
// the history shaping; same-level save morphs in place, zero flash.
if(lv(t)!==c){go(t);return;}
c=lv(t);
if(!morphSwap(h,target,y,pageKey(t)===pageKey(new URL(location.href))))go(t);});})
.catch(function(){busy=false;tgAlert("Network error");});
return true;}
window.addEventListener("submit",function(e){if(!e.defaultPrevented&&send(e.target,e.submitter))e.preventDefault();});
["touchstart","mousedown"].forEach(function(ev){document.addEventListener(ev,function(e){if(!e.target.closest("input,select,textarea,button,a,label")){if(document.activeElement)document.activeElement.blur();}},{passive:true});});
window.submitAdminForm=function(f){if(!send(f,null))f.submit();};   // 代替 form.submit()
})();
</script>"""


# Telegram Mini App behaviour for the panel pages.
#
# When the panel runs inside Telegram (Mini App WebView), this script:
#   * expands the app to fullscreen (expand + requestFullscreen when the
#     client supports it), so it opens like a real app, not a half-sheet;
#   * drives Telegram's own BackButton: hidden on the dashboard (level 1),
#     shown on deeper pages, and on tap it navigates straight to the
#     parent level - no browser-history dance, no bfcache flash. That is
#     the clean back behaviour the web PWA cannot have.
# It is a no-op outside Telegram (window.Telegram undefined).
TG_MINIAPP_SCRIPT = """<script>(function(){
try{if(sessionStorage.getItem("tgMini")!=="1")return}catch(e){return}
// Self-maintained navigation stack (array of {u,y}), persisted in
// sessionStorage. Telegram iOS WebView history/pushState proved
// unreliable for back (swipe/BackButton landed on the dashboard,
// skipping the guard list), so history is only a sentinel: one extra
// entry so an edge-swipe fires popstate instead of leaving the page,
// and the real stack lives here. BackButton and popstate both pop it.
function tgStack(){try{var v=JSON.parse(sessionStorage.getItem("tgNavStack")||"[]");return Array.isArray(v)?v:[]}catch(e){return[]}}
function tgSetStack(st){try{sessionStorage.setItem("tgNavStack",JSON.stringify(st.slice(-20)))}catch(e){}}
function tgSentinel(){try{history.pushState({tgSentinel:1},"",location.href)}catch(e){}}
function tgUpdateBack(){var tg=window.Telegram&&Telegram.WebApp;if(!tg||!tg.BackButton)return;var want=!!(parentUrl()||tgStack().length);if(window.__tgBackShown===want)return;window.__tgBackShown=want;try{if(want)tg.BackButton.show();else tg.BackButton.hide();}catch(e){}}
function tgReauth(u){var tg=window.Telegram&&Telegram.WebApp;var d=tg&&tg.initData;if(!d){location.assign("/app");return;}fetch("/api/panel-auth",{method:"POST",credentials:"same-origin",headers:{"Content-Type":"application/x-www-form-urlencoded"},body:"init_data="+encodeURIComponent(d)}).then(function(){tgNav(u);}).catch(function(){location.assign("/app");});}
// Morph only changed top-level blocks of <main>: unchanged sections
// (and their inputs/focus) stay untouched, so a save does not flash
// from a whole-main innerHTML repaint. Morph is same-page only;
// cross-page navigation replaces <main> in one assignment so old-page
// blocks never overlap the new page for a frame.
function tgMorph(cm,nm){var co=Array.prototype.slice.call(cm.children),no=Array.prototype.slice.call(nm.children);if(co.length!==no.length){cm.innerHTML=nm.innerHTML;return;}for(var i=0;i<no.length;i++){if(co[i].outerHTML!==no[i].outerHTML)co[i].outerHTML=no[i].outerHTML;}}
function tgPageKey(u){try{var x=new URL(u,location.href);return x.pathname+"?"+(x.pathname==="/admin/guard"?(x.searchParams.get("account")||""):"")}catch(e){return u}}
function tgSwap(html,u,keepY,morph){var doc=new DOMParser().parseFromString(html,"text/html");var nm=doc.querySelector("main.main"),cm=document.querySelector("main.main");if(!nm||!cm){if(html.indexOf("管理员登录")>=0&&!window.__tgReauthed){window.__tgReauthed=1;tgReauth(u);return false;}location.assign(u);return false;}var y=typeof keepY==="number"?keepY:0;var ae=document.activeElement;var fid=ae&&ae.id?ae.id:"";setTimeout(function(){if(morph)tgMorph(cm,nm);else cm.innerHTML=nm.innerHTML;if(Math.abs((window.scrollY||0)-y)>1)window.scrollTo(0,y);cm.querySelectorAll("[data-authz-bound],[data-authz-tools-bound],[data-dash-bound],[data-drag-bound],[data-guard-bound]").forEach(function(e){e.removeAttribute("data-authz-bound");e.removeAttribute("data-authz-tools-bound");e.removeAttribute("data-dash-bound");e.removeAttribute("data-drag-bound");e.removeAttribute("data-guard-bound")});var sc2=doc.querySelectorAll("body script");for(var j=0;j<sc2.length;j++){try{var ns2=document.createElement("script");if(sc2[j].textContent.indexOf("__dockFilter")>=0||sc2[j].textContent.indexOf("function tgConfirm")>=0||sc2[j].textContent.indexOf("function tgSwap")>=0||sc2[j].textContent.indexOf("tgMini")>=0)continue;ns2.textContent=sc2[j].textContent;document.body.appendChild(ns2);ns2.remove();}catch(e){}}tgHidePush();if(window.__dockFilter)window.__dockFilter();},0);var nn=doc.querySelector("nav.nav"),cn=document.querySelector("nav.nav");if(nn&&cn&&cn.innerHTML!==nn.innerHTML)cn.innerHTML=nn.innerHTML;document.title=doc.title;if(Math.abs((window.scrollY||0)-y)>1)window.scrollTo(0,y);var sc=nm.querySelectorAll("script");for(var i=0;i<sc.length;i++){var ns=document.createElement("script");ns.textContent=sc[i].textContent;document.body.appendChild(ns);ns.remove();}if(fid){var fe=document.getElementById(fid);if(fe&&document.activeElement!==fe)try{fe.focus({preventScroll:true})}catch(e){}}tgUpdateBack();tgHidePush();if(window.__dockFilter)window.__dockFilter();return true;}
function tgFetch(u,keepY,after){window.__tgMiniGen=(window.__tgMiniGen||0)+1;var gen=window.__tgMiniGen;fetch(u,{credentials:"same-origin",cache:"no-store"}).then(function(r){if(!r.ok)throw new Error("http "+r.status);return r.text().then(function(html){return{html:html,url:r.url||u};});}).then(function(res){if(gen!==window.__tgMiniGen)return;try{history.replaceState({tgSentinel:1},"",res.url)}catch(e){}if(tgSwap(res.html,res.url,keepY,false)&&after)after(res.url);}).catch(function(){location.assign(u);});}
function tgNav(u,keepY,mode){if(mode==="push"){var st=tgStack();if(st.length&&st[st.length-1].u===location.href)st.pop();st.push({u:location.href,y:window.scrollY||0});tgSetStack(st);}tgFetch(u,keepY||0);}
function tgBack(){var st=tgStack();var prev=st.pop();tgSetStack(st);if(prev&&prev.u!==location.href){tgFetch(prev.u,prev.y||0);return;}var p=parentUrl();if(p)tgFetch(p,0);else tgUpdateBack();}
window.addEventListener("popstate",function(){tgSentinel();tgBack();});
window.addEventListener("submit",function(e){var f=e.target;if(!f||e.defaultPrevented)return;var act=(e.submitter&&e.submitter.getAttribute("formaction"))||f.getAttribute("action")||"";if(act.indexOf("/admin/")!==0)return;if(act.indexOf("/admin/download_keys")===0||act.indexOf("/admin/download_sessions_zip")===0)return;if((f.getAttribute("method")||"get").toLowerCase()!=="post")return;e.preventDefault();var y=window.scrollY||0;var fd=new FormData(f);if(e.submitter&&e.submitter.name)fd.append(e.submitter.name,e.submitter.value);var mp=(f.getAttribute("enctype")||"").indexOf("multipart")>=0;window.__tgMiniGen=(window.__tgMiniGen||0)+1;var gen=window.__tgMiniGen;fetch(act,{method:"POST",credentials:"same-origin",body:mp?fd:new URLSearchParams(fd)}).then(function(r){return r.text().then(function(html){if(gen!==window.__tgMiniGen)return;var target=r.url||location.href;try{history.replaceState({tgSentinel:1},"",target);}catch(e){}if(!tgSwap(html,target,y,tgPageKey(target)===tgPageKey(location.href)))tgFetch(target,y);});}).catch(function(){f.submit();});});
window.addEventListener("click",function(e){if(e.defaultPrevented||e.button||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;var a=e.target.closest&&e.target.closest("a[href]");if(!a||a.hasAttribute("download")||(a.target&&a.target!=="_self"))return;var h=a.getAttribute("href");if(!h||h.charAt(0)==="#")return;var u;try{u=new URL(a.href)}catch(err){return}if(u.origin!==location.origin)return;var p=u.pathname;if(!(p==="/admin"||p.indexOf("/admin/")===0))return;if(p.indexOf("/admin/log")===0)return;if(u.href===location.href)return;e.preventDefault();if(p==="/admin"){tgSetStack([]);tgNav(u.href,0,"replace");}else tgNav(u.href,0,"push");});
function parentUrl(){var u=new URL(location.href);var p=u.pathname.replace(/[/]+$/,"");if(p==="/admin")return null;var seg=p.split("/");var detail=seg.length>3||(p==="/admin/guard"&&u.searchParams.has("account"));if(detail){if(p==="/admin/guard")return u.origin+"/admin/guard";return u.origin+"/"+seg.slice(1,3).join("/")}return u.origin+"/admin"}
function tgHidePush(){document.documentElement.classList.add("tg-mini");var els=document.querySelectorAll(".push-switch,.push-label,.sidebar-bottom,.push-panel");for(var i=0;i<els.length;i++){els[i].style.display="none";}}function tgApplyChromeColor(){if(window.__tgChromeSet)return;window.__tgChromeSet=1;var tg=window.Telegram&&Telegram.WebApp;if(!tg)return;var dark=window.matchMedia&&matchMedia("(prefers-color-scheme: dark)").matches;var c=dark?"#0b0d12":"#f5f7fb";try{tg.setHeaderColor(c)}catch(e){}try{if(tg.setBackgroundColor)tg.setBackgroundColor(c)}catch(e){}try{if(tg.setBottomBarColor)tg.setBottomBarColor(c)}catch(e){}}function tgApplySafeArea(){var tg=window.Telegram&&Telegram.WebApp;var top=0;if(tg){try{if(tg.contentSafeAreaInset&&tg.contentSafeAreaInset.top)top=Math.max(top,tg.contentSafeAreaInset.top);}catch(e){}try{if(tg.safeAreaInset&&tg.safeAreaInset.top)top=Math.max(top,tg.safeAreaInset.top);}catch(e){}}if(top<100)top=100;var v=top+"px";if(document.body.style.paddingTop!==v)document.body.style.paddingTop=v;}
function init(){var tg=window.Telegram&&Telegram.WebApp;if(!tg)return;tgSentinel();
try{tg.ready()}catch(e){}
try{tg.expand()}catch(e){}
try{if(tg.disableVerticalSwipes)tg.disableVerticalSwipes()}catch(e){}
try{if(tg.requestFullscreen&&!tg.isFullscreen&&tg.isVersionAtLeast("8.0"))tg.requestFullscreen()}catch(e){}
tgApplyChromeColor();
tgApplySafeArea();try{tg.onEvent("viewportChanged",function(){tgApplySafeArea();tgApplyChromeColor();});}catch(e){}try{tg.onEvent("themeChanged",tgApplyChromeColor);}catch(e){}try{var mq=window.matchMedia&&matchMedia("(prefers-color-scheme: dark)");if(mq&&mq.addEventListener)mq.addEventListener("change",tgApplyChromeColor);}catch(e){}tgHidePush();
try{tg.BackButton.onClick(tgBack);tgUpdateBack();}catch(e){}}
var s=document.createElement("script");s.src="https://telegram.org/js/telegram-web-app.js";s.onload=init;document.head.appendChild(s);
})();</script>"""


# Mini App panel entry (GET /app).
#
# A tiny page whose only job is to hand Telegram's initData to the panel
# auth endpoint. It runs inside the Telegram Mini App WebView, expands to
# fullscreen, then POSTs initData to /api/panel-auth via a plain form, so
# the server can set the admin_session cookie and 302-redirect to /admin.
# (A form POST + redirect sets the cookie on a top-level navigation, which
# is the most reliable way inside a WebView.)
MINIAPP_PANEL_HTML = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover"><title>\u9762\u677f</title><script src="https://telegram.org/js/telegram-web-app.js"></script><style>body{margin:0;font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif;background:#0b0d12;color:#e8eaf2;display:flex;align-items:center;justify-content:center;min-height:100vh}#msg{padding:24px;text-align:center;font-size:15px;line-height:1.6}</style></head><body><div id="msg">\u6b63\u5728\u6253\u5f00\u9762\u677f\u2026</div><form id="f" method="post" action="/api/panel-auth" style="display:none"><input type="hidden" name="init_data" id="init_data"></form><script>(function(){var tg=window.Telegram&&Telegram.WebApp;var msg=document.getElementById("msg");if(!tg){msg.textContent="\u8bf7\u5728 Telegram \u91cc\u6253\u5f00\u672c\u9875\u3002";return}try{tg.ready()}catch(e){}try{tg.expand()}catch(e){}try{if(tg.requestFullscreen)tg.requestFullscreen()}catch(e){}try{tg.setHeaderColor("#0b0d12")}catch(e){}var initData=tg.initData||"";if(!initData){msg.textContent="\u8eab\u4efd\u6821\u9a8c\u5931\u8d25\uFF0C\u8bf7\u4ece\u673a\u5668\u4eba\u91cc\u91cd\u65b0\u6253\u5f00\u3002";return}document.getElementById("init_data").value=initData;try{sessionStorage.setItem("tgMini","1")}catch(e){}try{if(tg.disableVerticalSwipes)tg.disableVerticalSwipes()}catch(e){}document.getElementById("f").submit()})();</script></body></html>"""


# Drag-to-sort for the account lists (dashboard + guard tab). The
# handle (.drag-handle, far right of each card) is the only drag
# surface: pointerdown there starts a Pointer Events drag (touch-action
# none, so the page does not scroll), other cards shift out of the way,
# and on drop the full DOM order (hidden cards included) is POSTed to
# /admin/account-order with its surface (dashboard / guard — the two
# orders are independent), which persists it server-side. Collapsed lists
# (only 5 shown) drag within the visible cards only; hidden cards keep
# their relative order after them. Searching disables dragging. A
# failed save rolls the DOM back and toasts. Double-tapping a handle
# (manual pointer timing, dblclick is unreliable in the Mini App
# WebView) toggles dashboard/guard order sync via
# /admin/account-order-sync; sync-on handles render accent-coloured
# with a small dot. Binding is delegated on
# the list root, so Mini App fetch-and-swap / bfcache row swaps need
# no re-binding for fresh handles.
DRAG_SORT_SCRIPT = r"""<script>(function(){
if(window.__tgInitDragSort)return;
window.__tgInitDragSort=function(root,opts){
if(!root||root.getAttribute("data-drag-bound")==="1")return;
root.setAttribute("data-drag-bound","1");
var dragging=null;
function items(){return Array.prototype.slice.call(root.querySelectorAll(opts.item));}
function searching(){return !!(opts.searchInput&&opts.searchInput.value.replace(/\s+/g,"")!=="");}
function toast(msg){
  var old=document.querySelector(".drag-toast");if(old)old.remove();
  var el=document.createElement("div");el.className="drag-toast";el.textContent=msg;
  document.body.appendChild(el);
  setTimeout(function(){el.remove();},2600);
}
function keysOf(list){
  return list.map(function(it){return it.getAttribute("data-order-key")||"";})
             .filter(function(k){return !!k;});
}
var lastTap={key:"",time:0};
var tapCandidate=null;
function toggleSync(){
  fetch("/admin/account-order-sync",{method:"POST",credentials:"same-origin",
    headers:{"Content-Type":"application/json"},
    body:JSON.stringify({surface:opts.surface||"dashboard"})})
  .then(function(r){
    if(r.status===403){toast("只有主人可以切换顺序同步。");return null;}
    if(!r.ok)throw new Error("bad");
    return r.json();
  })
  .then(function(j){
    if(!j)return;
    if(!j.ok)throw new Error("bad");
    root.querySelectorAll(".drag-handle").forEach(function(h){
      h.classList.toggle("sync-on",!!j.sync);
    });
    toast(j.sync?"已开启顺序同步":"已取消顺序同步");
  })
  .catch(function(){toast("切换顺序同步失败。");});
}
function commit(orig){
  var keys=keysOf(items());
  if(keys.join(",")===keysOf(orig).join(","))return;
  fetch("/admin/account-order",{method:"POST",credentials:"same-origin",
    headers:{"Content-Type":"application/json"},
    body:JSON.stringify({order:keys,surface:opts.surface||"dashboard"})})
  .then(function(r){if(!r.ok)throw new Error("bad");return r.json();})
  .then(function(j){if(!j||!j.ok)throw new Error("bad");})
  .catch(function(){
    var list=orig.length&&orig[0].parentNode;
    if(list)orig.forEach(function(it){list.appendChild(it);});
    if(opts.apply)opts.apply();
    toast("保存排序失败，已恢复原顺序。");
  });
}
function move(clientY){
  var d=dragging;if(!d)return;
  d.lastY=clientY;
  var dy=(clientY-d.startY)+(window.scrollY-d.startScroll);
  if(Math.abs(dy)>6)d.moved=true;
  dy=Math.max(-d.idx*d.step,Math.min((d.visible.length-1-d.idx)*d.step,dy));
  d.item.style.transform="translateY("+dy+"px)";
  var target=d.idx+Math.round(dy/d.step);
  target=Math.max(0,Math.min(d.visible.length-1,target));
  d.target=target;
  d.visible.forEach(function(it,i){
    if(it===d.item)return;
    var shift=0;
    if(d.idx<target&&i>d.idx&&i<=target)shift=-d.step;
    else if(d.idx>target&&i>=target&&i<d.idx)shift=d.step;
    it.style.transition="transform .15s";
    it.style.transform=shift?"translateY("+shift+"px)":"";
  });
}
function endDrag(cancel){
  var d=dragging;if(!d)return;
  dragging=null;
  if(d.timer)clearInterval(d.timer);
  d.visible.forEach(function(it){it.style.transform="";it.style.transition="";});
  d.item.classList.remove("dragging");
  d.item.style.zIndex="";d.item.style.position="";
  if(!cancel&&d.target===d.idx&&!d.moved
     &&Date.now()-d.downTime<350){
    lastTap={key:d.key,time:Date.now()};
  }
  if(!cancel&&d.target!==d.idx){
    var ref=d.visible[d.target];
    if(d.target>d.idx)ref.parentNode.insertBefore(d.item,ref.nextSibling);
    else ref.parentNode.insertBefore(d.item,ref);
    if(opts.apply)opts.apply();
    commit(d.all);
  }
}
root.addEventListener("pointerdown",function(e){
  var handle=e.target.closest?e.target.closest(".drag-handle"):null;
  if(!handle||!root.contains(handle))return;
  if(e.pointerType==="mouse"&&e.button!==0)return;
  var item=handle.closest(opts.item);if(!item)return;
  var key=item.getAttribute("data-order-key")||"";
  if(key&&lastTap.key===key&&Date.now()-lastTap.time<450){
    e.preventDefault();
    lastTap={key:"",time:0};
    tapCandidate={pointerId:e.pointerId,time:Date.now(),
                  x:e.clientX,y:e.clientY};
    return;
  }
  if(searching()){toast("搜索时不能排序，清除搜索后再拖。");return;}
  var all=items();
  var visible=all.filter(function(it){return it.style.display!=="none";});
  if(visible.length<2){lastTap={key:key,time:Date.now()};return;}
  e.preventDefault();
  var idx=visible.indexOf(item);
  var step=visible.length>1
    ?Math.abs(visible[1].getBoundingClientRect().top-visible[0].getBoundingClientRect().top)
    :item.getBoundingClientRect().height+12;
  if(!step)step=item.getBoundingClientRect().height+12;
  dragging={item:item,all:all,visible:visible,idx:idx,target:idx,step:step,
            startY:e.clientY,startScroll:window.scrollY,lastY:e.clientY,
            pointerId:e.pointerId,timer:null,key:key,moved:false,
            downTime:Date.now()};
  item.classList.add("dragging");
  item.style.position="relative";item.style.zIndex="5";
  try{handle.setPointerCapture(e.pointerId);}catch(err){}
  dragging.timer=setInterval(function(){
    if(!dragging)return;
    var vh=window.innerHeight||0;
    if(dragging.lastY<70)window.scrollBy(0,-10);
    else if(dragging.lastY>vh-70)window.scrollBy(0,10);
    else return;
    move(dragging.lastY);
  },16);
});
root.addEventListener("pointermove",function(e){
  if(dragging&&e.pointerId===dragging.pointerId){e.preventDefault();move(e.clientY);}
});
root.addEventListener("pointerup",function(e){
  if(tapCandidate&&e.pointerId===tapCandidate.pointerId){
    var c=tapCandidate;tapCandidate=null;
    if(Date.now()-c.time<450&&Math.abs(e.clientY-c.y)<12
       &&Math.abs(e.clientX-c.x)<12)toggleSync();
    return;
  }
  if(dragging&&e.pointerId===dragging.pointerId)endDrag(false);
});
root.addEventListener("pointercancel",function(e){
  if(tapCandidate&&e.pointerId===tapCandidate.pointerId)tapCandidate=null;
  if(dragging&&e.pointerId===dragging.pointerId)endDrag(true);
});
root.addEventListener("click",function(e){
  if(e.target.closest&&e.target.closest(".drag-handle")){
    e.preventDefault();e.stopPropagation();
  }
},true);
root.addEventListener("contextmenu",function(e){
  if(e.target.closest&&e.target.closest(".drag-handle"))e.preventDefault();
});
root.addEventListener("keydown",function(e){
  if(e.key!=="ArrowUp"&&e.key!=="ArrowDown")return;
  var handle=e.target.closest?e.target.closest(".drag-handle"):null;
  if(!handle)return;
  if(searching()){toast("搜索时不能排序，清除搜索后再拖。");return;}
  var item=handle.closest(opts.item);if(!item)return;
  var all=items();
  var visible=all.filter(function(it){return it.style.display!=="none";});
  var idx=visible.indexOf(item);
  var target=idx+(e.key==="ArrowDown"?1:-1);
  if(idx<0||target<0||target>=visible.length)return;
  e.preventDefault();
  var ref=visible[target];
  if(target>idx)ref.parentNode.insertBefore(item,ref.nextSibling);
  else ref.parentNode.insertBefore(item,ref);
  if(opts.apply)opts.apply();
  commit(all);
  handle.focus();
});
};
})();</script>"""

DRAG_ICON_GRIP = ('<svg width="18" height="18" viewBox="0 0 24 24" fill="currentColor" '
                  'aria-hidden="true"><circle cx="9" cy="5" r="1.8"></circle>'
                  '<circle cx="15" cy="5" r="1.8"></circle>'
                  '<circle cx="9" cy="12" r="1.8"></circle>'
                  '<circle cx="15" cy="12" r="1.8"></circle>'
                  '<circle cx="9" cy="19" r="1.8"></circle>'
                  '<circle cx="15" cy="19" r="1.8"></circle></svg>')
def _drag_handle_html():
    cls = "drag-handle sync-on" if _load_order_sync() else "drag-handle"
    return ('<span class="' + cls + '" role="button" tabindex="0" '
            'title="按住拖动排序，双击切换顺序同步" '
            'aria-label="按住拖动排序，双击切换顺序同步">'
            + DRAG_ICON_GRIP + '</span>')


CUSTOM_ENTRIES_SCRIPT = r"""<script>(function(){
if(window.__tgCustomEntries)return;window.__tgCustomEntries=1;
var CHOICES=[["accounts","账号"],["download","会话下载"],["phone","手机号"],["twofa","2FA"],["tags","标签"],["guard","反登录"]];
document.addEventListener("click",function(e){
  var btn=e.target.closest?e.target.closest(".custom-add-btn"):null;
  if(!btn)return;
  e.preventDefault();
  var phone=btn.getAttribute("data-phone")||"";
  var current=(btn.getAttribute("data-entries")||"").split(",").filter(Boolean);
  var old=document.getElementById("custom-entries-modal");if(old)old.remove();
  var wrap=document.createElement("div");wrap.id="custom-entries-modal";
  wrap.style.cssText="position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:9999;display:flex;align-items:center;justify-content:center;padding:20px";
  var rows=CHOICES.map(function(c){
    var on=current.indexOf(c[0])>=0;
    return '<label style="display:flex;align-items:center;gap:10px;padding:10px 4px;font-size:15px;cursor:pointer">'
      +'<input type="checkbox" value="'+c[0]+'"'+(on?" checked":"")+' style="width:20px;height:20px;margin:0">'+c[1]+'</label>';
  }).join("");
  wrap.innerHTML='<div style="background:var(--panel,#fff);color:var(--text,#111);border-radius:16px;padding:20px;width:100%;max-width:340px;max-height:85vh;overflow:auto">'
    +'<div style="font-size:16px;font-weight:800;margin-bottom:4px">自定义入口</div>'
    +'<div style="font-size:12px;color:var(--muted,#888);margin-bottom:8px">最多选 3 个，显示在「打开」旁边。顺序同步开着时，保存会同步到所有账号。</div>'
    +rows
    +'<div style="display:flex;gap:8px;margin-top:14px">'
    +'<button type="button" id="ce-save" class="button primary" style="flex:1">保存</button>'
    +'<button type="button" id="ce-cancel" class="button" style="flex:1">取消</button></div></div>';
  document.body.appendChild(wrap);
  wrap.addEventListener("click",function(ev){if(ev.target===wrap)wrap.remove();});
  wrap.querySelector("#ce-cancel").addEventListener("click",function(){wrap.remove();});
  wrap.querySelectorAll("input[type=checkbox]").forEach(function(cb){
    cb.addEventListener("change",function(){
      var n=wrap.querySelectorAll("input[type=checkbox]:checked").length;
      if(n>3){cb.checked=false;tgAlert("最多选 3 个。");}
    });
  });
  wrap.querySelector("#ce-save").addEventListener("click",function(){
    var keys=Array.prototype.slice.call(wrap.querySelectorAll("input[type=checkbox]:checked")).map(function(cb){return cb.value;});
    fetch("/admin/custom-entries",{method:"POST",credentials:"same-origin",
      headers:{"Content-Type":"application/json"},
      body:JSON.stringify({phone:phone,entries:keys})})
    .then(function(r){if(!r.ok)throw new Error("bad");return r.json();})
    .then(function(j){
      if(!j||!j.ok)throw new Error("bad");
      wrap.remove();
      location.href="/admin";
    })
    .catch(function(){tgAlert("保存失败，请重试。");});
  });
});
})();</script>"""


# Dashboard account-list tools (search / mask / expand). The script
# ships inside the dashboard content (not admin_scripts) so the Mini
# App fetch-and-swap navigation re-executes it on the fresh DOM; the
# data-dash-bound flag keeps a re-run from double-binding. Mask and
# expand states persist in localStorage (tgDashMasked /
# tgDashExpanded); search always matches the full number
# (data-search) even while the display is masked.
DASH_ACCOUNTS_SCRIPT = r"""<script>(function(){
var root=document.getElementById("dash-accounts");
if(!root||root.getAttribute("data-dash-bound")==="1")return;
root.setAttribute("data-dash-bound","1");
function items(){return Array.prototype.slice.call(root.querySelectorAll(".dash-account"));}
var searchBtn=document.getElementById("dash-search-btn");
var eyeBtn=document.getElementById("dash-eye-btn");
var triBtn=document.getElementById("dash-expand-btn");
var searchRow=document.getElementById("dash-search-row");
var searchInput=document.getElementById("dash-search-input");
var emptyEl=document.getElementById("dash-search-empty");
var expanded=false;
var masked=false;
try{masked=localStorage.getItem("tgDashMasked")==="1";expanded=localStorage.getItem("tgDashExpanded")==="1";}catch(e){}
function applyMask(){
  items().forEach(function(it){
    var ph=it.querySelector(".dash-phone");
    if(!ph)return;
    ph.textContent=masked?ph.getAttribute("data-masked"):ph.getAttribute("data-full");
  });
  if(eyeBtn){eyeBtn.setAttribute("aria-pressed",masked?"true":"false");eyeBtn.title=masked?"显示号码":"脱敏显示";var eyeOpen=eyeBtn.querySelector(".dash-eye-open");var eyeOff=eyeBtn.querySelector(".dash-eye-off");if(eyeOpen)eyeOpen.hidden=masked;if(eyeOff)eyeOff.hidden=!masked;}
}
function apply(){
  var q=searchInput?searchInput.value.replace(/\s+/g,"").toLowerCase():"";
  var qDigits=q.replace(/\D/g,"");
  var shown=0;
  items().forEach(function(it,idx){
    var hay=(it.getAttribute("data-search")||"").toLowerCase();
    var match=!q||hay.indexOf(q)>=0||(qDigits&&hay.replace(/\D/g,"").indexOf(qDigits)>=0);
    var visible=q?match:(expanded||idx<5);
    it.style.display=visible?"":"none";
    if(visible)shown++;
  });
  if(emptyEl)emptyEl.style.display=(q&&shown===0)?"":"none";
  if(triBtn){
    triBtn.setAttribute("aria-expanded",expanded?"true":"false");
    triBtn.title=expanded?"收起":"展开全部";
    var tri=triBtn.querySelector(".dash-tri");
    if(tri)tri.style.transform=expanded?"rotate(180deg)":"";
  }
}
if(searchBtn&&searchRow)searchBtn.addEventListener("click",function(){
  var open=searchRow.style.display!=="none";
  searchRow.style.display=open?"none":"";
  if(open&&searchInput){searchInput.value="";apply();}
  else if(searchInput)searchInput.focus();
});
if(searchInput)searchInput.addEventListener("input",apply);
var clearBtn=document.getElementById("dash-search-clear");
if(clearBtn)clearBtn.addEventListener("click",function(){
  if(searchInput)searchInput.value="";
  if(searchRow)searchRow.style.display="none";
  apply();
});
if(eyeBtn)eyeBtn.addEventListener("click",function(){
  masked=!masked;
  try{localStorage.setItem("tgDashMasked",masked?"1":"0");}catch(e){}
  applyMask();
});
if(triBtn)triBtn.addEventListener("click",function(){expanded=!expanded;try{localStorage.setItem("tgDashExpanded",expanded?"1":"0");}catch(e){}apply();});
if(window.__tgInitDragSort)window.__tgInitDragSort(root,{item:".dash-account",searchInput:searchInput,apply:apply,surface:"dashboard"});
applyMask();apply();
})();</script>"""

DASH_ICON_SEARCH = ('<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
                    'stroke-width="2" stroke-linecap="round"><circle cx="11" cy="11" r="7"></circle>'
                    '<line x1="16.5" y1="16.5" x2="21" y2="21"></line></svg>')
DASH_ICON_EYE = ('<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
                 'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
                 '<path d="M1 12s4-7 11-7 11 7 11 7-4 7-11 7S1 12 1 12z"></path>'
                 '<circle cx="12" cy="12" r="3"></circle></svg>')
DASH_ICON_EYE_OFF = ('<svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
                     'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
                     '<path d="M17.94 17.94A10.07 10.07 0 0 1 12 20c-7 0-11-8-11-8a18.45 18.45 0 0 1 5.06-5.94'
                     'M9.9 4.24A9.12 9.12 0 0 1 12 4c7 0 11 8 11 8a18.5 18.5 0 0 1-2.16 3.19'
                     'm-6.72-1.07a3 3 0 1 1-4.24-4.24"></path>'
                     '<line x1="1" y1="1" x2="23" y2="23"></line></svg>')
DASH_ICON_TRI = ('<svg class="dash-tri" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" style="transition:transform .15s"><polyline points="6 9 12 15 18 9"></polyline></svg>')



# Guard tab 受保护账号 list tools: same search / mask / expand trio as
# the dashboard account list; mask and expand states persist
# per list (tgGuardMasked/tgGuardExpanded here, tgDashMasked/
# tgDashExpanded on the dashboard, tgAuthzMasked in 授权管理). Ships inside the list content
# (not admin_scripts) so Mini App fetch-and-swap re-executes it on the
# fresh DOM; data-guard-bound keeps a re-run from double-binding.
# window.__tgGuardToolsRefresh re-queries the rows and re-applies the
# current state after the bfcache row refresh swaps them in place.
GUARD_ACCOUNTS_SCRIPT = r"""<script>(function(){
var root=document.getElementById("guard-accounts");
if(!root||root.getAttribute("data-guard-bound")==="1")return;
root.setAttribute("data-guard-bound","1");
var searchBtn=document.getElementById("guard-search-btn");
var eyeBtn=document.getElementById("guard-eye-btn");
var triBtn=document.getElementById("guard-expand-btn");
var searchRow=document.getElementById("guard-search-row");
var searchInput=document.getElementById("guard-search-input");
var emptyEl=document.getElementById("guard-search-empty");
var expanded=false;
var masked=false;
try{masked=localStorage.getItem("tgGuardMasked")==="1";expanded=localStorage.getItem("tgGuardExpanded")==="1";}catch(e){}
function items(){return Array.prototype.slice.call(root.querySelectorAll(".guard-account"));}
function applyMask(){
  items().forEach(function(it){
    var ph=it.querySelector(".guard-phone");
    if(!ph)return;
    ph.textContent=masked?ph.getAttribute("data-masked"):ph.getAttribute("data-full");
  });
  if(eyeBtn){eyeBtn.setAttribute("aria-pressed",masked?"true":"false");eyeBtn.title=masked?"显示号码":"脱敏显示";var eyeOpen=eyeBtn.querySelector(".dash-eye-open");var eyeOff=eyeBtn.querySelector(".dash-eye-off");if(eyeOpen)eyeOpen.hidden=masked;if(eyeOff)eyeOff.hidden=!masked;}
}
function apply(){
  var q=searchInput?searchInput.value.replace(/\s+/g,"").toLowerCase():"";
  var qDigits=q.replace(/\D/g,"");
  var shown=0;
  var list=items();
  list.forEach(function(it,idx){
    var hay=(it.getAttribute("data-search")||"").toLowerCase();
    var match=!q||hay.indexOf(q)>=0||(qDigits&&hay.replace(/\D/g,"").indexOf(qDigits)>=0);
    var visible=q?match:(expanded||idx<5);
    it.style.display=visible?"":"none";
    if(visible)shown++;
  });
  if(emptyEl)emptyEl.style.display=(q&&shown===0)?"":"none";
  if(triBtn){
    triBtn.style.display=list.length>5?"":"none";
    triBtn.setAttribute("aria-expanded",expanded?"true":"false");
    triBtn.title=expanded?"收起":"展开全部";
    var tri=triBtn.querySelector(".dash-tri");
    if(tri)tri.style.transform=expanded?"rotate(180deg)":"";
  }
}
if(searchBtn&&searchRow)searchBtn.addEventListener("click",function(){
  var open=searchRow.style.display!=="none";
  searchRow.style.display=open?"none":"";
  if(open&&searchInput){searchInput.value="";apply();}
  else if(searchInput)searchInput.focus();
});
if(searchInput)searchInput.addEventListener("input",apply);
var clearBtn=document.getElementById("guard-search-clear");
if(clearBtn)clearBtn.addEventListener("click",function(){
  if(searchInput)searchInput.value="";
  if(searchRow)searchRow.style.display="none";
  apply();
});
if(eyeBtn)eyeBtn.addEventListener("click",function(){
  masked=!masked;
  try{localStorage.setItem("tgGuardMasked",masked?"1":"0");}catch(e){}
  applyMask();
});
if(triBtn)triBtn.addEventListener("click",function(){expanded=!expanded;try{localStorage.setItem("tgGuardExpanded",expanded?"1":"0");}catch(e){}apply();});
window.__tgGuardToolsRefresh=function(){applyMask();apply();};
if(window.__tgInitDragSort)window.__tgInitDragSort(root,{item:".guard-account",searchInput:searchInput,apply:apply,surface:"guard"});
applyMask();apply();
})();</script>"""


# Custom scope dropdown for the 添加授权 form: the closed control only
# shows 权限 (box about the size of the 移除 button); detailed texts
# appear in the opened menu. Ships inside the dashboard content so
# Mini App fetch-and-swap re-executes it; data-authz-bound prevents
# double-binding on a re-run.
AUTHZ_SCOPE_SCRIPT = r"""<script>(function(){
var wrap=document.querySelector(".authz-scope");
if(!wrap||wrap.getAttribute("data-authz-bound")==="1")return;
wrap.setAttribute("data-authz-bound","1");
var btn=wrap.querySelector(".authz-scope-btn");
var menu=wrap.querySelector(".authz-scope-menu");
var hidden=wrap.querySelector(".authz-scope-value");
var opts=Array.prototype.slice.call(wrap.querySelectorAll(".authz-scope-option"));
function close(){menu.hidden=true;btn.setAttribute("aria-expanded","false");}
function open(){
  // Direction is judged fresh on every open: below the button when
  // there is room, above it when the menu would run past the bottom
  // of the viewport (the 添加授权 card sits at the page end).
  menu.classList.remove("up");
  menu.style.visibility="hidden";
  menu.hidden=false;
  var rect=btn.getBoundingClientRect();
  var viewH=window.visualViewport?window.visualViewport.height:window.innerHeight;
  var spaceBelow=viewH-rect.bottom;
  var spaceAbove=rect.top;
  if(spaceBelow<menu.offsetHeight+14&&spaceAbove>spaceBelow)menu.classList.add("up");
  menu.style.visibility="";
  btn.setAttribute("aria-expanded","true");
}
btn.addEventListener("click",function(e){e.stopPropagation();if(menu.hidden)open();else close();});
opts.forEach(function(o){o.addEventListener("click",function(){
  hidden.value=o.getAttribute("data-scope");
  opts.forEach(function(x){x.setAttribute("aria-selected",x===o?"true":"false");});
  close();
});});
document.addEventListener("click",function(e){
  if(!wrap.isConnected)return;
  if(!wrap.contains(e.target))close();
});
document.addEventListener("keydown",function(e){
  if(!wrap.isConnected)return;
  if(e.key==="Escape")close();
});
})();</script>"""

# 授权管理 list tools: the same search / mask / expand trio as the
# account lists, on the dashboard page below them. Masking shares
# its own tgAuthzMasked mask state, independent of the account
# lists on the same page; expand
# state persists separately (tgAuthzExpanded). Search matches the
# full TGID (data-search) even while masked, and ignores the 5-cap.
# The 添加授权 card sits outside the list and is never hidden.
# Ships inside the dashboard content so Mini App fetch-and-swap
# re-executes it; data-authz-tools-bound prevents double-binding.
AUTHZ_TOOLS_SCRIPT = r"""<script>(function(){
var root=document.getElementById("authz-admins");
if(!root||root.getAttribute("data-authz-tools-bound")==="1")return;
root.setAttribute("data-authz-tools-bound","1");
var searchBtn=document.getElementById("authz-search-btn");
var eyeBtn=document.getElementById("authz-eye-btn");
var triBtn=document.getElementById("authz-expand-btn");
var searchRow=document.getElementById("authz-search-row");
var searchInput=document.getElementById("authz-search-input");
var emptyEl=document.getElementById("authz-search-empty");
var noneEl=document.getElementById("authz-none");
var expanded=false;
var masked=false;
try{masked=localStorage.getItem("tgAuthzMasked")==="1";expanded=localStorage.getItem("tgAuthzExpanded")==="1";}catch(e){}
function items(){return Array.prototype.slice.call(root.querySelectorAll(".authz-admin"));}
function applyMask(){
  items().forEach(function(it){
    var el=it.querySelector(".authz-tgid");
    if(!el)return;
    el.textContent=masked?el.getAttribute("data-masked"):el.getAttribute("data-full");
  });
  if(eyeBtn){eyeBtn.setAttribute("aria-pressed",masked?"true":"false");eyeBtn.title=masked?"显示 TGID":"脱敏显示";var eyeOpen=eyeBtn.querySelector(".dash-eye-open");var eyeOff=eyeBtn.querySelector(".dash-eye-off");if(eyeOpen)eyeOpen.hidden=masked;if(eyeOff)eyeOff.hidden=!masked;}
}
function apply(){
  var q=searchInput?searchInput.value.replace(/\D/g,""):"";
  var shown=0;
  var list=items();
  list.forEach(function(it,idx){
    var hay=it.getAttribute("data-search")||"";
    var match=!q||hay.indexOf(q)>=0;
    var visible=q?match:(expanded||idx<5);
    it.style.display=visible?"":"none";
    if(visible)shown++;
  });
  if(emptyEl)emptyEl.style.display=(q&&shown===0&&list.length)?"":"none";
  if(noneEl)noneEl.style.display=q?"none":"";
  if(triBtn){
    triBtn.style.display=list.length>5?"":"none";
    triBtn.setAttribute("aria-expanded",expanded?"true":"false");
    triBtn.title=expanded?"收起":"展开全部";
    var tri=triBtn.querySelector(".dash-tri");
    if(tri)tri.style.transform=expanded?"rotate(180deg)":"";
  }
}
if(searchBtn&&searchRow)searchBtn.addEventListener("click",function(){
  var open=searchRow.style.display!=="none";
  searchRow.style.display=open?"none":"";
  if(open&&searchInput){searchInput.value="";apply();}
  else if(searchInput)searchInput.focus();
});
if(searchInput)searchInput.addEventListener("input",apply);
var clearBtn=document.getElementById("authz-search-clear");
if(clearBtn)clearBtn.addEventListener("click",function(){
  if(searchInput)searchInput.value="";
  if(searchRow)searchRow.style.display="none";
  apply();
});
if(eyeBtn)eyeBtn.addEventListener("click",function(){
  masked=!masked;
  try{localStorage.setItem("tgAuthzMasked",masked?"1":"0");}catch(e){}
  applyMask();
});
if(triBtn)triBtn.addEventListener("click",function(){expanded=!expanded;try{localStorage.setItem("tgAuthzExpanded",expanded?"1":"0");}catch(e){}apply();});
applyMask();apply();
})();</script>"""


def _mask_tgid(tgid):
    """Masked TGID for the 授权管理 eye toggle: first 3 + last 4
    (883****4292); shorter ids reveal less."""
    text = str(tgid or "")
    if len(text) > 7:
        return text[:3] + "****" + text[-4:]
    if len(text) >= 5:
        return text[:2] + "****" + text[-2:]
    return "****" if text else ""


def _panel_admins_html():
    """Dashboard 授权管理 section (owner / password login only).

    Each authorized TGID carries a scope: "own" （仅查看本人添加的账号）
    or "all" （查看全部账号）. The 权限管理 button expands an inline
    scope picker; saving posts to /admin/panel-admins/scope and takes
    effect on the next request (live sessions are not kicked). The
    list carries the same search / mask / expand trio as the account
    lists (AUTHZ_TOOLS_SCRIPT); the 添加授权 card below it is not
    part of the list and always shows."""
    # No owner card: the owner/password login always has full access
    # and manages this section, but is not listed in it.
    admins = _load_panel_admins()
    scope_labels = {"own": "仅本人账号", "all": "全部账号"}
    rows = ""
    for entry in admins:
        tgid = entry["tgid"]
        scope = entry["scope"]
        own_checked = " checked" if scope == "own" else ""
        all_checked = " checked" if scope == "all" else ""
        quota = int(entry.get("quota") or 0)
        quota_label = ("账号配额：{0} / {1}".format(_quota_used(tgid), quota)
                       if quota else "账号配额：不限")
        sustain_label = ("持续Flood：可管控" if entry.get("sustain", True)
                         else "持续Flood：不可管控")
        rows += (
            '<div class="item authz-admin" data-search="{0}">'
            '<div class="item-top"><div>'
            '<div class="item-phone authz-tgid" data-full="{0}" '
            'data-masked="{4}">{0}</div>'
            '<div class="small">授权范围：{1} · {5} · {7}</div></div>'
            '<div class="item-actions">'
            '<button class="button" type="button" data-authz-perm="{0}" '
            'onclick="var e=document.getElementById(\'authz-perm-{0}\');'
            'e.style.display=e.style.display===\'none\'?\'block\':\'none\'">权限管理</button>'
            '<form method="post" action="/admin/panel-admins/remove" class="inline-form" data-confirm="确定移除这个授权用户吗？">'
            '<input type="hidden" name="tgid" value="{0}">'
            '<button class="button" type="submit">移除</button></form></div></div>'
            '<div id="authz-perm-{0}" style="display:none;margin-top:12px">'
            '<form method="post" action="/admin/panel-admins/scope">'
            '<input type="hidden" name="tgid" value="{0}">'
            '<label class="bulk-option" style="margin-bottom:8px">'
            '<input type="radio" name="scope" value="own"{2}><span>仅查看本人添加的账号</span></label>'
            '<label class="bulk-option" style="margin-bottom:8px">'
            '<input type="radio" name="scope" value="all"{3}><span>查看全部账号</span></label>'
            '<div class="label" style="margin-top:12px">账号配额（能添加几个账号，0 = 不限）</div>'
            '<input type="number" name="quota" min="0" max="999" step="1" '
            'inputmode="numeric" value="{6}">'
            '<input type="hidden" name="sustain_present" value="1">'
            '<label class="bulk-option" style="margin-bottom:8px">'
            '<input type="checkbox" name="sustain" value="1"{8}>'
            '<span>可管控持续 Flood（开启/关闭持续保护）</span></label>'
            '<div class="actions"><button class="button primary" type="submit">保存</button>'
            '<button class="button" type="button" '
            'onclick="document.getElementById(\'authz-perm-{0}\').style.display=\'none\'">取消</button>'
            '</div></form></div></div>'
        ).format(tgid, scope_labels.get(scope, scope), own_checked,
                 all_checked, html_escape(_mask_tgid(tgid), quote=True),
                 quota_label, quota, sustain_label,
                 " checked" if entry.get("sustain", True) else "")
    if not rows:
        rows = ('<div class="panel" id="authz-none">'
                '<div class="small">暂无授权用户。</div></div>')
    tri_button = ""
    if len(admins) > 5:
        tri_button = ('<button class="dash-tool" type="button" '
                      'id="authz-expand-btn" aria-expanded="false" '
                      'title="展开全部" aria-label="展开或收起授权用户列表">'
                      + DASH_ICON_TRI + '</button>')
    return (
        '<div id="authz-admins">'
        '<div class="accounts-head"><div>'
        '<div class="dash-accounts-title-row">'
        '<span class="panel-title dash-accounts-title">授权管理</span>'
        '<button class="dash-tool" type="button" id="authz-search-btn" '
        'title="搜索授权用户" aria-label="搜索授权用户">'
        + DASH_ICON_SEARCH + '</button>'
        '<button class="dash-tool" type="button" id="authz-eye-btn" '
        'title="脱敏显示" aria-label="切换 TGID 脱敏显示" '
        'aria-pressed="false">'
        '<span class="dash-eye-open">' + DASH_ICON_EYE + '</span>'
        '<span class="dash-eye-off" hidden>' + DASH_ICON_EYE_OFF
        + '</span></button>'
        + tri_button +
        '</div>'
        '<div class="panel-desc">把 TGID 加进来，对方就能在 Telegram 小程序里打开这个面板，并按授权范围查看账号：'
        '仅查看本人添加的账号，或查看全部账号；还能给每人设账号配额，限制能添加几个账号。</div></div></div>'
        '<div id="authz-search-row" style="display:none;margin:0 0 12px">'
        '<div class="tag-form"><input type="text" id="authz-search-input" '
        'inputmode="numeric" placeholder="按 TGID 搜索" autocomplete="off">'
        '<button class="button" type="button" '
        'id="authz-search-clear">清除</button></div></div>'
        '<div class="panel" style="margin-bottom:12px">'
        '<div class="panel-title">添加授权</div>'
        '<form method="post" action="/admin/panel-admins/add" class="authz-add-form" style="margin-top:12px">'
        '<input type="text" name="tgid" class="authz-add-tgid" inputmode="numeric" placeholder="TGID" required>'
        '<input type="number" name="quota" min="0" max="999" step="1" '
        'inputmode="numeric" placeholder="配额，0=不限" title="账号配额：能添加几个账号，0 = 不限">'
        '<div class="authz-scope">'
        '<input type="hidden" name="scope" class="authz-scope-value" value="own">'
        '<button class="button authz-scope-btn" type="button" aria-haspopup="listbox" aria-expanded="false">'
        '<span>权限</span>'
        '<svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" '
        'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
        '<path d="M6 9l6 6 6-6"></path></svg></button>'
        '<div class="authz-scope-menu" role="listbox" hidden>'
        '<button class="authz-scope-option" type="button" role="option" data-scope="own" aria-selected="true">'
        '<span>仅查看本人添加的账号</span><span class="authz-scope-check">✓</span></button>'
        '<button class="authz-scope-option" type="button" role="option" data-scope="all" aria-selected="false">'
        '<span>查看全部账号</span><span class="authz-scope-check">✓</span></button>'
        '</div></div>'
        '<button class="button primary authz-add-btn" type="submit">添加</button></form></div>'
        '<div class="accounts-list" id="authz-admins-list">{0}</div>'
        '<div class="panel" id="authz-search-empty" '
        'style="display:none;margin-top:12px">'
        '<div class="small">没有匹配的授权用户。</div></div>'
        '</div>'
    ).format(rows) + AUTHZ_TOOLS_SCRIPT + AUTHZ_SCOPE_SCRIPT

def admin_scripts(extra=""):
    platform_data = {key: (None if value is None else [value[0], value[1]]) for key, value in PLATFORM_API.items()}
    device_labels = {key: label for key, label in DEVICE_POOL_OPTIONS}
    scripts = COPY_SCRIPT + (
        PLATFORM_SCRIPT
        .replace("__PLATFORM_DATA__", json.dumps(platform_data))
        .replace("__PLATFORM_DEVICE_MAP__", json.dumps(PLATFORM_DEVICE_MAP))
        .replace("__DEVICE_LABELS__", json.dumps(device_labels))
    )
    scripts += (
        ACCOUNTS_SCRIPT
        .replace("__REVOKE_WARNING__", REVOKE_WARNING.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " "))
        .replace("__KICK_WARNING__", KICK_WARNING.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " "))
    )
    return scripts + PUSH_SCRIPT + GUARD_SCROLL_SCRIPT + GUARD_DECISION_SCRIPT + TG_MINIAPP_SCRIPT + extra


def fill_platform_content(content, settings, viewer_tgid=None):
    # 保存的自定义 API 只回填给主人/密码登录；授权用户打开添加账号页
    # 时输入框留空，看不到主人的 API_ID/API_HASH。
    selected_platform = settings.get("platform", "desktop")
    platform_options = platform_options_html(selected_platform)
    _show_api = (viewer_tgid is None or viewer_tgid == 0
                 or viewer_tgid == _panel_owner_id())
    safe_api_id = html_escape(str(settings.get("api_id", "")), quote=True) if selected_platform == "custom" and _show_api else ""
    safe_api_hash = html_escape(str(settings.get("api_hash", "")), quote=True) if selected_platform == "custom" and _show_api else ""
    allowed_devices = PLATFORM_DEVICE_MAP.get(selected_platform, PLATFORM_DEVICE_MAP["custom"])
    default_dev = allowed_devices[0] if allowed_devices else "random"
    return (
        content
        .replace("__DEVICE_POOL_OPTIONS__", device_pool_options(default_dev, selected_platform))
        .replace("__PLATFORM_OPTIONS__", platform_options)
        .replace("__API_ID_VALUE__", safe_api_id)
        .replace("__API_HASH_VALUE__", safe_api_hash)
        .replace("__API_NOTE__",
                 '<div class="small">留空则默认使用机器主人的 API'
                 '（数值只有主人能看见）。</div>'
                 if (settings.get("platform") == "custom"
                     and settings.get("api_id")
                     and settings.get("api_hash")) else "")
    )


def admin_page(title, content, scripts="", active="", hide_sidebar=False):
    html = ADMIN_TEMPLATE
    if hide_sidebar:
        html = html.replace('<html lang="zh-CN">', '<html lang="zh-CN" class="detail">', 1)
    html = html.replace("__TITLE__", title)
    html = html.replace("__CONTENT__", content)
    html = html.replace("__NAV_BACK__", NAV_BACK_SCRIPT)
    html = html.replace("__SCRIPT__", scripts)
    html = html.replace("__STYLE__", COMMON_STYLE)
    html = html.replace("__DASH_ACTIVE__", "active" if active == "dash" else "")
    html = html.replace("__ACCOUNTS_ACTIVE__", "active" if active == "accounts" else "")
    html = html.replace("__ADD_ACTIVE__", "active" if active == "add" else "")
    html = html.replace("__DOWNLOAD_ACTIVE__", "active" if active == "download" else "")
    html = html.replace("__PHONE_ACTIVE__", "active" if active == "phone" else "")
    html = html.replace("__TWOFa_ACTIVE__", "active" if active == "twofa" else "")
    html = html.replace("__TAGS_ACTIVE__", "active" if active == "tags" else "")
    html = html.replace("__GUARD_ACTIVE__", "active" if active == "guard" else "")
    return html



def _surface_universe(surface, viewer):
    """(all phones, viewer-visible phones) for one order surface,
    in that surface's current full order."""
    if surface == "dashboard":
        pairs = [(stored_phone_digits(str(m.get("phone", "") or "")), m)
                 for m in list_accounts()]
        pairs = [(ph, m) for ph, m in pairs if ph]
        universe = [ph for ph, _m in pairs]
        visible = [ph for ph, m in pairs if _meta_visible_to(viewer, m)]
    else:
        try:
            snap_accounts = guardian.get_snapshot().get("accounts", []) or []
        except Exception:
            snap_accounts = []
        universe = [stored_phone_digits(str(a.get("phone", "") or ""))
                    for a in snap_accounts]
        universe = [ph for ph in universe if ph]
        visible = [ph for ph in universe if _phone_visible_to(viewer, ph)]
    return _ordered_phones(universe, surface), visible


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        pass

    def _client_ip(self):
        xff = self.headers.get("X-Forwarded-For", "") or ""
        hops = [h.strip() for h in xff.split(",") if h.strip()]
        if hops:
            return hops[-1]
        try:
            return self.client_address[0]
        except Exception:
            return "?"

    def _is_https(self):
        proto = (self.headers.get("X-Forwarded-Proto", "") or "").lower()
        return proto.split(",")[0].strip() == "https"

    def _security_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        if self._is_https():
            self.send_header("Strict-Transport-Security",
                             "max-age=31536000; includeSubDomains")

    def _session_cookie(self, token):
        # Secure only over HTTPS so plain-HTTP no-domain deployments
        # (docker-compose.nodomain) can still log in.
        secure = "; Secure" if self._is_https() else ""
        return ("admin_session={0}; Path=/; HttpOnly{1}; "
                "SameSite=Strict; Max-Age=2592000").format(token, secure)

    def _send_html(self, code, html, no_cache=True):
        self.send_response(code)
        self._security_headers()
        self.send_header("Content-Type", "text/html; charset=utf-8")
        if no_cache:
            self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
            self.send_header("Pragma", "no-cache")
            self.send_header("Expires", "0")
        self.end_headers()
        self.wfile.write(html.encode("utf-8"))

    def _send_json(self, obj):
        data = json.dumps(obj).encode("utf-8")
        self.send_response(200)
        self._security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _send_json_status(self, status, obj):
        """_send_json with an explicit HTTP status (the Mini App API
        returns 403/404 from handle_miniapp_api)."""
        data = json.dumps(obj).encode("utf-8")
        self.send_response(status)
        self._security_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store, no-cache, must-revalidate, max-age=0")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _redirect(self, url, cookie=None):
        self.send_response(302)
        self._security_headers()
        self.send_header("Location", url)
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()

    def _send_file(self, data, content_type, filename):
        self.send_response(200)
        self._security_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Disposition", 'attachment; filename="{0}"'.format(filename))
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _get_base_url(self):
        candidates = []
        origin = sanitize_base_url(self.headers.get("Origin", ""))
        if origin:
            candidates.append(origin)
        referer = self.headers.get("Referer", "")
        if referer:
            parsed = urlparse(referer)
            origin = sanitize_base_url("{0}://{1}".format(parsed.scheme, parsed.netloc))
            if origin:
                candidates.append(origin)
        xf_proto = header_first(self.headers.get("X-Forwarded-Proto", "")).lower()
        xf_host = header_first(self.headers.get("X-Forwarded-Host", ""))
        xf_ssl = str(self.headers.get("X-Forwarded-Ssl", "") or "").lower()
        forwarded = self.headers.get("Forwarded", "")
        if forwarded:
            first = forwarded.split(",")[0]
            proto = ""
            host = ""
            for part in first.split(";"):
                part = part.strip()
                lower = part.lower()
                if lower.startswith("proto="):
                    proto = part.split("=", 1)[1].strip().strip('"').lower()
                elif lower.startswith("host="):
                    host = part.split("=", 1)[1].strip().strip('"')
            if host:
                if proto not in ("http", "https"):
                    proto = "https" if xf_ssl == "on" else "http"
                origin = sanitize_base_url("{0}://{1}".format(proto, host))
                if origin:
                    candidates.append(origin)
        if xf_host:
            proto = xf_proto if xf_proto in ("http", "https") else ("https" if xf_ssl == "on" else "http")
            origin = sanitize_base_url("{0}://{1}".format(proto, xf_host))
            if origin:
                candidates.append(origin)
        host = header_first(self.headers.get("Host", ""))
        if host:
            proto = xf_proto if xf_proto in ("http", "https") else "http"
            origin = sanitize_base_url("{0}://{1}".format(proto, host))
            if origin:
                candidates.append(origin)
        public = []
        for item in candidates:
            parsed = urlparse(item)
            if not is_local_host(parsed.hostname):
                public.append(item)
        if public:
            return public[0]
        if candidates:
            return candidates[0]
        return "http://localhost:{0}".format(SERVER_PORT)

    def _get_admin_session_token(self):
        cookie = self.headers.get("Cookie", "")
        for item in cookie.split(";"):
            item = item.strip()
            if item.startswith("admin_session="):
                return item.split("=", 1)[1]
        return ""

    def _admin_logged_in(self):
        token = self._get_admin_session_token()
        if not token:
            return False
        with admin_sessions_lock:
            entry = admin_sessions.get(token)
            if not isinstance(entry, dict):
                return False
            if entry.get("exp", 0) <= time.time():
                admin_sessions.pop(token, None)
                _save_admin_sessions_locked()
                return False
            return True

    def _admin_session_tgid(self):
        """TGID that owns this admin session (0 = password login)."""
        with admin_sessions_lock:
            entry = admin_sessions.get(self._get_admin_session_token())
            return entry.get("tgid") if isinstance(entry, dict) else None

    def _viewer_tgid(self):
        """Viewer identity for account-visibility filtering: 0 =
        password login, else the authorized TGID. Only call on
        routes already gated by _admin_logged_in."""
        who = self._admin_session_tgid()
        return 0 if who is None else who

    def _send_bytes(self, data, content_type, cache_control=None):
        self.send_response(200)
        self._security_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        if cache_control:
            self.send_header("Cache-Control", cache_control)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/apple-touch-icon.png", "/apple-touch-icon-precomposed.png", "/icon-192.png", "/icon-512.png", "/favicon.ico"):
            self._send_bytes(ICON_PNG_BYTES, "image/png", cache_control="no-cache")
            return
        if path == "/sw.js":
            try:
                with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "sw.js"), "rb") as fh:
                    sw_bytes = fh.read()
            except OSError:
                self._send_html(404, "页面不存在")
                return
            self._send_bytes(sw_bytes, "application/javascript", cache_control="no-cache")
            return
        if path == "/api/push/vapid-key":
            self._send_json({"public_key": push.get_vapid_public_key()})
            return
        if path == "/miniapp" or path == "/miniapp/":
            # Step 2: the Mini App add-account page is served by the
            # panel itself (bot.miniapp_page, no secrets in the HTML).
            self._send_html(200, guard_bot.miniapp_page(""), no_cache=True)
            return
        if path == "/app" or path == "/app/":
            # Mini App panel entry: hands Telegram initData to
            # /api/panel-auth, which sets the admin cookie and
            # redirects to /admin. No admin login is needed here -
            # the TGID check happens in /api/panel-auth.
            self._send_html(200, MINIAPP_PANEL_HTML, no_cache=True)
            return
        if path == "/manifest.webmanifest":
            self._send_bytes(MANIFEST_BYTES, "application/manifest+json", cache_control="public, max-age=3600")
            return
        if path == "/admin/login":
            if self._admin_logged_in():
                self._redirect("/admin")
                return
            body = '''<style>html,body{height:100%;overflow:hidden}.container{position:fixed;inset:0;display:flex;align-items:center;justify-content:center;padding:16px;box-sizing:border-box}.card{width:100%;max-width:480px;margin:0}.actions button{width:100%;padding:16px;font-size:17px}</style><form method="post" action="/admin/auth">
<div class="label">密码</div>
<input type="password" name="pwd" required>
<div class="actions">
<button type="submit">登录</button>
</div>
<div id='login-err' style='color:#d94b5b'></div>
<script src="https://telegram.org/js/telegram-web-app.js"></script>
<script>
(function(){var tg=window.Telegram&&Telegram.WebApp;var d=tg&&tg.initData;if(!d)return;try{sessionStorage.setItem("tgMini","1")}catch(e){}document.querySelector('.card').style.visibility='hidden';fetch('/api/panel-auth',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:'init_data='+encodeURIComponent(d)}).then(function(r){if(r.url.slice(-6)==='/admin'){location.replace('/admin');}else{document.querySelector('.card').style.visibility='';}}).catch(function(){document.querySelector('.card').style.visibility='';});})();

document.querySelector('form').addEventListener('submit',function(e){
e.preventDefault();
var pwd=document.querySelector('input[name=pwd]').value;
var err=document.getElementById('login-err');err.textContent='';
fetch('/admin/auth',{method:'POST',headers:{'Content-Type':'application/x-www-form-urlencoded'},body:'pwd='+encodeURIComponent(pwd),credentials:'same-origin'})
.then(function(r){if(r.url.slice(-6)==='/admin'){location.replace('/admin');}else{err.textContent='\u5bc6\u7801\u9519\u8bef\u3002';}})
.catch(function(){document.querySelector('form').submit();});
});
</script>
</form>'''
            self._send_html(200, simple_page("管理员登录", body))
            return
        if path.startswith("/getcode/"):
            account_id = path.split("/getcode/", 1)[-1].strip("/")
            if not is_safe_account_id(account_id):
                self._send_html(404, "页面不存在")
                return
            meta = load_meta(account_id)
            if meta is None or not os.path.exists(session_path(account_id)):
                self._send_html(404, "页面不存在")
                return
            if self._admin_logged_in() and not _meta_visible_to(self._viewer_tgid(), meta):
                # A logged-in viewer outside this account's scope gets
                # the same 404 as a nonexistent account. (The bare
                # /getcode/<uuid> link itself stays a capability link
                # for whoever the owner copied it to.)
                self._send_html(404, "页面不存在")
                return

            async def prepare_page():
                client = await ensure_client(account_id)
                if client is None:
                    return "offline", "no_session"
                status = await check_account_status(account_id, client)
                return "active", status

            future = asyncio.run_coroutine_threadsafe(prepare_page(), main_loop)
            try:
                session_state, status = future.result(timeout=10)
            except Exception:
                session_state, status = "unknown", "timeout"
            meta = load_meta(account_id) or meta
            code = str(meta.get("latest_code", ""))
            try:
                code_ts = float(meta.get("latest_code_ts", 0) or 0)
            except Exception:
                code_ts = 0
            if code and time.time() - code_ts <= 1200:
                code_html = html_escape(code)
            else:
                code_html = "等待中…"
            twofa = str(meta.get("password_2fa", "")) or "无"
            if meta.get("allow_session_download", True):
                download_button = '<a class="button" href="/downloadsession/{0}">下载会话</a>'.format(
                    html_escape(account_id, quote=True)
                )
            else:
                download_button = ""
            if session_state == "active":
                session_text = "会话在线"
                session_class = "status ok"
            elif session_state == "offline":
                session_text = "会话离线"
                session_class = "status error"
            else:
                session_text = "会话状态未知"
                session_class = "status warn"
            status_text, status_class = get_status_display(status)
            html = (
                GETCODE_TEMPLATE
                .replace("__CODE__", code_html)
                .replace("__2FA__", html_escape(twofa))
                .replace("__ID__", html_escape(account_id, quote=True))
                .replace("__SESSION_STATUS__", html_escape(session_text))
                .replace("__SESSION_CLASS__", session_class)
                .replace("__STATUS__", html_escape(status_text))
                .replace("__STATUS_CLASS__", status_class)
                .replace("__DOWNLOAD_BUTTON__", download_button)
            )
            self._send_html(200, html, no_cache=True)
            return
        if path.startswith("/downloadsession/"):
            account_id = path.split("/downloadsession/", 1)[-1].strip("/")
            if not is_safe_account_id(account_id):
                self._send_html(404, "页面不存在")
                return
            meta = load_meta(account_id)
            if meta is None or not meta.get("allow_session_download", True):
                self._send_html(403, "会话下载已禁用。")
                return
            if self._admin_logged_in() and not _meta_visible_to(self._viewer_tgid(), meta):
                self._send_html(404, "页面不存在")
                return
            path_to_session = session_path(account_id)
            if not os.path.isfile(path_to_session):
                self._send_html(404, "页面不存在")
                return
            try:
                data, zip_name = account_zip_bytes(meta, account_id)
                self._send_file(data, "application/zip", zip_name)
            except Exception:
                self._send_html(500, "下载失败。")
            return
        if path == "/admin/phone_detect_status":
            if not self._admin_logged_in() or _viewer_scope(self._viewer_tgid()) != "all":
                self._send_json({"running": False, "finished": False, "total": 0, "done": 0, "changed": 0, "current": ""})
                return
            with PHONE_DETECT_LOCK:
                payload = {
                    "running": PHONE_DETECT_JOB["running"],
                    "total": PHONE_DETECT_JOB["total"],
                    "done": PHONE_DETECT_JOB["done"],
                    "changed": PHONE_DETECT_JOB["changed"],
                    "current": PHONE_DETECT_JOB["current"],
                    "finished": False
                }
                if not PHONE_DETECT_JOB["running"] and PHONE_DETECT_JOB["announce"]:
                    PHONE_DETECT_JOB["announce"] = False
                    payload["finished"] = True
                    payload["total"] = PHONE_DETECT_JOB["total"]
                    payload["done"] = PHONE_DETECT_JOB["done"]
                    payload["changed"] = PHONE_DETECT_JOB["changed"]
                    PHONE_DETECT_JOB["total"] = 0
                    PHONE_DETECT_JOB["done"] = 0
                    PHONE_DETECT_JOB["changed"] = 0
                    PHONE_DETECT_JOB["current"] = ""
            self._send_json(payload)
            return
        if path == "/admin/logout":
            token = self._get_admin_session_token()
            if token:
                with admin_sessions_lock:
                    admin_sessions.pop(token, None)
                    _save_admin_sessions_locked()
            self._redirect(
                "/admin/login",
                "admin_session=; Expires=Thu, 01 Jan 1970 00:00:00 GMT; Path=/; HttpOnly; SameSite=Strict"
            )
            return
        if path in (
            "/admin",
            "/admin/login_new_account",
            "/admin/import_session_page",
            "/admin/accounts",
            "/admin/add_account",
            "/admin/session_download_page",
            "/admin/phone_edit",
            "/admin/twofa_edit",
            "/admin/tags",
            "/admin/guard",
            "/admin/guard/import",
            "/admin/guard/pending-box",
            "/admin/guard/detail-pending",
            "/admin/guard/list-rows",
            "/admin/settings"
        ):
            if not self._admin_logged_in():
                self._redirect("/admin/login")
                return
            if path in ("/admin/login_new_account", "/admin/import_session_page"):
                self._redirect("/admin/add_account")
                return
            settings = load_settings()
            scripts = admin_scripts()
            if path == "/admin/add_account":
                content = fill_platform_content(
                    ADD_ACCOUNT_CONTENT.replace("__LOGIN_PANEL__", LOGIN_PANEL).replace("__IMPORT_PANEL__", IMPORT_PANEL),
                    settings, viewer_tgid=self._viewer_tgid()
                )
                self._send_html(200, admin_page("添加账号", content, scripts, "add"))
                return
            if path == "/admin/accounts":
                base_url = self._get_base_url()
                accounts = _visible_metas(self._viewer_tgid(), list_accounts())
                query = parse_qs(urlparse(self.path).query)
                selected_cc = str(get_first(query, "cc", "") or "").strip()
                selected_tag = str(get_first(query, "tag", "") or "").strip()
                counts = calling_code_counts(accounts)
                tag_counts = {}
                for meta in accounts:
                    tag = str(meta.get("tag", "") or "").strip()
                    if tag:
                        tag_counts[tag] = tag_counts.get(tag, 0) + 1
                visible = accounts
                if selected_cc and selected_cc != "all":
                    visible = [meta for meta in visible if phone_calling_code(meta.get("phone", "")) == selected_cc]
                else:
                    selected_cc = "all"
                if selected_tag and selected_tag != "all":
                    visible = [meta for meta in visible if str(meta.get("tag", "") or "").strip() == selected_tag]
                else:
                    selected_tag = "all"
                chips = '<a class="code-chip{0}" href="/admin/accounts">全部 <span class="n">({1})</span></a>'.format(
                    " active" if selected_cc == "all" and selected_tag == "all" else "",
                    len(accounts)
                )
                for code in sorted(counts.keys(), key=lambda item: (int(item) if item.isdigit() else 0, item)):
                    url = "/admin/accounts?cc={0}".format(html_escape(code, quote=True))
                    if selected_tag != "all":
                        url += "&tag=" + html_escape(selected_tag, quote=True)
                    chips += '<a class="code-chip{0}" href="{1}">+{2} <span class="n">({3})</span></a>'.format(
                        " active" if selected_cc == code else "",
                        url,
                        html_escape(code, quote=True),
                        counts[code]
                    )
                chips += '<div style="flex-basis:100%;height:0"></div><span class="small">标签：</span>'
                for tag in sorted(tag_counts.keys()):
                    url = "/admin/accounts?tag={0}".format(html_escape(tag, quote=True))
                    if selected_cc != "all":
                        url += "&cc=" + html_escape(selected_cc, quote=True)
                    chips += '<a class="code-chip{0}" href="{1}">{2} <span class="n">({3})</span></a>'.format(
                        " active" if selected_tag == tag else "",
                        url,
                        html_escape(tag),
                        tag_counts[tag]
                    )
                items = ""
                for meta in visible:
                    account_id = str(meta.get("id", ""))
                    copy_value = card_key_line(meta.get("phone", ""), base_url, account_id)
                    safe_id = html_escape(account_id, quote=True)
                    safe_phone = html_escape(display_phone(meta))
                    safe_copy = html_escape(copy_value, quote=True)
                    items += (
                        '<div class="item"><div class="item-top"><div class="item-check">'
                        '<input form="bulk-form" type="checkbox" name="account_ids" value="{0}" data-key="{1}">'
                        '<div class="item-phone">{2}</div></div><div class="item-actions">'
                        '<button type="button" data-copy="{1}" onclick="copyText(applyPageOrigin(this.dataset.copy))">复制</button>'
                        '<a class="button" href="/getcode/{0}">打开</a>'
                        '<form class="inline-form" method="post" action="/admin/kick/{0}" data-confirm="' + KICK_WARNING + '">'
                        '<button type="submit" class="danger">踢下线</button></form>'
                        '<form class="inline-form" method="post" action="/admin/revoke/{0}" data-confirm="' + REVOKE_WARNING + '">'
                        '<button type="submit" class="danger">注销</button></form>'
                        '<form class="inline-form" method="post" action="/admin/delete/{0}" data-confirm="删除此账号及其本地会话文件？">'
                        '<button type="submit">删除</button></form></div></div></div>'
                    ).format(safe_id, safe_copy, safe_phone)
                account_body = items or '<div class="panel"><div class="small">暂无账号。</div></div>'
                content = (
                    '<div class="topbar"><div><h1>账号</h1>'
                    '<div class="subtitle">复制密钥、打开接码页面、踢掉其他会话、<br>注销面板会话、删除会话，或导出所选账号。</div></div>'
                    '<div class="live"><span class="dot"></span> 服务器在线</div></div>'
                    '{2}'
                    '<div class="code-filters">{0}</div>'
                    '<form id="bulk-form" method="post" action="/admin/download_keys">'
                    '<input type="hidden" name="base_url" id="page-origin" value="">'
                    '<div class="accounts-toolbar"><div class="random-field">'
                    '<label class="select-all-row"><input type="checkbox" onchange="toggleAll(this)"> 全选</label>'
                    '<input type="number" id="random-count" min="0" step="1" placeholder="数量">'
                    '<button type="button" onclick="randomSelect()">随机选择</button></div>'
                    '<div class="actions"><button type="button" onclick="tgConfirm(&quot;确定复制所选账号的密钥吗？&quot;,function(ok){{if(ok)copySelectedKeys()}})">复制密钥</button>'
                    '<button type="submit" data-confirm="确定下载所选账号的密钥吗？" formaction="/admin/download_keys">下载密钥</button>'
                    '<button type="submit" data-confirm="确定下载所选账号的会话吗？" formaction="/admin/download_sessions_zip">下载会话</button>'
                    '<button type="submit" class="danger" data-confirm="确定踢下线所选账号的其他会话吗？" formaction="/admin/kick_selected">踢下线</button>'
                    '<button type="submit" class="danger" data-confirm="确定踢下线全部账号的其他会话吗？" formaction="/admin/kick_all">全部踢下线</button>'
                    '<button type="submit" class="danger" data-confirm="确定注销所选账号的面板会话吗？" formaction="/admin/revoke_selected">注销</button>'
                    '<button type="submit" class="danger" data-confirm="确定删除所选账号及其本地会话文件吗？" formaction="/admin/delete_selected">删除</button></div></div>'
                    '<div class="accounts-toolbar"><div class="tag-form"><input type="text" name="tag" placeholder="为所选账号批量设置标签">'
                    '<button type="submit" formaction="/admin/bulk_tag">设置标签</button></div></div></form>'
                    '<div id="account-items" class="accounts-list">{1}</div>'
                ).format(chips, account_body, _guard_pending_box_html("/admin/accounts", viewer_tgid=self._viewer_tgid()))
                self._send_html(200, admin_page("账号", content, scripts, "accounts"))
                return
            if path == "/admin/session_download_page":
                accounts = _visible_metas(self._viewer_tgid(), list_accounts())
                options = ""
                for meta in accounts:
                    account_id = str(meta.get("id", ""))
                    safe_id = html_escape(account_id, quote=True)
                    safe_phone = html_escape(display_phone(meta))
                    checked = " checked" if meta.get("allow_session_download", True) else ""
                    options += '<label class="bulk-option"><input type="checkbox" name="account_ids" value="{0}"{1}><span>{2}</span></label>'.format(safe_id, checked, safe_phone)
                bulk_body = options or '<div class="small">暂无可用账号。</div>'
                content = (
                    '<div class="topbar"><div><h1>会话下载</h1>'
                    '<div class="subtitle">选择哪些账号可以从接码页面下载会话压缩包。</div></div>'
                    '<div class="live"><span class="dot"></span> 服务器在线</div></div>'
                    '<section class="panel bulk-panel"><div class="panel-head"><div>'
                    '<div class="panel-title">下载权限</div>'
                    '<div class="panel-desc">勾选的账号保持启用。保存时将一次性应用全部选择。</div></div></div>'
                    '<form id="download-settings-form" method="post" action="/admin/save_session_download">'
                    '<label class="select-all-row"><input type="checkbox" onchange="toggleDownloadAll(this)"> 全选</label>'
                    '<div class="bulk-list">{0}</div>'
                    '<div class="bulk-actions"><button class="primary" type="submit">保存</button></div></form></section>'
                ).format(bulk_body)
                self._send_html(200, admin_page("会话下载", content, scripts, "download"))
                return
            if path == "/admin/phone_edit":
                query = parse_qs(urlparse(self.path).query)
                msg = str(get_first(query, "msg", "") or "").strip()
                accounts = _visible_metas(self._viewer_tgid(), list_accounts())
                rows = ""
                for meta in accounts:
                    account_id = str(meta.get("id", ""))
                    safe_id = html_escape(account_id, quote=True)
                    safe_phone = html_escape(display_phone(meta))
                    digits = stored_phone_digits(meta.get("phone", ""))
                    value = ("+" + digits) if digits else ""
                    rows += (
                        '<div class="tag-row"><div class="item-phone">{0}</div>'
                        '<div class="row-actions">'
                        '<input form="phone-save-form" type="text" name="phone__{1}" value="{2}" placeholder="手机号">'
                        '<form class="inline-form" method="post" action="/admin/phone_detect_one/{1}">'
                        '<button type="submit">检测</button></form>'
                        '</div></div>'
                    ).format(safe_phone, safe_id, html_escape(value, quote=True))
                body_rows = rows or '<div class="small">暂无可用账号。</div>'
                msg_block = '<div class="warn">{0}</div>'.format(html_escape(msg)) if msg else ""
                content = (
                    '<div class="topbar"><div><h1>手机号</h1>'
                    '<div class="subtitle">编辑已保存的手机号，或从 Telegram 检测真实手机号。</div></div>'
                    '<div class="live"><span class="dot"></span> 服务器在线</div></div>'
                    + msg_block +
                    '<div class="warn">注意：保存或检测会重写已保存的手机号。复制的卡密行、导出的 JSON 文件和面板中的所有显示都会使用保存的号码。手动填错号码会导致下次登录时无法正确识别重复账号。</div>'
                    '<section class="panel bulk-panel"><div class="panel-head"><div>'
                    '<div class="panel-title">真实手机号检测</div>'
                    '<div class="panel-desc">逐个连接 Telegram，当真实号码与保存的号码不一致时写入真实号码。</div></div></div>'
                    '<form method="post" action="/admin/phone_detect_bulk">'
                    '<div class="bulk-actions"><button class="primary" type="submit">检测全部真实手机号</button></div></form>'
                    '<div id="detect-box" style="display:none;margin-top:12px">'
                    '<div class="small" id="detect-label"></div>'
                    '<div style="border:1px solid var(--line);border-radius:9px;height:14px;background:var(--panel2);overflow:hidden;margin-top:6px">'
                    '<div id="detect-bar" style="height:100%;width:0%;background:var(--accent);transition:width .3s"></div>'
                    '</div></div></section>'
                    '<section class="panel"><div class="panel-head"><div>'
                    '<div class="panel-title">已保存的手机号</div>'
                    '<div class="panel-desc">一次保存写入所有行，每行也有单独的检测按钮。</div></div></div>'
                    '<form id="phone-save-form" method="post" action="/admin/save_phone"></form>'
                    '<div class="tag-list">{0}</div>'
                    '<div class="bulk-actions"><button form="phone-save-form" class="primary" type="submit">保存手机号</button></div></section>'
                ).format(body_rows)
                self._send_html(200, admin_page("手机号", content, scripts + PHONE_SCRIPT, "phone"))
                return
            if path == "/admin/twofa_edit":
                accounts = _visible_metas(self._viewer_tgid(), list_accounts())
                rows = ""
                options = ""
                for meta in accounts:
                    account_id = str(meta.get("id", ""))
                    safe_id = html_escape(account_id, quote=True)
                    safe_phone = html_escape(display_phone(meta))
                    current = html_escape(str(meta.get("password_2fa", "") or "（无）"))
                    rows += '<div class="tag-row"><div class="item-phone">{0}<div class="small">已保存的 2FA：{1}</div></div><input type="password" name="new__{2}" placeholder="此账号的新 2FA 密码"></div>'.format(safe_phone, current, safe_id)
                    options += '<label class="bulk-option"><input type="checkbox" name="twofa_ids" value="{0}"><span>{1}</span></label>'.format(safe_id, safe_phone)
                body_rows = rows or '<div class="small">暂无可用账号。</div>'
                bulk_body = options or '<div class="small">暂无可用账号。</div>'
                content = (
                    '<div class="topbar"><div><h1>2FA</h1>'
                    '<div class="subtitle">修改 Telegram 上真实的两步验证密码，或仅把已知密码保存到面板。</div></div>'
                    '<div class="live"><span class="dot"></span> 服务器在线</div></div>'
                    '<div class="warn">真实变更：「保存修改 / 应用批量修改」会使用保存的当前密码在 Telegram 服务器上更新，随后把保存的密码替换为新密码；保存的密码不正确的账号将修改失败并保留旧密码。「仅保存到面板」只把填写的值写入已保存的 2FA，不修改 Telegram 账号密码（账号已有现行密码、只是面板没存时用这个）。</div>'
                    '<section class="panel bulk-panel"><div class="panel-head"><div>'
                    '<div class="panel-title">批量修改</div>'
                    '<div class="panel-desc">为所有勾选的账号设置同一个新密码。</div></div></div>'
                    '<form method="post" action="/admin/save_twofa">'
                    '<div class="bulk-list">{0}</div>'
                    '<div class="row"><div><div class="label">勾选账号的新密码</div><input type="password" name="bulk_new" placeholder="留空则跳过批量修改"></div></div>'
                    '<div class="bulk-actions"><button class="primary" type="submit" data-confirm="确定应用批量修改吗？">应用批量修改</button></div></form></section>'
                    '<section class="panel"><div class="panel-head"><div>'
                    '<div class="panel-title">逐个修改</div>'
                    '<div class="panel-desc">填写某一行后点「保存修改」即只修改该账号；点「仅保存到面板」只写入已保存的 2FA，不改 Telegram 密码。</div></div></div>'
                    '<form method="post" action="/admin/save_twofa"><div class="tag-list">{1}</div>'
                    '<div class="bulk-actions"><button class="primary" type="submit" name="mode" value="change" data-confirm="确定保存修改吗？">保存修改</button><button type="submit" name="mode" value="save_only" data-confirm="确定仅保存到面板吗？">仅保存到面板</button></div></form></section>'
                ).format(bulk_body, body_rows)
                self._send_html(200, admin_page("2FA", content, scripts, "twofa"))
                return
            if path == "/admin/tags":
                accounts = _visible_metas(self._viewer_tgid(), list_accounts())
                rows = ""
                for meta in accounts:
                    account_id = str(meta.get("id", ""))
                    safe_id = html_escape(account_id, quote=True)
                    safe_phone = html_escape(display_phone(meta))
                    safe_tag = html_escape(str(meta.get("tag", "") or ""))
                    rows += '<div class="tag-row"><div class="item-phone">{0}</div><input type="text" name="tag__{1}" value="{2}" placeholder="标签"></div>'.format(safe_phone, safe_id, safe_tag)
                tag_body = rows or '<div class="small">暂无可用账号。</div>'
                content = (
                    '<div class="topbar"><div><h1>标签</h1>'
                    '<div class="subtitle">编辑账号标签并一次性全部保存。</div></div>'
                    '<div class="live"><span class="dot"></span> 服务器在线</div></div>'
                    '<section class="panel"><div class="panel-head"><div>'
                    '<div class="panel-title">账号标签</div>'
                    '<div class="panel-desc">一次保存写入列表中的全部标签。</div></div></div>'
                    '<form method="post" action="/admin/save_tags"><div class="tag-list">{0}</div>'
                    '<div class="bulk-actions"><button class="primary" type="submit">保存标签</button></div></form></section>'
                ).format(tag_body)
                self._send_html(200, admin_page("标签", content, scripts, "tags"))
                return
            if path == "/admin/guard/import":
                if self._viewer_tgid() not in (0, _panel_owner_id()):
                    self._send_html(403, simple_page("无权访问", "<p>只有主人可以导入迁移状态。</p>"))
                    return
                content = (
                    '<section class="panel"><div class="panel-head"><div class="panel-title">导入迁移状态</div></div>'
                    '<p class="small">把 tools/migrate_d1_to_local.mjs 导出的 guardian_state.json 上传到面板，'
                    '覆盖本地状态文件。文件里不含 session 字符串，导入后立即生效，不用重启。</p>'
                    '<form method="post" action="/admin/guard/import-state" enctype="multipart/form-data">'
                    '<input type="file" name="state" accept=".json,application/json">'
                    '<div class="actions"><button class="primary" type="submit">导入</button>'
                    '<a class="button" href="/admin/guard">取消</a></div></form></section>'
                )
                self._send_html(200, admin_page("导入迁移状态", content, scripts, "guard"))
                return
            if path == "/admin/guard/pending-box":
                q = parse_qs(urlparse(self.path).query)
                nxt = (q.get("next") or ["/admin"])[0]
                if not nxt.startswith("/admin"):
                    nxt = "/admin"
                self._send_html(200, _guard_pending_box_html(nxt, live=False, viewer_tgid=self._viewer_tgid()), no_cache=True)
                return
            if path == "/admin/guard/detail-pending":
                q = parse_qs(urlparse(self.path).query)
                acct_phone = (q.get("account") or [""])[0]
                self._send_html(200, _guard_detail_pending_fragment(acct_phone, viewer_tgid=self._viewer_tgid()), no_cache=True)
                return
            if path == "/admin/guard/list-rows":
                self._send_html(200, _guard_list_rows_fragment(viewer_tgid=self._viewer_tgid()), no_cache=True)
                return

            if path == "/admin/settings":
                content = (
                    '<div class="topbar"><div><h1>设置</h1><div class="subtitle">通知与账号</div></div></div>'
                    '<div class="panel push-panel"><div class="switch-row" style="border-top:0;margin-top:0;padding-top:0">'
                    '<div><div style="font-weight:800">推送通知</div><div class="small">新设备、验证码等告警推送到这台设备</div></div>'
                    '<label class="switch"><input type="checkbox" id="push-switch" aria-label="推送通知" onchange="togglePushSwitch(this)"><span class="slider"></span></label>'
                    '</div></div>'
                    '<div class="panel" style="margin-top:16px"><div style="font-weight:800;margin-bottom:6px">全部功能</div><a class="dock-opt" href="/admin"><span>仪表盘</span><span>›</span></a><a class="dock-opt" href="/admin/accounts"><span>账号</span><span>›</span></a><a class="dock-opt" href="/admin/add_account"><span>添加账号</span><span>›</span></a><a class="dock-opt" href="/admin/session_download_page"><span>会话下载</span><span>›</span></a><a class="dock-opt" href="/admin/phone_edit"><span>手机号</span><span>›</span></a><a class="dock-opt" href="/admin/twofa_edit"><span>2FA</span><span>›</span></a><a class="dock-opt" href="/admin/tags"><span>标签</span><span>›</span></a><a class="dock-opt" href="/admin/guard"><span>反登录</span><span>›</span></a></div>'
                    '<div class="panel logout-panel" style="margin-top:16px"><a class="button danger" href="/admin/logout">退出登录</a></div>'
                )
                self._send_html(200, admin_page("设置", content, scripts, "settings"))
                return
            if path == "/admin/guard":
                q = parse_qs(urlparse(self.path).query)
                account = (q.get("account") or [""])[0]
                confirm_remove = (q.get("confirm_remove") or [""])[0]
                notice = (q.get("notice") or [""])[0]
                if (q.get("added") or [""])[0]:
                    notice = "已提交添加保护，守护将在下次同步时接管（约 2 分钟内）。"
                content = guard_page_html(account=account, confirm_remove=confirm_remove, notice=notice, viewer_tgid=self._viewer_tgid())
                self._send_html(200, admin_page("反登录", content, scripts, "guard", hide_sidebar=bool(account)))
                return
            viewer = self._viewer_tgid()
            accounts = _visible_metas(viewer, list_accounts())
            handle_html = _drag_handle_html()
            custom_map = _load_custom_entries()
            can_edit_custom = _viewer_scope(viewer) == "all"
            items = ""
            for meta in accounts:
                account_id = str(meta.get("id", ""))
                safe_id = html_escape(account_id, quote=True)
                safe_phone = html_escape(display_phone(meta))
                safe_masked = html_escape(mask_display_phone(meta), quote=True)
                search_key = html_escape(
                    (stored_phone_digits(meta.get("phone", "")) + " "
                     + str(meta.get("tag", "") or "")).strip(), quote=True)
                order_key = html_escape(
                    stored_phone_digits(meta.get("phone", "")), quote=True)
                digits = stored_phone_digits(meta.get("phone", ""))
                entry_keys = custom_map.get(digits, [])
                entry_btns = ""
                for k in entry_keys:
                    label, href = _CUSTOM_ENTRY_MAP[k]
                    entry_btns += ('<a class="button" style="height:38px;display:inline-flex;align-items:center;line-height:1" href="{0}">{1}</a>'
                                   .format(html_escape(href.format(phone=digits), quote=True),
                                           html_escape(label)))
                if can_edit_custom:
                    if len(entry_keys) >= 3:
                        # Full: small square minus = edit/delete entries,
                        # stays on the same row instead of wrapping.
                        entry_btns += ('<button type="button" class="button custom-add-btn" '
                                       'data-phone="{0}" data-entries="{1}" '
                                       'title="删除或修改自定义入口" aria-label="删除或修改自定义入口" '
                                       'style="width:38px;height:38px;padding:0;display:inline-flex;'
                                       'align-items:center;justify-content:center;font-size:18px;line-height:1">－</button>'
                                       .format(html_escape(digits, quote=True),
                                               html_escape(",".join(entry_keys), quote=True)))
                    else:
                        entry_btns += ('<button type="button" class="button custom-add-btn" '
                                       'data-phone="{0}" data-entries="{1}" '
                                       'title="添加自定义入口（最多 3 个）" '
                                       'style="height:38px;display:inline-flex;align-items:center;line-height:1">＋自定义</button>'
                                       .format(html_escape(digits, quote=True),
                                               html_escape(",".join(entry_keys), quote=True)))
                items += ('<div class="item dash-account" data-search="{3}" '
                          'data-order-key="{4}"><div class="item-top">'
                          '<div class="item-phone dash-phone" data-full="{0}" data-masked="{2}">{0}</div>'
                          '<div class="item-actions" style="flex-wrap:nowrap"><a class="button" style="height:38px;display:inline-flex;align-items:center;line-height:1" href="/getcode/{1}">打开</a>'
                          + entry_btns + '</div></div>'
                          + handle_html + '</div>'
                          ).format(safe_phone, safe_id, safe_masked, search_key,
                                   order_key)
            account_body = items or '<div class="panel"><div class="small">暂无账号。</div></div>'
            tri_button = ""
            if len(accounts) > 5:
                tri_button = ('<button class="dash-tool" type="button" id="dash-expand-btn" '
                              'aria-expanded="false" title="展开全部" aria-label="展开或收起账号列表">'
                              + DASH_ICON_TRI + '</button>')
            content = (
                '<div class="topbar"><div><h1>仪表盘</h1>'
                '<div class="subtitle">Telegram 账号与会话管理</div></div>'
                '<div class="live"><span class="dot"></span> 服务器在线</div></div>'
                '<div class="stats"><div class="stat"><div class="label">账号总数</div>'
                '<div class="stat-value">{0}</div></div></div>'
                '{2}'
                '<div id="dash-accounts" data-dash-count="{0}">'
                '<div class="accounts-head"><div>'
                '<div class="dash-accounts-title-row">'
                '<span class="panel-title dash-accounts-title">账号</span>'
                '<button class="dash-tool" type="button" id="dash-search-btn" title="搜索账号" aria-label="搜索账号">'
                + DASH_ICON_SEARCH + '</button>'
                '<button class="dash-tool" type="button" id="dash-eye-btn" title="脱敏显示" '
                'aria-label="切换手机号脱敏显示" aria-pressed="false">'
                '<span class="dash-eye-open">' + DASH_ICON_EYE + '</span>'
                '<span class="dash-eye-off" hidden>' + DASH_ICON_EYE_OFF + '</span></button>'
                + tri_button +
                '</div>'
                '<div class="panel-desc">打开某个账号的接码页面。</div></div>'
                '<a class="button primary" href="/admin/add_account">添加账号</a></div>'
                '<div id="dash-search-row" style="display:none;margin:0 0 12px">'
                '<div class="tag-form"><input type="text" id="dash-search-input" '
                'placeholder="按手机号或标签搜索" autocomplete="off">'
                '<button class="button" type="button" id="dash-search-clear">清除</button></div></div>'
                '<div class="accounts-list">{1}</div>'
                '<div class="panel" id="dash-search-empty" style="display:none">'
                '<div class="small">没有匹配的账号。</div></div>'
                '</div>'
            ).format(len(accounts), account_body,
                     _guard_pending_box_html(viewer_tgid=viewer)) + DRAG_SORT_SCRIPT + DASH_ACCOUNTS_SCRIPT + CUSTOM_ENTRIES_SCRIPT
            if viewer in (0, _panel_owner_id()):
                content += _panel_admins_html()
            self._send_html(200, admin_page("仪表盘", content, scripts, "dash"))
            return
        self._redirect("/admin")

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0) or 0)
        body = self.rfile.read(length) if length > 0 else b""
        path = urlparse(self.path).path
        content_type = self.headers.get("Content-Type", "")
        if "multipart/form-data" in content_type:
            fields, files = parse_multipart(body, content_type)
            data = fields
        elif "application/json" in content_type:
            try:
                data = json.loads(body.decode("utf-8", "ignore")) if body else {}
            except ValueError:
                data = {}
            files = {}
        else:
            data = parse_qs(body.decode("utf-8", "ignore")) if body else {}
            files = {}
        if path == "/admin/auth":
            ip = self._client_ip()
            wait = _login_throttle_wait(ip)
            if wait:
                page = simple_page(
                    "管理员登录",
                    '<p>尝试次数过多，请 {0} 分钟后再试。</p>'
                    '<div class="actions"><a class="button" '
                    'href="/admin/login">返回</a></div>'.format(
                        max(1, (wait + 59) // 60)))
                self._send_html(429, page)
                return
            pwd = get_first(data, "pwd", "")
            if ADMIN_PASSWORD and hmac.compare_digest(
                    str(pwd), str(ADMIN_PASSWORD)):
                _login_clear_failures(ip)
                token = _mint_admin_session(0)
                self._redirect("/admin", self._session_cookie(token))
            else:
                _login_record_failure(ip)
                page = simple_page(
                    "管理员登录",
                    '<p>密码错误。</p><div class="actions"><a class="button" href="/admin/login">返回</a></div>'
                )
                self._send_html(200, page)
            return
        if path == "/api/panel-auth":
            # Mini App panel auth: validate Telegram initData, check the
            # TGID against the panel-admin allow-list (owner always
            # allowed), then set an admin_session cookie and go to /admin.
            init_data = get_first(data, "init_data", "")
            user_id = None
            bot = guardian.BACKEND.bot if guardian.BACKEND is not None else None
            if bot is not None and init_data:
                try:
                    checked = bot.validate_init_data(init_data)
                except Exception:
                    checked = None
                if checked:
                    user_id = checked.get("user_id")
            if user_id and _is_panel_admin(user_id):
                token = _mint_admin_session(int(user_id))
                self._redirect("/admin", self._session_cookie(token))
            else:
                if user_id:
                    deny_body = '<p>这个 Telegram 账号没有面板权限。</p><p>你的 TGID 是 {0}。</p><p>请联系主人，把这个 TGID 加进授权管理列表。</p>'.format(html_escape(str(user_id)))
                else:
                    deny_body = '<p>这个 Telegram 账号没有面板权限。</p><p>请联系主人，把你的 TGID 加进授权管理列表。</p>'
                page = simple_page(
                    "\u65e0\u6743\u8bbf\u95ee",
                    deny_body
                )
                self._send_html(403, page)
            return
        if path in ("/api/auth", "/api/start", "/api/qr_start", "/api/state",
                    "/api/send_code", "/api/submit_code", "/api/submit_password",
                    "/api/qr_status", "/api/cancel"):
            # Step 2: Mini App API, served by the in-process Bot.
            # Auth is the Telegram initData / session token inside
            # handle_miniapp_api — no admin login is required here.
            bot = guardian.BACKEND.bot if guardian.BACKEND is not None else None
            if bot is None:
                self._send_json_status(403, {"ok": False, "error": "forbidden"})
                return
            headers = dict(self.headers.items()) if hasattr(self.headers, "items") else {}
            try:
                future = asyncio.run_coroutine_threadsafe(
                    bot.handle_miniapp_api(
                        path, data if isinstance(data, dict) else {}, headers),
                    main_loop)
                status, payload = future.result(timeout=30)
            except Exception:
                import logging as _logging
                _logging.getLogger(__name__).exception("miniapp api bridge failed: %s", path)
                status, payload = 500, {"ok": False, "error": "internal",
                                        "detail": "服务端出错，请稍后重试，或改用扫码登录；日志里有具体原因。"}
            self._send_json_status(status, payload)
            return
        # ---- Following POSTs all require an admin session ----
        if not self._admin_logged_in():
            self._redirect("/admin/login")
            return
        if path in ("/admin/panel-admins/add", "/admin/panel-admins/remove",
                    "/admin/panel-admins/scope"):
            # 授权管理 is owner/password-only; an authorized TGID
            # cannot grant, revoke or re-scope anyone (including
            # itself). Scope changes apply on the next request and
            # do not kick live sessions; removal still revokes them.
            who = self._admin_session_tgid()
            if who not in (0, _panel_owner_id()):
                self._send_html(403, simple_page("无权访问", "<p>只有主人可以管理授权。</p>"))
                return
            try:
                tgid = int(get_first(data, "tgid", "").strip())
            except (TypeError, ValueError):
                tgid = 0
            scope = get_first(data, "scope", "own").strip().lower()
            if scope not in PANEL_ADMIN_SCOPES:
                scope = "own"
            try:
                quota = int(get_first(data, "quota", "0").strip() or 0)
            except (TypeError, ValueError):
                quota = 0
            quota = max(0, min(999, quota))
            sustain = get_first(data, "sustain", "") == "1"
            sustain_present = get_first(data, "sustain_present", "") == "1"
            with file_lock:
                admins = _load_panel_admins()
                if path.endswith("/add"):
                    if tgid > 0 and tgid != _panel_owner_id():
                        old = next((a for a in admins
                                    if a["tgid"] == tgid), None)
                        admins = [a for a in admins if a["tgid"] != tgid]
                        admins.append({
                            "tgid": tgid, "scope": scope, "quota": quota,
                            "sustain": (sustain if sustain_present else
                                        (old.get("sustain", True)
                                         if old else True))})
                        _save_panel_admins(admins)
                elif path.endswith("/scope"):
                    if tgid and any(a["tgid"] == tgid for a in admins):
                        _save_panel_admins([
                            {"tgid": a["tgid"],
                             "scope": scope if a["tgid"] == tgid else a["scope"],
                             "quota": quota if a["tgid"] == tgid
                             else int(a.get("quota") or 0),
                             "sustain": (sustain if a["tgid"] == tgid
                                         else a.get("sustain", True))}
                            for a in admins])
                elif tgid:
                    _save_panel_admins([a for a in admins if a["tgid"] != tgid])
            if path.endswith("/remove") and tgid:
                _revoke_admin_sessions_of(tgid)
            self._redirect("/admin")
            return
        if path == "/admin/account-order":
            # Drag-to-sort save: the submitted list is the viewer's
            # full visible list from ONE surface ("dashboard" panel
            # accounts or "guard" guarded accounts — the two orders
            # are independent unless sync is on), as phone digits in
            # the new order. It is merged back into that surface's
            # full order by replacing the visible subsequence in
            # place, so accounts the viewer cannot see keep their
            # exact positions. While sync is on the other surface is
            # aligned to the new order in the same write, moving
            # only the submitted (viewer-visible) phones' slots
            # there. Anything else (unknown surface / unknown /
            # invisible / partial lists) is rejected whole, without
            # echoing any number back.
            viewer = self._viewer_tgid()
            if _viewer_scope(viewer) not in ("all", "own"):
                self._send_json_status(403, {"ok": False, "error": "forbidden"})
                return
            surface = data.get("surface") if isinstance(data, dict) else None
            if surface not in _ORDER_SURFACES:
                self._send_json_status(400, {"ok": False, "error": "bad order"})
                return
            submitted = data.get("order") if isinstance(data, dict) else None
            if (not isinstance(submitted, list)
                    or any(not isinstance(x, str) for x in submitted)):
                self._send_json_status(400, {"ok": False, "error": "bad order"})
                return
            submitted = [stored_phone_digits(x) for x in submitted]
            if (any(not x for x in submitted)
                    or len(set(submitted)) != len(submitted)):
                self._send_json_status(400, {"ok": False, "error": "bad order"})
                return
            full, visible = _surface_universe(surface, viewer)
            if set(submitted) != set(visible):
                self._send_json_status(400, {"ok": False, "error": "bad order"})
                return
            wanted = set(submitted)
            merged = []
            it = iter(submitted)
            for ph in full:
                merged.append(next(it) if ph in wanted else ph)
            with file_lock:
                orders = _load_account_orders()
                orders[surface] = merged
                if _load_order_sync():
                    other = ("guard" if surface == "dashboard"
                             else "dashboard")
                    other_full, _other_visible = _surface_universe(
                        other, viewer)
                    orders[other] = _align_order(
                        merged, other_full, movable=wanted)
                _write_account_orders(orders)
            self._send_json({"ok": True})
            return
        if path == "/admin/custom-entries":
            viewer = self._viewer_tgid()
            if _viewer_scope(viewer) != "all":
                self._send_json_status(403, {"ok": False, "error": "forbidden"})
                return
            phone = stored_phone_digits(str(data.get("phone") or "")) if isinstance(data, dict) else ""
            entries = data.get("entries") if isinstance(data, dict) else None
            if not phone or not isinstance(entries, list):
                self._send_json_status(400, {"ok": False, "error": "bad entries"})
                return
            all_phones = [stored_phone_digits(m.get("phone", ""))
                          for m in list_accounts()]
            all_phones = [ph for ph in all_phones if ph]
            if phone not in all_phones:
                self._send_json_status(400, {"ok": False, "error": "bad entries"})
                return
            synced = _save_custom_entries(phone, entries, all_phones)
            self._send_json({"ok": True, "synced": synced})
            return
        if path == "/admin/account-order-sync":
            # Double-tap on a drag handle toggles dashboard/guard
            # order sync. Global state, so only owner / password /
            # "all"-scope viewers may flip it. Turning it on aligns
            # the OTHER surface to the tapped surface's current
            # order (shared phones take the source relative order,
            # target-only phones keep their exact positions);
            # turning it off just freezes both orders as they are.
            viewer = self._viewer_tgid()
            if _viewer_scope(viewer) != "all":
                self._send_json_status(403, {"ok": False, "error": "forbidden"})
                return
            surface = data.get("surface") if isinstance(data, dict) else None
            if surface not in _ORDER_SURFACES:
                self._send_json_status(400, {"ok": False, "error": "bad surface"})
                return
            with file_lock:
                sync = not _load_order_sync()
                orders = _load_account_orders()
                if sync:
                    other = ("guard" if surface == "dashboard"
                             else "dashboard")
                    source_full, _vis = _surface_universe(surface, viewer)
                    other_full, _ovis = _surface_universe(other, viewer)
                    orders[surface] = source_full
                    orders[other] = _align_order(source_full, other_full)
                _write_account_orders(orders, sync=sync)
            self._send_json({"ok": True, "sync": sync})
            return
        if path == "/admin/guard/import-state":
            if self._viewer_tgid() not in (0, _panel_owner_id()):
                self._send_json_status(403, {"ok": False, "error": "forbidden"})
                return
            # One-time cutover import: write a D1-migrated state file
            # (produced by tools/migrate_d1_to_local.mjs) into the
            # panel volume. Admin-only (the gate above). The file holds
            # no session strings (the migration tool skips them).
            # Accepts a JSON body, or a multipart file field "state"
            # (the /admin/guard/import form).
            try:
                raw = None
                if isinstance(files, dict) and "state" in files:
                    raw = files["state"].get("content")
                if raw is not None:
                    payload = json.loads(raw.decode("utf-8"))
                else:
                    payload = data if isinstance(data, dict) else {}
                if not isinstance(payload, dict) or not payload or not all(isinstance(v, str) for v in payload.values()):
                    raise ValueError("state must be a flat {key: string} object")
                dest = os.environ.get("GUARDIAN_STATE_PATH") or os.path.join(SESSIONS_DIR, "guardian_state.json")
                tmp = dest + ".tmp.import"
                with open(tmp, "w", encoding="utf-8") as fh:
                    fh.write(json.dumps({k: payload[k] for k in sorted(payload)}, ensure_ascii=False, indent=2) + "\n")
                os.replace(tmp, dest)
                # The backend caches state in memory: reload it so the
                # imported state is live immediately, no restart needed.
                be = guardian.BACKEND
                if be is not None and getattr(be, "state", None) is not None:
                    be.state.reload()
                try:
                    guardian.refresh_pending()
                except Exception:
                    pass
                self._send_json({"ok": True, "keys": len(payload)})
            except Exception as exc:
                self._send_json_status(400, {"ok": False, "error": str(exc)})
            return
        if path == "/admin/guard/refresh":
            phone = get_first(data, "phone", "").strip()
            if phone and not _phone_visible_to(self._viewer_tgid(), phone):
                phone = ""
            try:
                guardian.refresh_pending()
            except Exception:
                pass
            self._redirect("/admin/guard?account=" + quote(phone) if phone else "/admin/guard")
            return
        if path == "/admin/guard/probe":
            phone = get_first(data, "phone", "").strip()
            if phone and not _phone_visible_to(self._viewer_tgid(), phone):
                self._send_html(200, _guard_error_page("操作失败，请重试。", viewer_tgid=self._viewer_tgid()))
                return
            notice = "探测失败，请重试。"
            if phone:
                try:
                    fut = asyncio.run_coroutine_threadsafe(guardian.probe_flood_now(phone), main_loop)
                    r = fut.result(timeout=30) or {}
                    notice = ("探测完成：Flood 已解除，验证码能正常发送。" if r.get("lifted")
                              else "探测完成：Flood 还在，" + str(r.get("detail") or "验证码请求仍被限制") + "。")
                except Exception:
                    pass
            dest = "/admin/guard?account=" + quote(phone) if phone else "/admin/guard"
            self._redirect(dest + ("&" if phone else "?") + "notice=" + quote(notice))
            return
        if path == "/admin/guard/manual-flood":
            phone = get_first(data, "phone", "").strip()
            if phone and not _phone_visible_to(self._viewer_tgid(), phone):
                self._send_html(200, _guard_error_page("操作失败，请重试。", viewer_tgid=self._viewer_tgid()))
                return
            if phone:
                try:
                    asyncio.run_coroutine_threadsafe(guardian.manual_flood_now(phone), main_loop)
                except Exception:
                    pass
            self._redirect("/admin/guard?account=" + quote(phone) if phone else "/admin/guard")
            return
        if path == "/admin/guard/decision":
            phone = get_first(data, "phone", "").strip()
            if phone and not _phone_visible_to(self._viewer_tgid(), phone):
                self._send_html(200, _guard_error_page("操作失败，请重试。", viewer_tgid=self._viewer_tgid()))
                return
            kind = get_first(data, "kind", "").strip()
            if phone and kind in ("device_allow", "device_revoke"):
                h = get_first(data, "hash", "").strip()
                if h:
                    try:
                        asyncio.run_coroutine_threadsafe(
                            guardian.decide_device(phone, h, "allow" if kind == "device_allow" else "revoke"), main_loop)
                    except Exception:
                        pass
            elif phone and kind in ("reset_allow", "reset_cancel"):
                ev = get_first(data, "event", "").strip()
                if ev:
                    try:
                        asyncio.run_coroutine_threadsafe(
                            guardian.decide_reset(
                                phone, ev,
                                "allow" if kind == "reset_allow" else "cancel"),
                            main_loop)
                    except Exception:
                        pass
            elif phone and kind in ("code_allow", "code_deny_2fa",
                                    "code_deny_invalidate"):
                ev = get_first(data, "event", "").strip()
                if ev:
                    mode = {"code_allow": "allow", "code_deny_2fa": "deny_2fa",
                            "code_deny_invalidate": "deny_invalidate"}[kind]
                    try:
                        asyncio.run_coroutine_threadsafe(guardian.decide_code(phone, ev, mode), main_loop)
                    except Exception:
                        pass
            # Fire-and-forget above: the decision runs on the panel
            # loop while the page redirects at once. The live pending
            # box polls the fresh state every 1 s and shows the
            # decided badge as soon as the freeze lands.
            try:
                guardian.refresh_pending()
            except Exception:
                pass
            nxt = get_first(data, "next", "").strip()
            if nxt.startswith("/admin"):
                self._redirect(nxt)
            else:
                self._redirect("/admin/guard?account=" + quote(phone) if phone else "/admin/guard")
            return
        if path == "/admin/guard/revoke-session":
            phone = get_first(data, "phone", "").strip()
            if phone and not _phone_visible_to(self._viewer_tgid(), phone):
                self._send_html(200, _guard_error_page("操作失败，请重试。", viewer_tgid=self._viewer_tgid()))
                return
            h = get_first(data, "hash", "").strip()
            notice = ""
            if phone and h:
                try:
                    fut = asyncio.run_coroutine_threadsafe(
                        guardian.revoke_trusted_session(phone, h), main_loop)
                    ok = fut.result(timeout=15)
                    notice = "已退出该设备的登录。" if ok else "退出失败，请重试。"
                except Exception:
                    notice = "退出失败，请重试。"
            if phone:
                dest = "/admin/guard?account=" + quote(phone)
                if notice:
                    dest += "&notice=" + quote(notice)
            else:
                dest = "/admin/guard"
            self._redirect(dest)
            return
        if path == "/admin/guard/settings":
            # Auto times (seconds; a unit suffix like 5m / 1h is allowed)
            # or the alerts switch, via the Worker's /guard-settings.
            phone = get_first(data, "phone", "").strip()
            if phone and not _phone_visible_to(self._viewer_tgid(), phone):
                self._send_html(200, _guard_error_page("操作失败，请重试。", viewer_tgid=self._viewer_tgid()))
                return
            field = get_first(data, "field", "").strip()
            err = None
            notice = ""
            if not phone or field not in ("auto_code_after", "auto_revoke_after",
                                          "auto_reset_after",
                                          "alerts_enabled", "code_scheme", "reset_defaults",
                                          "code_unsync"):
                err = "请求无效。"
            elif field == "reset_defaults":
                try:
                    ok = guardian.BACKEND.update_settings(phone, auto_code_after=300, auto_revoke_after=300, auto_reset_after=300, code_action="invalidate", code_breaker_window_min=10, code_breaker_threshold=3, code_sync=False)
                    guardian.BACKEND.set_sustain(phone, "off")
                except Exception:
                    ok = False
                if not ok:
                    err = "恢复默认失败，请重试。"
                else:
                    notice = "已恢复默认设置。"
            elif field == "code_unsync":
                # 取消勾选立刻生效（不用点保存）：本账号和其他账号
                # 的同步勾选一起取消。
                visible = [a.get("phone") for a in
                           (guardian.get_snapshot().get("accounts", []) or [])
                           if _phone_visible_to(self._viewer_tgid(), a.get("phone"))]
                try:
                    ok = guardian.BACKEND.update_settings(
                        phone, code_sync=False, sync_phones=visible)
                except Exception:
                    ok = False
                if not ok:
                    err = "取消同步失败，请重试。"
            elif field == "code_scheme":
                # 验证码默认处理方案：处理方式 + 熔断 + 同步勾选。
                # 勾选同步时前端先弹窗确认，同意才带 sync_confirmed=1；
                # 取消则前端取消勾选，只保存本账号。
                action = get_first(data, "code_action", "").strip()
                sync_checked = get_first(data, "code_sync", "") in ("1", "on", "true")
                sync_confirmed = get_first(data, "sync_confirmed", "") == "1"
                try:
                    breaker_window = int(get_first(data, "code_breaker_window_min", ""))
                    breaker_threshold = int(get_first(data, "code_breaker_threshold", ""))
                except ValueError:
                    breaker_window = breaker_threshold = -1
                scheme_seconds = None
                if get_first(data, "seconds", "").strip():
                    scheme_seconds = parse_duration_to_seconds(
                        get_first(data, "seconds", ""))
                if action not in ("flood", "invalidate"):
                    err = "处理方式无效。"
                elif scheme_seconds is not None and not 0 <= scheme_seconds <= 3600:
                    err = "验证码倒计时要在 0–3600 秒之间（0 是紧急状态）。"
                elif not (1 <= breaker_window <= 1440):
                    err = "熔断窗口要在 1–1440 分钟之间。"
                elif not (0 <= breaker_threshold <= 20):
                    err = "熔断次数要在 0–20 之间（0 表示关闭熔断）。"
                else:
                    visible = [a.get("phone") for a in
                               (guardian.get_snapshot().get("accounts", []) or [])
                               if _phone_visible_to(self._viewer_tgid(), a.get("phone"))]
                    try:
                        ok = guardian.BACKEND.update_settings(
                            phone, auto_code_after=scheme_seconds,
                            code_action=action,
                            code_breaker_window_min=breaker_window,
                            code_breaker_threshold=breaker_threshold,
                            code_sync=bool(sync_checked and sync_confirmed),
                            sync_to_others=bool(sync_checked and sync_confirmed),
                            sync_phones=visible)
                    except Exception:
                        ok = False
                    if not ok:
                        err = "保存失败，请重试。"
                    elif scheme_seconds is not None and scheme_seconds < 30:
                        notice = ("⚠️ 风险提醒：验证码倒计时不足 30 秒，反应窗口很短。"
                                  "你自己登录时如果来不及点同意，验证码也会被自动"
                                  "失效/Flood保护，可能登不上去；填 0 更是立刻"
                                  "执行、完全没有反应时间。确定要这样用再保持这个设置。")
            elif field == "alerts_enabled":
                enabled = get_first(data, "enabled", "") in ("1", "on", "true")
                try:
                    ok = guardian.BACKEND.update_settings(phone, alerts_enabled=enabled)
                except Exception:
                    ok = False
                if not ok:
                    err = "保存失败，请重试。"
            else:
                seconds = parse_duration_to_seconds(get_first(data, "seconds", ""))
                # 三个倒计时都是 0-3600 任意秒数（0=立刻执行）。
                if seconds is None:
                    err = "时间格式不对，例如 300、5m、1h、1d，默认按秒。"
                elif not 0 <= seconds <= 3600:
                    err = ("验证码倒计时要在 0–3600 秒之间（0 是紧急状态）。"
                           if field == "auto_code_after"
                           else "请求取消倒计时要在 0–3600 秒之间（0 是一出现立刻取消）。"
                           if field == "auto_reset_after"
                           else "新设备注销倒计时要在 0–3600 秒之间（0 是一出现立刻注销）。")
                else:
                    kwargs = {field: seconds}
                    if field == "auto_code_after" and get_first(data, "code_action", ""):
                        # 上面的「保存」连方案一起存，避免刷新丢掉
                        # 下面没保存的方案改动（反之亦然）。
                        try:
                            bw = int(get_first(data, "code_breaker_window_min", ""))
                            bt = int(get_first(data, "code_breaker_threshold", ""))
                        except ValueError:
                            bw = bt = -1
                        act = get_first(data, "code_action", "").strip()
                        if act not in ("flood", "invalidate") or not (
                                1 <= bw <= 1440) or not (0 <= bt <= 20):
                            err = "方案参数无效（熔断窗口 1–1440 分钟、次数 0–20）。"
                            kwargs = None
                        else:
                            sync_on = (get_first(data, "code_sync", "") in ("1", "on", "true")
                                       and get_first(data, "sync_confirmed", "") == "1")
                            visible = [a.get("phone") for a in
                                       (guardian.get_snapshot().get("accounts", []) or [])
                                       if _phone_visible_to(self._viewer_tgid(), a.get("phone"))]
                            kwargs.update(code_action=act,
                                          code_breaker_window_min=bw,
                                          code_breaker_threshold=bt,
                                          code_sync=sync_on,
                                          sync_to_others=sync_on,
                                          sync_phones=visible)
                    try:
                        ok = (guardian.BACKEND.update_settings(phone, **kwargs)
                              if kwargs is not None else False)
                    except Exception:
                        ok = False
                    if not ok:
                        err = "保存失败，请重试。"
                    elif seconds < 30:
                        # 30 秒以下提醒一次风险：反应窗口很短，自己操作
                        # 也可能来不及确认就被自动处理。
                        notice = ("⚠️ 风险提醒：验证码倒计时不足 30 秒，反应窗口很短。"
                                  "你自己登录时如果来不及点同意，验证码也会被自动"
                                  "失效/Flood保护，可能登不上去；填 0 更是立刻"
                                  "执行、完全没有反应时间。确定要这样用再保持这个设置。"
                                  if field == "auto_code_after" else
                                  "⚠️ 风险提醒：请求取消倒计时不足 30 秒，反应窗口很短。"
                                  "你自己重置二级密码时如果来不及点同意，请求也会被自动取消；"
                                  "填 0 更是一出现立刻取消、完全没有反应时间。"
                                  "确定要这样用再保持这个设置。"
                                  if field == "auto_reset_after" else
                                  "⚠️ 风险提醒：新设备注销倒计时不足 30 秒，反应窗口很短。"
                                  "你自己刚登录的新设备如果来不及点允许，就会被自动注销，"
                                  "等于白登录；填 0 更是一出现立刻注销、完全没有反应时间。"
                                  "先等心跳同步一次再设置为零，不然自己刚登录的设备也会被踢。"
                                  "确定要这样用再保持这个设置。")
            if err:
                self._send_html(200, _guard_error_page(err, account=phone, viewer_tgid=self._viewer_tgid()))
            else:
                try:
                    guardian.refresh_pending()
                except Exception:
                    pass
                dest = "/admin/guard?account=" + quote(phone)
                if notice:
                    dest += "&notice=" + quote(notice)
                self._redirect(dest)
            return
        if path == "/admin/guard/pause":
            phone = get_first(data, "phone", "").strip()
            if phone and not _phone_visible_to(self._viewer_tgid(), phone):
                self._send_html(200, _guard_error_page("操作失败，请重试。", viewer_tgid=self._viewer_tgid()))
                return
            paused = get_first(data, "paused", "") in ("1", "on", "true")
            ok = False
            if phone:
                try:
                    ok = guardian.BACKEND.set_pause(phone, paused)
                except Exception:
                    ok = False
            if not ok:
                self._send_html(200, _guard_error_page("操作失败，请重试。", account=phone, viewer_tgid=self._viewer_tgid()))
            else:
                try:
                    guardian.refresh_pending()
                except Exception:
                    pass
                self._redirect("/admin/guard?account=" + quote(phone))
            return
        if path == "/admin/guard/sustain":
            phone = get_first(data, "phone", "").strip()
            if phone and not _phone_visible_to(self._viewer_tgid(), phone):
                self._send_html(200, _guard_error_page("操作失败，请重试。", viewer_tgid=self._viewer_tgid()))
                return
            action = get_first(data, "action", "").strip()
            err = None
            if not _sustain_allowed(self._viewer_tgid()):
                err = "你没有持续 Flood 管控权限。"
            elif not phone or action not in ("on", "off"):
                err = "请求无效。"
            elif action == "off":
                try:
                    ok = guardian.BACKEND.set_sustain(phone, "off")
                except Exception:
                    ok = False
                if not ok:
                    err = "关闭失败，请重试。"
            else:
                _m=get_first(data,"minutes","").strip(); seconds=int(_m)*60 if _m.isdigit() else parse_duration_to_seconds(get_first(data, "seconds", ""))
                count_raw = get_first(data, "count", "1").strip()
                count = int(count_raw) if count_raw.isdigit() else None
                if seconds is None:
                    err = "时间格式不对，例如 300、5m、1h、1d，默认按秒。"
                elif seconds < 600 or seconds > 86400 or seconds % 60 != 0:
                    err = "间隔最低 10 分钟，默认 30 分钟。"
                elif count is None or not 0 <= count <= 100:
                    err = "次数要在 0–100 之间（0 是循环不停）。"
                else:
                    try:
                        # 次数 0 = 循环：按间隔一直触发，直到手动关闭。
                        ok = guardian.BACKEND.set_sustain(
                            phone, "on", minutes=seconds // 60,
                            mode="loop" if count == 0 else "count",
                            total=count or 1)
                    except Exception:
                        ok = False
                    if not ok:
                        err = "开启失败，请重试。"
            if err:
                self._send_html(200, _guard_error_page(err, account=phone, viewer_tgid=self._viewer_tgid()))
            else:
                try:
                    guardian.refresh_pending()
                except Exception:
                    pass
                self._redirect("/admin/guard?account=" + quote(phone))
            return
        if path == "/admin/guard/tag":
            # Tag = the panel account's tag meta, written exactly the
            # way /admin/tags writes it (update_meta, stripped; "" clears).
            phone = get_first(data, "phone", "").strip()
            if phone and not _phone_visible_to(self._viewer_tgid(), phone):
                self._send_html(200, _guard_error_page("操作失败，请重试。", viewer_tgid=self._viewer_tgid()))
                return
            tag = get_first(data, "tag", "").strip()
            err = None
            account_id = find_account_id_by_phone(phone) if phone else None
            if not phone or not account_id:
                err = "这个账号不在面板里，无法设置标签。"
            else:
                try:
                    update_meta(account_id, tag=tag)
                except Exception:
                    err = "保存失败，请重试。"
            if err:
                self._send_html(200, _guard_error_page(err, account=phone, viewer_tgid=self._viewer_tgid()))
            else:
                try:
                    guardian.refresh_pending()
                except Exception:
                    pass
                self._redirect("/admin/guard?account=" + quote(phone))
            return
        if path == "/admin/guard/remove":
            phone = get_first(data, "phone", "").strip()
            if phone and not _phone_visible_to(self._viewer_tgid(), phone):
                self._send_html(200, _guard_error_page("操作失败，请重试。", viewer_tgid=self._viewer_tgid()))
                return
            if not phone:
                self._redirect("/admin/guard")
                return
            if get_first(data, "confirm", "") != "1":
                self._redirect("/admin/guard?account=" + quote(phone) + "&confirm_remove=" + quote(phone))
                return
            try:
                ok = guardian.BACKEND.remove_account(phone)
            except Exception:
                ok = False
            if not ok:
                self._send_html(200, _guard_error_page("删除失败，请重试。", account=phone, viewer_tgid=self._viewer_tgid()))
            else:
                try:
                    guardian.refresh_pending()
                except Exception:
                    pass
                self._redirect("/admin/guard?account=" + quote(phone))
            return
        if path == "/admin/guard/add":
            phone = get_first(data, "phone", "").strip()
            if phone and not _phone_visible_to(self._viewer_tgid(), phone):
                self._send_html(200, _guard_error_page("操作失败，请重试。", viewer_tgid=self._viewer_tgid()))
                return
            ok = False
            if phone:
                name = ""
                for meta in _visible_metas(self._viewer_tgid(), list_accounts()):
                    if stored_phone_digits(str(meta.get("phone", "") or "")) == stored_phone_digits(phone):
                        name = str(meta.get("tag", "") or "")
                        break
                try:
                    ok = guardian.BACKEND.register_account(phone, name)
                except Exception:
                    ok = False
            if not ok:
                self._send_html(200, _guard_error_page("添加保护失败，请重试。", viewer_tgid=self._viewer_tgid()))
            else:
                try:
                    guardian.refresh_pending()
                except Exception:
                    pass
                self._redirect("/admin/guard?added=1")
            return
        if path == "/api/push/subscribe":
            sub = data.get("subscription") if isinstance(data, dict) else None
            if not isinstance(sub, dict) or not sub.get("endpoint"):
                self._send_json({"ok": False, "error": "bad subscription"})
            else:
                self._send_json({"ok": bool(push.add_subscription(sub, tgid=self._viewer_tgid()))})
            return
        if path == "/api/push/unsubscribe":
            endpoint = data.get("endpoint") if isinstance(data, dict) else None
            ok = push.remove_subscription(str(endpoint)) if endpoint else False
            self._send_json({"ok": bool(ok)})
            return
        if path == "/admin/send_code":
            phone = normalize_phone_input(get_first(data, "phone", ""))
            if not phone:
                self._send_html(200, message_page("错误", "缺少手机号。"))
                return
            block = _quota_block(self._viewer_tgid(), [phone])
            if block:
                self._send_html(200, message_page(
                    "已达配额上限",
                    "你的账号配额是 {1} 个，已添加 {0} 个，不能再添加新账号。"
                    "删掉不用的账号，或让主人调高配额。".format(*block)))
                return
            tag = get_first(data, "tag", "").strip()
            platform_raw = get_first(data, "platform", "")
            api_id_raw = get_first(data, "api_id", "")
            api_hash_raw = get_first(data, "api_hash", "")
            api_id, api_hash, platform, error = parse_credentials_with_platform(
                platform_raw,
                api_id_raw,
                api_hash_raw
            )
            if error:
                self._send_html(200, message_page("错误", error))
                return
            device_pool = get_first(data, "device_pool", "random")
            device = pick_device(device_pool, platform)
            # 只有主人/密码登录添加账号时才记住 API 设置，授权用户
            # 添加不能覆盖主人保存的自定义 API。
            if self._viewer_tgid() in (0, _panel_owner_id()):
                remember_credentials(platform, api_id_raw, api_hash_raw)

            _viewer = self._viewer_tgid()
            async def _send_code():
                # 点发送验证码先注销清理旧会话再登录;仅当该号码对
                # 操作者可见(或根本没有旧会话)时才清,防授权用户
                # 注销他人会话。
                if _phone_visible_to(_viewer, phone) or \
                        not _account_ids_by_phone(phone):
                    await guardian_preclean_panel_account(phone)
                    _old_acct = guardian.ACCOUNTS.get(
                        stored_phone_digits(phone))
                    if _old_acct is not None:
                        _old_acct.authorized = False
                        _old_acct.client = None
                        _old_acct.onboard_tmp_retained = False
                tmp_base = os.path.join(SESSIONS_DIR, f"_tmp_{uuid.uuid4().hex}")
                client = create_client(tmp_base, api_id, api_hash, device)
                try:
                    await client.connect()
                    result = await client.send_code_request(phone)
                    guardian.note_panel_login_window(phone, code_sent=True)
                    old = pending_logins.get(phone)
                    if old:
                        try:
                            await old["client"].disconnect()
                        except Exception:
                            pass
                        remove_session_files(old["tmp_base"])
                    pending_logins[phone] = {
                        "added_by": self._viewer_tgid(),
                        "client": client,
                        "hash": result.phone_code_hash,
                        "api_id": api_id,
                        "api_hash": api_hash,
                        "platform": platform,
                        "device": device,
                        "tmp_base": tmp_base,
                        "tag": tag
                    }
                    return simple_page("输入验证码", f'''
<form method="post" action="/admin/verify">
<input type="hidden" name="phone" value="{html_escape(phone, quote=True)}">
<input type="hidden" name="tag" value="{html_escape(tag, quote=True)}">
<div class="label">验证码</div>
<input type="text" name="code" required>
<div class="label">两步验证密码</div>
<input type="password" name="password">
<div class="actions">
<button type="submit">验证</button>
<a class="button" href="/admin">返回</a>
</div>
</form>
''')
                except Exception as e:
                    try:
                        await client.disconnect()
                    except Exception:
                        pass
                    remove_session_files(tmp_base)
                    return message_page("错误", f"错误：{str(e)}")

            future = asyncio.run_coroutine_threadsafe(_send_code(), main_loop)
            try:
                html = future.result(timeout=30)
            except Exception as e:
                html = message_page("错误", f"超时：{str(e)}")
            self._send_html(200, html)
            return
        if path == "/admin/verify":
            phone = normalize_phone_input(get_first(data, "phone", ""))
            code = get_first(data, "code", "").strip()
            pwd = get_first(data, "password", "")
            tag = get_first(data, "tag", "").strip()
            pending = pending_logins.get(phone)
            if not pending:
                self._send_html(200, message_page("错误", "会话已过期。"))
                return
            if not tag:
                tag = str(pending.get("tag", "")).strip()

            async def _verify():
                client = pending["client"]
                tmp_base = pending["tmp_base"]
                try:
                    await client.sign_in(phone, code, phone_code_hash=pending["hash"])
                except SessionPasswordNeededError:
                    if not pwd:
                        try:
                            await client.disconnect()
                        except Exception:
                            pass
                        remove_session_files(tmp_base)
                        pending_logins.pop(phone, None)
                        return message_page("错误", "需要两步验证密码。")
                    try:
                        await client.sign_in(password=pwd)
                    except Exception as e:
                        try:
                            await client.disconnect()
                        except Exception:
                            pass
                        remove_session_files(tmp_base)
                        pending_logins.pop(phone, None)
                        return message_page("错误", f"两步验证失败：{str(e)}")
                except Exception as e:
                    try:
                        await client.disconnect()
                    except Exception:
                        pass
                    remove_session_files(tmp_base)
                    pending_logins.pop(phone, None)
                    return message_page("错误", f"验证码验证失败：{str(e)}")
                try:
                    client.session.save()
                    me = await client.get_me()
                    real_phone = getattr(me, "phone", "") or phone
                    await client.disconnect()
                except Exception as e:
                    try:
                        await client.disconnect()
                    except Exception:
                        pass
                    remove_session_files(tmp_base)
                    pending_logins.pop(phone, None)
                    return message_page("错误", f"保存会话失败：{str(e)}")
                clean_phone = stored_phone_digits(real_phone)
                existing_id = find_account_id_by_phone(clean_phone)
                account_id = existing_id or str(uuid.uuid4())
                if not is_safe_account_id(account_id):
                    account_id = str(uuid.uuid4())
                old_meta = load_meta(account_id)
                if old_meta is not None and not _meta_visible_to(
                        pending.get("added_by", 0), old_meta):
                    try:
                        await client.disconnect()
                    except Exception:
                        pass
                    remove_session_files(tmp_base)
                    pending_logins.pop(phone, None)
                    return message_page("错误", "该账号已存在，无法重复添加。")
                created_at = 0
                if old_meta:
                    try:
                        created_at = float(old_meta.get("created_at", 0) or 0)
                    except Exception:
                        created_at = 0
                if not created_at:
                    try:
                        if os.path.exists(session_path(account_id)):
                            created_at = os.path.getmtime(session_path(account_id))
                    except Exception:
                        created_at = 0
                if not created_at:
                    created_at = time.time()
                old_client = clients.pop(account_id, None)
                if old_client:
                    try:
                        await old_client.disconnect()
                    except Exception:
                        pass
                delete_account(account_id)
                try:
                    shutil.move(tmp_base + ".session", session_path(account_id))
                except Exception as e:
                    remove_session_files(tmp_base)
                    pending_logins.pop(phone, None)
                    return message_page("错误", f"移动会话文件失败：{str(e)}")
                remove_session_files(tmp_base)
                save_meta(account_id, {
                    "phone": clean_phone,
                    "api_id": pending["api_id"],
                    "api_hash": pending["api_hash"],
                    "api_platform": pending.get("platform", ""),
                    "password_2fa": pwd or str((old_meta or {}).get("password_2fa", "") or ""),
                    "latest_code": "",
                    "latest_code_ts": 0,
                    "tag": tag,
                    "created_at": created_at,
                    "last_login_at": time.time(),
                    "device": pending.get("device"),
                    "allow_session_download": True,
                    "added_by": (_account_added_by(old_meta) if old_meta
                                 else pending.get("added_by", 0))
                })
                pending_logins.pop(phone, None)
                guardian.note_panel_login_window(clean_phone, finished=True)
                return simple_page("登录成功", f'''
<p>手机号：{html_escape(clean_phone)}</p>
<p>会话文件：sessions/{html_escape(account_id)}.session</p>
<div class="actions">
<a class="button" href="/admin">返回</a>
</div>
''')

            future = asyncio.run_coroutine_threadsafe(_verify(), main_loop)
            try:
                html = future.result(timeout=60)
            except Exception as e:
                html = message_page("错误", f"超时：{str(e)}")
            self._send_html(200, html)
            return
        if path == "/admin/import_session":
            if "session_file" not in files or not files["session_file"]["content"]:
                self._send_html(200, message_page("错误", "未上传文件。"))
                return
            file_content = files["session_file"]["content"]
            upload_name = str(files["session_file"].get("filename", "") or "")
            tag_upload = get_first(data, "tag", "").strip()
            entries, error = build_import_entries(upload_name, file_content)
            if error:
                self._send_html(200, message_page("错误", error))
                return
            block = _quota_block(
                self._viewer_tgid(),
                [(e.get("parsed") or {}).get("phone", "") for e in entries])
            if block:
                self._send_html(200, message_page(
                    "已达配额上限",
                    "你的账号配额是 {1} 个，已添加 {0} 个，这次导入会超出配额，"
                    "已整批取消。删掉不用的账号，或让主人调高配额。".format(*block)))
                return

            async def _import_direct():
                lines = []
                ok_count = 0
                for entry in entries:
                    parsed = entry.get("parsed")
                    if not parsed:
                        lines.append("{0}: {1}".format(entry["name"], entry.get("error", "无效条目")))
                        continue
                    entry_api_id = parsed["api_id"]
                    entry_api_hash = str(parsed["api_hash"])
                    entry_platform = resolve_platform_by_api_id(entry_api_id)
                    device = parsed["device"]
                    result = await import_authorized_session(
                        entry["content"],
                        parsed.get("phone", ""),
                        parsed.get("password_2fa", ""),
                        tag_upload,
                        entry_api_id,
                        entry_api_hash,
                        entry_platform,
                        device,
                        added_by=self._viewer_tgid()
                    )
                    if result.get("ok"):
                        ok_count += 1
                        lines.append("{0}：已导入 {1}".format(entry["name"], result.get("phone", "")))
                    else:
                        lines.append("{0}: {1}".format(entry["name"], result.get("error", "失败")))
                body = "".join(
                    '<div class="small">{0}</div>'.format(html_escape(item))
                    for item in lines
                )
                title = "导入成功" if ok_count else "导入失败"
                return simple_page(
                    title,
                    '{0}<p>已导入 {1} 个。</p><div class="actions">'
                    '<a class="button" href="/admin/accounts">返回</a></div>'.format(
                        body, ok_count
                    )
                )

            future = asyncio.run_coroutine_threadsafe(_import_direct(), main_loop)
            try:
                html = future.result(timeout=max(60, min(300, 45 * len(entries))))
            except Exception as e:
                html = message_page("错误", "超时：{0}".format(str(e)))
            self._send_html(200, html)
            return
        if path == "/admin/save_session_download":
            selected = set(posted_account_ids(data))
            for meta in _visible_metas(self._viewer_tgid(), list_accounts()):
                account_id = str(meta.get("id", ""))
                if is_safe_account_id(account_id):
                    update_meta(account_id, allow_session_download=account_id in selected)
            self._redirect("/admin/session_download_page")
            return
        if path == "/admin/save_phone":
            for meta in _visible_metas(self._viewer_tgid(), list_accounts()):
                account_id = str(meta.get("id", ""))
                if not is_safe_account_id(account_id):
                    continue
                value = get_first(data, "phone__{0}".format(account_id), "").strip()
                update_meta(account_id, phone=stored_phone_digits(value))
            self._redirect("/admin/phone_edit")
            return
        if path == "/admin/phone_detect_bulk":
            with PHONE_DETECT_LOCK:
                if PHONE_DETECT_JOB["running"]:
                    self._redirect("/admin/phone_edit?msg=" + quote("检测正在进行中。"))
                    return
                ids = [str(m.get("id", "")) for m in _visible_metas(self._viewer_tgid(), list_accounts()) if is_safe_account_id(str(m.get("id", "")))]
                PHONE_DETECT_JOB["running"] = True
                PHONE_DETECT_JOB["announce"] = False
                PHONE_DETECT_JOB["total"] = len(ids)
                PHONE_DETECT_JOB["done"] = 0
                PHONE_DETECT_JOB["changed"] = 0
                PHONE_DETECT_JOB["current"] = ""
            if ids:
                try:
                    asyncio.run_coroutine_threadsafe(detect_job(ids), main_loop)
                except Exception:
                    with PHONE_DETECT_LOCK:
                        PHONE_DETECT_JOB["running"] = False
                        PHONE_DETECT_JOB["total"] = 0
                    self._redirect("/admin/phone_edit?msg=" + quote("启动检测失败。"))
                    return
            self._redirect("/admin/phone_edit?msg=" + quote("检测已开始。"))
            return
        if path.startswith("/admin/phone_detect_one/"):
            account_id = path.split("/admin/phone_detect_one/", 1)[-1].strip("/")
            if not is_safe_account_id(account_id) or not _account_id_visible_to(self._viewer_tgid(), account_id):
                self._redirect("/admin/phone_edit")
                return

            async def _detect_one():
                meta = load_meta(account_id)
                if meta is None:
                    return "账号不存在。"
                client = await ensure_client(account_id)
                if client is None:
                    return "会话离线。"
                try:
                    me = await client.get_me()
                except Exception as e:
                    return "检测失败：{0}".format(str(e))
                actual = stored_phone_digits(getattr(me, "phone", "") or "")
                if not actual:
                    return "Telegram 未返回手机号。"
                stored = stored_phone_digits(meta.get("phone", ""))
                if actual != stored:
                    update_meta(account_id, phone=actual)
                    return "手机号已更新为 +{0}".format(actual)
                return "保存的手机号与真实号码一致。"

            future = asyncio.run_coroutine_threadsafe(_detect_one(), main_loop)
            try:
                msg = future.result(timeout=30)
            except Exception as e:
                msg = "超时：{0}".format(str(e))
            self._redirect("/admin/phone_edit?msg=" + quote(msg))
            return
        if path == "/admin/save_twofa":
            targets = []
            bulk_new = get_first(data, "bulk_new", "")
            checked = data.get("twofa_ids", [])
            if not isinstance(checked, list):
                checked = [checked]
            for meta in _visible_metas(self._viewer_tgid(), list_accounts()):
                account_id = str(meta.get("id", ""))
                if not is_safe_account_id(account_id):
                    continue
                per_new = get_first(data, "new__{0}".format(account_id), "").strip()
                if per_new:
                    targets.append((account_id, per_new))
                elif bulk_new and str(account_id) in [str(item) for item in checked]:
                    targets.append((account_id, bulk_new))
            if not targets:
                self._redirect("/admin/twofa_edit")
                return
            if get_first(data, "mode", "") == "save_only":
                lines = []
                for account_id, new_pwd in targets:
                    meta = load_meta(account_id)
                    if meta is None:
                        lines.append("{0}：缺少元数据".format(account_id))
                        continue
                    update_meta(account_id, password_2fa=new_pwd)
                    lines.append("{0}：已仅保存到面板（未修改 Telegram 密码）".format(display_phone(meta)))
                body = "".join('<div class="small">{0}</div>'.format(html_escape(item)) for item in lines)
                self._send_html(200, simple_page(
                    "2FA 保存结果",
                    '{0}<div class="actions"><a class="button" href="/admin/twofa_edit">返回</a></div>'.format(body)
                ))
                return

            async def _change_all():
                lines = []
                for account_id, new_pwd in targets:
                    meta = load_meta(account_id)
                    if meta is None:
                        lines.append("{0}：缺少元数据".format(account_id))
                        continue
                    client = await ensure_client(account_id)
                    if client is None:
                        lines.append("{0}：会话离线".format(account_id))
                        continue
                    current = str(meta.get("password_2fa", "") or "") or None
                    try:
                        await client.edit_2fa(current_password=current, new_password=new_pwd)
                        update_meta(account_id, password_2fa=new_pwd)
                        lines.append("{0}：2FA 已修改".format(display_phone(meta)))
                    except Exception as e:
                        lines.append("{0}：失败 {1}".format(display_phone(meta), str(e)))
                body = "".join('<div class="small">{0}</div>'.format(html_escape(item)) for item in lines)
                return simple_page(
                    "2FA 修改结果",
                    '{0}<div class="actions"><a class="button" href="/admin/twofa_edit">返回</a></div>'.format(body)
                )

            future = asyncio.run_coroutine_threadsafe(_change_all(), main_loop)
            try:
                html = future.result(timeout=max(60, 30 * len(targets)))
            except Exception as e:
                html = message_page("错误", "超时：{0}".format(str(e)))
            self._send_html(200, html)
            return
        if path == "/admin/save_tags":
            for meta in _visible_metas(self._viewer_tgid(), list_accounts()):
                account_id = str(meta.get("id", ""))
                if not is_safe_account_id(account_id):
                    continue
                tag = get_first(data, "tag__{0}".format(account_id), "").strip()
                update_meta(account_id, tag=tag)
            self._redirect("/admin/tags")
            return
        if path == "/admin/bulk_tag":
            tag = get_first(data, "tag", "").strip()
            account_ids = _filter_account_ids(self._viewer_tgid(), posted_account_ids(data))
            for account_id in account_ids:
                update_meta(account_id, tag=tag)
            self._redirect("/admin/accounts")
            return
        if path == "/admin/download_keys":
            account_ids = _filter_account_ids(self._viewer_tgid(), posted_account_ids(data))
            if not account_ids:
                self._send_html(200, message_page("错误", "未选择账号。"))
                return
            base_url = sanitize_base_url(get_first(data, "base_url", "")) or self._get_base_url()
            lines = []
            for account_id in account_ids:
                meta = load_meta(account_id) or {}
                lines.append(card_key_line(meta.get("phone", ""), base_url, account_id))
            text = "\n".join(lines) + "\n"
            self._send_file(text.encode("utf-8"), "text/plain; charset=utf-8", "keys.txt")
            return
        if path == "/admin/download_sessions_zip":
            account_ids = _filter_account_ids(self._viewer_tgid(), posted_account_ids(data))
            if not account_ids:
                self._send_html(200, message_page("错误", "未选择账号。"))
                return
            data_zip = build_sessions_zip(account_ids)
            if not data_zip:
                self._send_html(200, message_page("错误", "没有可下载的会话文件。"))
                return
            self._send_file(data_zip, "application/zip", "sessions.zip")
            return
        if path in ("/admin/kick_selected", "/admin/kick_all"):
            if path == "/admin/kick_all":
                account_ids = [
                    str(m.get("id", ""))
                    for m in _visible_metas(self._viewer_tgid(), list_accounts())
                    if is_safe_account_id(str(m.get("id", "")))
                ]
            else:
                account_ids = _filter_account_ids(self._viewer_tgid(), posted_account_ids(data))
            if not account_ids:
                self._send_html(200, message_page("错误", "未选择账号。"))
                return

            async def _kick_many():
                lines = []
                for account_id in account_ids:
                    meta = load_meta(account_id)
                    client = await ensure_client(account_id)
                    if client is None:
                        lines.append("{0}：会话离线".format(display_phone(meta or {})))
                        continue
                    try:
                        await client(functions.auth.ResetAuthorizationsRequest())
                        lines.append("{0}：已踢掉其他会话".format(display_phone(meta or {})))
                    except Exception as e:
                        lines.append("{0}：失败 {1}".format(display_phone(meta or {}), str(e)))
                body = "".join('<div class="small">{0}</div>'.format(html_escape(item)) for item in lines)
                return simple_page(
                    "踢下线结果",
                    '{0}<div class="actions"><a class="button" href="/admin/accounts">返回</a></div>'.format(body)
                )

            future = asyncio.run_coroutine_threadsafe(_kick_many(), main_loop)
            try:
                html = future.result(timeout=max(60, 30 * len(account_ids)))
            except Exception as e:
                html = message_page("错误", "超时：{0}".format(str(e)))
            self._send_html(200, html)
            return
        if path.startswith("/admin/kick/"):
            account_id = path.split("/admin/kick/", 1)[-1].strip("/")
            if not is_safe_account_id(account_id) or not _account_id_visible_to(self._viewer_tgid(), account_id):
                self._redirect("/admin/accounts")
                return

            async def _kick_one():
                meta = load_meta(account_id)
                client = await ensure_client(account_id)
                if client is None:
                    return message_page("踢下线", "会话离线。")
                try:
                    await client(functions.auth.ResetAuthorizationsRequest())
                    message = "已踢掉 {0} 的所有其他会话。".format(display_phone(meta or {}))
                except Exception as e:
                    message = "踢下线失败：{0}".format(str(e))
                return simple_page(
                    "踢下线",
                    '<p>{0}</p><div class="actions"><a class="button" href="/admin/accounts">返回</a></div>'.format(
                        html_escape(message)
                    )
                )

            future = asyncio.run_coroutine_threadsafe(_kick_one(), main_loop)
            try:
                html = future.result(timeout=60)
            except Exception as e:
                html = message_page("错误", "超时：{0}".format(str(e)))
            self._send_html(200, html)
            return
        if path == "/admin/revoke_selected":
            account_ids = _filter_account_ids(self._viewer_tgid(), posted_account_ids(data))
            if not account_ids:
                self._send_html(200, message_page("错误", "未选择账号。"))
                return

            async def _revoke_many():
                lines = []
                for account_id in account_ids:
                    meta = load_meta(account_id)
                    client = clients.pop(account_id, None)
                    if client is None:
                        client = await ensure_client(account_id)
                    if client is None:
                        lines.append("{0}：会话离线，本地文件已保留".format(display_phone(meta or {})))
                        continue
                    try:
                        await client(functions.auth.LogOutRequest())
                        lines.append("{0}：面板会话已注销".format(display_phone(meta or {})))
                    except Exception as e:
                        lines.append("{0}：失败 {1}".format(display_phone(meta or {}), str(e)))
                    try:
                        await client.disconnect()
                    except Exception:
                        pass
                    delete_account(account_id)
                body = "".join('<div class="small">{0}</div>'.format(html_escape(item)) for item in lines)
                return simple_page(
                    "注销结果",
                    '{0}<div class="actions"><a class="button" href="/admin/accounts">返回</a></div>'.format(body)
                )

            future = asyncio.run_coroutine_threadsafe(_revoke_many(), main_loop)
            try:
                html = future.result(timeout=max(60, 30 * len(account_ids)))
            except Exception as e:
                html = message_page("错误", "超时：{0}".format(str(e)))
            self._send_html(200, html)
            return
        if path.startswith("/admin/revoke/"):
            account_id = path.split("/admin/revoke/", 1)[-1].strip("/")
            if not is_safe_account_id(account_id) or not _account_id_visible_to(self._viewer_tgid(), account_id):
                self._redirect("/admin/accounts")
                return

            async def _revoke_one():
                meta = load_meta(account_id)
                client = clients.pop(account_id, None)
                if client is None:
                    client = await ensure_client(account_id)
                if client is None:
                    return message_page("注销", "会话离线，服务器上没有可注销的会话。")
                try:
                    await client(functions.auth.LogOutRequest())
                    message = "已注销 {0} 的面板会话。".format(display_phone(meta or {}))
                except Exception as e:
                    message = "注销失败：{0}".format(str(e))
                try:
                    await client.disconnect()
                except Exception:
                    pass
                delete_account(account_id)
                return message_page("注销", message)

            future = asyncio.run_coroutine_threadsafe(_revoke_one(), main_loop)
            try:
                html = future.result(timeout=60)
            except Exception as e:
                html = message_page("错误", "超时：{0}".format(str(e)))
            self._send_html(200, html)
            return
        if path == "/admin/delete_selected":
            account_ids = _filter_account_ids(self._viewer_tgid(), posted_account_ids(data))
            if not account_ids:
                self._send_html(200, message_page("错误", "未选择账号。"))
                return
            for account_id in account_ids:
                client = clients.pop(account_id, None)
                if client:
                    async def cleanup(client=client, account_id=account_id):
                        try:
                            await client.disconnect()
                        except Exception:
                            pass
                        delete_account(account_id)
                    try:
                        asyncio.run_coroutine_threadsafe(cleanup(), main_loop)
                    except Exception:
                        delete_account(account_id)
                else:
                    delete_account(account_id)
            self._redirect("/admin/accounts")
            return
        if path.startswith("/admin/delete/"):
            account_id = path.split("/admin/delete/", 1)[-1].strip("/")
            if not is_safe_account_id(account_id) or not _account_id_visible_to(self._viewer_tgid(), account_id):
                self._redirect("/admin/accounts")
                return
            client = clients.pop(account_id, None)
            if client:
                async def cleanup():
                    try:
                        await client.disconnect()
                    except Exception:
                        pass
                    delete_account(account_id)
                try:
                    asyncio.run_coroutine_threadsafe(cleanup(), main_loop)
                except Exception:
                    delete_account(account_id)
            else:
                delete_account(account_id)
            self._redirect("/admin/accounts")
            return
        self._redirect("/admin")


def start_server():
    migrate_legacy_sessions()
    cleanup_temporary_sessions()
    threading.Thread(target=keepalive_worker, daemon=True).start()
    server = ThreadingHTTPServer(("0.0.0.0", SERVER_PORT), Handler)
    print(f"Server running on port {SERVER_PORT}")
    print(f"Sessions directory: {os.path.abspath(SESSIONS_DIR)}")
    server.serve_forever()


# --- TG Guardian merged monitor (step 2) ---------------------------------
# The guardian runs as a background task on main_loop, on the panel's own
# sessions (one session per account). The Cloudflare Worker is retired:
# the bot frontend (bot.py, long-polling) and all state live in-process,
# and all guardian traffic goes through the in-process GuardianBackend
# (guardian_backend.py). See guardian.py for the full port notes.
#
# Bot lifecycle (below): the polling loop runs as a supervised asyncio
# task on main_loop, gated by GUARD_BOT_POLLING=1 (off by default);
# GUARD_BOT_TAKEOVER=1 deletes the webhook exactly once at startup.
# The getUpdates offset persists in sessions/guardian_bot_offset.json.
GUARD_BOT_POLLING_ENV = "GUARD_BOT_POLLING"
GUARD_BOT_TAKEOVER_ENV = "GUARD_BOT_TAKEOVER"
GUARD_BOT_OFFSET_FILE = "guardian_bot_offset.json"
GUARD_BOT_TASK = None
GUARD_BOT_STOP = None


def _guard_bot_polling_enabled():
    """GUARD_BOT_POLLING=1 starts the bot polling loop (off by default)."""
    return os.environ.get(GUARD_BOT_POLLING_ENV, "") == "1"


def _guard_bot_takeover_enabled():
    """GUARD_BOT_TAKEOVER=1 deletes the webhook once at startup
    (explicit, off by default, never from the loop, never from tests)."""
    return os.environ.get(GUARD_BOT_TAKEOVER_ENV, "") == "1"


def _guard_bot_offset_path():
    return os.path.join(SESSIONS_DIR, GUARD_BOT_OFFSET_FILE)


def _guard_bot_load_offset():
    """Restore the persisted getUpdates offset (None = start fresh).
    A restart must not replay old updates."""
    try:
        with open(_guard_bot_offset_path(), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        off = data.get("offset")
        return int(off) if isinstance(off, int) and off > 0 else None
    except Exception:
        return None


def _guard_bot_save_offset(offset):
    """Persist the getUpdates offset atomically after every poll round."""
    if offset is None:
        return
    try:
        path = _guard_bot_offset_path()
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"offset": int(offset)}, fh)
        os.replace(tmp, path)
    except Exception:
        pass


def _guard_wake(order):
    """In-process wake for the Bot (the Bot.wake callable): enqueue the
    order for guardian_main and end the poll sleep — no Telegram round
    trip. `order` is the Worker wake-up order string
    ("kind:phone:id:ts") or "" for a bare wake-up (plain state write).
    Called from the panel loop (Bot commands, guardian reports) and
    from HTTP threads (tab POSTs via the backend); the HTTP-thread case
    schedules onto main_loop thread-safely."""
    def _apply():
        if order:
            directive = guardian.parse_directive(
                guardian.WAKEUP_MARKER + "\n" + order)
            if directive is not None:
                guardian.DIRECT_QUEUE.append(directive)
        try:
            guardian.WAKEUP.set()
        except Exception:
            pass
        try:
            guardian._onboard_wake_event().set()
        except Exception:
            pass
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is not None:
        _apply()
    else:
        try:
            main_loop.call_soon_threadsafe(_apply)
        except Exception:
            _apply()


async def _guard_bot_supervised(bot, stop_event):
    """Supervised bot polling loop: poll getUpdates forever, persist
    the offset after every round, and restart after any unexpected
    exception — a bot exception must never kill the panel."""
    offset = _guard_bot_load_offset()
    bot.offset = offset
    while not stop_event.is_set():
        try:
            while not stop_event.is_set():
                offset = await bot.poll_once(offset)
                bot.offset = offset
                if offset is not None:
                    _guard_bot_save_offset(offset)
                await asyncio.sleep(0)
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - supervise, never die
            print("TG Guardian bot loop failed, restarting in 5 s:", exc)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=5)
            except asyncio.TimeoutError:
                pass


async def _guard_bot_bootstrap(bot, stop_event):
    """Takeover (only with GUARD_BOT_TAKEOVER=1) then supervised
    polling. If the takeover fails the loop is NOT started: polling
    against a live webhook would 409-conflict, and the Worker stays
    live until the cutover's step 5, so staying on it is the safe
    state."""
    if _guard_bot_takeover_enabled():
        try:
            await bot.takeover()
            print("TG Guardian bot: webhook deleted (takeover).")
        except Exception as exc:  # noqa: BLE001
            print("TG Guardian bot takeover failed, polling not started:", exc)
            return
    try:
        await bot.ensure_menu()
        print('TG Guardian bot menu updated:', bot.miniapp_panel_url())
    except Exception as exc:  # noqa: BLE001
        print('TG Guardian bot ensure_menu failed:', exc)
    await _guard_bot_supervised(bot, stop_event)


def start_guard_bot():
    """Start the step-2 bot loop on main_loop when GUARD_BOT_POLLING=1.
    Returns the task, or None when polling is off / no bot is
    configured. Never raises."""
    global GUARD_BOT_TASK, GUARD_BOT_STOP
    if not _guard_bot_polling_enabled():
        return None
    backend = guardian.BACKEND
    bot = getattr(backend, "bot", None) if backend is not None else None
    if bot is None:
        print("TG Guardian bot polling requested but no bot is configured (BOT_TOKEN?).")
        return None
    try:
        if GUARD_BOT_TASK is not None and not GUARD_BOT_TASK.done():
            return GUARD_BOT_TASK
        GUARD_BOT_STOP = asyncio.Event()
        GUARD_BOT_TASK = main_loop.create_task(
            _guard_bot_bootstrap(bot, GUARD_BOT_STOP))
        return GUARD_BOT_TASK
    except Exception as exc:  # noqa: BLE001
        print("TG Guardian bot failed to start:", exc)
        return None


def _guard_bot_wire_wake():
    """Wire the in-process wake: the Bot's wake callable becomes the
    guardian wake handler, and the backend schedules its bot calls on
    main_loop. Safe to call when no bot is configured (no-op)."""
    backend = guardian.BACKEND
    bot = getattr(backend, "bot", None) if backend is not None else None
    if bot is not None:
        bot.wake = _guard_wake
    if backend is not None:
        backend.loop = main_loop


def _guard_bot_health_line():
    """Bot health for the guard tab (step 2): polling mode + last
    getUpdates outcome. The bot frontend lives in-process now — there
    is no Worker or webhook any more."""
    backend = guardian.BACKEND
    bot = getattr(backend, "bot", None) if backend is not None else None
    if bot is None:
        return "未启用（未设置 BOT_TOKEN）"
    if not _guard_bot_polling_enabled():
        return "轮询未开启（设 GUARD_BOT_POLLING=1 开启）"
    ok = getattr(bot, "last_poll_ok", None)
    err = getattr(bot, "last_poll_error", None)
    if ok:
        return "轮询中 · 上次拉取 {0}".format(_guard_time(ok))
    if err:
        return "轮询中 · 上次拉取失败 {0}".format(_guard_time(err))
    return "轮询中 · 尚未拉取"


def _guard_time(epoch):
    """Epoch seconds -> 'MM-DD HH:MM' in Asia/Taipei, '' when 0/None."""
    try:
        ts = float(epoch or 0)
    except (TypeError, ValueError):
        return ""
    if ts <= 0:
        return ""
    return fmt_time_taipei(ts)


_DURATION_RE = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*([smhdSMHD]?)\s*$")


def parse_duration_to_seconds(text):
    """'300' / '300s' / '5m' / '1h' / '1d' -> seconds (int), or None
    when unparsable. A bare number defaults to seconds; the unit is
    case-insensitive; surrounding spaces are allowed."""
    if text is None:
        return None
    m = _DURATION_RE.match(str(text))
    if not m:
        return None
    try:
        value = float(m.group(1))
    except ValueError:
        return None
    mult = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}[m.group(2).lower()]
    seconds = value * mult
    if seconds != int(seconds) or seconds < 0:
        return None
    return int(seconds)


def _guard_sustain_line(sustain):
    """Sustain record -> the Worker's own status wording (sustainLine):
    已关闭 / 已开启，<下次> 触发（X 分钟）/ 循环 / 选择次数."""
    if not sustain:
        return "已关闭"
    minutes = sustain.get("minutes")
    trigger = ""
    if sustain.get("trigger_at"):
        try:
            trigger = _guard_time(datetime.fromisoformat(
                str(sustain.get("trigger_at")).replace("Z", "+00:00")).timestamp())
        except (ValueError, TypeError):
            trigger = ""
    mode = sustain.get("mode") or "once"
    if mode == "loop":
        line = "已开启，每 {0} 分钟触发一次（循环）".format(minutes)
        return line + ("<br><span style=\"margin-left:5.5em\">下次 {0} 触发</span>".format(trigger) if trigger else "")
    if mode == "count":
        line = "已开启，每 {0} 分钟触发一次（还剩 {1} 次，共 {2} 次）".format(
            minutes, sustain.get("remaining"), sustain.get("total"))
        return line + ("<br><span style=\"margin-left:5.5em\">下次 {0} 触发</span>".format(trigger) if trigger else "")
    if trigger:
        return "已开启，{0} 触发（{1} 分钟）".format(trigger, minutes)
    return "已开启（{0} 分钟）".format(minutes)


def _guard_time_form_html(phone, safe_phone, field, seconds):
    """Seconds input for one auto time (prefilled plain seconds).

    The code-countdown form also carries the scheme fields below it
    (filled from the scheme form by JS on submit), so pressing either
    保存 or 保存方案 saves countdown + scheme together and neither
    button discards the other's unsaved edits on reload."""
    value = "" if seconds is None else str(seconds)
    extra = ""
    onsubmit = ""
    if field == "auto_code_after":
        extra = (
            '<input type="hidden" name="code_action" value="">'
            '<input type="hidden" name="code_breaker_window_min" value="">'
            '<input type="hidden" name="code_breaker_threshold" value="">'
            '<input type="hidden" name="code_sync" value="">'
            '<input type="hidden" name="sync_confirmed" value="">')
        onsubmit = (
            ' onsubmit="var f=document.querySelector(\'.code-scheme-form\');'
            'if(f){{var r=f.querySelector(\'input[name=code_action]:checked\');'
            'if(r)this.querySelector(\'input[name=code_action]\').value=r.value;'
            'this.querySelector(\'input[name=code_breaker_window_min]\').value='
            'f.querySelector(\'input[name=code_breaker_window_min]\').value;'
            'this.querySelector(\'input[name=code_breaker_threshold]\').value='
            'f.querySelector(\'input[name=code_breaker_threshold]\').value;'
            'var c=f.querySelector(\'input[name=code_sync]\');var self=this;'
            'if(c&&c.checked&&!self.__syncOk){{tgConfirm(\'将此方案（倒计时、处理方式、熔断）立即同步到其他账号？\',function(yes){{'
            'if(yes){{self.querySelector(\'input[name=code_sync]\').value=\'1\';'
            'self.querySelector(\'input[name=sync_confirmed]\').value=\'1\';self.__syncOk=1;self.requestSubmit();}}'
            'else{{c.checked=false;}}}});return false;}}'
            'if(c&&c.checked){{self.querySelector(\'input[name=code_sync]\').value=\'1\';'
            'self.querySelector(\'input[name=sync_confirmed]\').value=\'1\';}}}}"')
    return (
        '<form class="random-field" method="post" action="/admin/guard/settings"' + onsubmit + '>'
        '<input type="hidden" name="phone" value="{0}">'
        '<input type="hidden" name="field" value="{1}">' + extra +
        '<input type="text" name="seconds" data-time-field="{1}" value="{2}" placeholder="例如 300 / 5m / 1h，默认按秒" style="width:110px;margin:0">' +
        ('<button class="button" type="submit" style="width:74px">保存</button>' if field == "auto_code_after" else '<button class="button" type="submit" style="width:74px">保存</button>') + '</form>'
    ).format(safe_phone, field, html_escape(value, quote=True))


def _guard_account_controls_html(acct, phone, safe_phone, account_count, confirm_remove,
                                 tag="", has_panel_account=True):
    """Tag input + pause/resume + alerts toggle + remove (two-step).

    The tag writes the panel account's tag meta (the same meta-write
    path /admin/tags uses); there is no guard-side name.
    """
    paused_now = bool(acct.get("paused"))
    alerts_on = acct.get("alerts_enabled", True)
    if account_count <= 1:
        remove_html = '<span class="small">至少保留一个受保护账号。</span>'
    else:
        remove_html = (
            '<form class="inline-form" method="post" action="/admin/guard/remove" '
            'data-confirm="确定要删除吗？保护将停止，这个账号也会从面板移除（会话删除；重新添加需要重新登录）。">'
            '<input type="hidden" name="phone" value="{0}">'
            '<input type="hidden" name="confirm" value="1">'
            '<button class="danger" type="submit">删除账号</button></form>'
        ).format(safe_phone)
    tag_form = ''  # 标签统一在「标签」页管理，反登录详情不再重复
    return (
        '<div class="item-actions" style="margin:12px 0;flex-wrap:nowrap;gap:6px;justify-content:space-between;width:100%">'
        '{0}'
        '<form class="inline-form" method="post" action="/admin/guard/pause" data-confirm="{6}">'
        '<input type="hidden" name="phone" value="{1}">'
        '<input type="hidden" name="paused" value="{2}">'
        '<button class="button" type="submit">{3}</button></form>'
        '<form class="inline-form" method="post" action="/admin/guard/settings" data-confirm="{7}">'
        '<input type="hidden" name="phone" value="{1}">'
        '<input type="hidden" name="field" value="alerts_enabled">'
        '<input type="hidden" name="enabled" value="{4}">'
        '<button class="button" type="submit">{5}</button></form>'
        '<form class="inline-form" method="post" action="/admin/guard/settings" data-confirm="确定恢复默认设置吗？三个倒计时恢复 300 秒，验证码处理恢复让验证码失效，持续保护关闭。">'
        '<input type="hidden" name="phone" value="{1}">'
        '<input type="hidden" name="field" value="reset_defaults">'
        '<button class="button" type="submit">恢复默认</button></form>'
        '{8}'
        '</div>'
    ).format(tag_form, safe_phone, "0" if paused_now else "1",
             "恢复保护" if paused_now else "暂停保护",
             "0" if alerts_on else "1",
             "关闭异常告警" if alerts_on else "开启异常告警",
             "确定恢复这个账号的反登录保护吗？" if paused_now else "确定暂停这个账号的反登录保护吗？暂停期间新设备、验证码请求都不会自动处理。",
             "确定开启这个账号的异常告警吗？" if not alerts_on else "确定关闭这个账号的异常告警吗？关闭后机器人不再推送这个账号的安全异常。",
             remove_html)


def _guard_add_protection_html(guarded_phones, viewer_tgid=None):
    """Panel accounts that are not guarded yet, each with an 添加保护
    button (register_account + refresh; the guardian picks the account
    up on its next cycle)."""
    unguarded = []
    for meta in _visible_metas(viewer_tgid, list_accounts()):
        ph = stored_phone_digits(str(meta.get("phone", "") or ""))
        if ph and ph not in guarded_phones:
            unguarded.append((ph, meta))
    if not unguarded:
        return ""  # 没有待添加账号时隐藏添加保护框
    items = ""
    for ph, meta in unguarded:
        items += (
            '<div class="item"><div class="item-top"><div><div class="item-phone">{0}</div>'
            '<div class="small">接码面板里的账号，尚未受守护保护。</div></div>'
            '<div class="item-actions"><form class="inline-form" method="post" action="/admin/guard/add">'
            '<input type="hidden" name="phone" value="{1}">'
            '<button class="primary" type="submit">添加保护</button></form></div></div></div>'
        ).format(html_escape(display_phone(meta)), html_escape(ph, quote=True))
    return (
        '<section class="panel"><div class="panel-head"><div><div class="panel-title">添加保护</div>'
        '<div class="panel-desc">从面板里选一个账号交给守护保护（共用这个账号的面板会话）。</div></div></div>'
        '<div class="accounts-list">{0}</div></section>'
    ).format(items)


def _guard_error_page(message, account="", viewer_tgid=None):
    """Full 反登录 tab HTML with an inline error banner (for POST
    handlers that fail validation or a Worker save). The account keeps
    the detail view the user was on; "" re-renders the account list."""
    return admin_page("反登录", guard_page_html(account=account, error=message, viewer_tgid=viewer_tgid), admin_scripts(), "guard")


def _guard_rel_time(active_str):
    """'active' timestamp -> official-app style relative time: '刚刚' /
    'X 分钟之前' / 'X 小时之前' / 'X 天之前' / 'YYYY-MM-DD'. '' when
    the timestamp is missing or unparsable."""
    try:
        ts = datetime.fromisoformat(str(active_str or "").replace("Z", "+00:00")).timestamp()
    except (ValueError, TypeError):
        return ""
    if ts <= 0:
        return ""
    delta = time.time() - ts
    if delta < 0:
        delta = 0
    if delta < 60:
        return "刚刚"
    if delta < 3600:
        return "{} 分钟之前".format(int(delta // 60))
    if delta < 86400:
        return "{} 小时之前".format(int(delta // 3600))
    if delta < 86400 * 30:
        return "{} 天之前".format(int(delta // 86400))
    return fmt_time_taipei(ts, "%Y-%m-%d")


_APP_BUILD_RE = re.compile(r"\s*\(\d+\)\s*$")


def _guard_app_name(app):
    """'Telegram iOS 13.5 (37946)' -> 'Telegram iOS 13.5': the official
    Devices screen shows no build number."""
    return _APP_BUILD_RE.sub("", (app or "?").strip()) or "?"


def _guard_session_html(sess, phone):
    """One trusted session, Telegram Devices-screen style: device name,
    app + version, place · relative time, with a 退出 button on the
    right for every session except this device (revoking the panel's
    own session would kill the guardian). Falls back to the raw desc
    line when the stored entry has no structured fields."""
    device = sess.get("device") or "?"
    if device == "?" and not sess.get("app"):
        return '<div class="small">{0}</div>'.format(html_escape(str(sess.get("desc", ""))))
    app = _guard_app_name(sess.get("app"))
    place = ", ".join(x for x in (sess.get("country"), sess.get("region")) if x and x != "?")
    place = place or "未知"
    when = "在线" if sess.get("current") else (_guard_rel_time(sess.get("active")) or _guard_rel_time(sess.get("created")))
    meta = " · ".join(x for x in (place, when) if x)
    actions = ""
    if not sess.get("current") and sess.get("hash"):
        actions = (
            '<div class="item-actions">'
            '<form class="inline-form" method="post" action="/admin/guard/revoke-session" '
            'data-confirm="确定退出这个设备的登录吗？">'
            '<input type="hidden" name="phone" value="{0}">'
            '<input type="hidden" name="hash" value="{1}">'
            '<button class="danger" type="submit">退出</button></form></div>'
        ).format(html_escape(phone, quote=True), html_escape(str(sess.get("hash")), quote=True))
    return (
        '<div class="item"><div class="item-top" style="flex-direction:row;align-items:center;justify-content:space-between"><div>'
        '<div class="item-phone">{0}</div>'
        '<div class="small">{1}</div>'
        '<div class="small">{2}</div>'
        '</div>{3}</div></div>'
    ).format(html_escape(device), html_escape(app), html_escape(meta), actions)


def _guard_pause_text(pause_until):
    """Worker pause_until -> human text (-1 = until resumed, ms epoch)."""
    try:
        pu = int(pause_until or 0)
    except (TypeError, ValueError):
        return ""
    if pu == -1:
        return "一直暂停，直到手动恢复"
    if pu > 0:
        return "暂停到 " + fmt_time_taipei(pu / 1000)
    return ""


def _guard_panel_meta_by_phone():
    """Panel account metas keyed by digit-only phone."""
    by_phone = {}
    for meta in list_accounts():  # newest first
        ph = stored_phone_digits(str(meta.get("phone", "") or ""))
        # Duplicate metas for one phone: keep the newest, never let an
        # older duplicate overwrite it (list is sorted newest-first).
        if ph and ph not in by_phone:
            by_phone[ph] = meta
    return by_phone


def _guard_display_name(phone, meta_by_phone):
    """Guard tab display name: the panel tag if set, else the full
    phone number exactly as the code panel's account list shows it
    (format_phone_dashed). Never the Worker name, never a tail number."""
    meta = meta_by_phone.get(phone)
    tag = str((meta or {}).get("tag", "") or "").strip()
    if tag:
        return tag
    if meta is not None:
        return display_phone(meta)
    return format_phone_dashed(phone) or phone


def _guard_decided_badge(status):
    """Decided-outcome badge for a pending row (Amendment 5): the row
    keeps showing for 60 s after the decision, as a badge line with
    no buttons. Statuses: allow / deny_2fa / deny (code
    events), allow / revoke / gone (devices), frozen (freeze outcome)."""
    words = {
        "allow": "已同意",
        "deny_2fa": "已拒绝·Flood保护",
        "deny": "已拒绝·Flood保护",
        "revoke": "已拒绝",
        "gone": "已拒绝（会话已不存在）",
        "frozen": "已拒绝·已冻结",
        "deny_invalidate": "已拒绝·验证码已失效",
        "cancel": "已取消重置",
        "failed": "取消失败",
    }
    word = words.get(str(status or ""))
    if not word:
        return ""
    cls = "status ok" if status == "allow" else "status error"
    return '<span class="{0}">{1}</span>'.format(cls, html_escape(word))


def _guard_pending_box_html(next_url="/admin", live=True, viewer_tgid=None):
    """Pending box (dashboard below 账号总数， and the accounts page):
    the guardian's unhandled new devices + code events, with the same
    decision buttons as the 反登录 tab, plus decided rows (60 s, badge
    only, no buttons). The forms carry next=<page> so the user lands
    back on the page they decided from. Returns "" when the guardian
    is off or its snapshot cannot be read (the page stays as-is).
    With zero pending items it still renders as a narrow box
    showing just "无"; with items it is the full-width box.
    Live (default): the box carries id="guard-pending-box" and a
    small script polls /admin/guard/pending-box every 3 s, swapping
    the box in place when the state changes — a decision lands in
    the box within seconds, no manual refresh. live=False renders
    only the container (the fragment endpoint's response)."""
    try:
        snap = guardian.get_snapshot()
    except Exception:
        return ""
    if not snap.get("enabled"):
        return ""
    meta_by_phone = _guard_panel_meta_by_phone()
    rows = ""
    total = 0
    for acct in _sort_by_account_order(snap.get("accounts", []) or [],
                                       lambda a: a.get("phone", ""),
                                       "guard"):
        phone = str(acct.get("phone", ""))
        if not _phone_visible_to(viewer_tgid, phone):
            continue
        safe_phone = html_escape(phone, quote=True)
        name = _guard_display_name(phone, meta_by_phone)
        for dev in acct.get("pending_devices", []) or []:
            decided = str(dev.get("status") or "pending") != "pending"
            if not decided:
                total += 1
            h = str(dev.get("hash", ""))
            dev_desc = " · ".join(x for x in [
                str(dev.get("device") or "?"),
                str(dev.get("platform") or "?"),
                str(dev.get("app") or ""),
                str(dev.get("ip") or "?"),
                str(dev.get("country") or ""),
                str(dev.get("region") or ""),
            ] if x)
            detected = ""
            if dev.get("detected_at"):
                try:
                    detected = _guard_time(datetime.fromisoformat(str(dev.get("detected_at")).replace("Z", "+00:00")).timestamp())
                except ValueError:
                    detected = html_escape(str(dev.get("detected_at")))
            if decided:
                rows += (
                    '<div class="item"><div class="item-top"><div><div class="item-phone">{0} · 新设备</div>'
                    '<div class="small">{1}</div><div class="small">发现时间：{2}</div></div>'
                    '<div class="item-actions">{3}</div></div></div>'
                ).format(html_escape(name), html_escape(dev_desc), detected,
                         _guard_decided_badge(dev.get("status")))
                continue
            rows += (
                '<div class="item"><div class="item-top"><div><div class="item-phone">{0} · 新设备</div>'
                '<div class="small">{1}</div><div class="small">发现时间：{2}</div></div>'
                '<div class="item-actions">'
                '<form class="inline-form" method="post" action="/admin/guard/decision">'
                '<input type="hidden" name="phone" value="{3}"><input type="hidden" name="kind" value="device_allow">'
                '<input type="hidden" name="hash" value="{4}"><input type="hidden" name="next" value="{5}">'
                '<button class="primary" type="submit">同意</button></form>'
                '<form class="inline-form" method="post" action="/admin/guard/decision">'
                '<input type="hidden" name="phone" value="{3}"><input type="hidden" name="kind" value="device_revoke">'
                '<input type="hidden" name="hash" value="{4}"><input type="hidden" name="next" value="{5}">'
                '<button class="danger" type="submit">拒绝并踢掉</button></form>'
                '</div></div></div>'
            ).format(html_escape(name), html_escape(dev_desc), detected, safe_phone, html_escape(h, quote=True),
                     html_escape(next_url, quote=True))
        for ev in acct.get("pending_codes", []) or []:
            decided = str(ev.get("status") or "pending") != "pending"
            if not decided:
                total += 1
            event_id = str(ev.get("event_id", ""))
            detected = ""
            if ev.get("detected_at"):
                try:
                    detected = _guard_time(datetime.fromisoformat(str(ev.get("detected_at")).replace("Z", "+00:00")).timestamp())
                except ValueError:
                    detected = html_escape(str(ev.get("detected_at")))
            if decided:
                rows += (
                    '<div class="item"><div class="item-top"><div><div class="item-phone">{0} · 验证码请求</div>'
                    '<div class="small">事件 {1} · 发现时间：{2}</div></div>'
                    '<div class="item-actions">{3}</div></div></div>'
                ).format(html_escape(name), html_escape(event_id), detected,
                         _guard_decided_badge(ev.get("status")))
                continue
            rows += (
                '<div class="item"><div class="item-top"><div><div class="item-phone">{0} · 验证码请求</div>'
                '<div class="small">事件 {1} · 发现时间：{2}</div></div>'
                '<div class="item-actions">'
                '<form class="inline-form" method="post" action="/admin/guard/decision">'
                '<input type="hidden" name="phone" value="{3}"><input type="hidden" name="kind" value="code_allow">'
                '<input type="hidden" name="event" value="{4}"><input type="hidden" name="next" value="{5}">'
                '<button class="primary" type="submit">同意</button></form>'
                '<form class="inline-form" method="post" action="/admin/guard/decision">'
                '<input type="hidden" name="phone" value="{3}"><input type="hidden" name="kind" value="code_deny_invalidate">'
                '<input type="hidden" name="event" value="{4}"><input type="hidden" name="next" value="{5}">'
                '<button class="button" type="submit">作废验证码</button></form>'
                '<form class="inline-form" method="post" action="/admin/guard/decision">'
                '<input type="hidden" name="phone" value="{3}"><input type="hidden" name="kind" value="code_deny_2fa">'
                '<input type="hidden" name="event" value="{4}"><input type="hidden" name="next" value="{5}">'
                '<button class="danger" type="submit">Flood保护</button></form>'
                '</div></div></div>'
            ).format(html_escape(name), html_escape(event_id), detected, safe_phone, html_escape(event_id, quote=True),
                     html_escape(next_url, quote=True))
        for ev in acct.get("pending_resets", []) or []:
            decided = str(ev.get("status") or "pending") != "pending"
            if not decided:
                total += 1
            event_id = str(ev.get("event_id", ""))
            detected = ""
            if ev.get("detected_at"):
                try:
                    detected = _guard_time(datetime.fromisoformat(str(ev.get("detected_at")).replace("Z", "+00:00")).timestamp())
                except ValueError:
                    detected = html_escape(str(ev.get("detected_at")))
            reset_desc = " · ".join(x for x in [
                str(ev.get("location") or ""), str(ev.get("device") or "")] if x)
            if decided:
                rows += (
                    '<div class="item"><div class="item-top"><div><div class="item-phone">{0} · 请求（密码重置）</div>'
                    '<div class="small">{1}</div><div class="small">发现时间：{2}</div></div>'
                    '<div class="item-actions">{3}</div></div></div>'
                ).format(html_escape(name), html_escape(reset_desc), detected,
                         _guard_decided_badge(ev.get("status")))
                continue
            rows += (
                '<div class="item"><div class="item-top"><div><div class="item-phone">{0} · 请求（密码重置）</div>'
                '<div class="small">{1}</div><div class="small">发现时间：{2}</div></div>'
                '<div class="item-actions">'
                '<form class="inline-form" method="post" action="/admin/guard/decision">'
                '<input type="hidden" name="phone" value="{3}"><input type="hidden" name="kind" value="reset_allow">'
                '<input type="hidden" name="event" value="{4}"><input type="hidden" name="next" value="{5}">'
                '<button class="primary" type="submit">同意</button></form>'
                '<form class="inline-form" method="post" action="/admin/guard/decision">'
                '<input type="hidden" name="phone" value="{3}"><input type="hidden" name="kind" value="reset_cancel">'
                '<input type="hidden" name="event" value="{4}"><input type="hidden" name="next" value="{5}">'
                '<button class="danger" type="submit">立刻取消</button></form>'
                '</div></div></div>'
            ).format(html_escape(name), html_escape(reset_desc), detected, safe_phone,
                     html_escape(event_id, quote=True),
                     html_escape(next_url, quote=True))
    if not rows:
        # Elastic: nothing pending -> a narrow box with just 无; with
        # items the full-width box below takes over.
        inner = ('<div class="pending-empty"><span class="panel-title">待处理</span>'
                 '<span class="small">无</span></div>')
    else:
        inner = (
            '<div class="accounts-head"><div><div class="panel-title">待处理{0}</div></div>'
            '<a class="button" href="/admin/guard">去反登录</a></div>'
            '<div class="accounts-list">{1}</div>'
        ).format("（{0}）".format(total) if total else "", rows)
    box = ('<div id="guard-pending-box" data-next="{0}">{1}</div>'
           ).format(html_escape(next_url, quote=True), inner)
    if not live:
        return box
    return box + (
        '<script>(function(){var box=document.getElementById("guard-pending-box");'
        'if(!box)return;var gen=window.__tgMiniGen||0;var url="/admin/guard/pending-box?next="'
        '+encodeURIComponent(box.getAttribute("data-next")||"/admin");'
        'var iv=setInterval(function(){if((window.__tgMiniGen||0)!==gen){clearInterval(iv);return;}if(document.hidden)return;'
        'fetch(url,{credentials:"same-origin",cache:"no-store"})'
        '.then(function(r){if(!r.ok)return null;return r.text();})'
        '.then(function(html){if(!html||html===box.outerHTML)return;'
        'var t=document.createElement("div");t.innerHTML=html;'
        'var f=t.firstElementChild;if(f){box.replaceWith(f);box=f;}})'
        '.catch(function(){});},1000);})();</script>')

def _guard_list_rows_fragment(viewer_tgid=None):
    """The guard list's account rows only, for the bfcache refresh.
    Renders the full list view and slices the accounts-list container
    out, so the fragment can never drift from the page."""
    try:
        snap = guardian.get_snapshot()
    except Exception:
        return ""
    _materialize_guard_order(snap.get("accounts", []) or [])
    accounts = _sort_by_account_order(
        [a for a in (snap.get("accounts", []) or [])
         if _phone_visible_to(viewer_tgid, str(a.get("phone", "")))],
        lambda a: a.get("phone", ""), "guard")
    html = _guard_list_html(accounts, _guard_panel_meta_by_phone())
    return _extract_div_by_id(html, "guard-accounts-list")


def _extract_div_by_id(html, cid):
    """Slice one <div id=cid>...</div> out of a rendered page, by
    matching open/close div depth (the inner lists nest further divs)."""
    start = html.find('id="' + cid + '"')
    if start < 0:
        return ""
    start = html.rfind("<div", 0, start)
    if start < 0:
        return ""
    depth = 0
    i = start
    while i < len(html):
        j = html.find("<", i)
        if j < 0:
            break
        if html.startswith("</div", j):
            depth -= 1
            i = html.find(">", j) + 1
            if depth == 0:
                return html[start:i]
        elif html.startswith("<div", j):
            depth += 1
            i = html.find(">", j) + 1
        else:
            i = j + 1
    return ""


def _guard_detail_pending_fragment(phone, viewer_tgid=None):
    """The detail page's two pending lists only (devices + codes),
    for its 3 s poller. Renders the full detail view and slices the
    two containers out, so the fragment can never drift from the page."""
    if not _phone_visible_to(viewer_tgid, phone):
        return ""
    try:
        snap = guardian.get_snapshot()
    except Exception:
        return ""
    acct = None
    for a in snap.get("accounts", []) or []:
        if stored_phone_digits(str(a.get("phone", ""))) == stored_phone_digits(phone):
            if acct is None or (a.get("authorized") and not acct.get("authorized")):
                acct = a
    if acct is None:
        return ""
    html = _guard_account_detail_html(
        acct, _guard_panel_meta_by_phone(), len(snap.get("accounts", []) or []), "")
    out = ""
    for cid in ("guard-pending-devices", "guard-pending-resets",
                "guard-pending-codes", "guard-sessions"):
        out += _extract_div_by_id(html, cid)
    return out


def _guard_detail_pending_script(phone):
    """1 s poller for the detail page's pending lists: swaps the two
    containers in place when the fragment changes, so a new code or
    device appears without leaving the page. Looks the containers up
    fresh on every tick (no stale closure)."""
    return (
        '<script>(function(){var gen=window.__tgMiniGen||0;var url="/admin/guard/detail-pending?account="'
        '+encodeURIComponent("' + html_escape(phone, quote=True) + '");'
        'var iv=setInterval(function(){if((window.__tgMiniGen||0)!==gen){clearInterval(iv);return;}if(document.hidden)return;'
        'var dev=document.getElementById("guard-pending-devices");'
        'var rst=document.getElementById("guard-pending-resets");'
        'var cod=document.getElementById("guard-pending-codes");'
        'var ses=document.getElementById("guard-sessions");'
        'if(!dev||!cod)return;'
        'fetch(url,{credentials:"same-origin",cache:"no-store"})'
        '.then(function(r){if(!r.ok)return null;return r.text();})'
        '.then(function(html){if(!html)return;var t=document.createElement("div");t.innerHTML=html;'
        'var d=t.querySelector("#guard-pending-devices");var c=t.querySelector("#guard-pending-codes");'
        'var r=t.querySelector("#guard-pending-resets");'
        'var s=t.querySelector("#guard-sessions");'
        'if(d){dev.replaceWith(d);}if(c){cod.replaceWith(c);}'
        'if(r&&rst){rst.replaceWith(r);}'
        'if(s&&ses&&s.innerHTML!==ses.innerHTML){ses.replaceWith(s);}})'
        '.catch(function(){});},1000);})();</script>')


def _guard_list_scroll_script():
    """Back navigation keeps the list's scroll position: let the browser
    restore scroll automatically (scrollRestoration auto) instead of
    forcing the list to the top. The global scroll script still owns
    the submit-reload restore. List view only."""
    return ('<script>(function(){if("scrollRestoration" in history)'
            '{history.scrollRestoration="auto";}})'
            '})();</script>')


def _guard_list_refresh_script():
    """Refresh the account rows when the list is restored from bfcache
    (e.g. Back from a detail page after pausing). The bfcache snapshot
    shows the pre-action status; fetching the fresh fragment swaps the
    rows in place without a full reload (no white flash)."""
    return ('<script>(function(){'
            'function refresh(){var el=document.getElementById("guard-accounts-list");'
            'if(!el)return;'
            'fetch("/admin/guard/list-rows",{credentials:"same-origin",cache:"no-store"})'
            '.then(function(r){if(!r.ok)return null;return r.text();})'
            '.then(function(html){if(!html)return;'
            'var t=document.createElement("div");t.innerHTML=html;'
            'if(window.scrollY>0)return;var f=t.firstElementChild;if(f){el.innerHTML=f.innerHTML;''if(window.__tgGuardToolsRefresh)window.__tgGuardToolsRefresh();}})'
            '.catch(function(){});}'
            'window.addEventListener("pageshow",function(e){if(e.persisted)refresh();});'
            '})();</script>')


def _guard_list_html(accounts, meta_by_phone):
    """Account list (the tab's landing view): one row per guarded
    account — display name, status, last check, pending-count badges.
    Tapping a row opens its detail view."""
    rows = ""
    handle_html = _drag_handle_html()
    for acct in accounts:
        phone = str(acct.get("phone", ""))
        name = _guard_display_name(phone, meta_by_phone)
        if acct.get("paused"):
            status, status_class = "已暂停", "status error"
        elif acct.get("authorized"):
            status, status_class = "受保护中", "status ok"
        elif acct.get("has_client"):
            status, status_class = "会话未授权，请在面板重新登录", "status error"
        else:
            status, status_class = "面板里没有该账号的会话", "status error"
        badges = ""
        nd = len([d for d in (acct.get("pending_devices", []) or [])
                  if (d.get("status") or "pending") == "pending"])
        nc = len([e for e in (acct.get("pending_codes", []) or [])
                  if (e.get("status") or "pending") == "pending"])
        nr = len([e for e in (acct.get("pending_resets", []) or [])
                  if (e.get("status") or "pending") == "pending"])
        if nd:
            badges += '<span class="status error">待处理设备 {0}</span>'.format(nd)
        if nr:
            badges += '<span class="status error">待处理请求 {0}</span>'.format(nr)
        if nc:
            badges += '<span class="status error">待处理验证码 {0}</span>'.format(nc)
        meta = meta_by_phone.get(phone) or {}
        tag = str(meta.get("tag", "") or "").strip()
        # Masked display mirrors the dashboard format; a tagged row
        # shows its tag either way (the number is not on the card).
        masked_name = tag or mask_display_phone(meta or {"phone": phone})
        search_key = html_escape(
            (stored_phone_digits(phone) + " " + tag).strip(), quote=True)
        rows += (
            '<a class="item guard-account" data-search="{6}" data-order-key="{8}" '
            'href="/admin/guard?account={0}" '
            'style="text-decoration:none;color:inherit;display:block">'
            '<div class="item-top"><div>'
            '<div class="item-phone guard-phone" data-full="{1}" data-masked="{7}">{1}</div>'
            '<div class="small"><span class="{4}">{2}</span> · 上次检查 {3}</div></div>'
            '<div class="item-actions">{5}</div></div>'
            + handle_html + '</a>'
        ).format(html_escape(phone, quote=True),
                 html_escape(name, quote=True), html_escape(status),
                 _guard_time(acct.get("last_check")) or "—", status_class, badges,
                 search_key, html_escape(masked_name, quote=True),
                 html_escape(stored_phone_digits(phone), quote=True))
    if not rows:
        rows = '<div class="small">暂无受保护账号。</div>'
    tri_button = ""
    if len(accounts) > 5:
        tri_button = ('<button class="dash-tool" type="button" id="guard-expand-btn" '
                      'aria-expanded="false" title="展开全部" aria-label="展开或收起账号列表">'
                      + DASH_ICON_TRI + '</button>')
    return (
        '<section class="panel" id="guard-accounts" data-guard-count="{1}">'
        '<div class="panel-head"><div>'
        '<div class="dash-accounts-title-row">'
        '<span class="panel-title dash-accounts-title">受保护账号</span>'
        '<button class="dash-tool" type="button" id="guard-search-btn" title="搜索账号" aria-label="搜索账号">'
        + DASH_ICON_SEARCH + '</button>'
        '<button class="dash-tool" type="button" id="guard-eye-btn" title="脱敏显示" '
        'aria-label="切换手机号脱敏显示" aria-pressed="false">'
        '<span class="dash-eye-open">' + DASH_ICON_EYE + '</span>'
        '<span class="dash-eye-off" hidden>' + DASH_ICON_EYE_OFF + '</span></button>'
        + tri_button +
        '</div>'
        '<div class="panel-desc">点一个账号查看详情。</div></div></div>'
        '<div id="guard-search-row" style="display:none;margin:0 0 12px">'
        '<div class="tag-form"><input type="text" id="guard-search-input" '
        'placeholder="按手机号或标签搜索" autocomplete="off">'
        '<button class="button" type="button" id="guard-search-clear">清除</button></div></div>'
        '<div class="accounts-list" id="guard-accounts-list">{0}</div>'
        '<div class="panel" id="guard-search-empty" style="display:none;margin-top:12px">'
        '<div class="small">没有匹配的账号。</div></div>'
        '</section>'
    ).format(rows, len(accounts)) + DRAG_SORT_SCRIPT + GUARD_ACCOUNTS_SCRIPT


def _guard_status_color(cls):
    """Text colour for a status class ("status warn" / "status ok" /
    "status error"). Plain-text status lines use only the colour, never
    the class, so they do not pick up the .warn banner box."""
    return {"warn": "var(--warn)", "ok": "var(--success)",
            "error": "var(--danger)"}.get(
                str(cls or "").split()[-1], "var(--muted)")


def _guard_protection_status_html(acct):
    """One account's protection trigger state (detail view, between the
    Flood section and trusted sessions): at a glance whether protection
    has fired. Priority: paused / Flood frozen now / pending items /
    sustain running / normal (with the 24 h trigger count + last one)."""
    if acct.get("paused"):
        line, cls = "已暂停保护", "status warn"
        detail = _guard_pause_text(acct.get("pause_until")) or "保护已暂停，自动触发Flood保护与自动注销都不会触发。"
    else:
        frozen = acct.get("code_frozen") or {}
        active = False
        rec_at = ""
        if isinstance(frozen, dict) and frozen.get("frozen_at"):
            try:
                rec_ts = datetime.fromisoformat(
                    str(frozen.get("expected_recovery_at") or "").replace("Z", "+00:00")).timestamp()
                active = rec_ts > time.time()
                rec_at = _guard_time(rec_ts)
            except (ValueError, TypeError):
                # A frozen record with no usable recovery time still
                # means protection fired.
                active = True
        if active:
            what = {"2fa": "Flood保护"}.get(
                        str(frozen.get("mode") or ""), "已冻结")
            line, cls = "Flood 保护进行中", "status error"
            if acct.get("sustain"):
                detail = "持续保护中，一直处于保护状态。"
            else:
                detail = "登录已被冻结，预计恢复 {0}。".format(rec_at or "未知")
        else:
            pend_dev = [d for d in (acct.get("pending_devices", []) or [])
                        if (d.get("status") or "pending") == "pending"]
            pend_code = [e for e in (acct.get("pending_codes", []) or [])
                         if (e.get("status") or "pending") == "pending"]
            pend_reset = [e for e in (acct.get("pending_resets", []) or [])
                          if (e.get("status") or "pending") == "pending"]
            if pend_dev or pend_code or pend_reset:
                parts = []
                if pend_code:
                    parts.append("{0} 个验证码请求".format(len(pend_code)))
                if pend_reset:
                    parts.append("{0} 个待处理请求".format(len(pend_reset)))
                if pend_dev:
                    parts.append("{0} 个新设备".format(len(pend_dev)))
                line, cls = "有待处理事项", "status warn"
                detail = "、".join(parts) + "待确认，超时会自动处理。"
            elif acct.get("sustain"):
                line, cls = "持续保护进行中", "status ok"
                detail = _guard_sustain_line(acct.get("sustain") or {}).replace("<br>","，").replace('<span style="margin-left:5.5em">','').replace("</span>","")
            else:
                line, cls = "保护正常", "status ok"
                trigs = [t for t in (acct.get("flood_triggers", []) or [])
                         if isinstance(t, str)]
                if trigs:
                    last = ""
                    try:
                        last = _guard_time(datetime.fromisoformat(
                            str(trigs[-1]).replace("Z", "+00:00")).timestamp())
                    except ValueError:
                        last = ""
                    detail = "24 小时内触发 {0} 次{1}。".format(
                        len(trigs), "，上次 " + last if last else "")
                else:
                    detail = "24 小时内无触发。"
    return (
        '<div class="accounts-head"><div><div class="panel-title">保护状态</div></div></div>'
        '<div style="font-size:16px;font-weight:800;text-align:left;color:{2}">{0}</div>'
        '<div class="small" style="text-align:left">{1}</div>'
    ).format(html_escape(line), html_escape(detail), _guard_status_color(cls))


def _guard_account_detail_html(acct, meta_by_phone, account_count, confirm_remove,
                               viewer_tgid=None):
    """Detail view for one guarded account: status, pending devices
    and codes, trusted sessions, flood, sustain, tag, time inputs,
    pause/resume, alerts toggle, alert log. No other account renders.
    """
    phone = str(acct.get("phone", ""))
    safe_phone = html_escape(phone, quote=True)
    meta = meta_by_phone.get(phone)
    tag = str((meta or {}).get("tag", "") or "").strip()
    full_number = display_phone(meta) if meta is not None else (format_phone_dashed(phone) or phone)
    title = html_escape(_guard_display_name(phone, meta_by_phone))
    if acct.get("authorized"):
        status, status_class = "受保护中", "status ok"
    elif acct.get("has_client"):
        status, status_class = "会话未授权，请在面板重新登录", "status error"
    else:
        status, status_class = "面板里没有该账号的会话", "status error"
    pause_text = _guard_pause_text(acct.get("pause_until"))
    if acct.get("paused"):
        status = "已暂停保护" + ("（" + pause_text + "）" if pause_text else "")
        status_class = "status warn"
    auto_code = acct.get("auto_code_after")
    auto_revoke = acct.get("auto_revoke_after")
    auto_reset = acct.get("auto_reset_after")
    if auto_reset is None:
        auto_reset = 300  # 老账号缺字段默认 300,不是紧急 0
    _action_word = ("让验证码失效" if acct.get("code_action") == "invalidate"
                    else "Flood保护")
    def _sec(v):
        return html_escape(str(v)) if v is not None else "—"
    _parts = [
        ("验证码一出现立刻自动" + _action_word if auto_code == 0
         else "验证码无人回复 {0} 秒后自动{1}".format(_sec(auto_code), _action_word)),
        ("新设备一出现立刻自动注销" if auto_revoke == 0
         else "新设备无人回复 {0} 秒后自动注销".format(_sec(auto_revoke))),
        ("请求一出现立刻自动取消" if auto_reset == 0
         else "请求无人回复 {0} 秒后自动取消".format(_sec(auto_reset))),
    ]
    auto_line = ("🚨 紧急状态：" if 0 in (auto_code, auto_revoke, auto_reset)
                 else "") + "；".join(_parts) + "。"
    # Account controls: rename + pause/resume + alerts + remove.
    # Time inputs (seconds; a unit suffix like 5m / 1h is allowed).
    controls_html = _guard_account_controls_html(acct, phone, safe_phone, account_count, confirm_remove, tag, meta is not None)
    dev_time_form = _guard_time_form_html(phone, safe_phone, "auto_revoke_after", auto_revoke)
    reset_time_form = _guard_time_form_html(phone, safe_phone, "auto_reset_after", auto_reset)
    code_time_form = _guard_time_form_html(phone, safe_phone, "auto_code_after", auto_code)
    last_check = _guard_time(acct.get("last_check"))
    last_hb = _guard_time(acct.get("last_heartbeat"))
    desc_parts = ([full_number] if _guard_display_name(phone, meta_by_phone) != full_number else [])
    desc_parts.append("上次检查 " + (last_check or "—"))
    desc_parts.append("上次心跳 " + (last_hb or "—"))
    desc = html_escape(" · ".join(desc_parts))
    # Pending devices.
    dev_html = ""
    for dev in acct.get("pending_devices", []) or []:
        decided = str(dev.get("status") or "pending") != "pending"
        h = str(dev.get("hash", ""))
        dev_desc = " · ".join(x for x in [
            str(dev.get("device") or "?"),
            str(dev.get("platform") or "?"),
            str(dev.get("app") or ""),
            str(dev.get("ip") or "?"),
            str(dev.get("country") or ""),
            str(dev.get("region") or ""),
        ] if x)
        detected = ""
        if dev.get("detected_at"):
            try:
                detected = _guard_time(datetime.fromisoformat(str(dev.get("detected_at")).replace("Z", "+00:00")).timestamp())
            except ValueError:
                detected = html_escape(str(dev.get("detected_at")))
        if decided:
            dev_html += (
                '<div class="item"><div class="item-top"><div><div class="item-phone">{0}</div>'
                '<div class="small">{1}</div><div class="small">发现时间：{2}</div></div>'
                '<div class="item-actions">{3}</div></div></div>'
            ).format(html_escape(dev_desc), html_escape("会话 " + h[:12] + "…" if len(h) > 12 else "会话 " + h),
                    detected, _guard_decided_badge(dev.get("status")))
            continue
        dev_html += (
            '<div class="item"><div class="item-top"><div><div class="item-phone">{0}</div>'
            '<div class="small">{1}</div><div class="small">发现时间：{2}</div></div>'
            '<div class="item-actions">'
            '<form class="inline-form" method="post" action="/admin/guard/decision">'
            '<input type="hidden" name="phone" value="{3}"><input type="hidden" name="kind" value="device_allow">'
            '<input type="hidden" name="hash" value="{4}"><button class="primary" type="submit">同意</button></form>'
            '<form class="inline-form" method="post" action="/admin/guard/decision">'
            '<input type="hidden" name="phone" value="{3}"><input type="hidden" name="kind" value="device_revoke">'
            '<input type="hidden" name="hash" value="{4}"><button class="danger" type="submit">拒绝并踢掉</button></form>'
            '</div></div></div>'
        ).format(html_escape(dev_desc), html_escape("会话 " + h[:12] + "…" if len(h) > 12 else "会话 " + h),
                detected, safe_phone, html_escape(h, quote=True))
    dev_html = dev_html or '<div class="small">暂无待处理的新设备。</div>'
    # Pending password-reset requests （待处理请求）.
    reset_html = ""
    for ev in acct.get("pending_resets", []) or []:
        decided = str(ev.get("status") or "pending") != "pending"
        event_id = str(ev.get("event_id", ""))
        detected = ""
        if ev.get("detected_at"):
            try:
                detected = _guard_time(datetime.fromisoformat(str(ev.get("detected_at")).replace("Z", "+00:00")).timestamp())
            except ValueError:
                detected = html_escape(str(ev.get("detected_at")))
        reset_desc = " · ".join(x for x in [
            str(ev.get("location") or ""), str(ev.get("device") or "")] if x)
        if decided:
            reset_html += (
                '<div class="item"><div class="item-top"><div><div class="item-phone">请求（密码重置）</div>'
                '<div class="small">{0}</div><div class="small">事件 {1} · 发现时间：{2}</div></div>'
                '<div class="item-actions">{3}</div></div></div>'
            ).format(html_escape(reset_desc), html_escape(event_id), detected,
                     _guard_decided_badge(ev.get("status")))
            continue
        reset_html += (
            '<div class="item"><div class="item-top"><div><div class="item-phone">请求（密码重置）</div>'
            '<div class="small">{0}</div><div class="small">事件 {1} · 发现时间：{2}</div></div>'
            '<div class="item-actions">'
            '<form class="inline-form" method="post" action="/admin/guard/decision">'
            '<input type="hidden" name="phone" value="{3}"><input type="hidden" name="kind" value="reset_allow">'
            '<input type="hidden" name="event" value="{4}"><button class="primary" type="submit">同意</button></form>'
            '<form class="inline-form" method="post" action="/admin/guard/decision">'
            '<input type="hidden" name="phone" value="{3}"><input type="hidden" name="kind" value="reset_cancel">'
            '<input type="hidden" name="event" value="{4}"><button class="danger" type="submit">立刻取消</button></form>'
            '</div></div></div>'
        ).format(html_escape(reset_desc), html_escape(event_id), detected,
                 safe_phone, html_escape(event_id, quote=True))
    reset_html = reset_html or '<div class="small">暂无待处理请求。</div>'
    # Pending code events.
    code_html = ""
    for ev in acct.get("pending_codes", []) or []:
        decided = str(ev.get("status") or "pending") != "pending"
        event_id = str(ev.get("event_id", ""))
        detected = ""
        if ev.get("detected_at"):
            try:
                detected = _guard_time(datetime.fromisoformat(str(ev.get("detected_at")).replace("Z", "+00:00")).timestamp())
            except ValueError:
                detected = html_escape(str(ev.get("detected_at")))
        if decided:
            code_html += (
                '<div class="item"><div class="item-top"><div><div class="item-phone">验证码请求</div>'
                '<div class="small">事件 {0} · 发现时间：{1}</div></div>'
                '<div class="item-actions">{2}</div></div></div>'
            ).format(html_escape(event_id), detected, _guard_decided_badge(ev.get("status")))
            continue
        code_html += (
            '<div class="item"><div class="item-top"><div><div class="item-phone">验证码请求</div>'
            '<div class="small">事件 {0} · 发现时间：{1}</div></div>'
            '<div class="item-actions">'
            '<form class="inline-form" method="post" action="/admin/guard/decision">'
            '<input type="hidden" name="phone" value="{2}"><input type="hidden" name="kind" value="code_allow">'
            '<input type="hidden" name="event" value="{3}"><button class="primary" type="submit">同意</button></form>'
            '<form class="inline-form" method="post" action="/admin/guard/decision">'
            '<input type="hidden" name="phone" value="{2}"><input type="hidden" name="kind" value="code_deny_invalidate">'
            '<input type="hidden" name="event" value="{3}"><button class="button" type="submit">作废验证码</button></form>'
            '<form class="inline-form" method="post" action="/admin/guard/decision">'
            '<input type="hidden" name="phone" value="{2}"><input type="hidden" name="kind" value="code_deny_2fa">'
            '<input type="hidden" name="event" value="{3}"><button class="danger" type="submit">Flood保护</button></form>'
            '</div></div></div>'
        ).format(html_escape(event_id), detected, safe_phone, html_escape(event_id, quote=True))
    code_html = code_html or '<div class="small">暂无待处理的验证码请求。</div>'
    # Trusted sessions, Telegram Devices-screen style: this device
    # first, then the other active sessions, most recent first.
    sess_html = ""
    current_html = ""
    other_html = ""
    for sess in acct.get("sessions", []) or []:
        if sess.get("current"):
            current_html += _guard_session_html(sess, safe_phone)
        else:
            other_html += _guard_session_html(sess, safe_phone)
    if current_html:
        sess_html += '<div class="accounts-head"><div><div class="panel-title">此设备</div></div></div>' + current_html
    if other_html:
        sess_html += '<div class="accounts-head"><div><div class="panel-title">活跃会话</div></div></div>' + other_html
    sess_html = sess_html or '<div class="small">暂无已信任会话记录（首次检查后建立基线）。</div>'
    # Alert log (newest first, from /pending): the first 5 lines
    # inline, the rest behind an expandable banner whose box scrolls.
    alert_lines = acct.get("alerts", []) or []
    if acct.get("sustain"):
        # Sustained protection never "recovers" between triggers;
        # the expected-recovery suffix is noise on every line.
        alert_lines = [re.sub(r"，预计恢复[^。]*", "", str(line)) for line in alert_lines]
    if not alert_lines:
        alerts_html = '<div class="small">暂无告警记录。</div>'
    elif len(alert_lines) <= 5:
        alerts_html = "".join(
            '<div class="small">{0}</div>'.format(html_escape(str(line)))
            for line in alert_lines)
    else:
        # One scroll box for the whole list: collapsed shows the
        # first 5 lines, expanded shows 20 and scrolls the rest
        # inside the same box (from the top, not mid-list).
        all_lines = "".join(
            '<div class="small">{0}</div>'.format(html_escape(str(line)))
            for line in alert_lines)
        rest_count = len(alert_lines) - 5
        alerts_html = (
            '<div id="guard-alerts-box" style="max-height:7em;overflow:hidden">'
            + all_lines + '</div>'
            '<button type="button" class="button" style="margin-top:8px" '
            'onclick="var r=document.getElementById(\'guard-alerts-box\');'
            'var open=r.style.overflow!==\'auto\';'
            'r.style.maxHeight=open?\'28em\':\'7em\';'
            'r.style.overflow=open?\'auto\':\'hidden\';'
            'if(!open)r.scrollTop=0;'
            'this.textContent=open?\'收起\':\'展开其余 ' + str(rest_count) + ' 条\';">'
            '展开其余 ' + str(rest_count) + ' 条</button>'
        )
    # 验证码默认处理方案（红线位置：待处理验证码与 Flood 之间）：
    # 倒计时结束走洪水还是让验证码失效 + 熔断 + 同步到其他账号勾选
    # （在标题行右边）。勾选保存时弹窗确认同步，取消则只存本账号；
    # 已同步的账号取消勾选保存后单独设置。
    _scheme_action = acct.get("code_action") or "invalidate"
    _bw = acct.get("code_breaker_window_min", 10)
    _bt = acct.get("code_breaker_threshold", 3)
    _sync_checked = " checked" if acct.get("code_sync") else ""
    scheme_html = (
        '<form class="code-scheme-form" id="code-scheme-form" method="post" action="/admin/guard/settings" '
        'onsubmit="var t=document.querySelector(\'input[data-time-field=auto_code_after]\');'
        'if(t)this.querySelector(\'input[name=seconds]\').value=t.value;'
        'var c=this.querySelector(\'input[name=code_sync]\');'
        'if(c&&c.checked){{tgConfirm(\'将此方案（倒计时、处理方式、熔断）立即同步到其他账号？\',function(yes){{if(yes)'
        '{{this.querySelector(\'input[name=sync_confirmed]\').value=\'1\';}}'
        'else{{c.checked=false;}}}}">'
        '<input type="hidden" name="phone" value="{0}">'
        '<input type="hidden" name="field" value="code_scheme">'
        '<input type="hidden" name="sync_confirmed" value="">'
        '<input type="hidden" name="seconds" value="">'
        '<div style="display:flex;justify-content:space-between;align-items:center;margin-top:10px">'
        '<div class="small" style="font-weight:700">验证码默认处理</div>'
        '<label class="small" style="display:flex;align-items:center;gap:6px;white-space:nowrap">'
        '<input type="checkbox" name="code_sync" value="1"{5} style="width:auto;margin:0" '
        'onchange="if(!this.checked){{var c=this;'
        'fetch(\'/admin/guard/settings\',{{method:\'POST\','
        'headers:{{\'Content-Type\':\'application/x-www-form-urlencoded\'}},'
        'body:\'phone=\'+encodeURIComponent(\'{0}\')+\'&field=code_unsync\'}})'
        '.then(function(r){{if(!r.ok){{c.checked=true;tgAlert(\'取消同步失败，请重试\');}}}})'
        '.catch(function(){{c.checked=true;tgAlert(\'取消同步失败，请重试\');}});}}">'
        '同步到其他账号</label></div>'
        '<div class="small">倒计时结束（填 0 为紧急状态，验证码一出现立刻执行）自动：</div>'
        '<div style="display:flex;gap:24px;justify-content:center;flex-wrap:wrap;margin:8px 0">'
        '<label class="small" style="display:flex;align-items:center;gap:6px">'
        '<input type="radio" name="code_action" value="invalidate"{1} style="width:auto;margin:0">'
        '让验证码失效</label>'
        '<label class="small" style="display:flex;align-items:center;gap:6px">'
        '<input type="radio" name="code_action" value="flood"{2} style="width:auto;margin:0">'
        'Flood保护</label></div>'
        '<div class="small" style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">'
        '熔断：<input type="text" inputmode="numeric" name="code_breaker_window_min" value="{3}" '
        'style="width:36px;margin:0;padding:4px 6px;text-align:center"> 分钟内连续失效 '
        '<input type="text" inputmode="numeric" name="code_breaker_threshold" value="{4}" '
        'style="width:28px;margin:0;padding:4px 6px;text-align:center"> 次</div>'
        '<div class="small">立刻触发Flood保护（次数填 0 关闭熔断）</div>'
        '<div class="small" style="margin-top:8px">勾选「同步到其他账号」保存时会先确认，同意后方案立即同步到其他账号；'
        '取消勾选立刻生效（不用点保存），其他账号的同步勾选一起取消，之后各自单独设置。</div>'
        '</form>'
    ).format(safe_phone,
             " checked" if _scheme_action == "invalidate" else "",
             " checked" if _scheme_action != "invalidate" else "",
             html_escape(str(_bw), quote=True),
             html_escape(str(_bt), quote=True), _sync_checked)
    # Sustain: status line keeps the Worker's own wording; the
    # duration input is seconds (a unit suffix is allowed).
    sustain = acct.get("sustain") or {}
    sustain_seconds = (sustain.get("minutes") or 30) if sustain else 30
    sustain_count = 0 if (not sustain or sustain.get("mode") == "loop") else (sustain.get("total") or 1)
    # 标题行右端放开启/关闭按钮（与标题同行对齐），下面一行
    # 间隔+次数不换行：每 [1800] 分钟一次，共 [0] 次（0=循环）。
    if viewer_tgid is not None and not _sustain_allowed(viewer_tgid):
        # 没有管控权限的人直接看不到这个功能（整块不渲染）。
        sustain_html = "" 
    else:
        sustain_html = (
        '<form method="post" action="/admin/guard/sustain">'
        '<input type="hidden" name="phone" value="{0}">'
        '<input type="hidden" name="action" value="{1}">'
        '<div class="accounts-head"><div><div class="panel-title">Flood 与持续保护</div></div>'
        '<button class="button" type="submit" data-confirm="{6}" style="white-space:nowrap">{3}</button></div>'
        '<div class="small"><b style="color:var(--text)">持续Flood：</b>{5}</div>'
        '<div class="random-field" style="flex-wrap:nowrap;gap:6px;margin-top:8px;align-items:center">'
        '<span class="small" style="white-space:nowrap">每</span>'
        '<input type="text" name="minutes" value="{2}" placeholder="30" style="width:36px;margin:0;padding:4px 6px;text-align:center">'
        '<span class="small" style="white-space:nowrap">分钟一次，共</span>'
        '<input type="text" name="count" value="{4}" inputmode="numeric" style="width:28px;margin:0;padding:4px 6px;text-align:center">'
        '<span class="small" style="white-space:nowrap">次（0=循环）</span>'
        '</div></form>'
    ).format(safe_phone, "off" if sustain else "on", sustain_seconds,
             "关闭持续保护" if sustain else "开启持续保护", sustain_count,
             _guard_sustain_line(sustain),
             "确定关闭持续保护吗？" if sustain else "确定开启持续保护吗？")
    # Flood probe: in-flight request first, then the last stored
    # result, and 未知 only when no result exists yet.
    probe = acct.get("flood_probe") or {}
    result = acct.get("flood_probe_result") or {}
    if probe.get("requested_at"):
        probe_line = '<div style="font-size:15px;font-weight:800;margin:10px 0 6px">Flood 探测进行中（Bot 请求于 {0}）。</div>'.format(
            html_escape(str(probe.get("requested_at"))))
    elif result:
        at = ""
        if result.get("at"):
            try:
                at = _guard_time(datetime.fromisoformat(
                    str(result.get("at")).replace("Z", "+00:00")).timestamp())
            except (ValueError, TypeError):
                at = ""
        detail = str(result.get("detail") or "")
        if result.get("lifted"):
            probe_line = '<div style="font-size:15px;font-weight:800;margin:10px 0 6px">Flood 状态：上次探测{0}已恢复。</div>'.format(
                " " + at if at else "")
        elif result.get("failed"):
            probe_line = '<div style="font-size:15px;font-weight:800;margin:10px 0 6px">Flood 状态：上次探测{0}检查失败{1}。</div>'.format(
                " " + at if at else "",
                "（" + html_escape(detail) + "）" if detail else "")
        else:
            rec_at = ""
            if result.get("expected_recovery_at"):
                try:
                    rec_at = _guard_time(datetime.fromisoformat(
                        str(result.get("expected_recovery_at")).replace("Z", "+00:00")).timestamp())
                except (ValueError, TypeError):
                    rec_at = ""
            if sustain:
                probe_line = '<div style="font-size:15px;font-weight:800;margin:10px 0 6px">Flood 状态：持续保护中。</div>'
            else:
                probe_line = '<div style="font-size:15px;font-weight:800;margin:10px 0 6px">Flood 状态：上次探测{0}仍在限制中{1}，预计恢复 {2}。</div>'.format(
                    " " + at if at else "",
                    "（" + html_escape(detail) + "）" if detail else "",
                    rec_at or "未知")
    else:
        _fr = acct.get("code_frozen") or {}
        _rec = ""
        if isinstance(_fr, dict) and _fr.get("frozen_at"):
            try:
                _ts = datetime.fromisoformat(str(_fr.get("expected_recovery_at") or "").replace("Z", "+00:00")).timestamp()
                if _ts > time.time():
                    _rec = _guard_time(_ts)
            except (ValueError, TypeError):
                _rec = "未知"
        if _rec and sustain:
            probe_line = '<div style="font-size:15px;font-weight:800;margin:10px 0 6px">Flood 状态：持续保护中。</div>'
        elif _rec:
            probe_line = '<div style="font-size:15px;font-weight:800;margin:10px 0 6px">Flood 状态：保护进行中，预计恢复 {0}。</div>'.format(_rec)
        else:
            probe_line = '<div style="font-size:15px;font-weight:800;margin:10px 0 6px">Flood 状态：未知。</div>'
    return (
        '<section class="panel"><div class="panel-head"><div><div class="panel-title">{0}</div>'
        '<div class="panel-desc">{1}</div>'
        '<div style="font-size:13px;font-weight:700;text-align:left;color:{4};margin-top:4px">{5}</div></div></div>'
        '<div class="small">{6}</div>{13}'
        '<div class="accounts-head"><div><div class="panel-title">待处理新设备</div></div>{15}</div><div id="guard-pending-devices">{7}</div>'
        '<div class="accounts-head"><div><div class="panel-title">待处理请求</div></div>{19}</div><div id="guard-pending-resets">{20}</div>'
        '<div class="accounts-head"><div><div class="panel-title">待处理验证码</div></div>{16}</div><div id="guard-pending-codes">{8}</div>{18}'
        '{10}{11}'
        '<div style="display:flex;gap:8px;flex-wrap:wrap">'
        '<form method="post" action="/admin/guard/probe" style="margin:0" data-confirm="确定要探测 Flood 状态吗？可能会发送一条验证码。">'
        '<input type="hidden" name="phone" value="{12}">'
        '<button class="button" type="submit">探测 Flood</button></form>'
        '<form method="post" action="/admin/guard/manual-flood" style="margin:0" '
        'data-confirm="立刻手动触发一次 Flood 保护？触发后新登录会被堵约 1 小时。">'
        '<input type="hidden" name="phone" value="{12}">'
        '<button class="button" type="submit">手动触发 Flood</button></form></div>{17}'
        '<div class="accounts-head"><div><div class="panel-title">已信任会话</div></div></div><div id="guard-sessions">{9}</div>'
        '<div class="accounts-head"><div><div class="panel-title">告警记录</div></div></div>{14}'
        '</section>'
    ).format(
        title, desc, last_check or "—", last_hb or "—",
        _guard_status_color(status_class), html_escape(status), auto_line, dev_html, code_html, sess_html,
        sustain_html, probe_line, safe_phone, controls_html, alerts_html,
        dev_time_form, code_time_form, _guard_protection_status_html(acct),
        scheme_html, reset_time_form, reset_html) + _guard_detail_pending_script(safe_phone)


def guard_page_html(account="", confirm_remove="", error="", notice="", viewer_tgid=None):
    """Render the 反登录 tab from the guardian's in-process snapshot.

    List -> detail flow: with no (or an unknown) account param the tab
    shows the account list (display name, status, last check,
    pending-count badges); ?account=<phone> shows that account's detail
    only. The 添加保护 section sits above the list on the list view
    (push is managed by the header switch). Decisions act immediately
    in-process (no wake-up round trip): the forms POST to
    /admin/guard/decision and the handler fires the guardian's decide_*
    coroutines on main_loop. Pause / resume, 持续Flood, auto times, the
    alerts switch, tag, add/remove and the alert log are all edited
    here too, through the in-process GuardianBackend (step 2; the Worker's /guard-* endpoints are retired).
    confirm_remove is the phone awaiting delete confirm; error/notice
    are one-shot banners from a POST handler.
    """
    try:
        snap = guardian.get_snapshot()
    except Exception as exc:  # noqa: BLE001
        return (
            '<div class="topbar"><div><h1>反登录</h1><div class="subtitle">TG Guardian 监控</div></div></div>'
            '<section class="panel"><div class="small">读取守护状态失败：{0}</div></section>'
        ).format(html_escape(str(exc)))
    _materialize_guard_order(snap.get("accounts", []) or [])
    accounts = _sort_by_account_order(
        [a for a in (snap.get("accounts", []) or [])
         if _phone_visible_to(viewer_tgid, str(a.get("phone", "")))],
        lambda a: a.get("phone", ""), "guard")
    meta_by_phone = _guard_panel_meta_by_phone()
    selected = None
    if account:
        for a in accounts:
            if str(a.get("phone", "")) == account:
                selected = a
                break
    head = (
        '<div class="topbar"><div><h1>反登录</h1>'
        '<div class="subtitle">TG Guardian 监控（{0}）· {1}</div></div>'
        '<div style="display:flex;flex-direction:column;align-items:flex-end;gap:8px;flex-shrink:0">'
        '<div class="live"><span class="dot"></span> 服务器在线</div>'
        '<form method="post" action="/admin/guard/refresh">{2}'
        '<button class="button" style="white-space:nowrap" type="submit">刷新状态</button></form></div></div>'
    ).format(html_escape(str(snap.get("version", ""))),
            html_escape(_guard_bot_health_line()).replace(' · 上次拉取', '<br>上次拉取'),
            '<input type="hidden" name="phone" value="{0}">'.format(
                html_escape(account, quote=True)) if selected else "")
    note = ""
    if error:
        note += '<section class="panel"><div class="warn">{0}</div></section>'.format(html_escape(error))
    if notice:
        _bad = any(w in notice for w in ("失败", "错误", "无法", "不能", "未", "请重试", "已拒绝", "超时"))
        note += '<section class="panel"><div class="small">{0} {1}</div></section>'.format(
            "❌" if _bad else "✅", html_escape(notice))
    if not snap.get("enabled"):
        return head + note + (
            '<section class="panel"><div class="panel-head"><div><div class="panel-title">守护未启用</div>'
            '<div class="panel-desc">未设置 BOT_TOKEN / OWNER_ID，守护任务没有启动。'
            '请在部署环境里设置这两个变量后重启面板。</div></div></div></section>'
        )
    add_html = _guard_add_protection_html(
        {str(a.get("phone", "")) for a in (snap.get("accounts", []) or [])},
        viewer_tgid=viewer_tgid)
    if selected is None:
        return head + note + add_html + _guard_list_html(accounts, meta_by_phone) + _guard_list_scroll_script() + _guard_list_refresh_script()
    return head + note + _guard_account_detail_html(
        selected, meta_by_phone, len(accounts), confirm_remove,
        viewer_tgid=viewer_tgid)


async def guardian_client_provider(phone):
    """Resolve the panel's live client for a phone (or None).

    The panel owns the connection: ensure_client returns the existing
    connected client, or reconnects / creates one from the panel's
    session file. The guardian never connects a panel client itself.
    """
    # Duplicate metas for one phone: try newest first, fall through to
    # older duplicates until one yields an authorized client
    # (ensure_client returns None for an unauthorized session).
    ids = _account_ids_by_phone(phone)
    for account_id in ids:
        client = await ensure_client(account_id)
        if client is not None:
            return client
    # Throttled failure summary: provider is called every poll cycle
    # for a stuck account, but zero logging hid the failure entirely.
    _now = time.time()
    if _now - _provider_fail_log_at.get(phone, 0) >= 60:
        _provider_fail_log_at[phone] = _now
        print("guardian_client_provider tail={0}: no authorized client "
              "(metas={1})".format(str(phone)[-4:], len(ids)))
    return None


_provider_fail_log_at = {}


PRECLEAN_ENSURE_TIMEOUT = 15
PRECLEAN_LOGOUT_TIMEOUT = 10


async def guardian_preclean_panel_account(phone):
    """点发送验证码前置清理:注销+删除该号码全部旧面板会话/meta。

    Returns how many panel accounts were cleaned. log_out first
    (server-side session dies, device list drops it); a dead session
    that cannot log out is disconnected and its files deleted anyway.
    """
    ids = _account_ids_by_phone(phone)
    print("preclean tail={0}: cleaning {1} old panel session(s)".format(
        str(phone)[-4:], len(ids)))
    for account_id in ids:
        async with get_client_lock(account_id):
            client = clients.pop(account_id, None)
            if client is None:
                try:
                    # Already holding this account's client lock:
                    # must use the locked variant, ensure_client
                    # would deadlock on the same lock.
                    client = await asyncio.wait_for(
                        _ensure_client_locked(account_id),
                        timeout=PRECLEAN_ENSURE_TIMEOUT)
                    clients.pop(account_id, None)
                except Exception:
                    client = None
            if client is not None:
                try:
                    await asyncio.wait_for(
                        client.log_out(),
                        timeout=PRECLEAN_LOGOUT_TIMEOUT)
                except Exception:
                    try:
                        await asyncio.wait_for(
                            client.disconnect(), timeout=5)
                    except Exception:
                        pass
            delete_account(account_id)
    if ids:
        print("preclean tail={0}: logged out/removed {1} old panel "
              "session(s)".format(str(phone)[-4:], len(ids)))
    return len(ids)


def guardian_credentials_provider(phone):
    """API credentials for a phone: its panel meta first; for a brand-new
    or deleted-then-re-added account (no meta yet) the panel's saved
    custom API credentials, then env API_ID / API_HASH, then the built-in
    default. Without this, bot/Mini App onboarding silently logged in
    with the default Telegram Desktop API app even when the owner had
    configured their own API app in the panel."""
    account_id = find_account_id_by_phone(phone)
    meta = load_meta(account_id) if account_id else None
    if meta:
        return get_credentials(meta)
    settings = load_settings()
    if settings.get("platform") == "custom" and settings.get("api_id") and settings.get("api_hash"):
        try:
            return int(settings["api_id"]), str(settings["api_hash"])
        except (TypeError, ValueError):
            pass
    env_id = os.environ.get("API_ID", "").strip()
    env_hash = os.environ.get("API_HASH", "").strip()
    if env_id and env_hash:
        try:
            return int(env_id), env_hash
        except ValueError:
            pass
    return DEFAULT_API_ID, DEFAULT_API_HASH


async def guardian_onboard_save(phone, name, tmp_session_base, api_id, api_hash, device, added_by=0, password_2fa=""):
    """Create a panel account from a guardian temp session (onboarding
    hand-off). Copies the temp session file into a panel session file
    and writes the meta; never touches a session string. Returns the
    new account_id, or None on failure."""
    try:
        src = tmp_session_base + ".session"
        if not os.path.exists(src):
            return None
        clean = stored_phone_digits(phone)
        if not clean:
            return None
        existing_id = find_account_id_by_phone(clean)
        account_id = existing_id or str(uuid.uuid4())
        if not is_safe_account_id(account_id):
            account_id = str(uuid.uuid4())
        # Hold the per-account client lock for the whole swap: a
        # concurrent ensure_client (dashboard/provider) creating a
        # client from the OLD session file while we replace it leaves
        # two live clients on colliding auth keys -> the new session
        # dies with AuthKeyDuplicated and the panel shows 会话未授权.
        async with get_client_lock(account_id):
            saved = await _guardian_onboard_save_locked(
                clean, name, tmp_session_base, api_id, api_hash,
                device, added_by, account_id, password_2fa)
        if saved:
            # Clean duplicate metas/session files for this phone (old
            # dead duplicates from delete/re-add or orphan recovery):
            # leaving them lets a later lookup adopt the dead one.
            # Disconnect only, never log_out — a duplicate may share
            # the auth key with the fresh session.
            for dup_id in _account_ids_by_phone(clean):
                if dup_id == saved:
                    continue
                dup_client = clients.pop(dup_id, None)
                if dup_client is not None:
                    try:
                        await dup_client.disconnect()
                    except Exception:  # noqa: BLE001
                        pass
                delete_account(dup_id)
        return saved
    except Exception:  # noqa: BLE001
        return None


async def _guardian_onboard_save_locked(phone, name, tmp_session_base,
                                        api_id, api_hash, device,
                                        added_by, account_id,
                                        password_2fa=""):
    try:
        src = tmp_session_base + ".session"
        clean = phone
        old_meta = load_meta(account_id)
        old_client = clients.pop(account_id, None)
        if old_client is not None:
            try:
                # 只断开不注销：旧会话可能与新会话同一密钥，注销会误杀新登录
                await old_client.disconnect()
            except Exception:  # noqa: BLE001
                pass
        if not os.path.exists(src):
            return None  # 源已消失时绝不能先删面板现有会话
        delete_account(account_id)
        # Flush any WAL sidecar into the main file before copying:
        # copying only .session can leave auth_key/user_id behind in
        # -wal, and the panel copy then reads as not authorized
        # forever. Copy sidecars too as belt and braces.
        try:
            _con = sqlite3.connect(src)
            try:
                _con.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                _con.commit()
            finally:
                _con.close()
        except Exception:  # noqa: BLE001
            pass
        try:
            shutil.copyfile(src, session_path(account_id))
        except Exception:
            return None
        for _suffix in ("-journal", "-wal", "-shm"):
            _side = src + _suffix
            if os.path.exists(_side):
                try:
                    shutil.copyfile(_side,
                                    session_path(account_id) + _suffix)
                except Exception:  # noqa: BLE001
                    pass
        save_meta(account_id, {
            "phone": clean,
            "api_id": int(api_id),
            "api_hash": str(api_hash),
            "api_platform": "desktop" if int(api_id) == DEFAULT_API_ID else "custom",
            "password_2fa": (password_2fa or str(
                (old_meta or {}).get("password_2fa", "") or "")),
            "latest_code": "",
            "latest_code_ts": 0,
            "tag": "",
            "created_at": time.time(),
            "last_login_at": time.time(),
            "device": device,
            "allow_session_download": True,
            "added_by": _account_added_by(old_meta) if old_meta else added_by,
        })
        return account_id
    except Exception:  # noqa: BLE001
        return None


async def guardian_remove_panel_account(phone):
    """Delete a panel account (session file + meta) for a removed
    guarded phone. Pops + disconnects the panel's client first."""
    account_id = find_account_id_by_phone(phone)
    if not account_id:
        return
    old_client = clients.pop(account_id, None)
    if old_client is None:
        try:
            old_client = await ensure_client(account_id)
            clients.pop(account_id, None)
        except Exception:  # noqa: BLE001
            old_client = None
    if old_client is not None:
        try:
            await old_client.log_out()  # 注销服务端会话，设备列表不再挂着
        except Exception:  # noqa: BLE001
            try:
                await old_client.disconnect()
            except Exception:  # noqa: BLE001
                pass
    delete_account(account_id)


def guardian_panel_account_id(phone):
    """Panel account id for a phone (or None), for tab links."""
    return find_account_id_by_phone(phone)



if __name__ == "__main__":
    try:
        _proxy_desc = tg_proxy.validate_env()
    except ValueError as _exc:
        raise SystemExit(str(_exc))
    print("Telegram 出站连接：%s" % _proxy_desc)
    try:
        asyncio.set_event_loop(main_loop)
        # TG Guardian merged monitor (step 2): runs on the panel's own
        # sessions; the bot frontend + state live in-process (no Worker).
        try:
            guardian.CLIENT_PROVIDER = guardian_client_provider
            guardian.CREDENTIALS_PROVIDER = guardian_credentials_provider
            guardian.DEVICE_PROVIDER = lambda pool: pick_device(pool, "custom")
            guardian.ONBOARD_SAVE = guardian_onboard_save
            guardian.PRE_ONBOARD_CLEANUP = guardian_preclean_panel_account
            guardian.REMOVE_PANEL_ACCOUNT = guardian_remove_panel_account
            guardian.PANEL_ACCOUNT_ID = guardian_panel_account_id
            if guardian.BACKEND.bot is not None:
                guardian.BACKEND.bot.panel_account_exists = lambda ph: guardian_panel_account_id(ph) is not None
            # In-process wake: the Bot calls _guard_wake instead of the
            # Worker sending a wake-up Telegram message.
            _guard_bot_wire_wake()
            if guardian.guardian_enabled():
                # Warm the bot id before guardian_main starts (it reads
                # it once for the wake-up handler); a failure leaves it
                # None and the poll backstop still works.
                try:
                    main_loop.run_until_complete(
                        guardian.BACKEND.refresh_bot_id())
                except Exception as exc:  # noqa: BLE001
                    print("TG Guardian bot id lookup failed (wake-up disabled):", exc)
                main_loop.create_task(guardian.guardian_main())
                print("TG Guardian merged monitor started.")
                start_guard_bot()
            else:
                print("TG Guardian disabled: BOT_TOKEN / OWNER_ID not set.")
        except Exception as exc:  # noqa: BLE001
            print("TG Guardian failed to start:", exc)
        server_thread = threading.Thread(target=start_server, daemon=True)
        server_thread.start()
        main_loop.run_forever()
    except KeyboardInterrupt:
        print("Shutting down...")
