import asyncio
import html
import os
import platform
import re
import secrets
import sys
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple, Union

import psutil
from pyrogram import Client, __version__ as PYRO_VERSION, enums, filters
from pyrogram.errors import (
    ChannelInvalid,
    ChannelPrivate,
    ChatForwardsRestricted,
    ChatWriteForbidden,
    FloodWait,
    MessageNotModified,
    PeerIdInvalid,
    PhoneCodeExpired,
    PhoneCodeInvalid,
    SessionPasswordNeeded,
    UserNotParticipant,
)
from pyrogram.types import CallbackQuery, InlineKeyboardMarkup, Message

from config import Config
from database.users_chats_db import db
from info import ADMINS, COMMAND_PREFIXES, GRP_LNK, LOG_CHANNEL
from plugins.core_db import task_repo
from plugins.core_utils import (
    cache,
    _flood_wait_seconds,
    execute_with_floodwait,
    humanbytes,
    make_link_preview_options,
    parse_custom_buttons,
    pro_floodwait_sleep,
    remove_urls_from_text,
    render_progress_bar,
    replace_usernames_in_text,
    safe_answer_callback,
    safe_edit_text,
    safe_reply_text,
    spawn_mega_task,
    styled_button,
    get_forward_origin_info,
    to_smallcaps,
)
from utils import format_watermark_html, get_readable_time, is_admin_sync, make_progress_bar, temp

FWDP_SEP = "|"
_TG_MSG_LINK_RE = re.compile(
    r"(?:https?://)?(?:t\.me|telegram\.me)/(?:c/(\d+)|([A-Za-z0-9_]+))/(\d+)",
    re.IGNORECASE,
)
_TG_CHAT_ONLY_RE = re.compile(
    r"(?:https?://)?(?:t\.me|telegram\.me)/(?:c/(\d+)|([A-Za-z0-9_]+))",
    re.IGNORECASE,
)

DEFAULT_FWD_CONFIG: Dict[str, Any] = {
    "caption": None,
    "button": None,
    "button_color": "primary",
    "duplicate": True,
    "forward_tag": False,
    "protect": False,
    "file_size": 0,
    "size_mode": "+",
    "extensions": [],
    "keywords": [],
    "replace_username": {},
    "remove_urls": False,
    "db_uri": None,
    "filters": {
        "text": True,
        "document": True,
        "video": True,
        "photo": True,
        "audio": True,
        "voice": True,
        "animation": True,
        "sticker": True,
        "poll": True,
    },
}

_LIVE_FWD_SETTINGS: Dict[int, Dict[str, Any]] = {}
_USER_STATES: Dict[int, Dict[str, Any]] = {}
_ACTIVE_FWD_LOCKS: Dict[int, str] = {}
_TARGET_CHAT_LOCKS: Dict[int, str] = {}
_FWD_JOBS: Dict[str, "ForwardJob"] = {}
_UNEQUIFY_JOBS: Dict[int, Dict[str, Any]] = {}
_LOGIN_SESSIONS: Dict[int, Dict[str, Any]] = {}
_BOT_START_TS = time.monotonic()

@dataclass
class ForwardJob:
    job_id: str
    user_id: int
    status_chat_id: int
    status_msg_id: int
    source_id: Union[int, str]
    source_title: str
    target_id: int
    target_title: str
    last_msg_id: int
    skip_count: int = 0
    fetched: int = 0
    forwarded: int = 0
    deleted: int = 0
    duplicate: int = 0
    filtered: int = 0
    blacklist_filtered: int = 0
    size_filtered: int = 0
    failed: int = 0
    status: str = "running"
    worker_name: str = "MainBot"
    worker_state: str = "Starting..."
    started_at: float = field(default_factory=time.monotonic)
    last_update: float = field(default_factory=time.monotonic)
    cancel_event: asyncio.Event = field(default_factory=asyncio.Event)
    worker_task: Optional[asyncio.Task] = None
    last_error: str = ""
    progress_tracker: Any = field(default=None, repr=False)

    @property
    def total(self) -> int:
        return max(1, int(self.last_msg_id or 0) - int(self.skip_count or 0))

def _get_col(name: str):
    database = getattr(db, "db", None)
    if database is not None:
        return database[name]
    return None

def _merge_defaults(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    cfg = {k: (dict(v) if isinstance(v, dict) else list(v) if isinstance(v, list) else v) for k, v in DEFAULT_FWD_CONFIG.items()}
    if not isinstance(raw, dict):
        return cfg
    for k, v in raw.items():
        if k == "filters" and isinstance(v, dict):
            cfg["filters"].update(v)
        elif k == "replace_username" and isinstance(v, dict):
            cfg["replace_username"] = dict(v)
        elif k in ("extensions", "keywords") and isinstance(v, list):
            cfg[k] = list(v)
        elif k in cfg:
            cfg[k] = v
    return cfg

async def get_fwd_settings(user_id: int) -> Dict[str, Any]:
    cached = _LIVE_FWD_SETTINGS.get(user_id)
    if cached is not None:
        return cached
    col = _get_col("fwd_configs")
    doc = None
    if col is not None:
        try:
            doc = await col.find_one({"user_id": int(user_id)})
        except Exception:
            doc = None
    cfg = _merge_defaults(doc.get("config") if isinstance(doc, dict) else None)
    _LIVE_FWD_SETTINGS[user_id] = cfg
    return cfg

async def save_fwd_settings(user_id: int, cfg: Dict[str, Any]) -> Dict[str, Any]:
    merged = _merge_defaults(cfg)
    _LIVE_FWD_SETTINGS[user_id] = merged
    col = _get_col("fwd_configs")
    if col is not None:
        try:
            await col.update_one(
                {"user_id": int(user_id)},
                {"$set": {"user_id": int(user_id), "config": merged, "updated_at": time.time()}},
                upsert=True,
            )
        except Exception:
            pass
    return merged

async def reset_fwd_settings(user_id: int) -> Dict[str, Any]:
    cfg = _merge_defaults(None)
    return await save_fwd_settings(user_id, cfg)

async def get_user_bots(user_id: int) -> Optional[Dict[str, Any]]:
    ck = f"fwdp_bot_{user_id}"
    hit = await cache.get(ck)
    if hit is not None:
        return None if hit is False else hit
    col = _get_col("fwd_bots")
    if col is None:
        return None
    try:
        doc = await col.find_one({"user_id": int(user_id)})
        await cache.set(ck, doc if doc else False, ttl=120)
        return doc
    except Exception:
        return None

async def save_user_bot(user_id: int, data: Dict[str, Any]) -> None:
    col = _get_col("fwd_bots")
    if col is None:
        return
    try:
        payload = dict(data)
        payload["user_id"] = int(user_id)
        payload["updated_at"] = time.time()
        await col.update_one({"user_id": int(user_id)}, {"$set": payload}, upsert=True)
        await cache.set(f"fwdp_bot_{user_id}", payload, ttl=120)
    except Exception:
        pass

async def remove_user_bot(user_id: int) -> None:
    col = _get_col("fwd_bots")
    if col is None:
        return
    try:
        await col.delete_one({"user_id": int(user_id)})
        await cache.delete(f"fwdp_bot_{user_id}")
    except Exception:
        pass

async def get_user_channels(user_id: int) -> List[Dict[str, Any]]:
    ck = f"fwdp_chs_{user_id}"
    hit = await cache.get(ck)
    if hit is not None:
        return hit
    col = _get_col("fwd_channels")
    if col is None:
        return []
    try:
        res = await col.find({"user_id": int(user_id)}).to_list(length=50)
        await cache.set(ck, res, ttl=120)
        return res
    except Exception:
        return []

async def add_user_channel(user_id: int, chat_id: int, title: str, username: str = "") -> None:
    col = _get_col("fwd_channels")
    if col is None:
        return
    try:
        await col.update_one(
            {"user_id": int(user_id), "chat_id": int(chat_id)},
            {"$set": {"user_id": int(user_id), "chat_id": int(chat_id), "title": str(title or chat_id), "username": str(username or "")}},
            upsert=True,
        )
        await cache.delete(f"fwdp_chs_{user_id}")
    except Exception:
        pass

async def remove_user_channel(user_id: int, chat_id: int) -> None:
    col = _get_col("fwd_channels")
    if col is None:
        return
    try:
        await col.delete_one({"user_id": int(user_id), "chat_id": int(chat_id)})
        await cache.delete(f"fwdp_chs_{user_id}")
    except Exception:
        pass

async def _create_worker_client(bot_doc: Dict[str, Any], name_prefix: str = "fwd_worker") -> Client:
    if bot_doc.get("is_bot"):
        return Client(
            name=f"{name_prefix}_{secrets.token_hex(4)}",
            api_id=Config.API_ID,
            api_hash=Config.API_HASH,
            bot_token=bot_doc["token"],
            in_memory=True,
            no_updates=True,
        )
    return Client(
        name=f"{name_prefix}_{secrets.token_hex(4)}",
        api_id=Config.API_ID,
        api_hash=Config.API_HASH,
        session_string=bot_doc["session"],
        in_memory=True,
        no_updates=True,
    )

def _extract_media_info(msg: Message) -> Tuple[str, str, int, Optional[str]]:
    if msg.document:
        m = msg.document
        return "document", str(m.file_name or ""), int(m.file_size or 0), getattr(m, "file_unique_id", None)
    if msg.video:
        m = msg.video
        return "video", str(m.file_name or ""), int(m.file_size or 0), getattr(m, "file_unique_id", None)
    if msg.audio:
        m = msg.audio
        return "audio", str(m.file_name or ""), int(m.file_size or 0), getattr(m, "file_unique_id", None)
    if msg.photo:
        m = msg.photo
        return "photo", "", int(getattr(m, "file_size", 0) or 0), getattr(m, "file_unique_id", None)
    if msg.voice:
        m = msg.voice
        return "voice", "", int(getattr(m, "file_size", 0) or 0), getattr(m, "file_unique_id", None)
    if msg.animation:
        m = msg.animation
        return "animation", str(getattr(m, "file_name", "") or ""), int(getattr(m, "file_size", 0) or 0), getattr(m, "file_unique_id", None)
    if msg.sticker:
        m = msg.sticker
        return "sticker", "", int(getattr(m, "file_size", 0) or 0), getattr(m, "file_unique_id", None)
    if msg.video_note:
        m = msg.video_note
        return "video", "", int(getattr(m, "file_size", 0) or 0), getattr(m, "file_unique_id", None)
    if msg.poll:
        return "poll", "", 0, None
    if msg.text:
        return "text", "", 0, None
    return "other", "", 0, None

def _passes_live_filters(msg: Message, cfg: Dict[str, Any], seen_uids: Set[str]) -> Tuple[bool, str]:
    kind, fname, fsize, uid = _extract_media_info(msg)
    if kind == "other":
        return False, "filtered"
    flt = cfg.get("filters") or {}
    if not flt.get(kind, True):
        return False, "filtered"

    if cfg.get("duplicate", True) and uid:
        if uid in seen_uids:
            return False, "duplicate"
        seen_uids.add(uid)

    limit_mb = int(cfg.get("file_size") or 0)
    if limit_mb > 0 and fsize > 0:
        limit_bytes = limit_mb * 1024 * 1024
        mode = str(cfg.get("size_mode") or "+")
        if mode == "+" and fsize < limit_bytes:
            return False, "filtered"
        if mode == "-" and fsize > limit_bytes:
            return False, "filtered"
        if mode == "=" and abs(fsize - limit_bytes) > 1024 * 1024:
            return False, "filtered"

    exts = [str(x).lower().lstrip(".") for x in (cfg.get("extensions") or []) if str(x).strip()]
    if exts and fname:
        fext = os.path.splitext(fname)[1].lower().lstrip(".")
        if fext in exts:
            return False, "filtered"

    kws = [str(k).lower() for k in (cfg.get("keywords") or []) if str(k).strip()]
    if kws:
        haystack = f"{fname} {msg.caption or ''} {msg.text or ''}".lower()
        if not any(k in haystack for k in kws):
            return False, "filtered"

    return True, "ok"

def _build_processed_caption(msg: Message, cfg: Dict[str, Any]) -> Tuple[Optional[str], Optional[InlineKeyboardMarkup]]:
    _, fname, fsize, _ = _extract_media_info(msg)
    orig = str(msg.caption or msg.text or "")

    rep_map = cfg.get("replace_username") or {}
    if isinstance(rep_map, dict) and rep_map:
        for old_u, new_u in rep_map.items():
            orig = replace_usernames_in_text(orig, str(old_u), str(new_u))

    if cfg.get("remove_urls"):
        orig = remove_urls_from_text(orig)

    custom_cap = cfg.get("caption")
    if custom_cap:
        text_out = (
            str(custom_cap)
            .replace("{filename}", fname or "Media")
            .replace("{size}", humanbytes(fsize) if fsize > 0 else "0 B")
            .replace("{caption}", orig)
        )
    else:
        text_out = orig if (rep_map or cfg.get("remove_urls")) else None

    raw_btn = cfg.get("button")
    btn_style = cfg.get("button_color") or "primary"
    markup = parse_custom_buttons(raw_btn, default_style=btn_style) if raw_btn else None
    return text_out, markup

def _build_home_panel(user_id: int) -> Tuple[str, InlineKeyboardMarkup]:
    active_job_id = _ACTIVE_FWD_LOCKS.get(user_id)
    active_badge = f"⚡ {to_smallcaps('running')}" if active_job_id else f"✅ {to_smallcaps('idle')}"
    text = (
        f"🚀 <b>{to_smallcaps('pro forward panel — ultra 1.10+ lakh/24h engine')}</b>\n\n"
        f"<blockquote>"
        f"• ⚡ <b>{to_smallcaps('engine status')}</b> : <code>{active_badge}</code>\n"
        f"• 🔄 <b>{to_smallcaps('live hot-reload')}</b> : <code>{to_smallcaps('change settings anytime while running')}</code>\n"
        f"• 🎨 <b>{to_smallcaps('button colors')}</b> : <code>{to_smallcaps('kurigram 2.2.28 styled buttons')}</code>\n"
        f"• 🧹 <b>{to_smallcaps('smart cleaner')}</b> : <code>{to_smallcaps('username replace • url removal • unequify')}</code>"
        f"</blockquote>\n\n"
        f"<i>{to_smallcaps('select an option below to configure bots, channels, live filters, or launch ultra-fast forwarding.')}</i>"
        f"{format_watermark_html()}"
    )
    rows = [
        [
            styled_button(f"▶ {to_smallcaps('start forward')}", callback_data=f"fwdp{FWDP_SEP}start_fwd", style="success"),
            styled_button(f"⚙️ {to_smallcaps('settings')}", callback_data=f"fwdp{FWDP_SEP}settings", style="primary"),
        ],
        [
            styled_button(f"🧹 {to_smallcaps('unequify (dedupe)')}", callback_data=f"fwdp{FWDP_SEP}unequify", style="primary"),
            styled_button(f"📡 {to_smallcaps('proghost')}", callback_data=f"fwdp{FWDP_SEP}proghost", style="primary"),
        ],
        [
            styled_button(f"❓ {to_smallcaps('help & guide')}", callback_data=f"fwdp{FWDP_SEP}help"),
            styled_button(f"ℹ️ {to_smallcaps('about')}", callback_data=f"fwdp{FWDP_SEP}about"),
            styled_button(f"💖 {to_smallcaps('donate')}", callback_data=f"fwdp{FWDP_SEP}donate", style="success"),
        ],
        [
            styled_button(f"🔁 {to_smallcaps('live auto-forward')}", callback_data="autofwd|home"),
            styled_button(f"🔄 {to_smallcaps('reset settings')}", callback_data=f"fwdp{FWDP_SEP}reset_confirm", style="danger"),
        ],
        [
            styled_button(f"🏠 {to_smallcaps('home')}", callback_data="nav_home"),
            styled_button(f"❌ {to_smallcaps('close')}", callback_data="close_data", style="danger"),
        ],
    ]
    return text, InlineKeyboardMarkup(rows)

def _build_settings_panel(cfg: Dict[str, Any]) -> Tuple[str, InlineKeyboardMarkup]:
    tag_s = "✅" if cfg.get("forward_tag") else "❌"
    dup_s = "✅" if cfg.get("duplicate", True) else "❌"
    url_s = "✅" if cfg.get("remove_urls") else "❌"
    clr = str(cfg.get("button_color") or "primary")
    text = (
        f"⚙️ <b>{to_smallcaps('forward settings — live instant apply')}</b>\n\n"
        f"<blockquote>"
        f"• 🏷️ <b>{to_smallcaps('forward tag')}</b> : <code>{tag_s}</code> | <b>{to_smallcaps('skip dup')}</b> : <code>{dup_s}</code>\n"
        f"• 🔗 <b>{to_smallcaps('remove urls')}</b> : <code>{url_s}</code> | <b>{to_smallcaps('btn color')}</b> : <code>{to_smallcaps(clr)}</code>\n"
        f"• 📦 <b>{to_smallcaps('size limit')}</b> : <code>{cfg.get('size_mode', '+')} {cfg.get('file_size', 0)} MB</code>\n"
        f"• ⚡ <i>{to_smallcaps('changes apply instantly even while forwarding is active!')}</i>"
        f"</blockquote>{format_watermark_html()}"
    )
    rows = [
        [
            styled_button(f"🤖 {to_smallcaps('bots')}", callback_data=f"fwdp{FWDP_SEP}bots", style="primary"),
            styled_button(f"📢 {to_smallcaps('channels')}", callback_data=f"fwdp{FWDP_SEP}channels", style="primary"),
        ],
        [
            styled_button(f"📝 {to_smallcaps('caption')}", callback_data=f"fwdp{FWDP_SEP}caption"),
            styled_button(f"🗄️ {to_smallcaps('mongo db')}", callback_data=f"fwdp{FWDP_SEP}db"),
        ],
        [
            styled_button(f"🎛️ {to_smallcaps('filters')}", callback_data=f"fwdp{FWDP_SEP}filters", style="success"),
            styled_button(f"🎨 {to_smallcaps('button')}", callback_data=f"fwdp{FWDP_SEP}button", style="primary"),
        ],
        [
            styled_button(f"✨ {to_smallcaps('extra settings')}", callback_data=f"fwdp{FWDP_SEP}extra", style="primary"),
        ],
        [
            styled_button(f"🔙 {to_smallcaps('back')}", callback_data=f"fwdp{FWDP_SEP}home"),
        ],
    ]
    return text, InlineKeyboardMarkup(rows)

def _build_filters_panel(cfg: Dict[str, Any]) -> Tuple[str, InlineKeyboardMarkup]:
    flt = cfg.get("filters") or {}

    def _fbtn(label: str, key: str, val: bool):
        icon = "✅" if val else "❌"
        return styled_button(f"{icon} {to_smallcaps(label)}", callback_data=f"fwdp{FWDP_SEP}togf{FWDP_SEP}{key}", style="success" if val else "danger")

    text = (
        f"🎛️ <b>{to_smallcaps('live filter settings')}</b>\n\n"
        f"<blockquote><i>{to_smallcaps('toggle any filter below — applies immediately to running forwards!')}</i></blockquote>"
        f"{format_watermark_html()}"
    )
    rows = [
        [_fbtn("forward tag", "forward_tag", bool(cfg.get("forward_tag"))), _fbtn("skip duplicate", "duplicate", bool(cfg.get("duplicate", True)))],
        [_fbtn("text", "text", bool(flt.get("text", True))), _fbtn("documents", "document", bool(flt.get("document", True)))],
        [_fbtn("videos", "video", bool(flt.get("video", True))), _fbtn("photos", "photo", bool(flt.get("photo", True)))],
        [_fbtn("audios", "audio", bool(flt.get("audio", True))), _fbtn("voices", "voice", bool(flt.get("voice", True)))],
        [_fbtn("animations", "animation", bool(flt.get("animation", True))), _fbtn("stickers", "sticker", bool(flt.get("sticker", True)))],
        [styled_button(f"🔙 {to_smallcaps('back')}", callback_data=f"fwdp{FWDP_SEP}settings")],
    ]
    return text, InlineKeyboardMarkup(rows)

def _build_extra_panel(cfg: Dict[str, Any]) -> Tuple[str, InlineKeyboardMarkup]:
    flt = cfg.get("filters") or {}
    poll_on = bool(flt.get("poll", True))
    sec_on = bool(cfg.get("protect", False))
    url_on = bool(cfg.get("remove_urls", False))
    rep_cnt = len(cfg.get("replace_username") or {})
    text = (
        f"✨ <b>{to_smallcaps('extra settings — instant live apply')}</b>\n\n"
        f"<blockquote>"
        f"• 📊 <b>{to_smallcaps('poll')}</b> : <code>{'✅' if poll_on else '❌'}</code> | 🔒 <b>{to_smallcaps('secure')}</b> : <code>{'✅' if sec_on else '❌'}</code>\n"
        f"• 🔗 <b>{to_smallcaps('remove urls')}</b> : <code>{'✅' if url_on else '❌'}</code> | 🏷️ <b>{to_smallcaps('replace @user')}</b> : <code>{rep_cnt}</code>\n"
        f"• 📦 <b>{to_smallcaps('size limit')}</b> : <code>{cfg.get('size_mode', '+')} {cfg.get('file_size', 0)} MB</code>\n"
        f"• 🧩 <b>{to_smallcaps('extensions')}</b> : <code>{len(cfg.get('extensions') or [])}</code> | 🔑 <b>{to_smallcaps('keywords')}</b> : <code>{len(cfg.get('keywords') or [])}</code>"
        f"</blockquote>{format_watermark_html()}"
    )
    rows = [
        [
            styled_button(f"{'✅' if poll_on else '❌'} {to_smallcaps('poll')}", callback_data=f"fwdp{FWDP_SEP}togf{FWDP_SEP}poll", style="success" if poll_on else "danger"),
            styled_button(f"{'✅' if sec_on else '❌'} {to_smallcaps('secure messages')}", callback_data=f"fwdp{FWDP_SEP}togf{FWDP_SEP}protect", style="success" if sec_on else "danger"),
        ],
        [
            styled_button(f"📦 {to_smallcaps('size limit')}", callback_data=f"fwdp{FWDP_SEP}size", style="primary"),
            styled_button(f"🧩 {to_smallcaps('extension')}", callback_data=f"fwdp{FWDP_SEP}ext", style="primary"),
        ],
        [
            styled_button(f"🔑 {to_smallcaps('keyword')}", callback_data=f"fwdp{FWDP_SEP}kw", style="primary"),
            styled_button(f"{'✅' if url_on else '❌'} {to_smallcaps('remove urls')}", callback_data=f"fwdp{FWDP_SEP}togf{FWDP_SEP}remove_urls", style="success" if url_on else "danger"),
        ],
        [
            styled_button(f"🏷️ {to_smallcaps('replace username')}", callback_data=f"fwdp{FWDP_SEP}repuser", style="primary"),
        ],
        [styled_button(f"🔙 {to_smallcaps('back')}", callback_data=f"fwdp{FWDP_SEP}settings")],
    ]
    return text, InlineKeyboardMarkup(rows)

def _build_size_panel(cfg: Dict[str, Any]) -> Tuple[str, InlineKeyboardMarkup]:
    mode = str(cfg.get("size_mode") or "+")
    sz = int(cfg.get("file_size") or 0)
    text = (
        f"📦 <b>{to_smallcaps('file size limit')}</b>\n\n"
        f"<blockquote>• ⚖️ <b>{to_smallcaps('mode')}</b> : <code>{mode}</code>\n"
        f"• 💾 <b>{to_smallcaps('limit')}</b> : <code>{sz} MB</code> (<code>0 = {to_smallcaps('disabled')}</code>)</blockquote>"
        f"{format_watermark_html()}"
    )
    rows = [
        [
            styled_button("+", callback_data=f"fwdp{FWDP_SEP}szm{FWDP_SEP}+", style="success" if mode == "+" else None),
            styled_button("=", callback_data=f"fwdp{FWDP_SEP}szm{FWDP_SEP}=", style="success" if mode == "=" else None),
            styled_button("-", callback_data=f"fwdp{FWDP_SEP}szm{FWDP_SEP}-", style="success" if mode == "-" else None),
        ],
        [styled_button("+1", callback_data=f"fwdp{FWDP_SEP}szd{FWDP_SEP}1"), styled_button("-1", callback_data=f"fwdp{FWDP_SEP}szd{FWDP_SEP}-1")],
        [styled_button("+5", callback_data=f"fwdp{FWDP_SEP}szd{FWDP_SEP}5"), styled_button("-5", callback_data=f"fwdp{FWDP_SEP}szd{FWDP_SEP}-5")],
        [styled_button("+10", callback_data=f"fwdp{FWDP_SEP}szd{FWDP_SEP}10"), styled_button("-10", callback_data=f"fwdp{FWDP_SEP}szd{FWDP_SEP}-10")],
        [styled_button("+50", callback_data=f"fwdp{FWDP_SEP}szd{FWDP_SEP}50"), styled_button("-50", callback_data=f"fwdp{FWDP_SEP}szd{FWDP_SEP}-50")],
        [styled_button("+100", callback_data=f"fwdp{FWDP_SEP}szd{FWDP_SEP}100"), styled_button("-100", callback_data=f"fwdp{FWDP_SEP}szd{FWDP_SEP}-100")],
        [styled_button(f"🔙 {to_smallcaps('back')}", callback_data=f"fwdp{FWDP_SEP}extra")],
    ]
    return text, InlineKeyboardMarkup(rows)

def _build_proghost_panel(user_id: int) -> Tuple[str, InlineKeyboardMarkup]:
    cpu = psutil.cpu_percent(interval=None)
    vm = psutil.virtual_memory()
    dk = psutil.disk_usage("/")
    uptime = get_readable_time(time.monotonic() - _BOT_START_TS)
    active_cnt = len(_FWD_JOBS)
    has_lock = user_id in _ACTIVE_FWD_LOCKS
    ghost_status = f"⚠️ {to_smallcaps('locked')}" if has_lock else f"✅ {to_smallcaps('clean')}"
    text = (
        f"📡 <b>{to_smallcaps('proghost diagnostics & server telemetry')}</b>\n\n"
        f"<blockquote>"
        f"• 🧠 <b>{to_smallcaps('cpu')}</b> : <code>{cpu:.1f}%</code>\n"
        f"• 💾 <b>{to_smallcaps('ram')}</b> : <code>{vm.percent:.1f}%</code> ({humanbytes(vm.used)} / {humanbytes(vm.total)})\n"
        f"• 💿 <b>{to_smallcaps('disk')}</b> : <code>{dk.percent:.1f}%</code> ({to_smallcaps('free')}: {humanbytes(dk.free)})\n"
        f"• 🖥️ <b>{to_smallcaps('os / python')}</b> : <code>{platform.system()} / {sys.version.split()[0]}</code>\n"
        f"• 📚 <b>{to_smallcaps('kurigram')}</b> : <code>{PYRO_VERSION}</code> | 🔌 <b>{to_smallcaps('port')}</b> : <code>{Config.PORT}</code>\n"
        f"• ⏱️ <b>{to_smallcaps('uptime')}</b> : <code>{uptime}</code>\n"
        f"• 🚀 <b>{to_smallcaps('active forwards')}</b> : <code>{active_cnt}</code>\n"
        f"• 👻 <b>{to_smallcaps('ghost lock')}</b> : <code>{ghost_status}</code>"
        f"</blockquote>{format_watermark_html()}"
    )
    rows = [
        [
            styled_button(f"🔄 {to_smallcaps('refresh')}", callback_data=f"fwdp{FWDP_SEP}proghost", style="primary"),
            styled_button(f"📊 {to_smallcaps('server stats')}", callback_data="nav_status", style="primary"),
        ],
        [
            styled_button(f"🔓 {to_smallcaps('unlock ghost lock')}", callback_data=f"fwdp{FWDP_SEP}unlock_ghost", style="danger"),
        ],
        [styled_button(f"🔙 {to_smallcaps('back')}", callback_data=f"fwdp{FWDP_SEP}home")],
    ]
    return text, InlineKeyboardMarkup(rows)

def _format_progress_text(job: ForwardJob) -> str:
    total_to_process = max(1, job.last_msg_id - job.skip_count)
    total_all = max(total_to_process, job.last_msg_id)
    done = job.fetched
    remaining = max(0, total_to_process - done)
    pct = min(100.0, (done / total_to_process) * 100.0)
    from plugins.core_utils import ProgressTracker
    if job.progress_tracker is None:
        job.progress_tracker = ProgressTracker(total=float(total_to_process), initial_processed=0.0, window=10)
    snap = job.progress_tracker.update(processed=float(done), total=float(total_to_process))
    elapsed = max(0.5, float(snap.get("elapsed") or (time.monotonic() - job.started_at)))
    speed_s = float(snap.get("speed") or 0.0)
    speed_str = f"{speed_s * 60:.1f} msg/min ({speed_s:.2f}/s)" if speed_s > 0 else "calculating..."
    eta_sec = float(snap.get("eta") or 0.0)
    eta_str = "0s" if remaining == 0 else (get_readable_time(eta_sec) if eta_sec > 0 else "calculating...")
    bar = render_progress_bar(pct, width=10)
    footer_lbl = {
        "running": "PROGRESSING",
        "completed": "COMPLETED",
        "cancelled": "CANCELLED",
        "failed": "FAILED",
    }.get(job.status, str(job.status).upper())
    return (
        f"╔═══ ❰ <b>{to_smallcaps('forward status')}</b> ❱ ═══✦\n"
        f"╟──» <code>{bar}</code> <b>{pct:.1f}%</b>\n"
        f"║\n"
        f"╟──» 📄 <b>{to_smallcaps('fetched')}:</b> <code>{job.skip_count + done:,}</code>\n"
        f"╟──» ✉️ <b>{to_smallcaps('forwarded')}:</b> <code>{job.forwarded:,}</code>\n"
        f"╟──» 📤 <b>{to_smallcaps('remaining')}:</b> <code>{remaining:,}</code>\n"
        f"╟──» 📕 <b>{to_smallcaps('total msg')}:</b> <code>{total_all:,}</code>\n"
        f"╟──» 👥 <b>{to_smallcaps('duplicates')}:</b> <code>{job.duplicate:,}</code>\n"
        f"╟──» 🗑️ <b>{to_smallcaps('deleted')}:</b> <code>{job.deleted:,}</code>\n"
        f"╟──» 📩 <b>{to_smallcaps('skipped')}:</b> <code>{job.skip_count:,}</code>\n"
        f"╟──» 🎯 <b>{to_smallcaps('filtered')}:</b> <code>{job.filtered:,}</code>\n"
        f"╟──» 🚫 <b>{to_smallcaps('blacklist')}:</b> <code>{job.blacklist_filtered:,}</code>\n"
        f"╟──» 🔧 <b>{to_smallcaps('size filter')}:</b> <code>{job.size_filtered:,}</code>\n"
        f"║\n"
        f"╟──» 📊 <b>{to_smallcaps('bot status')}</b>\n"
        f"╟──» 🧰 <code>{html.escape(job.worker_name)}</code>: <code>{html.escape(job.worker_state)}</code>\n"
        f"║\n"
        f"╟──» 📈 <b>{to_smallcaps('speed')}:</b> <code>{speed_str}</code>\n"
        f"╟──» ⏳ <b>{to_smallcaps('eta')}:</b> <code>{eta_str}</code>\n"
        f"╟──» ⏱ <b>{to_smallcaps('elapsed')}:</b> <code>{get_readable_time(elapsed)}</code>\n"
        f"╚═══ ❰ <b>{to_smallcaps(footer_lbl)}</b> ❱ ═══✦{format_watermark_html()}"
    )

def _progress_markup(job: ForwardJob) -> InlineKeyboardMarkup:
    if job.status in ("completed", "cancelled", "failed"):
        rows = [
            [
                styled_button(f"💬 {to_smallcaps('support group')}", url=GRP_LNK, style="primary"),
                styled_button(f"📣 {to_smallcaps('update channel')}", url=Config.WATERMARK_URL, style="success"),
            ]
        ]
        if job.status == "failed":
            rows.insert(0, [styled_button(f"🔄 {to_smallcaps('retry')}", callback_data=f"fwdp{FWDP_SEP}retry{FWDP_SEP}{job.job_id}", style="primary")])
        return InlineKeyboardMarkup(rows)
    pct = (job.fetched / max(1, job.total)) * 100.0
    bar = render_progress_bar(pct, width=10)
    return InlineKeyboardMarkup([
        [styled_button(f"[{bar}] {pct:.1f}%", callback_data=f"fwdp{FWDP_SEP}status{FWDP_SEP}{job.job_id}", style="success")],
        [styled_button(f"⚙️ {to_smallcaps('live settings (instant)')}", callback_data=f"fwdp{FWDP_SEP}settings", style="primary")],
        [styled_button(f"🛑 {to_smallcaps('cancel')}", callback_data=f"fwdp{FWDP_SEP}cancel_job{FWDP_SEP}{job.job_id}", style="danger")],
    ])

async def _update_stage_msg(bot: Client, job: ForwardJob, stage_lines: List[str]):
    try:
        from plugins.core_utils import rate_limit_manager
        if rate_limit_manager.is_in_cooldown(job.status_chat_id):
            return
        await execute_with_floodwait(
            bot.edit_message_text,
            chat_id=job.status_chat_id,
            message_id=job.status_msg_id,
            text="\n".join(stage_lines) + format_watermark_html(),
            parse_mode=enums.ParseMode.HTML,
            reply_markup=_progress_markup(job),
            link_preview_options=make_link_preview_options(True),
        )
    except Exception:
        pass

def _fwdp_task_params(job: ForwardJob, resume_skip: Optional[int] = None) -> Dict[str, Any]:
    return {
        "job_id": job.job_id,
        "source_id": job.source_id,
        "source_title": job.source_title,
        "target_id": job.target_id,
        "target_title": job.target_title,
        "last_msg_id": int(job.last_msg_id or 0),
        "skip_count": int(resume_skip if resume_skip is not None else job.skip_count),
        "fetched": int(job.fetched),
        "forwarded": int(job.forwarded),
        "deleted": int(job.deleted),
        "duplicate": int(job.duplicate),
        "filtered": int(job.filtered),
        "failed": int(job.failed),
    }


async def _run_forward_job(
    bot: Client,
    job: ForwardJob,
    task_id: Optional[str] = None,
    is_recovery: bool = False,
) -> Optional[Dict[str, Any]]:
    user_id = job.user_id
    worker: Optional[Client] = None
    own_worker = False
    seen_uids: Set[str] = set()
    stages = [f"🚀 <b>{to_smallcaps('starting forward')}...</b>"]
    rec_tid = str(task_id or f"fwdp_{job.job_id}")
    last_db_ts = 0.0
    last_checkpoint_id = int(job.skip_count or 0)
    label_name = f"{job.source_title} -> {job.target_title}"[:96]
    try:
        existing_rec = await task_repo.get_task(rec_tid)
        if not existing_rec:
            await task_repo.create_task(
                task_id=rec_tid,
                task_type="forward_panel",
                user_id=user_id,
                chat_id=job.status_chat_id,
                original_message_id=int(job.status_msg_id or 0),
                status_chat_id=job.status_chat_id,
                status_message_id=int(job.status_msg_id or 0),
                file_name=label_name,
                file_size=0,
                mime_type="forward/panel",
                params=_fwdp_task_params(job),
            )
        else:
            await task_repo.update_task(
                rec_tid,
                {
                    "status": "running",
                    "stage": "forwarding",
                    "status_chat_id": job.status_chat_id,
                    "status_message_id": int(job.status_msg_id or 0),
                    "recovered": bool(is_recovery or existing_rec.get("recovered", False)),
                    "recovery_count": int(existing_rec.get("recovery_count", 0) or 0) + (1 if is_recovery else 0),
                    "params": _fwdp_task_params(job),
                },
            )
    except Exception:
        pass

    async def _checkpoint_fwdp(status_val: str = "running", stage_val: str = "forwarding", force: bool = False):
        nonlocal last_db_ts
        now = time.monotonic()
        if not force and (now - last_db_ts) < 6.0:
            return
        last_db_ts = now
        pct = min(99.0, round((job.fetched / max(1, job.total)) * 100.0, 1)) if status_val == "running" else (100.0 if status_val == "completed" else 0.0)
        upd: Dict[str, Any] = {
            "status": status_val,
            "stage": stage_val,
            "progress_pct": pct,
            "params": _fwdp_task_params(job, resume_skip=last_checkpoint_id),
        }
        if job.last_error:
            upd["last_error"] = str(job.last_error)[:400]
        if status_val == "completed":
            upd["completed_at"] = float(time.time())
        try:
            await task_repo.update_task(rec_tid, upd)
        except Exception:
            pass
    try:
        await _update_stage_msg(bot, job, stages)
        await get_fwd_settings(user_id)
        stages.append(f"✅ {to_smallcaps('settings loaded')}")
        await _update_stage_msg(bot, job, stages)

        stages.append(f"🔗 {to_smallcaps('connecting bots...')}")
        await _update_stage_msg(bot, job, stages)
        bot_doc = await get_user_bots(user_id)
        if bot_doc:
            worker = await _create_worker_client(bot_doc, f"fwd_{user_id}")
            await asyncio.wait_for(worker.start(), timeout=90)
            own_worker = True
            me_w = await worker.get_me()
            job.worker_name = getattr(me_w, "username", None) or getattr(me_w, "first_name", "WorkerBot")
        else:
            worker = bot
            me_w = getattr(bot, "me", None) or await bot.get_me()
            job.worker_name = getattr(me_w, "username", None) or getattr(me_w, "first_name", "MainBot")

        stages.append(f"🔍 {to_smallcaps('checking channel access...')}")
        await _update_stage_msg(bot, job, stages)
        try:
            await asyncio.wait_for(worker.get_chat(job.source_id), timeout=45)
        except Exception:
            pass
        try:
            await asyncio.wait_for(worker.get_chat(job.target_id), timeout=45)
        except Exception:
            pass

        stages.append(f"⚡ {to_smallcaps('starting forward')}")
        job.worker_state = "Running ⚡"
        job.started_at = time.monotonic()
        await _update_stage_msg(bot, job, stages)
        try:
            await bot.edit_message_text(
                chat_id=job.status_chat_id,
                message_id=job.status_msg_id,
                text=_format_progress_text(job),
                parse_mode=enums.ParseMode.HTML,
                reply_markup=_progress_markup(job),
                link_preview_options=make_link_preview_options(True),
            )
        except Exception:
            pass

        start_id = max(1, job.skip_count + 1)
        end_id = max(start_id, job.last_msg_id)
        batch_size = 100
        send_delay = 0.85
        batch_send_delay = 2.2
        clean_send_streak = 0

        async def _pace_wait(delay_sec: float) -> bool:
            if delay_sec <= 0.02:
                return not job.cancel_event.is_set()
            try:
                await asyncio.wait_for(job.cancel_event.wait(), timeout=delay_sec)
                return False
            except asyncio.TimeoutError:
                return not job.cancel_event.is_set()

        for batch_start in range(start_id, end_id + 1, batch_size):
            if job.cancel_event.is_set():
                job.status = "cancelled"
                break
            last_checkpoint_id = max(last_checkpoint_id, batch_start - 1)
            await _checkpoint_fwdp("running", "forwarding", force=False)
            batch_ids = list(range(batch_start, min(end_id + 1, batch_start + batch_size)))
            msgs = None
            for _attempt in range(5):
                try:
                    msgs = await asyncio.wait_for(worker.get_messages(job.source_id, batch_ids), timeout=120)
                    break
                except FloodWait as fw:
                    if not await pro_floodwait_sleep(int(_flood_wait_seconds(fw)), "fwd_batch", attempt=_attempt):
                        break
                except asyncio.TimeoutError:
                    continue
                except Exception as err:
                    job.last_error = str(err)
            if not msgs:
                job.fetched += len(batch_ids)
                job.deleted += len(batch_ids)
                continue
            if not isinstance(msgs, list):
                msgs = [msgs]

            live_cfg_batch = await get_fwd_settings(user_id)
            if live_cfg_batch.get("forward_tag"):
                eligible_ids: List[int] = []
                for msg in msgs:
                    if job.cancel_event.is_set():
                        job.status = "cancelled"
                        break
                    job.fetched += 1
                    if not msg or getattr(msg, "empty", False) or getattr(msg, "service", False):
                        job.deleted += 1
                        continue
                    ok, reason = _passes_live_filters(msg, live_cfg_batch, seen_uids)
                    if not ok:
                        r_low = str(reason or "").lower()
                        if r_low == "duplicate":
                            job.duplicate += 1
                        elif "keyword" in r_low or "black" in r_low:
                            job.blacklist_filtered += 1
                        elif "size" in r_low:
                            job.size_filtered += 1
                        else:
                            job.filtered += 1
                        continue
                    eligible_ids.append(msg.id)
                for chunk_i in range(0, len(eligible_ids), 20):
                    if job.cancel_event.is_set():
                        job.status = "cancelled"
                        break
                    live_cfg_now = await get_fwd_settings(user_id)
                    sub_ids = eligible_ids[chunk_i:chunk_i + 20]
                    protect_flag = bool(live_cfg_now.get("protect", False))
                    sent_chunk = False
                    for _try in range(5):
                        try:
                            await asyncio.wait_for(
                                worker.forward_messages(
                                    chat_id=job.target_id,
                                    from_chat_id=job.source_id,
                                    message_ids=sub_ids,
                                    protect_content=protect_flag,
                                ),
                                timeout=120,
                            )
                            sent_chunk = True
                            job.forwarded += len(sub_ids)
                            clean_send_streak += 1
                            if clean_send_streak >= 12 and batch_send_delay > 1.8:
                                batch_send_delay = max(1.8, round(batch_send_delay * 0.9, 2))
                                clean_send_streak = 0
                            break
                        except FloodWait as fw:
                            fw_s = int(_flood_wait_seconds(fw)) + 1
                            clean_send_streak = 0
                            batch_send_delay = min(6.0, max(round(batch_send_delay * 1.5, 2), 3.2))
                            if not await pro_floodwait_sleep(fw_s, "fwd_batch_send", chat_id=job.target_id, attempt=_try):
                                break
                        except asyncio.TimeoutError:
                            continue
                        except (ChatForwardsRestricted, ChatWriteForbidden, ChannelPrivate, ChannelInvalid, PeerIdInvalid) as fatal_err:
                            job.last_error = str(fatal_err)
                            job.status = "failed"
                            job.cancel_event.set()
                            break
                        except Exception as send_err:
                            job.last_error = str(send_err)
                    if not sent_chunk and job.status == "running":
                        job.failed += len(sub_ids)
                    elif sent_chunk and not await _pace_wait(batch_send_delay):
                        job.status = "cancelled"
                        break
                    now = time.monotonic()
                    if now - job.last_update >= 6.0:
                        job.last_update = now
                        try:
                            await bot.edit_message_text(
                                chat_id=job.status_chat_id,
                                message_id=job.status_msg_id,
                                text=_format_progress_text(job),
                                parse_mode=enums.ParseMode.HTML,
                                reply_markup=_progress_markup(job),
                                link_preview_options=make_link_preview_options(True),
                            )
                        except Exception:
                            pass
                continue

            for msg in msgs:
                if job.cancel_event.is_set():
                    job.status = "cancelled"
                    break
                job.fetched += 1
                if not msg or getattr(msg, "empty", False) or getattr(msg, "service", False):
                    job.deleted += 1
                    continue

                live_cfg = await get_fwd_settings(user_id)
                ok, reason = _passes_live_filters(msg, live_cfg, seen_uids)
                if not ok:
                    r_low = str(reason or "").lower()
                    if r_low == "duplicate":
                        job.duplicate += 1
                    elif "keyword" in r_low or "black" in r_low:
                        job.blacklist_filtered += 1
                    elif "size" in r_low:
                        job.size_filtered += 1
                    else:
                        job.filtered += 1
                    continue

                sent = False
                for _try in range(5):
                    try:
                        protect_flag = bool(live_cfg.get("protect", False))
                        if live_cfg.get("forward_tag"):
                            await asyncio.wait_for(
                                worker.forward_messages(
                                    chat_id=job.target_id,
                                    from_chat_id=job.source_id,
                                    message_ids=msg.id,
                                    protect_content=protect_flag,
                                ),
                                timeout=120,
                            )
                        else:
                            new_cap, markup = _build_processed_caption(msg, live_cfg)
                            copy_kwargs: Dict[str, Any] = {"protect_content": protect_flag}
                            if new_cap is not None and not msg.text:
                                copy_kwargs["caption"] = new_cap
                            if markup is not None:
                                copy_kwargs["reply_markup"] = markup
                            if msg.text and new_cap is not None:
                                await asyncio.wait_for(
                                    worker.send_message(
                                        chat_id=job.target_id,
                                        text=new_cap,
                                        reply_markup=markup,
                                        protect_content=protect_flag,
                                        link_preview_options=make_link_preview_options(True),
                                    ),
                                    timeout=120,
                                )
                            else:
                                await asyncio.wait_for(
                                    msg.copy(chat_id=job.target_id, **copy_kwargs),
                                    timeout=120,
                                )
                        sent = True
                        job.forwarded += 1
                        clean_send_streak += 1
                        if clean_send_streak >= 25 and send_delay > 0.85:
                            send_delay = max(0.85, round(send_delay * 0.9, 2))
                            clean_send_streak = 0
                        break
                    except FloodWait as fw:
                        fw_s = int(_flood_wait_seconds(fw)) + 1
                        clean_send_streak = 0
                        send_delay = min(3.5, max(round(send_delay * 1.45, 2), 2.4))
                        if not await pro_floodwait_sleep(fw_s, "fwd_send", chat_id=job.target_id, attempt=_try):
                            break
                    except asyncio.TimeoutError:
                        continue
                    except (ChatForwardsRestricted, ChatWriteForbidden, ChannelPrivate, ChannelInvalid, PeerIdInvalid) as fatal_err:
                        job.last_error = str(fatal_err)
                        job.status = "failed"
                        job.cancel_event.set()
                        break
                    except Exception as send_err:
                        job.last_error = str(send_err)
                if not sent and job.status == "running":
                    job.failed += 1
                elif sent and not await _pace_wait(send_delay):
                    job.status = "cancelled"
                    break

                now = time.monotonic()
                if now - job.last_update >= 6.0:
                    job.last_update = now
                    try:
                        await bot.edit_message_text(
                            chat_id=job.status_chat_id,
                            message_id=job.status_msg_id,
                            text=_format_progress_text(job),
                            parse_mode=enums.ParseMode.HTML,
                            reply_markup=_progress_markup(job),
                            link_preview_options=make_link_preview_options(True),
                        )
                    except MessageNotModified:
                        pass
                    except Exception:
                        pass

        if job.status == "running":
            job.status = "completed"
            last_checkpoint_id = end_id
        if job.status == "completed":
            await _checkpoint_fwdp("completed", "completed", force=True)
        elif job.status == "cancelled":
            await _checkpoint_fwdp("cancelled", "cancelled", force=True)
        else:
            await _checkpoint_fwdp("failed", "forwarding", force=True)
    except asyncio.CancelledError:
        job.status = "interrupted"
        await _checkpoint_fwdp("interrupted", "forwarding", force=True)
        raise
    except Exception as e:
        job.status = "failed"
        job.last_error = str(e)
        await _checkpoint_fwdp("failed", "forwarding", force=True)
    finally:
        if own_worker and worker is not None:
            try:
                await worker.stop()
            except Exception:
                pass
        _ACTIVE_FWD_LOCKS.pop(user_id, None)
        _TARGET_CHAT_LOCKS.pop(job.target_id, None)
        try:
            final_txt = _format_progress_text(job)
            if job.last_error and job.status == "failed":
                final_txt += f"\n\n⚠️ <code>{html.escape(job.last_error[:200])}</code>"
            await bot.edit_message_text(
                chat_id=job.status_chat_id,
                message_id=job.status_msg_id,
                text=final_txt,
                parse_mode=enums.ParseMode.HTML,
                reply_markup=_progress_markup(job),
                link_preview_options=make_link_preview_options(True),
            )
        except Exception:
            pass
    try:
        return await task_repo.get_task(rec_tid)
    except Exception:
        return None


async def recover_forward_panel_task(bot: Client, doc: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    tid = str(doc.get("task_id") or "")
    uid = int(doc.get("user_id") or 0)
    params = dict(doc.get("params") or {})
    source_id = params.get("source_id")
    target_id = params.get("target_id")
    last_msg_id = int(params.get("last_msg_id") or 0)
    if not source_id or not target_id or not uid or last_msg_id <= 0:
        await task_repo.update_task(tid, {"status": "failed", "last_error": "Incomplete forward panel task metadata"})
        return await task_repo.get_task(tid)

    job_id = str(params.get("job_id") or uuid.uuid4().hex[:8])
    status_chat = int(doc.get("status_chat_id") or doc.get("chat_id") or uid)
    status_msg_id = int(doc.get("status_message_id") or 0)
    try:
        sent_status = await bot.send_message(
            chat_id=status_chat,
            text=f"♻️ <b>{to_smallcaps('recovering forward panel task')}...</b>",
            parse_mode=enums.ParseMode.HTML,
        )
        status_msg_id = int(getattr(sent_status, "id", status_msg_id) or status_msg_id)
    except Exception:
        pass

    job = ForwardJob(
        job_id=job_id,
        user_id=uid,
        status_chat_id=status_chat,
        status_msg_id=status_msg_id,
        source_id=source_id,
        source_title=str(params.get("source_title") or source_id),
        target_id=int(target_id),
        target_title=str(params.get("target_title") or target_id),
        last_msg_id=last_msg_id,
        skip_count=int(params.get("skip_count") or 0),
        fetched=int(params.get("fetched") or 0),
        forwarded=int(params.get("forwarded") or 0),
        deleted=int(params.get("deleted") or 0),
        duplicate=int(params.get("duplicate") or 0),
        filtered=int(params.get("filtered") or 0),
        failed=int(params.get("failed") or 0),
    )
    _FWD_JOBS[job_id] = job
    _ACTIVE_FWD_LOCKS[uid] = job_id
    _TARGET_CHAT_LOCKS[int(target_id)] = job_id
    return await _run_forward_job(bot, job, task_id=tid, is_recovery=True)

async def _run_unequify_job(bot: Client, user_id: int, chat_id: Union[int, str], last_id: int, status_msg: Message):
    bot_doc = await get_user_bots(user_id)
    if not bot_doc or bot_doc.get("is_bot"):
        return await safe_edit_text(
            status_msg,
            f"⚠️ <b>{to_smallcaps('userbot session required for unequify!')}</b>\n\n<i>{to_smallcaps('add or login a userbot in forward panel → settings → bots.')}</i>{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
        )
    cancel_ev = asyncio.Event()
    _UNEQUIFY_JOBS[user_id] = {"cancel": cancel_ev}
    worker = await _create_worker_client(bot_doc, f"uneq_{user_id}")
    seen: Set[str] = set()
    to_del: List[int] = []
    scanned = deleted = unsupported = 0
    last_ui = time.monotonic()
    try:
        await asyncio.wait_for(worker.start(), timeout=30)
        for batch_start in range(1, max(1, last_id) + 1, 100):
            if cancel_ev.is_set():
                break
            ids = list(range(batch_start, min(last_id + 1, batch_start + 100)))
            try:
                msgs = await asyncio.wait_for(worker.get_messages(chat_id, ids), timeout=25)
            except FloodWait as fw:
                await pro_floodwait_sleep(int(_flood_wait_seconds(fw)) + 1, "unequify_get")
                msgs = await asyncio.wait_for(worker.get_messages(chat_id, ids), timeout=25)
            if not isinstance(msgs, list):
                msgs = [msgs]
            for m in msgs:
                if cancel_ev.is_set():
                    break
                scanned += 1
                if not m or getattr(m, "empty", False):
                    continue
                kind, _, _, uid = _extract_media_info(m)
                if not uid or kind in ("text", "poll", "other"):
                    unsupported += 1
                    continue
                if uid in seen:
                    to_del.append(m.id)
                    if len(to_del) >= 100:
                        try:
                            await worker.delete_messages(chat_id, to_del)
                            deleted += len(to_del)
                        except FloodWait as fw:
                            await pro_floodwait_sleep(int(_flood_wait_seconds(fw)) + 1, "unequify_del")
                            await worker.delete_messages(chat_id, to_del)
                            deleted += len(to_del)
                        to_del.clear()
                else:
                    seen.add(uid)
            if time.monotonic() - last_ui >= 4.0:
                last_ui = time.monotonic()
                await safe_edit_text(
                    status_msg,
                    f"🧹 <b>{to_smallcaps('unequify scanning...')}</b>\n\n<blockquote>• 🔍 <b>{to_smallcaps('scanned')}</b> : <code>{scanned:,}</code> / <code>{last_id:,}</code>\n• 🗑️ <b>{to_smallcaps('deleted duplicates')}</b> : <code>{deleted:,}</code>\n• ⏭️ <b>{to_smallcaps('unsupported')}</b> : <code>{unsupported:,}</code></blockquote>{format_watermark_html()}",
                    parse_mode=enums.ParseMode.HTML,
                    reply_markup=InlineKeyboardMarkup([[styled_button(f"🛑 {to_smallcaps('cancel')}", callback_data=f"fwdp{FWDP_SEP}cancel_uneq", style="danger")]]),
                )
        if to_del and not cancel_ev.is_set():
            await worker.delete_messages(chat_id, to_del)
            deleted += len(to_del)
        await safe_edit_text(
            status_msg,
            f"✅ <b>{to_smallcaps('unequify completed!')}</b>\n\n<blockquote>• 🔍 <b>{to_smallcaps('total scanned')}</b> : <code>{scanned:,}</code>\n• 🗑️ <b>{to_smallcaps('duplicates deleted')}</b> : <code>{deleted:,}</code>\n• ⏭️ <b>{to_smallcaps('unsupported')}</b> : <code>{unsupported:,}</code></blockquote>{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([[styled_button(f"💬 {to_smallcaps('support group')}", url=GRP_LNK, style="primary")]]),
        )
    except Exception as err:
        await safe_edit_text(
            status_msg,
            f"❌ <b>{to_smallcaps('unequify error')}</b> : <code>{html.escape(str(err))}</code>{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
        )
    finally:
        _UNEQUIFY_JOBS.pop(user_id, None)
        try:
            await worker.stop()
        except Exception:
            pass

@Client.on_message(filters.private & filters.command(["fwd", "forwardpanel"], prefixes=COMMAND_PREFIXES))
async def fwd_panel_cmd(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    txt, kb = _build_home_panel(uid)
    await safe_reply_text(message, txt, parse_mode=enums.ParseMode.HTML, reply_markup=kb, link_preview_options=make_link_preview_options(True))

@Client.on_message(filters.private & filters.command(["unequify"], prefixes=COMMAND_PREFIXES))
async def unequify_cmd(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    _USER_STATES[uid] = {"step": "unequify_source"}
    await safe_reply_text(
        message,
        f"🧹 <b>{to_smallcaps('unequify — duplicate media remover')}</b>\n\n<blockquote>{to_smallcaps('forward the last message from the target channel/group or send its telegram message link. send /cancel to abort.')}</blockquote>{format_watermark_html()}",
        parse_mode=enums.ParseMode.HTML,
    )

@Client.on_message(filters.private & filters.command(["proghost", "progress", "host"], prefixes=COMMAND_PREFIXES))
async def proghost_cmd(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    txt, kb = _build_proghost_panel(uid)
    await safe_reply_text(message, txt, parse_mode=enums.ParseMode.HTML, reply_markup=kb, link_preview_options=make_link_preview_options(True))

@Client.on_message(filters.private & filters.command(["donate"], prefixes=COMMAND_PREFIXES))
async def donate_cmd(client: Client, message: Message):
    await safe_reply_text(
        message,
        f"💖 <b>{to_smallcaps('support & donate')}</b>\n\n<blockquote>{to_smallcaps('thank you for supporting multi task bot – mmw botz! join our updates channel & support group for premium features.')}</blockquote>{format_watermark_html()}",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=InlineKeyboardMarkup([[styled_button(f"📣 {to_smallcaps('updates channel')}", url=Config.WATERMARK_URL, style="success"), styled_button(f"💬 {to_smallcaps('support group')}", url=GRP_LNK, style="primary")]]),
    )

@Client.on_message(filters.private & filters.command(["reset"], prefixes=COMMAND_PREFIXES))
async def reset_fwd_cmd(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    await reset_fwd_settings(uid)
    await safe_reply_text(message, f"✅ <b>{to_smallcaps('your forward settings have been reset to defaults!')}</b>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.private & filters.command(["resetall"], prefixes=COMMAND_PREFIXES))
async def resetall_fwd_cmd(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    if not is_admin_sync(uid):
        return await safe_reply_text(message, f"🚫 <b>{to_smallcaps('admin only command!')}</b>", parse_mode=enums.ParseMode.HTML)
    _LIVE_FWD_SETTINGS.clear()
    col = _get_col("fwd_configs")
    if col is not None:
        try:
            await col.delete_many({})
        except Exception:
            pass
    await safe_reply_text(message, f"✅ <b>{to_smallcaps('all users forward settings reset!')}</b>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.private & filters.command(["stopfwd", "stop"], prefixes=COMMAND_PREFIXES))
async def stop_fwd_cmd(client: Client, message: Message):
    uid = message.from_user.id if message.from_user else 0
    fwdp_stopped = 0
    for jid, job in list(_FWD_JOBS.items()):
        if int(getattr(job, "user_id", 0) or 0) == int(uid):
            job.cancel_event.set()
            job.status = "cancelled"
            if job.worker_task and not job.worker_task.done():
                job.worker_task.cancel()
            _TARGET_CHAT_LOCKS.pop(getattr(job, "target_id", None), None)
            _FWD_JOBS.pop(jid, None)
            fwdp_stopped += 1
    _ACTIVE_FWD_LOCKS.pop(uid, None)
    uj = _UNEQUIFY_JOBS.pop(uid, None)
    if uj and uj.get("cancel"):
        uj["cancel"].set()
        fwdp_stopped += 1
    if _USER_STATES.pop(uid, None) is not None:
        fwdp_stopped += 1

    fwd_stopped = 0
    try:
        from plugins.forward import SHIFT_JOBS, USER_ACTIVE_SHIFT
        for jid, job in list(SHIFT_JOBS.items()):
            if int(getattr(job, "owner_id", 0) or 0) == int(uid):
                job.stop_event.set()
                job.pause_event.set()
                job.phase = "stopped"
                if job.worker_task and not job.worker_task.done():
                    job.worker_task.cancel()
                SHIFT_JOBS.pop(jid, None)
                fwd_stopped += 1
        USER_ACTIVE_SHIFT.pop(uid, None)
    except Exception:
        pass

    tor_stopped = 0
    try:
        from plugins.torrent import stop_user_torrent_tasks
        tor_stopped = await stop_user_torrent_tasks(uid)
    except Exception:
        tor_stopped = 0

    mgr_stopped = 0
    try:
        from plugins.core_utils import task_manager
        mgr_stopped = await task_manager.cancel_user_tasks(uid)
    except Exception:
        mgr_stopped = 0

    db_stopped = 0
    try:
        pend_st = [
            "queued", "running", "downloading", "downloaded", "encoding",
            "encoded", "uploading", "forwarding", "scanning", "interrupted", "retrying",
        ]
        db_stopped = len(await task_repo.clear_tasks(user_id=uid, statuses=pend_st, mark_cancelled=True))
    except Exception:
        pass

    total = fwdp_stopped + fwd_stopped + tor_stopped + mgr_stopped + db_stopped
    if total > 0:
        return await safe_reply_text(
            message,
            f"🛑 <b>{to_smallcaps('all active & pending tasks stopped!')}</b>\n\n"
            f"• 🧲 <b>{to_smallcaps('torrent / join')}:</b> <code>{tor_stopped}</code>\n"
            f"• 🗜 <b>{to_smallcaps('compress / rename')}:</b> <code>{mgr_stopped}</code>\n"
            f"• ⏩ <b>{to_smallcaps('forward')}:</b> <code>{fwd_stopped}</code> │ 🚀 <b>{to_smallcaps('fwd panel')}:</b> <code>{fwdp_stopped}</code>\n"
            f"• 📋 <b>{to_smallcaps('pending queue cleared')}:</b> <code>{db_stopped}</code>"
            f"{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
        )
    await safe_reply_text(message, f"ℹ️ <b>{to_smallcaps('no active forwarding, torrent, or media task found.')}</b>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)

@Client.on_callback_query(filters.regex(r"^fwdp\|"))
async def fwdp_callback_router(client: Client, query: CallbackQuery):
    uid = query.from_user.id if query.from_user else 0
    parts = query.data.split(FWDP_SEP)
    action = parts[1] if len(parts) > 1 else "home"
    arg = parts[2] if len(parts) > 2 else ""

    if action == "home":
        txt, kb = _build_home_panel(uid)
        await safe_answer_callback(query)
        return await safe_edit_text(query.message, txt, parse_mode=enums.ParseMode.HTML, reply_markup=kb, link_preview_options=make_link_preview_options(True))

    if action == "settings":
        cfg = await get_fwd_settings(uid)
        txt, kb = _build_settings_panel(cfg)
        await safe_answer_callback(query)
        return await safe_edit_text(query.message, txt, parse_mode=enums.ParseMode.HTML, reply_markup=kb, link_preview_options=make_link_preview_options(True))

    if action == "filters":
        cfg = await get_fwd_settings(uid)
        txt, kb = _build_filters_panel(cfg)
        await safe_answer_callback(query)
        return await safe_edit_text(query.message, txt, parse_mode=enums.ParseMode.HTML, reply_markup=kb, link_preview_options=make_link_preview_options(True))

    if action == "togf":
        cfg = await get_fwd_settings(uid)
        if arg in ("forward_tag", "duplicate", "protect", "remove_urls"):
            cfg[arg] = not bool(cfg.get(arg))
        else:
            flt = cfg.setdefault("filters", {})
            flt[arg] = not bool(flt.get(arg, True))
        cfg = await save_fwd_settings(uid, cfg)
        await safe_answer_callback(query, to_smallcaps("applied instantly!"))
        if arg in ("poll", "protect", "remove_urls"):
            txt, kb = _build_extra_panel(cfg)
        else:
            txt, kb = _build_filters_panel(cfg)
        return await safe_edit_text(query.message, txt, parse_mode=enums.ParseMode.HTML, reply_markup=kb, link_preview_options=make_link_preview_options(True))

    if action == "extra":
        cfg = await get_fwd_settings(uid)
        txt, kb = _build_extra_panel(cfg)
        await safe_answer_callback(query)
        return await safe_edit_text(query.message, txt, parse_mode=enums.ParseMode.HTML, reply_markup=kb, link_preview_options=make_link_preview_options(True))

    if action == "size":
        cfg = await get_fwd_settings(uid)
        txt, kb = _build_size_panel(cfg)
        await safe_answer_callback(query)
        return await safe_edit_text(query.message, txt, parse_mode=enums.ParseMode.HTML, reply_markup=kb, link_preview_options=make_link_preview_options(True))

    if action == "szm" and arg in ("+", "=", "-"):
        cfg = await get_fwd_settings(uid)
        cfg["size_mode"] = arg
        cfg = await save_fwd_settings(uid, cfg)
        txt, kb = _build_size_panel(cfg)
        await safe_answer_callback(query, f"{to_smallcaps('mode')} {arg}")
        return await safe_edit_text(query.message, txt, parse_mode=enums.ParseMode.HTML, reply_markup=kb, link_preview_options=make_link_preview_options(True))

    if action == "szd":
        cfg = await get_fwd_settings(uid)
        cfg["file_size"] = max(0, int(cfg.get("file_size") or 0) + int(arg or 0))
        cfg = await save_fwd_settings(uid, cfg)
        txt, kb = _build_size_panel(cfg)
        await safe_answer_callback(query, f"{cfg['file_size']} MB")
        return await safe_edit_text(query.message, txt, parse_mode=enums.ParseMode.HTML, reply_markup=kb, link_preview_options=make_link_preview_options(True))

    if action == "bots":
        bdoc = await get_user_bots(uid)
        info = f"<code>{html.escape(str(bdoc.get('name') or 'Saved'))}</code> ({to_smallcaps('bot' if bdoc.get('is_bot') else 'userbot')})" if bdoc else f"<code>{to_smallcaps('none')}</code>"
        rows = [
            [styled_button(f"🤖 {to_smallcaps('add bot')}", callback_data=f"fwdp{FWDP_SEP}ask{FWDP_SEP}add_bot", style="primary"), styled_button(f"👤 {to_smallcaps('add user bot')}", callback_data=f"fwdp{FWDP_SEP}ask{FWDP_SEP}add_ubot", style="primary")],
            [styled_button(f"📱 {to_smallcaps('login user bot')}", callback_data=f"fwdp{FWDP_SEP}ask{FWDP_SEP}login_phone", style="success")],
        ]
        if bdoc:
            rows.append([styled_button(f"🗑️ {to_smallcaps('remove')}", callback_data=f"fwdp{FWDP_SEP}rm_bot", style="danger")])
        rows.append([styled_button(f"🔙 {to_smallcaps('back')}", callback_data=f"fwdp{FWDP_SEP}settings")])
        await safe_answer_callback(query)
        return await safe_edit_text(query.message, f"🤖 <b>{to_smallcaps('bot & userbot manager')}</b>\n\n<blockquote>• <b>{to_smallcaps('selected')}</b> : {info}</blockquote>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))

    if action == "rm_bot":
        await remove_user_bot(uid)
        await safe_answer_callback(query, to_smallcaps("removed!"))
        return await fwdp_callback_router(client, CallbackQuery(id=query.id, from_user=query.from_user, chat_instance=query.chat_instance, message=query.message, data=f"fwdp{FWDP_SEP}bots"))

    if action == "channels":
        chs = await get_user_channels(uid)
        rows = [[styled_button(f"➕ {to_smallcaps('add channel')}", callback_data=f"fwdp{FWDP_SEP}ask{FWDP_SEP}add_ch", style="success")]]
        for ch in chs[:15]:
            rows.append([
                styled_button(f"📢 {str(ch.get('title', ch['chat_id']))[:24]}", callback_data=f"fwdp{FWDP_SEP}ch_info{FWDP_SEP}{ch['chat_id']}"),
                styled_button("🗑️", callback_data=f"fwdp{FWDP_SEP}rm_ch{FWDP_SEP}{ch['chat_id']}", style="danger"),
            ])
        rows.append([styled_button(f"🔙 {to_smallcaps('back')}", callback_data=f"fwdp{FWDP_SEP}settings")])
        await safe_answer_callback(query)
        return await safe_edit_text(query.message, f"📢 <b>{to_smallcaps('target channels')}</b> (<code>{len(chs)}</code>){format_watermark_html()}", parse_mode=enums.ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))

    if action == "rm_ch" and arg:
        await remove_user_channel(uid, int(arg))
        await safe_answer_callback(query, to_smallcaps("channel removed!"))
        query.data = f"fwdp{FWDP_SEP}channels"
        return await fwdp_callback_router(client, query)

    if action == "caption":
        cfg = await get_fwd_settings(uid)
        cur = html.escape(str(cfg.get("caption") or to_smallcaps("none")))
        rows = [
            [styled_button(f"➕ {to_smallcaps('add / edit caption')}", callback_data=f"fwdp{FWDP_SEP}ask{FWDP_SEP}set_cap", style="primary"), styled_button(f"👁️ {to_smallcaps('see caption')}", callback_data=f"fwdp{FWDP_SEP}see_cap", style="success")],
            [styled_button(f"🗑️ {to_smallcaps('delete caption')}", callback_data=f"fwdp{FWDP_SEP}del_cap", style="danger")],
            [styled_button(f"🔙 {to_smallcaps('back')}", callback_data=f"fwdp{FWDP_SEP}settings")],
        ]
        await safe_answer_callback(query)
        return await safe_edit_text(query.message, f"📝 <b>{to_smallcaps('custom caption')}</b>\n\n<blockquote>{cur}</blockquote>\n<i>{to_smallcaps('variables')}: <code>{{filename}}</code> <code>{{size}}</code> <code>{{caption}}</code></i>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))

    if action == "del_cap":
        cfg = await get_fwd_settings(uid)
        cfg["caption"] = None
        await save_fwd_settings(uid, cfg)
        await safe_answer_callback(query, to_smallcaps("caption deleted!"))
        query.data = f"fwdp{FWDP_SEP}caption"
        return await fwdp_callback_router(client, query)

    if action == "button":
        cfg = await get_fwd_settings(uid)
        cur = html.escape(str(cfg.get("button") or to_smallcaps("none")))
        clr = str(cfg.get("button_color") or "primary")
        rows = [
            [styled_button(f"➕ {to_smallcaps('add button')}", callback_data=f"fwdp{FWDP_SEP}ask{FWDP_SEP}set_btn", style="primary"), styled_button(f"👁️ {to_smallcaps('see button')}", callback_data=f"fwdp{FWDP_SEP}see_btn", style="success"), styled_button(f"🗑️ {to_smallcaps('remove button')}", callback_data=f"fwdp{FWDP_SEP}del_btn", style="danger")],
            [
                styled_button(f"🔵 {to_smallcaps('blue')}", callback_data=f"fwdp{FWDP_SEP}bclr{FWDP_SEP}primary", style="primary"),
                styled_button(f"🟢 {to_smallcaps('green')}", callback_data=f"fwdp{FWDP_SEP}bclr{FWDP_SEP}success", style="success"),
                styled_button(f"🔴 {to_smallcaps('red')}", callback_data=f"fwdp{FWDP_SEP}bclr{FWDP_SEP}danger", style="danger"),
            ],
            [styled_button(f"🔙 {to_smallcaps('back')}", callback_data=f"fwdp{FWDP_SEP}settings")],
        ]
        await safe_answer_callback(query)
        return await safe_edit_text(query.message, f"🎨 <b>{to_smallcaps('custom coloured buttons')}</b>\n\n<blockquote>• <b>{to_smallcaps('color')}</b> : <code>{to_smallcaps(clr)}</code>\n• <b>{to_smallcaps('template')}</b> : <code>{cur}</code></blockquote>\n<i>{to_smallcaps('format')}: <code>[label][buttonurl:https://example.com]</code></i>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))

    if action == "bclr" and arg in ("primary", "success", "danger", "default"):
        cfg = await get_fwd_settings(uid)
        cfg["button_color"] = arg
        await save_fwd_settings(uid, cfg)
        await safe_answer_callback(query, f"{to_smallcaps('color')}: {arg}")
        query.data = f"fwdp{FWDP_SEP}button"
        return await fwdp_callback_router(client, query)

    if action == "del_btn":
        cfg = await get_fwd_settings(uid)
        cfg["button"] = None
        await save_fwd_settings(uid, cfg)
        await safe_answer_callback(query, to_smallcaps("button removed!"))
        query.data = f"fwdp{FWDP_SEP}button"
        return await fwdp_callback_router(client, query)

    if action == "db":
        cfg = await get_fwd_settings(uid)
        has_uri = bool(cfg.get("db_uri"))
        rows = [
            [styled_button(f"➕ {to_smallcaps('add url')}", callback_data=f"fwdp{FWDP_SEP}ask{FWDP_SEP}set_db", style="primary"), styled_button(f"👁️ {to_smallcaps('see url')}", callback_data=f"fwdp{FWDP_SEP}see_db", style="success"), styled_button(f"🗑️ {to_smallcaps('remove url')}", callback_data=f"fwdp{FWDP_SEP}del_db", style="danger")],
            [styled_button(f"🔙 {to_smallcaps('back')}", callback_data=f"fwdp{FWDP_SEP}settings")],
        ]
        await safe_answer_callback(query)
        return await safe_edit_text(query.message, f"🗄️ <b>{to_smallcaps('mongo db url')}</b>\n\n<blockquote>• <b>{to_smallcaps('status')}</b> : <code>{to_smallcaps('configured' if has_uri else 'using default bot db')}</code></blockquote>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))

    if action == "del_db":
        cfg = await get_fwd_settings(uid)
        cfg["db_uri"] = None
        await save_fwd_settings(uid, cfg)
        await safe_answer_callback(query, to_smallcaps("url removed!"))
        query.data = f"fwdp{FWDP_SEP}db"
        return await fwdp_callback_router(client, query)

    if action == "ext":
        cfg = await get_fwd_settings(uid)
        exts = cfg.get("extensions") or []
        rows = [[styled_button(f"➕ {to_smallcaps('add')}", callback_data=f"fwdp{FWDP_SEP}ask{FWDP_SEP}add_ext", style="success"), styled_button(f"🗑️ {to_smallcaps('remove all')}", callback_data=f"fwdp{FWDP_SEP}clr_ext", style="danger")]]
        for e in exts[:12]:
            rows.append([styled_button(f"❌ .{e}", callback_data=f"fwdp{FWDP_SEP}rm_ext{FWDP_SEP}{e}")])
        rows.append([styled_button(f"🔙 {to_smallcaps('back')}", callback_data=f"fwdp{FWDP_SEP}extra")])
        await safe_answer_callback(query)
        return await safe_edit_text(query.message, f"🧩 <b>{to_smallcaps('blocked extensions')}</b> (<code>{len(exts)}</code>){format_watermark_html()}", parse_mode=enums.ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))

    if action == "clr_ext":
        cfg = await get_fwd_settings(uid)
        cfg["extensions"] = []
        await save_fwd_settings(uid, cfg)
        await safe_answer_callback(query, to_smallcaps("cleared!"))
        query.data = f"fwdp{FWDP_SEP}ext"
        return await fwdp_callback_router(client, query)

    if action == "rm_ext" and arg:
        cfg = await get_fwd_settings(uid)
        cfg["extensions"] = [x for x in (cfg.get("extensions") or []) if x != arg]
        await save_fwd_settings(uid, cfg)
        await safe_answer_callback(query, to_smallcaps("removed!"))
        query.data = f"fwdp{FWDP_SEP}ext"
        return await fwdp_callback_router(client, query)

    if action == "kw":
        cfg = await get_fwd_settings(uid)
        kws = cfg.get("keywords") or []
        rows = [[styled_button(f"➕ {to_smallcaps('add')}", callback_data=f"fwdp{FWDP_SEP}ask{FWDP_SEP}add_kw", style="success"), styled_button(f"🗑️ {to_smallcaps('remove all')}", callback_data=f"fwdp{FWDP_SEP}clr_kw", style="danger")]]
        for k in kws[:12]:
            rows.append([styled_button(f"❌ {k[:20]}", callback_data=f"fwdp{FWDP_SEP}rm_kw{FWDP_SEP}{k[:20]}")])
        rows.append([styled_button(f"🔙 {to_smallcaps('back')}", callback_data=f"fwdp{FWDP_SEP}extra")])
        await safe_answer_callback(query)
        return await safe_edit_text(query.message, f"🔑 <b>{to_smallcaps('required keywords')}</b> (<code>{len(kws)}</code>){format_watermark_html()}", parse_mode=enums.ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))

    if action == "clr_kw":
        cfg = await get_fwd_settings(uid)
        cfg["keywords"] = []
        await save_fwd_settings(uid, cfg)
        await safe_answer_callback(query, to_smallcaps("cleared!"))
        query.data = f"fwdp{FWDP_SEP}kw"
        return await fwdp_callback_router(client, query)

    if action == "rm_kw" and arg:
        cfg = await get_fwd_settings(uid)
        cfg["keywords"] = [x for x in (cfg.get("keywords") or []) if x != arg]
        await save_fwd_settings(uid, cfg)
        await safe_answer_callback(query, to_smallcaps("removed!"))
        query.data = f"fwdp{FWDP_SEP}kw"
        return await fwdp_callback_router(client, query)

    if action == "repuser":
        cfg = await get_fwd_settings(uid)
        rmap = cfg.get("replace_username") or {}
        summary = "\n".join(f"• <code>{html.escape(k)}</code> → <code>{html.escape(v)}</code>" for k, v in rmap.items()) or f"<code>{to_smallcaps('none')}</code>"
        rows = [
            [styled_button(f"➕ {to_smallcaps('add rule')}", callback_data=f"fwdp{FWDP_SEP}ask{FWDP_SEP}add_rep", style="success"), styled_button(f"🗑️ {to_smallcaps('clear all')}", callback_data=f"fwdp{FWDP_SEP}clr_rep", style="danger")],
            [styled_button(f"🔙 {to_smallcaps('back')}", callback_data=f"fwdp{FWDP_SEP}extra")],
        ]
        await safe_answer_callback(query)
        return await safe_edit_text(query.message, f"🏷️ <b>{to_smallcaps('replace username rules')}</b>\n\n<blockquote>{summary}</blockquote>\n<i>{to_smallcaps('format')}: <code>@old @new</code></i>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))

    if action == "clr_rep":
        cfg = await get_fwd_settings(uid)
        cfg["replace_username"] = {}
        await save_fwd_settings(uid, cfg)
        await safe_answer_callback(query, to_smallcaps("cleared!"))
        query.data = f"fwdp{FWDP_SEP}repuser"
        return await fwdp_callback_router(client, query)

    if action == "ask" and arg:
        _USER_STATES[uid] = {"step": arg}
        prompts = {
            "add_bot": to_smallcaps("send your bot token (from @botfather). send /cancel to abort."),
            "add_ubot": to_smallcaps("send your pyrogram/kurigram session string. send /cancel to abort."),
            "login_phone": to_smallcaps("send your phone number with country code (e.g. +919876543210). send /cancel to abort."),
            "add_ch": to_smallcaps("forward a message from your target channel or send channel id / @username. send /cancel to abort."),
            "set_cap": to_smallcaps("send your custom caption. variables: {filename}, {size}, {caption}. send /cancel to abort."),
            "set_btn": to_smallcaps("send buttons in format: [label][buttonurl:https://example.com]. send /cancel to abort."),
            "set_db": to_smallcaps("send your mongodb uri. send /cancel to abort."),
            "add_ext": to_smallcaps("send extensions to block separated by spaces (e.g. zip rar apk). send /cancel to abort."),
            "add_kw": to_smallcaps("send keywords separated by commas. send /cancel to abort."),
            "add_rep": to_smallcaps("send username replacement as: @olduser @newuser (or @olduser to remove). send /cancel to abort."),
        }
        await safe_answer_callback(query)
        return await safe_reply_text(query.message, f"✍️ <b>{prompts.get(arg, to_smallcaps('send value'))}</b>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)

    if action == "start_fwd":
        if uid in _ACTIVE_FWD_LOCKS:
            await safe_answer_callback(query, to_smallcaps("a task is already running!"))
            return
        chs = await get_user_channels(uid)
        if not chs:
            await safe_answer_callback(query, to_smallcaps("add a target channel first!"))
            query.data = f"fwdp{FWDP_SEP}channels"
            return await fwdp_callback_router(client, query)
        rows = [[styled_button(f"📥 {str(c.get('title', c['chat_id']))[:32]}", callback_data=f"fwdp{FWDP_SEP}pick_tgt{FWDP_SEP}{c['chat_id']}", style="primary")] for c in chs[:20]]
        rows.append([styled_button(f"❌ {to_smallcaps('cancel')}", callback_data=f"fwdp{FWDP_SEP}home", style="danger")])
        await safe_answer_callback(query)
        return await safe_edit_text(query.message, f"📥 <b>{to_smallcaps('select target channel')}</b>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML, reply_markup=InlineKeyboardMarkup(rows))

    if action == "pick_tgt" and arg:
        tgt_id = int(arg)
        chs = await get_user_channels(uid)
        title = next((c.get("title", str(tgt_id)) for c in chs if int(c["chat_id"]) == tgt_id), str(tgt_id))
        _USER_STATES[uid] = {"step": "fwd_source", "target_id": tgt_id, "target_title": title}
        await safe_answer_callback(query)
        return await safe_reply_text(query.message, f"📤 <b>{to_smallcaps('send source last message')}</b>\n\n<blockquote>{to_smallcaps('forward the last message from source channel or send its t.me link. send /cancel to abort.')}</blockquote>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)

    if action == "confirm_fwd":
        st = _USER_STATES.get(uid)
        if not st or st.get("step") != "fwd_confirm":
            return await safe_answer_callback(query, to_smallcaps("session expired!"))
        if arg != "yes":
            _USER_STATES.pop(uid, None)
            await safe_answer_callback(query, to_smallcaps("cancelled"))
            return await safe_edit_text(query.message, f"❌ <b>{to_smallcaps('forwarding cancelled.')}</b>", parse_mode=enums.ParseMode.HTML)
        tgt_id = int(st["target_id"])
        if tgt_id in _TARGET_CHAT_LOCKS:
            return await safe_answer_callback(query, to_smallcaps("target channel busy!"))
        job_id = secrets.token_hex(4)
        job = ForwardJob(
            job_id=job_id,
            user_id=uid,
            status_chat_id=query.message.chat.id,
            status_msg_id=query.message.id,
            source_id=st["source_id"],
            source_title=st["source_title"],
            target_id=tgt_id,
            target_title=st["target_title"],
            last_msg_id=int(st["last_msg_id"]),
            skip_count=int(st.get("skip_count", 0)),
        )
        _FWD_JOBS[job_id] = job
        _ACTIVE_FWD_LOCKS[uid] = job_id
        _TARGET_CHAT_LOCKS[tgt_id] = job_id
        _USER_STATES.pop(uid, None)
        await safe_answer_callback(query, to_smallcaps("forwarding started!"))
        try:
            await safe_edit_text(query.message, _format_progress_text(job), parse_mode=enums.ParseMode.HTML, reply_markup=_progress_markup(job))
        except Exception:
            pass
        job.worker_task = spawn_mega_task(_run_forward_job(client, job), name=f"fwdp_{job_id}")
        return

    if action == "see_cap":
        cfg = await get_fwd_settings(uid)
        cur = str(cfg.get("caption") or to_smallcaps("no caption configured"))
        return await safe_answer_callback(query, cur[:190])

    if action == "see_btn":
        cfg = await get_fwd_settings(uid)
        cur = str(cfg.get("button") or to_smallcaps("no button configured"))
        return await safe_answer_callback(query, cur[:190])

    if action == "see_db":
        cfg = await get_fwd_settings(uid)
        has_u = bool(cfg.get("db_uri"))
        return await safe_answer_callback(query, to_smallcaps("custom mongodb url is active") if has_u else to_smallcaps("using default bot database"))

    if action == "status" and arg:
        job = _FWD_JOBS.get(arg)
        if not job or (job.user_id != uid and not is_admin_sync(uid)):
            return await safe_answer_callback(query, to_smallcaps("job not found"))
        await safe_answer_callback(query, f"{job.forwarded}/{job.total} forwarded")
        try:
            await safe_edit_text(
                query.message,
                _format_progress_text(job),
                parse_mode=enums.ParseMode.HTML,
                reply_markup=_progress_markup(job),
                link_preview_options=make_link_preview_options(True),
            )
        except Exception:
            pass
        return

    if action == "retry" and arg:
        old_job = _FWD_JOBS.get(arg)
        if not old_job or (old_job.user_id != uid and not is_admin_sync(uid)):
            return await safe_answer_callback(query, to_smallcaps("job not found"))
        if uid in _ACTIVE_FWD_LOCKS:
            return await safe_answer_callback(query, to_smallcaps("another forward job is already running"))
        new_skip = old_job.skip_count + old_job.fetched
        new_id = uuid.uuid4().hex[:8]
        new_job = ForwardJob(
            job_id=new_id,
            user_id=uid,
            status_chat_id=query.message.chat.id,
            status_msg_id=query.message.id,
            source_id=old_job.source_id,
            source_title=old_job.source_title,
            target_id=old_job.target_id,
            target_title=old_job.target_title,
            last_msg_id=old_job.last_msg_id,
            skip_count=new_skip,
        )
        _FWD_JOBS[new_id] = new_job
        _ACTIVE_FWD_LOCKS[uid] = new_id
        _TARGET_CHAT_LOCKS[old_job.target_id] = new_id
        await safe_answer_callback(query, to_smallcaps("retrying forward job..."))
        await safe_edit_text(
            query.message,
            _format_progress_text(new_job),
            parse_mode=enums.ParseMode.HTML,
            reply_markup=_progress_markup(new_job),
            link_preview_options=make_link_preview_options(True),
        )
        new_job.worker_task = spawn_mega_task(_run_forward_job(client, new_job), name=f"fwdp_retry_{new_id}")
        return

    if action == "cancel_job" and arg:
        job = _FWD_JOBS.get(arg)
        if job and (job.user_id == uid or is_admin_sync(uid)):
            job.cancel_event.set()
            job.status = "cancelled"
            if job.worker_task and not job.worker_task.done():
                job.worker_task.cancel()
            _ACTIVE_FWD_LOCKS.pop(job.user_id, None)
            _TARGET_CHAT_LOCKS.pop(job.target_id, None)
            _FWD_JOBS.pop(arg, None)
            try:
                await task_repo.update_task(f"fwdp_{arg}", {"status": "cancelled", "stage": "cancelled", "last_error": "Cancelled by user"})
            except Exception:
                pass
            return await safe_answer_callback(query, f"🛑 {to_smallcaps('forward task cancelled!')}", show_alert=True)
        return await safe_answer_callback(query, f"⚠️ {to_smallcaps('task already finished or not found!')}", show_alert=True)

    if action == "unequify":
        _USER_STATES[uid] = {"step": "unequify_source"}
        await safe_answer_callback(query)
        return await safe_reply_text(query.message, f"🧹 <b>{to_smallcaps('unequify — duplicate remover')}</b>\n\n<blockquote>{to_smallcaps('forward the last message from your channel/group or send its t.me message link. send /cancel to abort.')}</blockquote>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)

    if action == "cancel_uneq":
        uj = _UNEQUIFY_JOBS.get(uid)
        if uj:
            uj["cancel"].set()
        return await safe_answer_callback(query, to_smallcaps("cancelling unequify..."))

    if action == "proghost":
        txt, kb = _build_proghost_panel(uid)
        await safe_answer_callback(query)
        return await safe_edit_text(query.message, txt, parse_mode=enums.ParseMode.HTML, reply_markup=kb, link_preview_options=make_link_preview_options(True))

    if action == "unlock_ghost":
        old_id = _ACTIVE_FWD_LOCKS.pop(uid, None)
        if old_id and old_id in _FWD_JOBS:
            _FWD_JOBS[old_id].cancel_event.set()
            _TARGET_CHAT_LOCKS.pop(_FWD_JOBS[old_id].target_id, None)
        _USER_STATES.pop(uid, None)
        await safe_answer_callback(query, to_smallcaps("ghost lock released!"))
        txt, kb = _build_proghost_panel(uid)
        return await safe_edit_text(query.message, txt, parse_mode=enums.ParseMode.HTML, reply_markup=kb, link_preview_options=make_link_preview_options(True))

    if action == "reset_confirm":
        await reset_fwd_settings(uid)
        await safe_answer_callback(query, to_smallcaps("settings reset!"))
        txt, kb = _build_home_panel(uid)
        return await safe_edit_text(query.message, txt, parse_mode=enums.ParseMode.HTML, reply_markup=kb, link_preview_options=make_link_preview_options(True))

    if action == "help":
        txt = (
            f"❓ <b>{to_smallcaps('forward panel — how to use')}</b>\n\n"
            f"<blockquote>"
            f"<code>1.</code> {to_smallcaps('open settings → bots to add a bot token or userbot session.')}\n"
            f"<code>2.</code> {to_smallcaps('open settings → channels to add target channels.')}\n"
            f"<code>3.</code> {to_smallcaps('configure filters, caption, coloured buttons, replace @username & remove urls.')}\n"
            f"<code>4.</code> {to_smallcaps('tap start forward or send /fwd — change any setting live while running!')}\n"
            f"<code>5.</code> {to_smallcaps('use /unequify to remove duplicate files in batches of 100.')}\n"
            f"<code>6.</code> {to_smallcaps('use /proghost for cpu/ram/disk & ghost lock recovery.')}"
            f"</blockquote>{format_watermark_html()}"
        )
        kb = InlineKeyboardMarkup([
            [styled_button(f"⚙️ {to_smallcaps('settings')}", callback_data=f"fwdp{FWDP_SEP}settings", style="primary"), styled_button(f"📡 {to_smallcaps('proghost')}", callback_data=f"fwdp{FWDP_SEP}proghost", style="primary")],
            [styled_button(f"ℹ️ {to_smallcaps('about')}", callback_data=f"fwdp{FWDP_SEP}about"), styled_button(f"🔙 {to_smallcaps('back')}", callback_data=f"fwdp{FWDP_SEP}home")],
        ])
        await safe_answer_callback(query)
        return await safe_edit_text(query.message, txt, parse_mode=enums.ParseMode.HTML, reply_markup=kb)

    if action == "about":
        txt = (
            f"ℹ️ <b>{to_smallcaps('about forward panel')}</b>\n\n"
            f"<blockquote>• 📚 <b>{to_smallcaps('library')}</b> : <code>Kurigram {PYRO_VERSION}</code>\n"
            f"• ⚡ <b>{to_smallcaps('speed')}</b> : <code>1.10+ Lakh msg / 24h</code>\n"
            f"• 🎨 <b>{to_smallcaps('ui')}</b> : <code>{to_smallcaps('coloured buttons + live hot-reload')}</code></blockquote>{format_watermark_html()}"
        )
        await safe_answer_callback(query)
        return await safe_edit_text(query.message, txt, parse_mode=enums.ParseMode.HTML, reply_markup=InlineKeyboardMarkup([[styled_button(f"🔙 {to_smallcaps('back')}", callback_data=f"fwdp{FWDP_SEP}home")]]))

    if action == "donate":
        await safe_answer_callback(query)
        return await safe_edit_text(
            query.message,
            f"💖 <b>{to_smallcaps('donate & support')}</b>\n\n<blockquote>{to_smallcaps('support development by joining our official updates channel and sharing the bot!')}</blockquote>{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=InlineKeyboardMarkup([
                [styled_button(f"📣 {to_smallcaps('updates channel')}", url=Config.WATERMARK_URL, style="success")],
                [styled_button(f"🔙 {to_smallcaps('back')}", callback_data=f"fwdp{FWDP_SEP}home")],
            ]),
        )

    await safe_answer_callback(query)

@Client.on_message(filters.private & filters.incoming, group=7)
async def fwdp_interactive_input_handler(client: Client, message: Message):
    from plugins.core_utils import is_torrent_message as _is_tor_msg
    if _is_tor_msg(message):
        return
    uid = message.from_user.id if message.from_user else 0
    st = _USER_STATES.get(uid)
    if not st:
        return
    txt_raw = str(message.text or "").strip()
    if txt_raw.lower() == "/cancel":
        _USER_STATES.pop(uid, None)
        ls = _LOGIN_SESSIONS.pop(uid, None)
        if ls and ls.get("client"):
            try:
                await ls["client"].disconnect()
            except Exception:
                pass
        return await safe_reply_text(message, f"❌ <b>{to_smallcaps('cancelled.')}</b>", parse_mode=enums.ParseMode.HTML)

    step = st.get("step")

    if step == "add_bot":
        _USER_STATES.pop(uid, None)
        try:
            test_c = Client(f"chk_{secrets.token_hex(3)}", api_id=Config.API_ID, api_hash=Config.API_HASH, bot_token=txt_raw, in_memory=True, no_updates=True)
            await asyncio.wait_for(test_c.start(), timeout=20)
            me = await test_c.get_me()
            await test_c.stop()
            await save_user_bot(uid, {"is_bot": True, "token": txt_raw, "name": me.first_name, "username": me.username or "", "id": me.id})
            return await safe_reply_text(message, f"✅ <b>{to_smallcaps('bot saved')}</b> : <code>@{me.username or me.first_name}</code>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            return await safe_reply_text(message, f"❌ <b>{to_smallcaps('invalid bot token')}</b> : <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)

    if step == "add_ubot":
        _USER_STATES.pop(uid, None)
        try:
            test_c = Client(f"chku_{secrets.token_hex(3)}", api_id=Config.API_ID, api_hash=Config.API_HASH, session_string=txt_raw, in_memory=True, no_updates=True)
            await asyncio.wait_for(test_c.start(), timeout=20)
            me = await test_c.get_me()
            await test_c.stop()
            await save_user_bot(uid, {"is_bot": False, "session": txt_raw, "name": me.first_name, "username": me.username or "", "id": me.id})
            return await safe_reply_text(message, f"✅ <b>{to_smallcaps('userbot saved')}</b> : <code>{html.escape(me.first_name or '')}</code>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            return await safe_reply_text(message, f"❌ <b>{to_smallcaps('invalid session string')}</b> : <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)

    if step == "login_phone":
        try:
            lc = Client(f"login_{uid}_{secrets.token_hex(3)}", api_id=Config.API_ID, api_hash=Config.API_HASH, in_memory=True, no_updates=True)
            await lc.connect()
            code_info = await asyncio.wait_for(lc.send_code(txt_raw), timeout=20)
            _LOGIN_SESSIONS[uid] = {"client": lc, "phone": txt_raw, "hash": code_info.phone_code_hash}
            _USER_STATES[uid] = {"step": "login_otp"}
            return await safe_reply_text(message, f"🔑 <b>{to_smallcaps('send the otp code received on telegram (e.g. 1 2 3 4 5).')}</b>", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            _USER_STATES.pop(uid, None)
            return await safe_reply_text(message, f"❌ <b>{to_smallcaps('login failed')}</b> : <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)

    if step == "login_otp":
        ls = _LOGIN_SESSIONS.get(uid)
        if not ls:
            _USER_STATES.pop(uid, None)
            return
        otp = txt_raw.replace(" ", "").replace("-", "")
        lc: Client = ls["client"]
        try:
            await lc.sign_in(ls["phone"], ls["hash"], otp)
            s_str = await lc.export_session_string()
            me = await lc.get_me()
            await lc.disconnect()
            _LOGIN_SESSIONS.pop(uid, None)
            _USER_STATES.pop(uid, None)
            await save_user_bot(uid, {"is_bot": False, "session": s_str, "name": me.first_name, "username": me.username or "", "id": me.id})
            return await safe_reply_text(message, f"✅ <b>{to_smallcaps('userbot logged in & saved!')}</b>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)
        except SessionPasswordNeeded:
            _USER_STATES[uid] = {"step": "login_2fa"}
            return await safe_reply_text(message, f"🔐 <b>{to_smallcaps('2fa enabled! send your cloud password.')}</b>", parse_mode=enums.ParseMode.HTML)
        except (PhoneCodeInvalid, PhoneCodeExpired) as e:
            return await safe_reply_text(message, f"⚠️ <b>{to_smallcaps('invalid or expired otp')}</b> : <code>{e}</code>", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            _USER_STATES.pop(uid, None)
            _LOGIN_SESSIONS.pop(uid, None)
            try:
                await lc.disconnect()
            except Exception:
                pass
            return await safe_reply_text(message, f"❌ <b>{to_smallcaps('error')}</b> : <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)

    if step == "login_2fa":
        ls = _LOGIN_SESSIONS.get(uid)
        if not ls:
            _USER_STATES.pop(uid, None)
            return
        lc: Client = ls["client"]
        try:
            await lc.check_password(txt_raw)
            s_str = await lc.export_session_string()
            me = await lc.get_me()
            await lc.disconnect()
            _LOGIN_SESSIONS.pop(uid, None)
            _USER_STATES.pop(uid, None)
            await save_user_bot(uid, {"is_bot": False, "session": s_str, "name": me.first_name, "username": me.username or "", "id": me.id})
            return await safe_reply_text(message, f"✅ <b>{to_smallcaps('2fa verified & userbot saved!')}</b>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            return await safe_reply_text(message, f"❌ <b>{to_smallcaps('2fa failed')}</b> : <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)

    if step == "add_ch":
        _USER_STATES.pop(uid, None)
        _fwd_ch, _, _ = get_forward_origin_info(message)
        if _fwd_ch:
            ch = _fwd_ch
            await add_user_channel(uid, ch.id, ch.title or str(ch.id), ch.username or "")
            return await safe_reply_text(message, f"✅ <b>{to_smallcaps('channel added')}</b> : <code>{html.escape(ch.title or str(ch.id))}</code>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)
        try:
            cid: Union[int, str] = int(txt_raw) if txt_raw.lstrip("-").isdigit() else txt_raw
            chat = await client.get_chat(cid)
            await add_user_channel(uid, chat.id, chat.title or str(chat.id), chat.username or "")
            return await safe_reply_text(message, f"✅ <b>{to_smallcaps('channel added')}</b> : <code>{html.escape(chat.title or str(chat.id))}</code>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            return await safe_reply_text(message, f"❌ <b>{to_smallcaps('cannot verify channel')}</b> : <code>{html.escape(str(e))}</code>", parse_mode=enums.ParseMode.HTML)

    if step == "set_cap":
        _USER_STATES.pop(uid, None)
        cfg = await get_fwd_settings(uid)
        cfg["caption"] = txt_raw
        await save_fwd_settings(uid, cfg)
        return await safe_reply_text(message, f"✅ <b>{to_smallcaps('caption updated & applied live!')}</b>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)

    if step == "set_btn":
        _USER_STATES.pop(uid, None)
        cfg = await get_fwd_settings(uid)
        cfg["button"] = txt_raw
        await save_fwd_settings(uid, cfg)
        return await safe_reply_text(message, f"✅ <b>{to_smallcaps('custom coloured button saved & applied live!')}</b>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)

    if step == "set_db":
        _USER_STATES.pop(uid, None)
        cfg = await get_fwd_settings(uid)
        cfg["db_uri"] = txt_raw
        await save_fwd_settings(uid, cfg)
        return await safe_reply_text(message, f"✅ <b>{to_smallcaps('mongodb url saved!')}</b>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)

    if step == "add_ext":
        _USER_STATES.pop(uid, None)
        cfg = await get_fwd_settings(uid)
        cur = list(cfg.get("extensions") or [])
        for tok in re.split(r"[\s,]+", txt_raw):
            clean = tok.strip().lower().lstrip(".")
            if clean and clean not in cur:
                cur.append(clean)
        cfg["extensions"] = cur
        await save_fwd_settings(uid, cfg)
        return await safe_reply_text(message, f"✅ <b>{to_smallcaps('extensions updated & applied live!')}</b>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)

    if step == "add_kw":
        _USER_STATES.pop(uid, None)
        cfg = await get_fwd_settings(uid)
        cur = list(cfg.get("keywords") or [])
        for tok in txt_raw.split(","):
            clean = tok.strip()
            if clean and clean not in cur:
                cur.append(clean)
        cfg["keywords"] = cur
        await save_fwd_settings(uid, cfg)
        return await safe_reply_text(message, f"✅ <b>{to_smallcaps('keywords updated & applied live!')}</b>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)

    if step == "add_rep":
        _USER_STATES.pop(uid, None)
        toks = txt_raw.split()
        if not toks:
            return
        old_u = toks[0] if toks[0].startswith("@") else f"@{toks[0]}"
        new_u = toks[1] if len(toks) > 1 else ""
        cfg = await get_fwd_settings(uid)
        rmap = dict(cfg.get("replace_username") or {})
        rmap[old_u] = new_u
        cfg["replace_username"] = rmap
        await save_fwd_settings(uid, cfg)
        return await safe_reply_text(message, f"✅ <b>{to_smallcaps('replace username rule applied live!')}</b>{format_watermark_html()}", parse_mode=enums.ParseMode.HTML)

    if step == "fwd_source":
        src_id: Optional[Union[int, str]] = None
        src_title = ""
        last_mid = 0
        _fwd_ch, _fwd_mid, _ = get_forward_origin_info(message)
        if _fwd_ch and _fwd_mid:
            src_id = _fwd_ch.id
            src_title = getattr(_fwd_ch, "title", None) or str(src_id)
            last_mid = int(_fwd_mid)
        else:
            m = _TG_MSG_LINK_RE.search(txt_raw)
            if m:
                priv_c, pub_u, mid_s = m.group(1), m.group(2), m.group(3)
                src_id = int(f"-100{priv_c}") if priv_c else f"@{pub_u}"
                src_title = str(src_id)
                last_mid = int(mid_s)
        if not src_id or last_mid <= 0:
            return await safe_reply_text(message, f"⚠️ <b>{to_smallcaps('invalid source! forward a message or send a valid t.me message link.')}</b>", parse_mode=enums.ParseMode.HTML)
        st["source_id"] = src_id
        st["source_title"] = src_title
        st["last_msg_id"] = last_mid
        st["step"] = "fwd_skip"
        return await safe_reply_text(message, f"⏭️ <b>{to_smallcaps('send message skip count (0 for none).')}</b>", parse_mode=enums.ParseMode.HTML)

    if step == "fwd_skip":
        skip_n = int(txt_raw) if txt_raw.isdigit() else 0
        st["skip_count"] = max(0, skip_n)
        st["step"] = "fwd_confirm"
        txt = (
            f"⚡ <b>{to_smallcaps('confirm forwarding')}</b>\n\n"
            f"<blockquote>• 📤 <b>{to_smallcaps('source')}</b> : <code>{html.escape(str(st['source_title']))}</code>\n"
            f"• 📥 <b>{to_smallcaps('target')}</b> : <code>{html.escape(str(st['target_title']))}</code>\n"
            f"• 🔢 <b>{to_smallcaps('messages')}</b> : <code>{st['skip_count'] + 1} → {st['last_msg_id']}</code></blockquote>"
            f"{format_watermark_html()}"
        )
        kb = InlineKeyboardMarkup([[
            styled_button(f"✅ {to_smallcaps('yes')}", callback_data=f"fwdp{FWDP_SEP}confirm_fwd{FWDP_SEP}yes", style="success"),
            styled_button(f"❌ {to_smallcaps('no')}", callback_data=f"fwdp{FWDP_SEP}confirm_fwd{FWDP_SEP}no", style="danger"),
        ]])
        return await safe_reply_text(message, txt, parse_mode=enums.ParseMode.HTML, reply_markup=kb)

    if step == "unequify_source":
        chat_id: Optional[Union[int, str]] = None
        last_mid = 0
        _fwd_ch, _fwd_mid, _ = get_forward_origin_info(message)
        if _fwd_ch and _fwd_mid:
            chat_id = _fwd_ch.id
            last_mid = int(_fwd_mid)
        else:
            m = _TG_MSG_LINK_RE.search(txt_raw)
            if m:
                priv_c, pub_u, mid_s = m.group(1), m.group(2), m.group(3)
                chat_id = int(f"-100{priv_c}") if priv_c else f"@{pub_u}"
                last_mid = int(mid_s)
        if not chat_id or last_mid <= 0:
            return await safe_reply_text(message, f"⚠️ <b>{to_smallcaps('send a valid forwarded message or t.me link.')}</b>", parse_mode=enums.ParseMode.HTML)
        _USER_STATES[uid] = {"step": "unequify_confirm", "chat_id": chat_id, "last_id": last_mid}
        return await safe_reply_text(message, f"⚠️ <b>{to_smallcaps('confirm unequify?')}</b>\n\n<blockquote>{to_smallcaps('send /yes to start deleting duplicates or /no to cancel.')}</blockquote>", parse_mode=enums.ParseMode.HTML)

    if step == "unequify_confirm":
        _USER_STATES.pop(uid, None)
        if txt_raw.lower() != "/yes":
            return await safe_reply_text(message, f"❌ <b>{to_smallcaps('unequify cancelled.')}</b>", parse_mode=enums.ParseMode.HTML)
        smsg = await safe_reply_text(message, f"🧹 <b>{to_smallcaps('starting unequify duplicate scanner...')}</b>", parse_mode=enums.ParseMode.HTML)
        if smsg:
            spawn_mega_task(_run_unequify_job(client, uid, st["chat_id"], int(st["last_id"]), smsg), name=f"uneq_{uid}")
        return
