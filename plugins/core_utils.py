import time
import asyncio
import contextvars
import functools
import hashlib
import inspect
import logging
import os
import re
import math
import random
import shutil
import uuid
from collections import deque, OrderedDict, defaultdict
from contextlib import asynccontextmanager
from urllib.parse import urlparse
from typing import (
    Any,
    Optional,
    Dict,
    List,
    Tuple,
    Callable,
    Set,
)
from config import Config
try:
    from pyrogram.errors import FloodWait, MessageNotModified
except ImportError:
    FloodWait = type("FloodWait", (Exception,), {})
    MessageNotModified = type("MessageNotModified", (Exception,), {})

SMALLCAPS_MAP = {
    'a': 'ᴀ', 'b': 'ʙ', 'c': 'ᴄ', 'd': 'ᴅ', 'e': 'ᴇ', 'f': 'ғ', 'g': 'ɢ',
    'h': 'ʜ', 'i': 'ɪ', 'j': 'ᴊ', 'k': 'ᴋ', 'l': 'ʟ', 'm': 'ᴍ', 'n': 'ɴ',
    'o': 'ᴏ', 'p': 'ᴘ', 'q': 'ǫ', 'r': 'ʀ', 's': 's', 't': 'ᴛ', 'u': 'ᴜ',
    'v': 'ᴠ', 'w': 'ᴡ', 'x': 'x', 'y': 'ʏ', 'z': 'ᴢ',
    'A': 'ᴀ', 'B': 'ʙ', 'C': 'ᴄ', 'D': 'ᴅ', 'E': 'ᴇ', 'F': 'ғ', 'G': 'ɢ',
    'H': 'ʜ', 'I': 'ɪ', 'J': 'ᴊ', 'K': 'ᴋ', 'L': 'ʟ', 'M': 'ᴍ', 'N': 'ɴ',
    'O': 'ᴏ', 'P': 'ᴘ', 'Q': 'ǫ', 'R': 'ʀ', 'S': 's', 'T': 'ᴛ', 'U': 'ᴜ',
    'V': 'ᴠ', 'W': 'ᴡ', 'X': 'x', 'Y': 'ʏ', 'Z': 'ᴢ',
    '0': '0', '1': '1', '2': '2', '3': '3', '4': '4',
    '5': '5', '6': '6', '7': '7', '8': '8', '9': '9'
}

ALPHA_SMALLCAPS_MAP = {k: v for k, v in SMALLCAPS_MAP.items() if k.isalpha()}
_SMALLCAPS_SPLIT_RE = re.compile(r'(<[^>]+>|https?://\S+|@\w+|/[a-zA-Z0-9_]+|\{[a-zA-Z0-9_:.]*\})')

@functools.lru_cache(maxsize=8192)
def _cached_smallcaps(text: str, convert_digits: bool = False) -> str:
    cmap = SMALLCAPS_MAP if convert_digits else ALPHA_SMALLCAPS_MAP
    tokens = _SMALLCAPS_SPLIT_RE.split(text)
    out = []
    for idx, tok in enumerate(tokens):
        if idx % 2 == 1:
            out.append(tok)
        else:
            out.append("".join(cmap.get(c, c) for c in tok))
    return "".join(out)

@functools.lru_cache(maxsize=4096)
def to_smallcaps(text: str, convert_digits: bool = False) -> str:
    """Converts text into clean smallcap stylish font while preserving URLs, HTML tags, @mentions, and /commands."""
    if not text:
        return ""
    s = str(text)
    if len(s) <= 512:
        return _cached_smallcaps(s, bool(convert_digits))
    cmap = SMALLCAPS_MAP if convert_digits else ALPHA_SMALLCAPS_MAP
    tokens = _SMALLCAPS_SPLIT_RE.split(s)
    out = []
    for idx, tok in enumerate(tokens):
        if idx % 2 == 1:
            out.append(tok)
        else:
            out.append("".join(cmap.get(c, c) for c in tok))
    return "".join(out)

sc = to_smallcaps
to_small_caps = to_smallcaps
to_smallcap = to_smallcaps
stylish = to_smallcaps
to_bold_serif = to_smallcaps

def format_watermark() -> str:
    import html as _html
    return f"\n\n📢 <b>{to_smallcaps('join')} : <a href='{Config.WATERMARK_URL}'>{_html.escape(str(Config.WATERMARK))}</a></b>"

def format_watermark_html() -> str:
    import html as _html
    return f"\n\n📢 <b>{to_smallcaps('join')} : <a href='{Config.WATERMARK_URL}'>{_html.escape(str(Config.WATERMARK))}</a></b>"

import logging.config
import sys
import threading
import traceback

LOG_FILE_PATH = "TelegramBot.txt"
ERROR_LOG_FILE_PATH = "errors_bugs.log"
LOGGING_CONF_PATH = "logging.conf"
MEMORY_LOGS: List[str] = []
_LOGGING_CONF_LOADED = False
_BUG_DIGEST_LOCK = threading.Lock()
_BUG_STATS: Dict[str, Any] = {
    "total_captured": 0,
    "unique_signatures": 0,
    "last_flush_ts": 0.0,
    "flushed_digests": 0,
}
_BUG_DEDUP: Dict[str, Dict[str, Any]] = {}
_BUG_PENDING_KEYS: List[str] = []

_SECRET_PATTERNS = [
    re.compile(r"mongodb(?:\+srv)?://[^\s\"'<>]+", re.IGNORECASE),
    re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,50}\b"),
    re.compile(r"(?i)(token|secret|password|api_hash|session_string|string_session|authorization|bearer)\s*[=:]\s*[^\s,;\"']+"),
    re.compile(r"\b1[A-Za-z0-9_-]{100,}\b"),
    re.compile(r"\bB[A-Za-z0-9_-]{140,}\b"),
]

def redact_secrets(text: str) -> str:
    if not text:
        return ""
    cleaned = str(text)
    for secret_val in (Config.BOT_TOKEN, Config.API_HASH, Config.MONGO_URI):
        if secret_val and len(str(secret_val)) > 6:
            cleaned = cleaned.replace(str(secret_val), "[REDACTED]")
    for pat in _SECRET_PATTERNS:
        cleaned = pat.sub("[REDACTED]", cleaned)
    return cleaned

class RedactSecretsFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        try:
            if record.args:
                record.msg = redact_secrets(record.getMessage())
                record.args = ()
            else:
                record.msg = redact_secrets(record.msg)
        except Exception:
            pass
        return True

FLOODWAIT_STATS: Dict[str, Any] = {
    "total_events": 0,
    "total_slept_seconds": 0,
    "last_wait_seconds": 0,
    "last_method": "None",
    "last_timestamp": 0.0,
    "deduplicated_edits": 0,
    "coalesced_progress_edits": 0,
    "scheduled_resumed_edits": 0,
    "circuit_breaks": 0,
    "circuit_aborts": 0,
    "short_retries": 0,
}

EXTENDED_ISSUE_LOGS: List[Dict[str, Any]] = []
ACTION_LOGS: List[Dict[str, Any]] = []
_ACTION_PENDING_QUEUE: List[Dict[str, Any]] = []

def log_action(
    action: str,
    user_id: int = 0,
    chat_id: int = 0,
    status: str = "ok",
    detail: str = "",
    extra: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    safe_detail = redact_secrets(str(detail or ""))[:400]
    safe_extra: Dict[str, Any] = {}
    if isinstance(extra, dict):
        for k, v in list(extra.items())[:12]:
            safe_extra[str(k)] = redact_secrets(str(v))[:200]
    entry = {
        "ts": float(time.time()),
        "action": str(action or "unknown").strip().lower(),
        "user_id": int(user_id or 0),
        "chat_id": int(chat_id or 0),
        "status": str(status or "ok").strip().lower(),
        "detail": safe_detail,
        "extra": safe_extra,
    }
    ACTION_LOGS.append(entry)
    if len(ACTION_LOGS) > 2000:
        del ACTION_LOGS[: len(ACTION_LOGS) - 2000]
    _ACTION_PENDING_QUEUE.append(entry)
    if len(_ACTION_PENDING_QUEUE) > 200:
        del _ACTION_PENDING_QUEUE[: len(_ACTION_PENDING_QUEUE) - 200]
    try:
        _st_icon = "✅" if entry["status"] == "ok" else ("🌊" if entry["status"] == "floodwait" else ("⚠️" if entry["status"] in ("warn", "warning") else "❌"))
        logger.info(
            "⚡ [%s] %s %s │ 👤 %s │ 💬 %s │ 📝 %s",
            to_smallcaps("ᴀᴄᴛɪᴏɴ"),
            _st_icon,
            to_smallcaps(entry["action"]),
            entry["user_id"],
            entry["chat_id"],
            to_smallcaps(entry["detail"][:160]),
        )
    except Exception:
        pass
    if entry["status"] in ("error", "failed", "fail", "floodwait", "warn", "warning") and entry["action"] != "floodwait":
        record_bug_event(
            f"action:{entry['action']}",
            entry["detail"] or entry["status"],
            context=f"user={entry['user_id']} chat={entry['chat_id']}",
            level="WARNING" if entry["status"] in ("floodwait", "warn", "warning") else "ERROR",
        )
    return entry

def get_action_logs_summary(limit: int = 50) -> Dict[str, Any]:
    counts: Dict[str, int] = {}
    for item in ACTION_LOGS:
        act = item.get("action", "unknown")
        counts[act] = counts.get(act, 0) + 1
    return {
        "total_actions": len(ACTION_LOGS),
        "by_action": counts,
        "recent": ACTION_LOGS[-max(1, min(200, int(limit or 50))):],
        "floodwait": dict(FLOODWAIT_STATS),
    }

def record_bug_event(
    source: str,
    err: Any,
    context: str = "",
    level: str = "ERROR",
    tb_text: str = "",
) -> None:
    try:
        err_type = type(err).__name__ if isinstance(err, BaseException) else str(level or "ISSUE")
        err_msg = redact_secrets(str(err or ""))[:320]
        safe_ctx = redact_secrets(str(context or ""))[:180]
        safe_src = str(source or "unknown")[:80]
        sig = f"{level}|{safe_src}|{err_type}|{err_msg[:120]}"
        now = time.time()
        with _BUG_DIGEST_LOCK:
            _BUG_STATS["total_captured"] += 1
            entry = _BUG_DEDUP.get(sig)
            if entry is None:
                if len(_BUG_DEDUP) >= 500:
                    oldest_key = min(_BUG_DEDUP.keys(), key=lambda k: _BUG_DEDUP[k].get("last_ts", 0.0))
                    _BUG_DEDUP.pop(oldest_key, None)
                _BUG_DEDUP[sig] = {
                    "signature": sig,
                    "level": str(level).upper(),
                    "source": safe_src,
                    "error_type": err_type,
                    "message": err_msg,
                    "context": safe_ctx,
                    "traceback": redact_secrets(tb_text)[:900] if tb_text else "",
                    "count": 1,
                    "first_ts": now,
                    "last_ts": now,
                }
                _BUG_PENDING_KEYS.append(sig)
                if len(_BUG_PENDING_KEYS) > 250:
                    del _BUG_PENDING_KEYS[: len(_BUG_PENDING_KEYS) - 250]
            else:
                entry["count"] = int(entry.get("count", 1)) + 1
                entry["last_ts"] = now
                if safe_ctx:
                    entry["context"] = safe_ctx
                if tb_text and not entry.get("traceback"):
                    entry["traceback"] = redact_secrets(tb_text)[:900]
                if sig not in _BUG_PENDING_KEYS:
                    _BUG_PENDING_KEYS.append(sig)
            _BUG_STATS["unique_signatures"] = len(_BUG_DEDUP)
    except Exception:
        pass

def get_bug_report_summary(limit: int = 25) -> Dict[str, Any]:
    with _BUG_DIGEST_LOCK:
        items = sorted(_BUG_DEDUP.values(), key=lambda x: x.get("last_ts", 0.0), reverse=True)
        err_file_kb = round(os.path.getsize(ERROR_LOG_FILE_PATH) / 1024.0, 2) if os.path.isfile(ERROR_LOG_FILE_PATH) else 0.0
        return {
            "stats": dict(_BUG_STATS),
            "pending_digest": len(_BUG_PENDING_KEYS),
            "error_file_kb": err_file_kb,
            "items": [dict(it) for it in items[:max(1, min(100, int(limit or 25)))]],
        }

def clear_bug_reports() -> int:
    with _BUG_DIGEST_LOCK:
        cleared = len(_BUG_DEDUP)
        _BUG_DEDUP.clear()
        _BUG_PENDING_KEYS.clear()
        EXTENDED_ISSUE_LOGS.clear()
        _BUG_STATS["total_captured"] = 0
        _BUG_STATS["unique_signatures"] = 0
    try:
        with open(ERROR_LOG_FILE_PATH, "w", encoding="utf-8") as fh:
            fh.write("")
    except OSError:
        pass
    return cleared

async def flush_bug_reports_to_log_channel(bot: Any, force: bool = False) -> bool:
    log_cid = int(getattr(Config, "LOG_CHANNEL", 0) or 0)
    if not bot or not log_cid:
        return False
    now = time.time()
    with _BUG_DIGEST_LOCK:
        if not _BUG_PENDING_KEYS and not _ACTION_PENDING_QUEUE:
            return False
        if not force and (now - float(_BUG_STATS.get("last_flush_ts", 0.0))) < 60.0:
            return False
        keys_to_send = list(_BUG_PENDING_KEYS[:10])
        _BUG_PENDING_KEYS[:] = _BUG_PENDING_KEYS[10:]
        entries = [dict(_BUG_DEDUP[k]) for k in keys_to_send if k in _BUG_DEDUP]
        action_batch = list(_ACTION_PENDING_QUEUE[-12:])
        _ACTION_PENDING_QUEUE.clear()
        if not entries and not action_batch:
            return False
        _BUG_STATS["last_flush_ts"] = now
        _BUG_STATS["flushed_digests"] += 1

    if rate_limit_manager.is_circuit_open(chat_id=log_cid, endpoint="log_channel_digest"):
        return False

    import html as _html
    lines = [
        f"🐞 <b>{to_smallcaps('expanded error & bug digest')}</b>",
        f"⏱ <code>{time.strftime('%Y-%m-%d %H:%M:%S')}</code> │ 📦 <code>{len(entries)}</code> {to_smallcaps('issues')}",
    ]
    fw_total = int(FLOODWAIT_STATS.get("total_events", 0) or 0)
    cb_total = int(FLOODWAIT_STATS.get("circuit_breaks", 0) or 0)
    dedup_total = int(FLOODWAIT_STATS.get("deduplicated_edits", 0) or 0)
    coal_total = int(FLOODWAIT_STATS.get("coalesced_progress_edits", 0) or 0)
    if fw_total or cb_total:
        lines.append(
            f"🚦 <b>{to_smallcaps('floodwait shield')}:</b> "
            f"<code>{fw_total}</code> {to_smallcaps('hits')} │ "
            f"<code>{cb_total}</code> {to_smallcaps('breaks')} │ "
            f"<code>{dedup_total + coal_total}</code> {to_smallcaps('saved')}"
        )
    lines.append("")
    for idx, it in enumerate(entries, 1):
        lines.append(
            f"{idx}. <b>[{_html.escape(it.get('level', 'ERR'))}]</b> "
            f"<code>{_html.escape(it.get('source', 'core'))}</code> ×<code>{it.get('count', 1)}</code>\n"
            f"   <code>{_html.escape(it.get('error_type', 'Err'))}: {_html.escape(it.get('message', '')[:160])}</code>"
        )
    if action_batch:
        lines.append("")
        lines.append(f"📊 <b>{to_smallcaps('recent actions & floodwait summary')}</b> (<code>{len(action_batch)}</code>)")
        for act in action_batch[-8:]:
            lines.append(
                f"• <code>{_html.escape(str(act.get('action', 'op')))}</code> "
                f"[<code>{_html.escape(str(act.get('status', 'ok')))}</code>] "
                f"u=<code>{act.get('user_id', 0)}</code> {_html.escape(str(act.get('detail', ''))[:90])}"
            )
    msg_text = "\n".join(lines)[:3900]
    try:
        from pyrogram import enums as _enums
        slot_ok = await rate_limit_manager.wait_for_write_slot(
            rpc_name="SendMessage",
            chat_id=log_cid,
            is_optional_progress=True,
        )
        if not slot_ok:
            return False
        await execute_with_floodwait(
            bot.send_message,
            chat_id=log_cid,
            text=msg_text,
            parse_mode=_enums.ParseMode.HTML,
            link_preview_options=make_link_preview_options(True),
        )
        return True
    except Exception:
        return False

def install_global_exception_hooks(loop: Optional[asyncio.AbstractEventLoop] = None) -> None:
    def _sys_hook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        tb_str = "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        record_bug_event("sys.excepthook", exc_value, level="CRITICAL", tb_text=tb_str)

    sys.excepthook = _sys_hook

    if hasattr(threading, "excepthook"):
        def _thread_hook(args):
            tb_str = "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback))
            tname = getattr(args.thread, "name", "thread")
            record_bug_event(f"thread:{tname}", args.exc_value, level="ERROR", tb_text=tb_str)

        threading.excepthook = _thread_hook

    if loop is not None:
        def _loop_handler(_loop, context):
            exc = context.get("exception")
            msg = context.get("message", "Asyncio loop exception")
            tb_str = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)) if exc else ""
            record_bug_event("asyncio.loop", exc or msg, context=msg, level="ERROR", tb_text=tb_str)

        loop.set_exception_handler(_loop_handler)

_LEVEL_BADGES = {
    "DEBUG": "🔍 ᴅᴇʙᴜɢ",
    "INFO": "✨ ɪɴꜰᴏ",
    "WARNING": "⚠️ ᴡᴀʀɴ",
    "ERROR": "❌ ᴇʀʀᴏʀ",
    "CRITICAL": "🚨 ᴄʀɪᴛ",
}

class MMWSmallCapsFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        ts = self.formatTime(record, "%H:%M:%S")
        badge = _LEVEL_BADGES.get(record.levelname, f"📌 {to_smallcaps(record.levelname)}")
        msg = redact_secrets(record.getMessage())
        loc = f" │ 📍 {record.filename}:{record.funcName}:{record.lineno}" if record.levelno >= logging.WARNING else ""
        line = f"{ts} │ {badge} │ ⚡ ᴍᴍᴡ [{record.name}]{loc} │ {msg}"
        if record.exc_info:
            tb_txt = redact_secrets(self.formatException(record.exc_info))
            line = f"{line}\n{tb_txt}"
        return line

class MemoryLogHandler(logging.Handler):
    def emit(self, record):
        try:
            msg = self.format(record)
            MEMORY_LOGS.append(msg)
            if len(MEMORY_LOGS) > 500:
                del MEMORY_LOGS[: len(MEMORY_LOGS) - 500]
            if record.levelno >= logging.WARNING:
                if (
                    record.levelno == logging.WARNING
                    and str(record.name) == "pyrogram.session.session"
                    and "Waiting for" in msg
                    and "before continuing" in msg
                ):
                    return
                EXTENDED_ISSUE_LOGS.append({
                    "ts": float(time.time()),
                    "level": str(record.levelname),
                    "logger": str(record.name),
                    "location": f"{record.funcName}:{record.lineno}",
                    "message": msg,
                })
                if len(EXTENDED_ISSUE_LOGS) > 250:
                    del EXTENDED_ISSUE_LOGS[: len(EXTENDED_ISSUE_LOGS) - 250]
                tb_txt = ""
                if record.exc_info:
                    tb_txt = "".join(traceback.format_exception(*record.exc_info))
                record_bug_event(
                    f"{record.name}:{record.funcName}:{record.lineno}",
                    record.exc_info[1] if record.exc_info and record.exc_info[1] else msg,
                    context=f"{record.filename}:{record.lineno}",
                    level=str(record.levelname),
                    tb_text=tb_txt,
                )
        except Exception:
            pass

def setup_logger(name: str = "MMW_PRO") -> logging.Logger:
    global _LOGGING_CONF_LOADED
    logging.disable(logging.NOTSET)
    from logging.handlers import RotatingFileHandler
    log_level_name = str(os.environ.get("LOG_LEVEL", getattr(Config, "LOG_LEVEL", "INFO"))).strip().upper()
    level = getattr(logging, log_level_name, logging.INFO)
    fmt = MMWSmallCapsFormatter()
    redact_filter = RedactSecretsFilter()

    if not _LOGGING_CONF_LOADED and os.path.isfile(LOGGING_CONF_PATH):
        try:
            logging.config.fileConfig(LOGGING_CONF_PATH, disable_existing_loggers=False)
            _LOGGING_CONF_LOADED = True
        except Exception:
            _LOGGING_CONF_LOADED = False

    lg = logging.getLogger(name)
    lg.setLevel(level)
    lg.propagate = False

    app_loggers = (
        logging.getLogger(),
        lg,
        logging.getLogger("MMW_PRO"),
        logging.getLogger("MMWCore"),
        logging.getLogger("MMW_BUGS"),
        logging.getLogger("GokuWebLogs"),
        logging.getLogger("asyncio"),
        logging.getLogger("uvicorn.error"),
        logging.getLogger("fastapi"),
        logging.getLogger("starlette"),
        logging.getLogger("uvicorn"),
    )
    for target_lg in app_loggers:
        if target_lg.level == logging.CRITICAL or target_lg.level == logging.NOTSET:
            target_lg.setLevel(level)
        has_stdout = any(
            isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler)
            for h in target_lg.handlers
        )
        if not has_stdout:
            stream_h = logging.StreamHandler(sys.stdout)
            stream_h.setLevel(level)
            stream_h.setFormatter(fmt)
            stream_h.addFilter(redact_filter)
            target_lg.addHandler(stream_h)
        else:
            for h in target_lg.handlers:
                if isinstance(h, logging.StreamHandler) and not isinstance(h, RotatingFileHandler):
                    h.setFormatter(fmt)
                    h.setLevel(level)
                if not any(isinstance(f, RedactSecretsFilter) for f in h.filters):
                    h.addFilter(redact_filter)
        if not any(isinstance(h, MemoryLogHandler) for h in target_lg.handlers):
            mem_h = MemoryLogHandler()
            mem_h.setLevel(logging.WARNING if target_lg is not lg else level)
            mem_h.setFormatter(fmt)
            mem_h.addFilter(redact_filter)
            target_lg.addHandler(mem_h)

    if not any(isinstance(h, RotatingFileHandler) for h in lg.handlers):
        for fpath, h_lvl in ((LOG_FILE_PATH, level), (ERROR_LOG_FILE_PATH, logging.WARNING)):
            try:
                file_h = RotatingFileHandler(
                    fpath,
                    maxBytes=1024 * 1024,
                    backupCount=1,
                    encoding="utf-8",
                    delay=True,
                )
                file_h.setLevel(h_lvl)
                file_h.setFormatter(fmt)
                file_h.addFilter(redact_filter)
                lg.addHandler(file_h)
            except Exception:
                pass

    for noisy in (
        "pyrogram",
        "pyrogram.session",
        "pyrogram.connection",
        "httpx",
        "httpcore",
        "urllib3",
        "uvicorn.access",
        "pymongo",
        "motor",
        "aiohttp.access",
    ):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return lg

def log_perf_metric(category: str, operation: str, elapsed_ms: float, detail: str = "") -> None:
    cat = to_smallcaps(str(category or "perf"))
    op = to_smallcaps(str(operation or "op"))
    ms = round(float(elapsed_ms or 0.0), 2)
    extra = f" │ {to_smallcaps(detail)}" if detail else ""
    if ms >= 1500.0:
        logger.warning("🐢 %s │ %s │ ⏱️ %.2fᴍs%s", cat, op, ms, extra)
    else:
        logger.debug("⚡ %s │ %s │ ⏱️ %.2fᴍs%s", cat, op, ms, extra)

logger = setup_logger()

def make_link_preview_options(disabled: bool = True):
    try:
        from pyrogram.types import LinkPreviewOptions
        return LinkPreviewOptions(is_disabled=bool(disabled))
    except Exception:
        return None

def _normalize_preview_kwargs(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    if "disable_web_page_preview" in kwargs:
        val = kwargs.pop("disable_web_page_preview")
        if "link_preview_options" not in kwargs or kwargs["link_preview_options"] is None:
            lpo = make_link_preview_options(bool(val))
            if lpo is not None:
                kwargs["link_preview_options"] = lpo
            else:
                kwargs["disable_web_page_preview"] = bool(val)
    if "link_preview_options" in kwargs and kwargs["link_preview_options"] is None:
        kwargs.pop("link_preview_options", None)
    return kwargs

async def safe_get_chat_members_count(client: Any, chat_id: Any) -> int:
    """Kurigram/Pyrogram-compatible chat member counter with graceful fallback."""
    try:
        getter = getattr(client, "get_chat_members_count", None)
        if callable(getter):
            val = await getter(chat_id)
            if isinstance(val, int) and val >= 0:
                return val
    except Exception:
        pass
    try:
        chat_obj = await client.get_chat(chat_id)
        cnt = getattr(chat_obj, "members_count", None)
        if isinstance(cnt, int) and cnt >= 0:
            return cnt
    except Exception:
        pass
    return 0

DEFAULT_GROUP_REACTION_POOL = (
    "👍", "❤️", "🔥", "🥰", "👏", "😁", "🎉", "🤩", "🙏", "👌",
    "😍", "❤️‍🔥", "⚡", "🏆", "💯", "🫡", "🤗", "😎", "👾", "👀",
)

def pick_reaction_emoji(raw_setting: Any) -> str:
    val = str(raw_setting or "").strip()
    if not val:
        return ""
    low = val.lower()
    if low in ("off", "none", "disable", "disabled", "0", "false"):
        return ""
    if low in ("random", "all", "mix", "auto"):
        return random.choice(DEFAULT_GROUP_REACTION_POOL)
    tokens = [tok.strip() for tok in re.split(r"[\s,|]+", val) if tok.strip()]
    if not tokens:
        return ""
    if len(tokens) == 1:
        return tokens[0]
    return random.choice(tokens)

async def _send_single_reaction_rpc(client: Any, chat_id: Any, message_id: int, emoji_str: str) -> bool:
    if hasattr(client, "send_reaction"):
        try:
            await client.send_reaction(chat_id=chat_id, message_id=int(message_id), emoji=emoji_str)
            return True
        except TypeError:
            try:
                await client.send_reaction(chat_id=chat_id, message_id=int(message_id), emoji=[emoji_str])
                return True
            except TypeError:
                try:
                    from pyrogram.types import ReactionTypeEmoji
                    await client.send_reaction(chat_id=chat_id, message_id=int(message_id), emoji=ReactionTypeEmoji(emoji=emoji_str))
                    return True
                except Exception:
                    pass
    if hasattr(client, "set_reaction"):
        try:
            await client.set_reaction(chat_id=chat_id, message_id=int(message_id), emoji=emoji_str)
            return True
        except TypeError:
            await client.set_reaction(chat_id=chat_id, message_id=int(message_id), reaction=emoji_str)
            return True
    try:
        from pyrogram.raw.functions.messages import SendReaction
        from pyrogram.raw.types import ReactionEmoji
        peer = await client.resolve_peer(chat_id)
        await client.invoke(
            SendReaction(
                peer=peer,
                msg_id=int(message_id),
                reaction=[ReactionEmoji(emoticon=emoji_str)],
            )
        )
        return True
    except Exception:
        return False

async def safe_set_reaction(client: Any, chat_id: Any, message_id: int, emoji: str) -> bool:
    if not client or not chat_id or not message_id or not emoji:
        return False
    emoji_str = pick_reaction_emoji(emoji)
    if not emoji_str:
        return False
    tried_fallback = False
    for attempt in range(3):
        try:
            sent_ok = await _send_single_reaction_rpc(client, chat_id, int(message_id), emoji_str)
            if not sent_ok:
                return False
            rate_limit_manager.record_rpc_success()
            return True
        except FloodWait as fw:
            wait_s = _flood_wait_seconds(fw)
            if wait_s <= 30 and attempt < 2:
                await pro_floodwait_sleep(wait_s, "safe_set_reaction", chat_id=int(chat_id) if str(chat_id).lstrip("-").isdigit() else 0, attempt=attempt)
                continue
            return False
        except Exception as exc:
            err_up = f"{type(exc).__name__} {exc}".upper()
            if ("REACTION_INVALID" in err_up or "REACTIONS_TOO_MANY" in err_up) and not tried_fallback and emoji_str != "👍":
                tried_fallback = True
                emoji_str = "👍"
                continue
            return False
    return False

def _flood_wait_seconds(error: Exception) -> int:
    """Extract exact server-provided wait duration from Pyrogram FloodWait exceptions."""
    try:
        val = getattr(error, "value", None)
        if val is None:
            val = getattr(error, "x", None)
        if val is None:
            m = re.search(r"(\d+)\s*seconds", str(error), re.IGNORECASE)
            if not m:
                m = re.search(r"FLOOD_WAIT_(\d+)", str(error), re.IGNORECASE)
            val = int(m.group(1)) if m else 1
        return max(1, int(val))
    except (TypeError, ValueError):
        return 1

def get_msg_text(msg: Any) -> str:
    """Safely extract text or caption from a Message (or return string directly if msg is already a str)."""
    if msg is None:
        return ""
    if isinstance(msg, str):
        return msg
    txt = getattr(msg, "text", None)
    if isinstance(txt, str):
        return txt
    cap = getattr(msg, "caption", None)
    if isinstance(cap, str):
        return cap
    return str(txt or cap or "")


_DANGER_BTN_HINTS = (
    "close", "cancel", "delete", "remove", "stop", "ban", "reset", "clear",
    "kill", "revoke", "unlock", "disable", "off", "del", "drop", "purge",
    "terminate", "kick", "mute", "warn", "danger", "❌", "🛑", "🗑️", "🚫", "✖",
)
_SUCCESS_BTN_HINTS = (
    "start", "confirm", "yes", "enable", "save", "watch", "stream", "download",
    "play", "refresh", "update", "join", "forward", "add", "create", "retry",
    "resume", "approve", "donate", "fast", "boost", "active", "open", "see",
    "✅", "▶", "⚡", "🚀", "📣", "➕", "🔄", "💖", "🎬", "⬇",
)
_ICON_KEYWORDS = (
    ("forward", ("forward", "fwd", "🚀")),
    ("unequify", ("unequify", "dedupe", "🧹")),
    ("proghost", ("proghost", "ghost", "📡")),
    ("settings", ("setting", "config", "filter", "⚙")),
    ("stream", ("stream", "watch", "play", "🎬", "▶")),
    ("download", ("download", "save", "⬇", "📥")),
    ("close", ("close", "❌")),
    ("cancel", ("cancel", "stop", "🛑")),
    ("delete", ("delete", "remove", "clear", "reset", "🗑")),
    ("refresh", ("refresh", "retry", "🔄")),
    ("back", ("back", "home", "🔙", "🏠")),
    ("help", ("help", "guide", "how to", "❓")),
    ("about", ("about", "info", "ℹ")),
    ("status", ("status", "stats", "ping", "usage", "📊", "🏓")),
    ("admin", ("admin", "owner", "master", "👑", "🛡")),
    ("channel", ("channel", "📢")),
    ("bot", ("bot", "🤖")),
    ("updates", ("update", "📣")),
    ("support", ("support", "group", "💬")),
)

def _infer_button_style_and_icon(text: str, callback_data: Any = None, url: Any = None):
    raw_t = str(text or "")
    low_t = raw_t.lower()
    low_cb = str(callback_data or "").lower()
    hay = f"{low_t} {low_cb}"
    style = "primary"
    if any(k in hay for k in _DANGER_BTN_HINTS):
        style = "danger"
    elif any(k in hay for k in _SUCCESS_BTN_HINTS):
        style = "success"
    icon_id = None
    icon_map = getattr(Config, "BTN_ICON_MAP", None) or {}
    if icon_map:
        for key, hints in _ICON_KEYWORDS:
            if key in icon_map and any(h in hay for h in hints):
                icon_id = icon_map[key]
                break
        if not icon_id:
            icon_id = icon_map.get(style)
    return style, icon_id

def _coerce_icon_id(val: Any) -> Optional[int]:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val if val > 0 else None
    s = str(val).strip()
    return int(s) if s.isdigit() and int(s) > 0 else None

def _apply_auto_style_to_btn(btn: Any) -> Any:
    if btn is None or not getattr(Config, "BTN_COLOR_AUTO_ENABLED", True):
        return btn
    try:
        cur_style = getattr(btn, "style", None)
        cur_icon = _coerce_icon_id(getattr(btn, "icon_custom_emoji_id", None))
        inferred_style, inferred_icon = _infer_button_style_and_icon(
            getattr(btn, "text", ""),
            getattr(btn, "callback_data", None),
            getattr(btn, "url", None),
        )
        if cur_style is None:
            resolved = _resolve_button_style(inferred_style)
            if resolved is not None:
                try:
                    setattr(btn, "style", resolved)
                except Exception:
                    pass
        elif isinstance(cur_style, str):
            resolved = _resolve_button_style(cur_style)
            if resolved is not None:
                try:
                    setattr(btn, "style", resolved)
                except Exception:
                    pass
        if getattr(Config, "BTN_ICON_AUTO_ENABLED", True):
            target_icon = cur_icon or _coerce_icon_id(inferred_icon)
            if target_icon is not None:
                try:
                    setattr(btn, "icon_custom_emoji_id", target_icon)
                except Exception:
                    pass
    except Exception:
        pass
    return btn

def _strip_markup_icons(reply_markup: Any) -> Any:
    if reply_markup is None:
        return None
    for _attr in ("inline_keyboard", "keyboard"):
        try:
            rows = getattr(reply_markup, _attr, None)
            if rows:
                for r in rows:
                    for b in r:
                        if hasattr(b, "icon_custom_emoji_id"):
                            try:
                                setattr(b, "icon_custom_emoji_id", None)
                            except Exception:
                                pass
        except Exception:
            pass
    return reply_markup

def _normalize_reply_markup(reply_markup: Any) -> Any:
    """Normalize InlineKeyboardMarkup rows so strings or 1D button lists never raise AttributeError on .text."""
    if reply_markup is None:
        return None
    try:
        from pyrogram.types import InlineKeyboardMarkup, InlineKeyboardButton
        rows = getattr(reply_markup, "inline_keyboard", None)
        if rows is not None:
            norm_rows = []
            for r in rows:
                if isinstance(r, (list, tuple)):
                    row_btns = []
                    for b in r:
                        if isinstance(b, str):
                            row_btns.append(InlineKeyboardButton(b, callback_data="noop"))
                        elif isinstance(b, dict):
                            row_btns.append(
                                InlineKeyboardButton(
                                    str(b.get("text", "Button")),
                                    callback_data=b.get("callback_data"),
                                    url=b.get("url"),
                                )
                            )
                        elif b is not None:
                            if not hasattr(b, "text"):
                                setattr(b, "text", str(b))
                            row_btns.append(_apply_auto_style_to_btn(b))
                    if row_btns:
                        norm_rows.append(row_btns)
                elif isinstance(r, str):
                    norm_rows.append([InlineKeyboardButton(r, callback_data="noop")])
                elif r is not None:
                    if not hasattr(r, "text"):
                        setattr(r, "text", str(r))
                    norm_rows.append([_apply_auto_style_to_btn(r)])
            reply_markup.inline_keyboard = norm_rows
    except Exception:
        pass
    return reply_markup

def _compute_edit_signature(text: Any, reply_markup: Any = None) -> str:
    """Compute a deterministic hash signature of message text + inline keyboard markup."""
    if not isinstance(text, str):
        text = get_msg_text(text)
    markup_str = ""
    if reply_markup is not None:
        try:
            rows = getattr(reply_markup, "inline_keyboard", None)
            if rows:
                parts = []
                for r in rows:
                    row_iter = r if isinstance(r, (list, tuple)) else [r]
                    for b in row_iter:
                        if isinstance(b, str):
                            parts.append(f"{b}::")
                        elif isinstance(b, dict):
                            parts.append(f"{b.get('text', '')}:{b.get('callback_data', '')}:{b.get('url', '')}")
                        else:
                            parts.append(f"{getattr(b, 'text', '')}:{getattr(b, 'callback_data', '')}:{getattr(b, 'url', '')}")
                markup_str = "|".join(parts)
            else:
                markup_str = str(reply_markup)
        except Exception:
            markup_str = str(reply_markup)
    raw = f"{text or ''}||{markup_str}"
    return hashlib.md5(raw.encode("utf-8", errors="ignore")).hexdigest()

def _extract_msg_identity(message: Any) -> Tuple[int, int]:
    if message is None or isinstance(message, (str, bytes, int, float, bool)):
        return (0, 0)
    chat = getattr(message, "chat", None)
    chat_id = int(getattr(chat, "id", 0) or getattr(message, "chat_id", 0) or 0)
    msg_id = int(getattr(message, "id", 0) or getattr(message, "message_id", 0) or 0)
    return (chat_id, msg_id)

class TelegramRateLimitManager:
    """
    Production-Grade Centralized Telegram API Rate-Limit Manager:
    - Shared Cooldown Circuit-Breaker across bot RPCs and web streaming.
    - Short FloodWait (<= 20s): single retry after server-mandated cooldown + 0.10-0.25s jitter.
    - Long FloodWait (> 20s): immediate abort + circuit-breaker open (zero multi-hour sleeps or retry storms).
    - Message-edit content deduplication and concurrent edit coalescing.
    """
    FLOODWAIT_HARD_CAP_SEC: int = 20

    def __init__(self):
        self._bound_loop = None
        self._global_lock: Optional[asyncio.Lock] = None
        self._last_global_write_ts: float = 0.0
        self._client_cooldown_until: float = 0.0
        self._client_circuit_until: float = 0.0
        self._progress_block_until: float = 0.0

        self._chat_locks: Dict[int, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._chat_cooldown_until: Dict[int, float] = defaultdict(float)
        self._chat_circuit_until: Dict[int, float] = {}
        self._endpoint_circuit_until: Dict[str, float] = {}
        self._chat_last_write_ts: Dict[int, float] = defaultdict(float)
        self._chat_last_edit_ts: Dict[int, float] = defaultdict(float)

        self._msg_locks: Dict[Tuple[int, int], asyncio.Lock] = defaultdict(asyncio.Lock)
        self._msg_last_edit_ts: Dict[Tuple[int, int], float] = {}
        self._msg_last_sig: Dict[Tuple[int, int], str] = {}
        self._msg_pending_edit: Dict[Tuple[int, int], Dict[str, Any]] = {}
        self._msg_flush_tasks: Dict[Tuple[int, int], asyncio.Task] = {}

        self.last_rpc_success_ts: float = time.time()
        self.last_floodwait_ts: float = 0.0
        self._adaptive_backoff_factor: float = 1.0
        self._consecutive_successes: int = 0

    def _ensure_loop(self) -> asyncio.Lock:
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if self._global_lock is None or (running is not None and self._bound_loop is not running):
            self._bound_loop = running
            self._global_lock = asyncio.Lock()
            self._chat_locks = defaultdict(asyncio.Lock)
            self._msg_locks = defaultdict(asyncio.Lock)
        return self._global_lock

    def _prune_stale_state(self) -> None:
        now = time.time()
        if len(self._chat_circuit_until) > 1024:
            for k in [k for k, v in list(self._chat_circuit_until.items()) if v <= now]:
                self._chat_circuit_until.pop(k, None)
        if len(self._endpoint_circuit_until) > 512:
            for k in [k for k, v in list(self._endpoint_circuit_until.items()) if v <= now]:
                self._endpoint_circuit_until.pop(k, None)
        if len(self._chat_locks) > 2000:
            now_m = time.monotonic()
            stale = [cid for cid, ts in list(self._chat_last_write_ts.items()) if (now_m - ts) > 1800 and not self._chat_locks[cid].locked()]
            for cid in stale[:500]:
                self._chat_locks.pop(cid, None)
                self._chat_cooldown_until.pop(cid, None)
                self._chat_last_write_ts.pop(cid, None)
                self._chat_last_edit_ts.pop(cid, None)
        if len(self._msg_locks) > 4000:
            stale_keys = [k for k, lk in list(self._msg_locks.items()) if not lk.locked() and k not in self._msg_pending_edit]
            for k in stale_keys[:1000]:
                self._msg_locks.pop(k, None)

    def record_rpc_success(self) -> None:
        self.last_rpc_success_ts = time.time()
        self._consecutive_successes += 1
        if self._adaptive_backoff_factor > 1.0 and self._consecutive_successes >= 15:
            self._adaptive_backoff_factor = max(1.0, round(self._adaptive_backoff_factor - 0.1, 2))
            self._consecutive_successes = 0

    def open_circuit(
        self,
        chat_id: int = 0,
        endpoint: str = "",
        wait_s: float = 20.0,
        reason: str = "floodwait",
    ) -> float:
        now = time.time()
        duration = max(1.0, float(wait_s or 20.0))
        until = now + duration
        ep_key = str(endpoint or "").strip()
        already_open = self.is_circuit_open(chat_id=chat_id, endpoint=ep_key)
        if chat_id:
            cid = int(chat_id)
            self._chat_circuit_until[cid] = max(self._chat_circuit_until.get(cid, 0.0), until)
            self._chat_cooldown_until[cid] = max(self._chat_cooldown_until.get(cid, 0.0), until)
        if ep_key:
            self._endpoint_circuit_until[ep_key] = max(self._endpoint_circuit_until.get(ep_key, 0.0), until)
        if not chat_id and not ep_key:
            self._client_circuit_until = max(self._client_circuit_until, until)
        self._progress_block_until = max(self._progress_block_until, until)
        if not already_open:
            FLOODWAIT_STATS["circuit_breaks"] = int(FLOODWAIT_STATS.get("circuit_breaks", 0)) + 1
            logging.getLogger("MMW_BUGS").warning(
                "🚦 %s │ ep=%s │ chat=%s │ wait=%.0fs │ reason=%s",
                to_smallcaps("circuit-breaker opened"),
                ep_key or "global",
                chat_id or 0,
                duration,
                reason,
            )
            record_bug_event(
                f"circuit_open:{ep_key or 'global'}",
                f"Circuit-Breaker opened for {int(duration)}s (chat={chat_id or 0}, reason={reason})",
                level="WARNING",
            )
        self._prune_stale_state()
        return duration

    def circuit_remaining(self, chat_id: int = 0, endpoint: str = "") -> float:
        now = time.time()
        rem = max(0.0, self._client_circuit_until - now)
        if chat_id:
            cid = int(chat_id)
            exp = self._chat_circuit_until.get(cid, 0.0)
            if exp > now:
                rem = max(rem, exp - now)
            elif exp > 0.0:
                self._chat_circuit_until.pop(cid, None)
        ep_key = str(endpoint or "").strip()
        if ep_key:
            exp = self._endpoint_circuit_until.get(ep_key, 0.0)
            if exp > now:
                rem = max(rem, exp - now)
            elif exp > 0.0:
                self._endpoint_circuit_until.pop(ep_key, None)
        return round(rem, 2)

    def is_circuit_open(self, chat_id: int = 0, endpoint: str = "") -> bool:
        return self.circuit_remaining(chat_id=chat_id, endpoint=endpoint) > 0.0

    def assert_circuit_closed(self, chat_id: int = 0, endpoint: str = "") -> None:
        rem = self.circuit_remaining(chat_id=chat_id, endpoint=endpoint)
        if rem > 0.0:
            FLOODWAIT_STATS["circuit_aborts"] = int(FLOODWAIT_STATS.get("circuit_aborts", 0)) + 1
            raise FloodWait(value=max(1, int(math.ceil(rem))))

    def is_in_cooldown(self, chat_id: int = 0, endpoint: str = "") -> bool:
        now = time.time()
        if self.is_circuit_open(chat_id=chat_id, endpoint=endpoint):
            return True
        if now < self._client_cooldown_until:
            return True
        if chat_id and now < self._chat_cooldown_until.get(int(chat_id), 0.0):
            return True
        return False

    def active_cooldown_seconds(self, chat_id: int = 0, endpoint: str = "") -> float:
        now = time.time()
        rem = max(0.0, self._client_cooldown_until - now, self.circuit_remaining(chat_id=chat_id, endpoint=endpoint))
        if chat_id:
            rem = max(rem, self._chat_cooldown_until.get(int(chat_id), 0.0) - now)
        return round(rem, 2)

    async def notify_floodwait(self, method_name: str, wait_s: int, chat_id: int = 0) -> None:
        now = time.time()
        eff_wait = max(1, int(wait_s))
        self.last_floodwait_ts = now
        self._consecutive_successes = 0
        if getattr(Config, "ADAPTIVE_SLEEP_ENABLED", True):
            self._adaptive_backoff_factor = min(2.0, round(self._adaptive_backoff_factor + 0.25, 2))
        if eff_wait > self.FLOODWAIT_HARD_CAP_SEC:
            self.open_circuit(chat_id=chat_id, endpoint=method_name, wait_s=float(eff_wait), reason="long_floodwait")
            return
        self._progress_block_until = max(self._progress_block_until, now + min(eff_wait, self.FLOODWAIT_HARD_CAP_SEC) + 1.5)
        if chat_id:
            self._chat_cooldown_until[int(chat_id)] = max(
                self._chat_cooldown_until.get(int(chat_id), 0.0),
                now + min(eff_wait, self.FLOODWAIT_HARD_CAP_SEC) + 0.25,
            )
        else:
            self._client_cooldown_until = max(
                self._client_cooldown_until,
                now + min(eff_wait, self.FLOODWAIT_HARD_CAP_SEC) + 0.25,
            )

    async def wait_for_write_slot(
        self,
        rpc_name: str = "SendMessage",
        chat_id: int = 0,
        is_edit: bool = False,
        is_optional_progress: bool = False,
    ) -> bool:
        """
        Acquire a rate-limited write slot for Telegram RPCs.
        Returns False if <code>is_optional_progress</code> is True and a cooldown or throttle window is active.
        Raises FloodWait immediately if the shared circuit-breaker is open for non-optional RPCs.
        """
        now = time.time()
        if self.is_circuit_open(chat_id=chat_id, endpoint=rpc_name):
            if is_optional_progress:
                FLOODWAIT_STATS["coalesced_progress_edits"] += 1
                return False
            self.assert_circuit_closed(chat_id=chat_id, endpoint=rpc_name)

        if is_optional_progress:
            if now < self._progress_block_until or self.is_in_cooldown(chat_id, endpoint=rpc_name):
                FLOODWAIT_STATS["coalesced_progress_edits"] += 1
                return False

        now_m = time.monotonic()
        if chat_id:
            if is_edit:
                if is_optional_progress:
                    min_chat_gap = float(getattr(Config, "PER_CHAT_EDIT_INTERVAL_SEC", 3.5))
                    if (now_m - self._chat_last_edit_ts.get(int(chat_id), 0.0)) < min_chat_gap:
                        FLOODWAIT_STATS["coalesced_progress_edits"] += 1
                        return False
                self._chat_last_edit_ts[int(chat_id)] = now_m
            else:
                self._chat_last_write_ts[int(chat_id)] = now_m
        self._last_global_write_ts = now_m
        self._prune_stale_state()

        return True

    def check_and_record_signature(self, chat_id: int, msg_id: int, sig: str) -> bool:
        """Returns True if signature is unchanged (duplicate edit), False if new."""
        if not chat_id or not msg_id:
            return False
        key = (int(chat_id), int(msg_id))
        if self._msg_last_sig.get(key) == sig:
            FLOODWAIT_STATS["deduplicated_edits"] += 1
            return True
        return False

    def commit_signature(self, chat_id: int, msg_id: int, sig: str) -> None:
        if chat_id and msg_id:
            key = (int(chat_id), int(msg_id))
            self._msg_last_sig[key] = sig
            self._msg_last_edit_ts[key] = time.monotonic()
            if len(self._msg_last_sig) > 4000:
                oldest = next(iter(self._msg_last_sig))
                self._msg_last_sig.pop(oldest, None)
                self._msg_last_edit_ts.pop(oldest, None)

    def clear_message_tracking(self, chat_id: int, msg_id: int) -> None:
        if chat_id and msg_id:
            key = (int(chat_id), int(msg_id))
            self._msg_last_sig.pop(key, None)
            self._msg_last_edit_ts.pop(key, None)
            self._msg_pending_edit.pop(key, None)
            self._msg_locks.pop(key, None)

    def get_stats(self) -> Dict[str, Any]:
        now = time.time()
        open_chats = sum(1 for v in self._chat_circuit_until.values() if v > now)
        open_eps = sum(1 for v in self._endpoint_circuit_until.values() if v > now)
        return {
            **FLOODWAIT_STATS,
            "active_cooldown_s": self.active_cooldown_seconds(),
            "client_circuit_remaining_s": self.circuit_remaining(),
            "open_chat_circuits": open_chats,
            "open_endpoint_circuits": open_eps,
            "last_rpc_success_age_s": round(max(0.0, now - self.last_rpc_success_ts), 1),
            "tracked_message_signatures": len(self._msg_last_sig),
            "adaptive_backoff_factor": self._adaptive_backoff_factor,
        }

rate_limit_manager = TelegramRateLimitManager()

_TELEGRAM_WRITE_BLOCK_UNTIL = 0.0
_PROGRESS_EDIT_BLOCK_UNTIL = 0.0
_TELEGRAM_WRITE_LOCK = asyncio.Lock()

async def _set_write_cooldown(until: float) -> None:
    global _TELEGRAM_WRITE_BLOCK_UNTIL
    capped = min(until, time.time() + 20.0)
    async with _TELEGRAM_WRITE_LOCK:
        _TELEGRAM_WRITE_BLOCK_UNTIL = max(_TELEGRAM_WRITE_BLOCK_UNTIL, capped)
        rate_limit_manager._client_cooldown_until = max(rate_limit_manager._client_cooldown_until, capped)

def record_floodwait_event(method_name: str, wait_s: int) -> None:
    FLOODWAIT_STATS["total_events"] = int(FLOODWAIT_STATS.get("total_events", 0)) + 1
    FLOODWAIT_STATS["last_wait_seconds"] = int(wait_s)
    FLOODWAIT_STATS["last_method"] = str(method_name)
    FLOODWAIT_STATS["last_timestamp"] = float(time.time())
    log_action("floodwait", status="floodwait", detail=f"method={method_name} wait={int(wait_s)}s total={FLOODWAIT_STATS['total_events']}")
    record_bug_event(f"floodwait:{method_name}", f"FloodWait {int(wait_s)}s (total={FLOODWAIT_STATS['total_events']})", level="WARNING")

async def pro_floodwait_sleep(
    wait_s: int,
    context_label: str = "TelegramRPC",
    chat_id: int = 0,
    attempt: int = 0,
    abort_on_long: bool = True,
    endpoint: str = "",
) -> bool:
    exact_wait = max(1, int(math.ceil(float(wait_s or 1))))
    max_cap = max(5, min(20, int(getattr(Config, "FLOODWAIT_MAX_SLEEP_SEC", 20) or 20)))
    ep_key = str(endpoint or context_label or "").strip()
    record_floodwait_event(context_label, exact_wait)
    await rate_limit_manager.notify_floodwait(context_label, exact_wait, chat_id=chat_id)
    if attempt >= 1 or exact_wait > max_cap:
        reason = "repeat_floodwait" if attempt >= 1 else "long_floodwait"
        rate_limit_manager.open_circuit(
            chat_id=chat_id,
            endpoint=ep_key,
            wait_s=float(exact_wait),
            reason=reason,
        )
        FLOODWAIT_STATS["circuit_aborts"] = int(FLOODWAIT_STATS.get("circuit_aborts", 0)) + 1
        logger.warning(
            "🚦 ꜰʟᴏᴏᴅᴡᴀɪᴛ ᴄɪʀᴄᴜɪᴛ-ʙʀᴇᴀᴋᴇʀ │ %s │ ᴡᴀɪᴛ=%ds > ᴄᴀᴘ=%ds │ ᴀᴛᴛᴇᴍᴘᴛ=%d │ ᴄʜᴀᴛ=%s │ ᴀʙᴏʀᴛᴇᴅ",
            to_smallcaps(context_label),
            exact_wait,
            max_cap,
            attempt + 1,
            chat_id,
        )
        return False
    jitter = random.uniform(0.10, 0.25)
    sleep_for = float(exact_wait) + jitter
    FLOODWAIT_STATS["short_retries"] = int(FLOODWAIT_STATS.get("short_retries", 0)) + 1
    FLOODWAIT_STATS["total_slept_seconds"] = int(FLOODWAIT_STATS.get("total_slept_seconds", 0)) + exact_wait
    logger.warning(
        "⏳ ꜰʟᴏᴏᴅᴡᴀɪᴛ ʀᴇᴛʀʏ │ %s │ sʟᴇᴇᴘ=%.2fs │ ᴀᴛᴛᴇᴍᴘᴛ=%d │ ᴄʜᴀᴛ=%s",
        to_smallcaps(context_label),
        sleep_for,
        attempt + 1,
        chat_id,
    )
    await asyncio.sleep(sleep_for)
    return True

async def handle_floodwait(
    coro_fn: Callable,
    *args,
    max_retries: int = 2,
    context_label: str = "TelegramRPC",
    chat_id: int = 0,
    **kwargs,
):
    rate_limit_manager.assert_circuit_closed(chat_id=chat_id, endpoint=context_label)
    attempts = max(1, min(2, int(max_retries or 2)))
    for attempt in range(attempts):
        try:
            return await coro_fn(*args, **kwargs)
        except FloodWait as fw:
            wait_s = _flood_wait_seconds(fw)
            can_retry = await pro_floodwait_sleep(
                wait_s,
                context_label=context_label,
                chat_id=chat_id,
                attempt=attempt,
                abort_on_long=True,
                endpoint=context_label,
            )
            if not can_retry or attempt + 1 >= attempts:
                raise
    return await coro_fn(*args, **kwargs)

_RESPONSE_CTX_CACHE: contextvars.ContextVar[Optional[Dict[str, Any]]] = contextvars.ContextVar(
    "_RESPONSE_CTX_CACHE", default=None
)
_PERSISTENT_KEY_PREFIXES = (
    "waiting_",
    "rename_name_",
    "custcomp_cfg_",
    "comp_target_",
    "sess_step_",
    "last_media_",
    "user_",
    "chat_",
    "file_",
    "task_",
    "media_fid_",
    "banned_",
    "tg_msg_",
    "chunk_",
    "stats_",
    "web_home_stats",
)
_TRANSIENT_KEY_PREFIXES = (
    "resp_",
    "tmp_",
    "cmd_",
    "cb_",
    "fn_",
    "probe_",
    "ffstatus_",
    "code_",
    "render_",
)

class FastMemoryCache:
    """
    High-performance multi-layer O(1) LRU + TTL + Per-Response Context Caching Engine.
    - L0 Context Cache: Zero-lock per-command / per-callback / per-function memoization that
      automatically clears immediately after each message/callback response completes.
    - L1 LRU+TTL RAM Cache: High-hit-ratio shared cache for user settings, chat configs, stream tokens,
      and active multi-step workflow states.
    """
    def __init__(self, default_ttl: Optional[int] = None, max_entries: Optional[int] = None):
        self._cache: OrderedDict[str, Any] = OrderedDict()
        self._expires: Dict[str, float] = {}
        self._transient_keys: Set[str] = set()
        self._default_ttl = default_ttl if default_ttl is not None else getattr(Config, "CACHE_TTL", 900)
        self._max_entries = max_entries if max_entries is not None else getattr(Config, "CACHE_MAX_ENTRIES", 12000)
        self._lock = asyncio.Lock()
        self._hits = 0
        self._misses = 0
        self._auto_clears = 0
        self._response_scopes_cleared = 0

    @asynccontextmanager
    async def response_scope(self, scope_name: str = "handler"):
        ctx_dict: Dict[str, Any] = {}
        token = _RESPONSE_CTX_CACHE.set(ctx_dict)
        try:
            yield ctx_dict
        finally:
            skip_sweep = bool(ctx_dict.get("__skip_sweep__", False))
            ctx_dict.clear()
            _RESPONSE_CTX_CACHE.reset(token)
            if not skip_sweep:
                self._response_scopes_cleared += 1
                self.auto_clear_after_response_sync()

    def get_sync(self, key: str) -> Optional[Any]:
        ctx = _RESPONSE_CTX_CACHE.get()
        if ctx is not None and key in ctx:
            self._hits += 1
            return ctx[key]
        if key not in self._cache:
            return None
        curr_now = float(time.time())
        if curr_now > self._expires.get(key, 0.0):
            self._cache.pop(key, None)
            self._expires.pop(key, None)
            self._transient_keys.discard(key)
            return None
        self._hits += 1
        return self._cache[key]

    async def get(self, key: str) -> Optional[Any]:
        ctx = _RESPONSE_CTX_CACHE.get()
        if ctx is not None and key in ctx:
            self._hits += 1
            return ctx[key]
        async with self._lock:
            if key not in self._cache:
                self._misses += 1
                return None
            curr_now = float(time.time())
            if curr_now > self._expires.get(key, 0):
                self._cache.pop(key, None)
                self._expires.pop(key, None)
                self._transient_keys.discard(key)
                self._misses += 1
                return None
            self._cache.move_to_end(key)
            self._hits += 1
            val = self._cache[key]
            if ctx is not None:
                ctx[key] = val
            return val

    async def set(self, key: str, value: Any, ttl: Optional[int] = None, transient: bool = False):
        ctx = _RESPONSE_CTX_CACHE.get()
        if ctx is not None:
            ctx[key] = value
        async with self._lock:
            curr_now = float(time.time())
            if key in self._cache:
                self._cache.move_to_end(key)
            elif len(self._cache) >= self._max_entries:
                expired_keys = [k for k, exp in list(self._expires.items()) if curr_now > exp]
                for k in expired_keys:
                    self._cache.pop(k, None)
                    self._expires.pop(k, None)
                    self._transient_keys.discard(k)
                if len(self._cache) >= self._max_entries:
                    oldest_key, _ = self._cache.popitem(last=False)
                    self._expires.pop(oldest_key, None)
                    self._transient_keys.discard(oldest_key)

            self._cache[key] = value
            effective_ttl = ttl if ttl is not None else self._default_ttl
            self._expires[key] = curr_now + float(effective_ttl)
            if transient or key.startswith(_TRANSIENT_KEY_PREFIXES):
                self._transient_keys.add(key)

    async def get_or_compute(
        self,
        key: str,
        compute_fn: Callable[[], Any],
        ttl: Optional[int] = 120,
        transient: bool = True,
    ) -> Any:
        """Fetch from L0/L1 cache or compute once and store (supports both async and sync callables)."""
        val = await self.get(key)
        if val is not None:
            return val
        res = compute_fn()
        if inspect.isawaitable(res):
            res = await res
        if res is not None:
            await self.set(key, res, ttl=ttl, transient=transient)
        return res

    async def delete(self, key: str) -> bool:
        ctx = _RESPONSE_CTX_CACHE.get()
        if ctx is not None:
            ctx.pop(key, None)
        async with self._lock:
            existed = key in self._cache
            self._cache.pop(key, None)
            self._expires.pop(key, None)
            self._transient_keys.discard(key)
            return existed

    def auto_clear_after_response_sync(self, preserve_workflows: bool = True) -> int:
        """
        Fast non-blocking post-response cache sweep executed automatically after every command,
        callback, or message response. Purges L0 context cache, transient keys, and expired entries
        while preserving active workflow states.
        """
        ctx = _RESPONSE_CTX_CACHE.get()
        removed = 0
        if ctx is not None:
            removed += len(ctx)
            ctx.clear()

        curr_now = float(time.time())
        for k in list(self._transient_keys):
            if preserve_workflows and k.startswith(_PERSISTENT_KEY_PREFIXES):
                continue
            self._transient_keys.discard(k)
            if self._cache.pop(k, None) is not None:
                removed += 1
            self._expires.pop(k, None)

        if len(self._expires) > 0:
            for k, exp in list(self._expires.items()):
                if curr_now > exp:
                    self._cache.pop(k, None)
                    self._expires.pop(k, None)
                    self._transient_keys.discard(k)
                    removed += 1

        if len(_PROGRESS_THROTTLE) > 64:
            for pk, ts in list(_PROGRESS_THROTTLE.items()):
                if (curr_now - ts) > 120.0:
                    _PROGRESS_THROTTLE.pop(pk, None)
                    _PROGRESS_STEP.pop(pk, None)

        self._auto_clears += 1
        return removed

    async def auto_clear_after_response(self, preserve_workflows: bool = True) -> int:
        async with self._lock:
            return self.auto_clear_after_response_sync(preserve_workflows=preserve_workflows)

    def cached_function(self, ttl: int = 60, transient: bool = True):
        """Decorator for caching async or sync functions with automatic post-response cleanup."""
        def decorator(func: Callable):
            if asyncio.iscoroutinefunction(func):
                @functools.wraps(func)
                async def async_wrapper(*args, **kwargs):
                    try:
                        key_raw = f"fn_{func.__module__}.{func.__qualname__}:{args}:{ sorted(kwargs.items()) }"
                        key = f"fn_{hashlib.md5(key_raw.encode('utf-8', errors='ignore')).hexdigest()}"
                    except Exception:
                        return await func(*args, **kwargs)
                    cached_val = await self.get(key)
                    if cached_val is not None:
                        return cached_val
                    res = await func(*args, **kwargs)
                    if res is not None:
                        await self.set(key, res, ttl=ttl, transient=transient)
                    return res
                return async_wrapper
            else:
                @functools.wraps(func)
                def sync_wrapper(*args, **kwargs):
                    try:
                        key_raw = f"fn_{func.__module__}.{func.__qualname__}:{args}:{ sorted(kwargs.items()) }"
                        key = f"fn_{hashlib.md5(key_raw.encode('utf-8', errors='ignore')).hexdigest()}"
                    except Exception:
                        return func(*args, **kwargs)
                    cached_val = self.get_sync(key)
                    if cached_val is not None:
                        return cached_val
                    res = func(*args, **kwargs)
                    ctx = _RESPONSE_CTX_CACHE.get()
                    if ctx is not None and res is not None:
                        ctx[key] = res
                    return res
                return sync_wrapper
        return decorator

    def cached_command(self, func: Callable):
        """Wrap a Pyrogram command handler in an isolated L0 response cache scope that auto-clears after response."""
        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            async with self.response_scope(f"cmd:{func.__name__}"):
                return await func(*args, **kwargs)
        return wrapper

    def cached_callback(self, func: Callable):
        """Wrap a Pyrogram callback handler in an isolated L0 response cache scope that auto-clears after response."""
        @functools.wraps(func)
        async def wrapper(*args, **kwargs):
            async with self.response_scope(f"cb:{func.__name__}"):
                return await func(*args, **kwargs)
        return wrapper

    async def clear(self):
        ctx = _RESPONSE_CTX_CACHE.get()
        if ctx is not None:
            ctx.clear()
        async with self._lock:
            self._cache.clear()
            self._expires.clear()
            self._transient_keys.clear()

    async def get_stats(self) -> Dict[str, Any]:
        async with self._lock:
            total_requests = self._hits + self._misses
            hit_ratio = (self._hits / total_requests * 100) if total_requests > 0 else 100.0
            return {
                "cached_keys": len(self._cache),
                "transient_keys": len(self._transient_keys),
                "max_entries": self._max_entries,
                "hits": self._hits,
                "misses": self._misses,
                "hit_ratio_percent": round(hit_ratio, 2),
                "auto_clears": self._auto_clears,
                "response_scopes_cleared": self._response_scopes_cleared,
            }

cache = FastMemoryCache()

async def execute_with_floodwait(
    coro_func,
    *args,
    max_retries: int = 4,
    max_wait_seconds: int = 20,
    **kwargs
):
    """
    Centralized FloodWait & RPC retry wrapper for critical Telegram operations.
    Enforces the shared cooldown circuit-breaker: <= 20s single retry, > 20s immediate abort.
    """
    last_exc = None
    chat_id = int(kwargs.get("chat_id", 0) or 0)
    fn_label = getattr(coro_func, "__name__", str(coro_func))
    rate_limit_manager.assert_circuit_closed(chat_id=chat_id, endpoint=fn_label)
    fw_attempt = 0
    total_attempts = max(1, int(max_retries))
    for attempt in range(total_attempts):
        try:
            await rate_limit_manager.wait_for_write_slot(rpc_name=fn_label, chat_id=chat_id)
            res = await coro_func(*args, **kwargs)
            rate_limit_manager.record_rpc_success()
            return res
        except FloodWait as fw:
            wait_s = _flood_wait_seconds(fw)
            can_retry = await pro_floodwait_sleep(
                wait_s,
                f"{fn_label}#{fw_attempt + 1}/{total_attempts}",
                chat_id=chat_id,
                attempt=fw_attempt,
                endpoint=fn_label,
            )
            fw_attempt += 1
            if not can_retry or wait_s > max(20, int(max_wait_seconds or 20)) or attempt >= total_attempts - 1:
                raise
            last_exc = fw
        except MessageNotModified:
            rate_limit_manager.record_rpc_success()
            return None
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            last_exc = exc
            err_name = type(exc).__name__.lower()
            err_msg = f"{err_name} {exc}".lower()
            is_transport_or_save_err = any(
                k in err_msg
                for k in (
                    "timeout",
                    "connection",
                    "network",
                    "brokenpipe",
                    "oserror",
                    "internal",
                    "serviceunavailable",
                    "badgateway",
                    "slowmode",
                    "tcptransport",
                    "closed=true",
                    "savebigfilepart",
                    "save_file",
                    "nontype",
                    "iterable",
                )
            )
            if is_transport_or_save_err and attempt < max_retries - 1:
                if any(k in err_msg for k in ("auth_bytes_invalid", "authbytesinvalid", "auth_key_unregistered")):
                    if args and hasattr(args[0], "reset_media_sessions") and callable(args[0].reset_media_sessions):
                        try:
                            await args[0].reset_media_sessions()
                        except Exception:
                            pass
                continue
            raise
    if last_exc:
        raise last_exc
    return None

def sanitize_send_document_kwargs(kwargs: Dict[str, Any]) -> Dict[str, Any]:
    """Ensure Pyrogram mutually exclusive send_document flags are never passed together."""
    clean = dict(kwargs or {})
    force_doc = clean.get("force_document", None)
    if force_doc:
        clean.pop("disable_content_type_detection", None)
    elif "disable_content_type_detection" in clean:
        clean.pop("force_document", None)
    elif "force_document" in clean and force_doc is None:
        clean.pop("force_document", None)
    return clean

async def safe_send_document(client: Any, *args: Any, **kwargs: Any) -> Any:
    """Upload a document safely via Pyrogram without mutually exclusive parameter conflicts."""
    clean_kwargs = sanitize_send_document_kwargs(kwargs)
    chat_id = int(clean_kwargs.get("chat_id", 0) or 0)
    try:
        return await execute_with_floodwait(client.send_document, *args, **clean_kwargs)
    except (ValueError, TypeError) as ve:
        err_msg = str(ve).lower()
        if "mutually exclusive" in err_msg or ("force_document" in err_msg and "disable_content_type_detection" in err_msg):
            fallback_kwargs = dict(clean_kwargs)
            fallback_kwargs.pop("disable_content_type_detection", None)
            fallback_kwargs.pop("force_document", None)
            log_action(
                "safe_send_document_fallback",
                chat_id=chat_id,
                status="warn",
                detail="Retried send_document after resolving mutually exclusive force_document/disable_content_type_detection flags",
            )
            return await execute_with_floodwait(client.send_document, *args, **fallback_kwargs)
        if any(k in err_msg for k in ("nontype", "iterable", "tcptransport", "closed", "savebigfilepart", "save_file")):
            if any(k in err_msg for k in ("auth_bytes_invalid", "authbytesinvalid", "auth_key_unregistered")):
                if hasattr(client, "reset_media_sessions") and callable(client.reset_media_sessions):
                    try:
                        await client.reset_media_sessions()
                    except Exception:
                        pass
            return await execute_with_floodwait(client.send_document, *args, **clean_kwargs)
        raise

async def safe_edit_text(message: Any, text: Any = "", **kwargs: Any) -> Any:
    """
    Centralized, deduplicated, and coalesced message editor:
    - Avoids editing unchanged messages (content + reply_markup signature check).
    - Prevents duplicate concurrent edits on the same message via per-message lock & coalescing.
    - Gracefully skips optional intermediate progress edits during FloodWait cooldowns or high load.
    - Automatically clears transient per-response cache when a non-progress response completes.
    """
    global _TELEGRAM_WRITE_BLOCK_UNTIL, _PROGRESS_EDIT_BLOCK_UNTIL
    if message is None:
        return None
    if isinstance(message, str) and not isinstance(text, str) and hasattr(text, "chat"):
        message, text = text, message
    if isinstance(message, (str, bytes, int, float, bool)):
        return None
    if not isinstance(text, str):
        text = get_msg_text(text)
    kwargs = _normalize_preview_kwargs(kwargs)
    kwargs.pop("quote", None)
    if "parse_mode" not in kwargs and isinstance(text, str) and re.search(r"<(?:b|i|u|s|code|pre|blockquote|a\s)", text):
        from pyrogram import enums as _pm_enums
        kwargs["parse_mode"] = _pm_enums.ParseMode.HTML
    if "reply_markup" in kwargs and kwargs["reply_markup"] is not None:
        kwargs["reply_markup"] = _normalize_reply_markup(kwargs["reply_markup"])

    chat_id, msg_id = _extract_msg_identity(message)
    reply_markup = kwargs.get("reply_markup")
    sig = _compute_edit_signature(text, reply_markup)

    if rate_limit_manager.check_and_record_signature(chat_id, msg_id, sig):
        return message

    now = time.time()
    is_progress = ("▰" in str(text) or "▱" in str(text))
    is_final_progress = is_progress and ("100.0%" in str(text) or "100%" in str(text))
    is_optional_progress = is_progress and not is_final_progress
    if not is_progress:
        stale_prog = _ACTIVE_PROGRESS_TASKS.pop((chat_id, msg_id), None)
        if stale_prog is not None and not stale_prog.done() and stale_prog is not asyncio.current_task():
            stale_prog.cancel()

    if rate_limit_manager.is_circuit_open(chat_id=chat_id, endpoint="safe_edit_text"):
        return message

    if is_optional_progress:
        if now < _PROGRESS_EDIT_BLOCK_UNTIL or rate_limit_manager.is_in_cooldown(chat_id, endpoint="safe_edit_text"):
            FLOODWAIT_STATS["coalesced_progress_edits"] += 1
            return message
        last_edit_m = rate_limit_manager._msg_last_edit_ts.get((chat_id, msg_id), 0.0)
        active_tasks = max(1, task_manager.active_count)
        min_edit_gap = max(
            float(getattr(Config, "PROGRESS_EDIT_MIN_INTERVAL_SEC", 3.0)),
            min(12.0, 1.8 * active_tasks),
        )
        if (time.monotonic() - last_edit_m) < min_edit_gap:
            FLOODWAIT_STATS["coalesced_progress_edits"] += 1
            return message

    rate_limit_manager._ensure_loop()
    msg_key = (chat_id, msg_id)
    msg_lock = rate_limit_manager._msg_locks[msg_key]

    if msg_lock.locked():
        if is_optional_progress:
            FLOODWAIT_STATS["coalesced_progress_edits"] += 1
            return message
        rate_limit_manager._msg_pending_edit[msg_key] = {"text": text, "kwargs": dict(kwargs), "sig": sig}

    async with msg_lock:
        pending = rate_limit_manager._msg_pending_edit.pop(msg_key, None)
        if pending is not None:
            text = pending["text"]
            kwargs = pending["kwargs"]
            sig = pending["sig"]
            FLOODWAIT_STATS["scheduled_resumed_edits"] += 1

        if rate_limit_manager.check_and_record_signature(chat_id, msg_id, sig):
            return message

        if is_optional_progress:
            slot_ok = await rate_limit_manager.wait_for_write_slot(
                rpc_name="EditMessage",
                chat_id=chat_id,
                is_edit=True,
                is_optional_progress=True,
            )
            if not slot_ok:
                return message

        fw_attempt = 0
        for attempt in range(4):
            if rate_limit_manager.is_circuit_open(chat_id=chat_id, endpoint="safe_edit_text"):
                return message
            try:
                has_media = getattr(message, "media", None) is not None and getattr(message, "text", None) is None
                if has_media:
                    client = getattr(message, "_client", None)
                    if client and getattr(message, "chat", None):
                        sent = await client.send_message(chat_id=message.chat.id, text=text, **kwargs)
                        try:
                            await message.delete()
                        except Exception:
                            pass
                        rate_limit_manager.record_rpc_success()
                        if sent:
                            s_chat, s_id = _extract_msg_identity(sent)
                            rate_limit_manager.commit_signature(s_chat, s_id, sig)
                        if not is_optional_progress:
                            cache.auto_clear_after_response_sync()
                        return sent
                edited = await message.edit_text(text=text, **kwargs)
                rate_limit_manager.record_rpc_success()
                rate_limit_manager.commit_signature(chat_id, msg_id, sig)
                if not is_optional_progress:
                    cache.auto_clear_after_response_sync()
                return edited or message
            except FloodWait as error:
                wait_for = _flood_wait_seconds(error)
                _PROGRESS_EDIT_BLOCK_UNTIL = max(_PROGRESS_EDIT_BLOCK_UNTIL, time.time() + min(wait_for, 20) + 2.0)
                if is_optional_progress:
                    await rate_limit_manager.notify_floodwait("safe_edit_text", wait_for, chat_id=chat_id)
                    record_floodwait_event("safe_edit_progress_skip", wait_for)
                    return message
                can_retry = await pro_floodwait_sleep(
                    wait_for,
                    "safe_edit_text",
                    chat_id=chat_id,
                    attempt=fw_attempt,
                    endpoint="safe_edit_text",
                )
                fw_attempt += 1
                if not can_retry:
                    return message
            except MessageNotModified:
                rate_limit_manager.record_rpc_success()
                rate_limit_manager.commit_signature(chat_id, msg_id, sig)
                return message
            except asyncio.CancelledError:
                raise
            except TypeError as type_err:
                if "link_preview_options" in kwargs:
                    kwargs.pop("link_preview_options", None)
                    continue
                return message
            except Exception as error:
                err_up = str(error).upper()
                if ("CUSTOM_EMOJI" in err_up or "DOCUMENT_INVALID" in err_up or "EMOJI" in err_up) and isinstance(text, str) and "<emoji" in text.lower():
                    text = strip_animated_text_emojis(text)
                    continue
                if ("PARSE" in err_up or "CAN'T PARSE ENTITIES" in err_up or "UNSUPPORTED START TAG" in err_up) and "parse_mode" in kwargs:
                    text = strip_animated_text_emojis(text)
                    kwargs.pop("parse_mode", None)
                    continue
                return message
        return message

async def safe_reply_text(target: Any, text: Any = "", **kwargs: Any) -> Any:
    """Reliable reply creation with centralized rate-limit pacing, FloodWait retry, and auto post-response cache clear."""
    global _TELEGRAM_WRITE_BLOCK_UNTIL
    if target is None:
        return None
    if isinstance(target, str) and not isinstance(text, str) and hasattr(text, "chat"):
        target, text = text, target
    if isinstance(target, (str, bytes, int, float, bool)):
        return None
    if not isinstance(text, str):
        text = get_msg_text(text)
    kwargs = _normalize_preview_kwargs(kwargs)
    if "parse_mode" not in kwargs and isinstance(text, str) and re.search(r"<(?:b|i|u|s|code|pre|blockquote|a\s)", text):
        from pyrogram import enums as _pm_enums
        kwargs["parse_mode"] = _pm_enums.ParseMode.HTML
    if "reply_markup" in kwargs and kwargs["reply_markup"] is not None:
        kwargs["reply_markup"] = _normalize_reply_markup(kwargs["reply_markup"])
    chat_id, _ = _extract_msg_identity(target)
    if rate_limit_manager.is_circuit_open(chat_id=chat_id, endpoint="safe_reply_text"):
        return None
    fw_attempt = 0
    aborted_by_flood = False
    for attempt in range(4):
        if rate_limit_manager.is_circuit_open(chat_id=chat_id, endpoint="safe_reply_text"):
            return None
        try:
            sent = await target.reply_text(text, **kwargs)
            rate_limit_manager.record_rpc_success()
            if sent:
                s_chat, s_id = _extract_msg_identity(sent)
                rate_limit_manager.commit_signature(s_chat, s_id, _compute_edit_signature(text, kwargs.get("reply_markup")))
            cache.auto_clear_after_response_sync()
            return sent
        except FloodWait as error:
            wait_for = _flood_wait_seconds(error)
            can_retry = await pro_floodwait_sleep(
                wait_for,
                "safe_reply_text",
                chat_id=chat_id,
                attempt=fw_attempt,
                endpoint="safe_reply_text",
            )
            fw_attempt += 1
            if can_retry:
                continue
            aborted_by_flood = True
            break
        except asyncio.CancelledError:
            raise
        except TypeError as type_err:
            if "quote" in kwargs:
                kwargs.pop("quote", None)
                continue
            if "link_preview_options" in kwargs:
                kwargs.pop("link_preview_options", None)
                continue
            break
        except Exception as error:
            err_up = str(error).upper()
            if ("CUSTOM_EMOJI" in err_up or "DOCUMENT_INVALID" in err_up or "EMOJI" in err_up) and isinstance(text, str) and "<emoji" in text.lower():
                text = strip_animated_text_emojis(text)
                continue
            if "PARSE" in err_up or "CAN'T PARSE ENTITIES" in err_up or "UNSUPPORTED START TAG" in err_up:
                if "parse_mode" in kwargs:
                    text = strip_animated_text_emojis(text)
                    kwargs.pop("parse_mode", None)
                    continue
            if "BUTTON_URL_INVALID" in err_up and "reply_markup" in kwargs:
                kwargs.pop("reply_markup", None)
                continue
            break
    if aborted_by_flood or rate_limit_manager.is_circuit_open(chat_id=chat_id, endpoint="safe_reply_text"):
        return None
    client = getattr(target, "_client", None)
    chat = getattr(target, "chat", None)
    if client and chat:
        try:
            send_kw = {k: v for k, v in kwargs.items() if k not in ("quote", "reply_to_message_id", "reply_parameters")}
            sent = await safe_send_message(client, chat_id=chat.id, text=text, **send_kw)
            if sent is not None:
                return sent
            if rate_limit_manager.is_circuit_open(chat_id=chat.id, endpoint="safe_send_message"):
                return None
            plain_txt = re.sub(r"<[^>]+>", "", str(text or "")).strip() or "Done."
            return await client.send_message(chat_id=chat.id, text=plain_txt[:4096])
        except Exception:
            pass
    return None

async def smart_sleep(base_delay: float = 0.05, chat_id: int = 0) -> None:
    """Adaptive async sleep scaled by live FloodWait pressure to prevent Telegram rate limits."""
    factor = rate_limit_manager._adaptive_backoff_factor if getattr(Config, "ADAPTIVE_SLEEP_ENABLED", True) else 1.0
    rem = rate_limit_manager.active_cooldown_seconds(chat_id)
    return None

async def safe_answer_callback(query: Any, text: str = "", show_alert: bool = True, **kwargs: Any) -> bool:
    """Safely answer Telegram callback queries without crashing on expired query IDs or FloodWaits."""
    if query is None:
        return False
    if rate_limit_manager.is_circuit_open(endpoint="safe_answer_callback"):
        return False
    for attempt in range(2):
        try:
            await query.answer(text=str(text or "")[:200], show_alert=bool(show_alert), **kwargs)
            rate_limit_manager.record_rpc_success()
            return True
        except FloodWait as fw:
            wait_s = _flood_wait_seconds(fw)
            if attempt == 0 and await pro_floodwait_sleep(
                wait_s,
                "safe_answer_callback",
                attempt=attempt,
                endpoint="safe_answer_callback",
            ):
                continue
            return False
        except Exception:
            return False
    return False

async def safe_send_message(client: Any, **kwargs: Any) -> Any:
    """Reliable message send with centralized rate-limit pacing, FloodWait retry, and auto post-response cache clear."""
    global _TELEGRAM_WRITE_BLOCK_UNTIL
    if "text" in kwargs and not isinstance(kwargs["text"], str):
        kwargs["text"] = get_msg_text(kwargs["text"])
    kwargs = _normalize_preview_kwargs(kwargs)
    _msg_txt = kwargs.get("text", "")
    if "parse_mode" not in kwargs and isinstance(_msg_txt, str) and re.search(r"<(?:b|i|u|s|code|pre|blockquote|a\s)", _msg_txt):
        from pyrogram import enums as _pm_enums
        kwargs["parse_mode"] = _pm_enums.ParseMode.HTML
    if "reply_markup" in kwargs and kwargs["reply_markup"] is not None:
        kwargs["reply_markup"] = _normalize_reply_markup(kwargs["reply_markup"])
    chat_id = int(kwargs.get("chat_id", 0) or 0)
    if rate_limit_manager.is_circuit_open(chat_id=chat_id, endpoint="safe_send_message"):
        return None
    fw_attempt = 0
    for attempt in range(4):
        if rate_limit_manager.is_circuit_open(chat_id=chat_id, endpoint="safe_send_message"):
            return None
        try:
            sent = await client.send_message(**kwargs)
            rate_limit_manager.record_rpc_success()
            cache.auto_clear_after_response_sync()
            return sent
        except FloodWait as error:
            wait_for = _flood_wait_seconds(error)
            can_retry = await pro_floodwait_sleep(
                wait_for,
                "safe_send_message",
                chat_id=chat_id,
                attempt=fw_attempt,
                endpoint="safe_send_message",
            )
            fw_attempt += 1
            if can_retry:
                continue
            return None
        except asyncio.CancelledError:
            raise
        except TypeError as type_err:
            if "link_preview_options" in kwargs:
                kwargs.pop("link_preview_options", None)
                continue
            return None
        except Exception as error:
            err_up = str(error).upper()
            if ("CUSTOM_EMOJI" in err_up or "DOCUMENT_INVALID" in err_up or "EMOJI" in err_up) and isinstance(kwargs.get("text"), str) and "<emoji" in kwargs["text"].lower():
                kwargs["text"] = strip_animated_text_emojis(kwargs["text"])
                continue
            if ("PARSE" in err_up or "CAN'T PARSE ENTITIES" in err_up or "UNSUPPORTED START TAG" in err_up) and "parse_mode" in kwargs:
                if isinstance(kwargs.get("text"), str):
                    kwargs["text"] = strip_animated_text_emojis(kwargs["text"])
                kwargs.pop("parse_mode", None)
                continue
            if "BUTTON_URL_INVALID" in err_up and "reply_markup" in kwargs:
                kwargs.pop("reply_markup", None)
                continue
            return None
    return None

async def safe_forward_message(message: Any, chat_id: Any) -> Any:
    """Forward for indexing with bounded FloodWait retry and safe fallback."""
    global _TELEGRAM_WRITE_BLOCK_UNTIL
    target_cid = int(chat_id) if str(chat_id).lstrip("-").isdigit() else 0
    if rate_limit_manager.is_circuit_open(chat_id=target_cid, endpoint="safe_forward_message"):
        return message
    fw_attempt = 0
    for attempt in range(2):
        try:
            await rate_limit_manager.wait_for_write_slot(rpc_name="ForwardMessages", chat_id=target_cid)
            fwd = await message.forward(chat_id)
            rate_limit_manager.record_rpc_success()
            return fwd
        except FloodWait as error:
            wait_for = _flood_wait_seconds(error)
            await _set_write_cooldown(time.time() + min(wait_for, 20))
            can_retry = await pro_floodwait_sleep(
                wait_for,
                "safe_forward_message",
                chat_id=target_cid,
                attempt=fw_attempt,
                endpoint="safe_forward_message",
            )
            fw_attempt += 1
            if can_retry:
                continue
            return message
        except asyncio.CancelledError:
            raise
        except Exception:
            return message
    return message

async def safe_delete_messages(client: Any, chat_id: Any, message_ids: Any) -> bool:
    """Delete message batches with bounded FloodWait retry."""
    global _TELEGRAM_WRITE_BLOCK_UNTIL
    target_cid = int(chat_id) if str(chat_id).lstrip("-").isdigit() else 0
    if rate_limit_manager.is_circuit_open(chat_id=target_cid, endpoint="safe_delete_messages"):
        return False
    fw_attempt = 0
    for attempt in range(2):
        try:
            await rate_limit_manager.wait_for_write_slot(rpc_name="DeleteMessages", chat_id=target_cid)
            await client.delete_messages(chat_id=chat_id, message_ids=message_ids)
            rate_limit_manager.record_rpc_success()
            return True
        except FloodWait as error:
            wait_for = _flood_wait_seconds(error)
            await _set_write_cooldown(time.time() + min(wait_for, 20))
            can_retry = await pro_floodwait_sleep(
                wait_for,
                "safe_delete_messages",
                chat_id=target_cid,
                attempt=fw_attempt,
                endpoint="safe_delete_messages",
            )
            fw_attempt += 1
            if can_retry:
                continue
            return False
        except asyncio.CancelledError:
            raise
        except Exception:
            return False
    return False

DEVIL_MODE_ACTIVE: bool = False

def is_devil_mode_active() -> bool:
    return DEVIL_MODE_ACTIVE

def set_devil_mode(state: bool) -> bool:
    global DEVIL_MODE_ACTIVE
    DEVIL_MODE_ACTIVE = bool(state)
    return DEVIL_MODE_ACTIVE

async def is_admin(*args, **kwargs) -> bool:
    user_id = kwargs.get("user_id")
    if user_id is None and args:
        for arg in args:
            if isinstance(arg, int) and not isinstance(arg, bool):
                user_id = arg
                break
            if isinstance(arg, str) and arg.strip().lstrip("-").isdigit():
                user_id = int(arg.strip())
                break
        if user_id is None:
            user_id = args[-1]
    if not user_id:
        return False
    try:
        uid = int(user_id)
        return uid in Config.ADMINS or str(uid) in Config.ADMINS
    except (ValueError, TypeError):
        return False

async def check_admin(client: Any, message: Any) -> bool:
    user_id = message.from_user.id if message.from_user else 0
    if not await is_admin(client, user_id):
        await safe_reply_text(
            message,
            f" <b>{to_smallcaps('access denied!')}</b>\n\n"
            f" {to_smallcaps('this command is restricted to bot admins only.')}"
            f"{format_watermark()}"
        )
        return False
    return True

@functools.lru_cache(maxsize=4096)
def format_speed_mbps(bytes_per_sec: Optional[float]) -> str:
    try:
        val = max(0.0, float(bytes_per_sec or 0.0)) / 1048576.0
    except (TypeError, ValueError):
        val = 0.0
    return f"{val:.2f} MB/s"

def humanbytes(size: Optional[int]) -> str:
    if not size or size <= 0:
        return "0 B"
    num_size = float(size)
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if num_size < 1024.0:
            break
        num_size /= 1024.0
    return f"{num_size:.2f} {unit}"

def time_formatter(milliseconds: int = 0, seconds: Optional[int] = None) -> str:
    if seconds is not None:
        total_seconds = int(seconds)
    elif milliseconds:
        total_seconds = int(milliseconds / 1000)
    else:
        total_seconds = 0

    if total_seconds < 0:
        total_seconds = 0

    minutes, secs = divmod(total_seconds, 60)
    hours, minutes = divmod(minutes, 60)
    days, hours = divmod(hours, 24)
    res = ""
    if days > 0:
        res += f"{days}d "
    if hours > 0:
        res += f"{hours}h "
    if minutes > 0:
        res += f"{minutes}m "
    res += f"{secs}s"
    return res.strip() or "0s"

def is_valid_url(url: str) -> bool:
    try:
        result = urlparse(url)
        return all([result.scheme in ["http", "https"], result.netloc])
    except Exception:
        return False

_EMOJI_STRIP_RE = re.compile(
    "["
    "\U0001F1E0-\U0001F1FF"
    "\U0001F300-\U0001F5FF"
    "\U0001F600-\U0001F64F"
    "\U0001F680-\U0001F6FF"
    "\U0001F700-\U0001F77F"
    "\U0001F780-\U0001F7FF"
    "\U0001F800-\U0001F8FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FA6F"
    "\U0001FA70-\U0001FAFF"
    "\U00002600-\U000027BF"
    "\U00002300-\U000023FF"
    "\U00002B00-\U00002BFF"
    "\U0000FE00-\U0000FE0F"
    "\U0000200B-\U0000200F"
    "\U00002028-\U0000202F"
    "\U00002060-\U0000206F"
    "\U0000FEFF"
    "]+",
    flags=re.UNICODE,
)

def sanitize_filename(name: str, max_bytes: int = 180) -> str:
    if not name:
        return "file.mp4"
    raw_str = str(name)
    short_hash = hashlib.blake2s(raw_str.encode("utf-8", errors="ignore"), digest_size=4).hexdigest()
    first_line = next((ln.strip() for ln in raw_str.splitlines() if ln.strip()), raw_str.strip())
    cleaned = re.sub(r"https?://\S+|t\.me/\S+", " ", first_line, flags=re.IGNORECASE)
    cleaned = re.sub(r"(?:^|\s)[@#][\w\d_]+", " ", cleaned)
    cleaned = _EMOJI_STRIP_RE.sub("", cleaned)
    cleaned = re.sub(r"[\r\n\t]+", " ", cleaned)
    cleaned = re.sub(r'[\\/*?:"<>|\x00-\x1f\x7f]', " ", cleaned)
    cleaned = re.sub(r"\s{2,}", " ", cleaned).strip()
    if not cleaned:
        return f"file_{short_hash}.mp4"
    if cleaned.startswith(".") and re.fullmatch(r"\.[A-Za-z0-9]{1,10}", cleaned):
        base, ext = f"file_{short_hash}", cleaned
    else:
        base, ext = os.path.splitext(cleaned)
    ext_low = ext.lower()
    valid_ext = bool(ext) and (
        ext_low in (".7z", ".3gp", ".3g2")
        or bool(re.fullmatch(r"\.[A-Za-z][A-Za-z0-9]{0,9}", ext))
    )
    if valid_ext:
        if ext_low in (".gz", ".bz2", ".xz", ".zst") and base.lower().endswith(".tar"):
            ext = base[-4:] + ext
            base = base[:-4]
    else:
        base = cleaned
        ext = ""
    base = re.sub(r"[._\-–—]+", " ", base)
    base = re.sub(r"\s{2,}", " ", base).strip()
    if not base:
        base = f"file_{short_hash}"
    cap_bytes = max(32, min(195, int(max_bytes or 180)))
    ext_b = ext.encode("utf-8")[:24].decode("utf-8", errors="ignore")
    cleaned = f"{base}{ext_b}".strip()
    if len(cleaned.encode("utf-8")) > cap_bytes:
        hash_tag = f"_{short_hash}"
        budget = max(8, cap_bytes - len(ext_b.encode("utf-8")) - len(hash_tag.encode("utf-8")))
        kept = []
        used = 0
        for ch in base:
            cb = len(ch.encode("utf-8"))
            if used + cb > budget:
                break
            kept.append(ch)
            used += cb
        stem_cut = "".join(kept).rstrip(". _-") or "file"
        cleaned = f"{stem_cut}{hash_tag}{ext_b}".strip(". ")
    return cleaned or f"file_{short_hash}.mp4"

def safe_temp_filepath(directory: str, filename: str, prefix: str = "", suffix: str = "", max_bytes: int = 190) -> str:
    os.makedirs(directory, exist_ok=True)
    clean_base = sanitize_filename(filename or "file.bin", max_bytes=max(48, max_bytes - len(prefix.encode("utf-8")) - len(suffix.encode("utf-8")) - 12))
    full_name = f"{prefix}{clean_base}{suffix}"
    if len(full_name.encode("utf-8")) >= 200:
        h = hashlib.blake2s(full_name.encode("utf-8", errors="ignore"), digest_size=4).hexdigest()
        stem, ext = os.path.splitext(clean_base)
        ext_b = ext.encode("utf-8")[:20].decode("utf-8", errors="ignore")
        budget = max(12, 185 - len(prefix.encode("utf-8")) - len(suffix.encode("utf-8")) - len(ext_b.encode("utf-8")) - len(h) - 1)
        kept = []
        used = 0
        for ch in stem:
            cb = len(ch.encode("utf-8"))
            if used + cb > budget:
                break
            kept.append(ch)
            used += cb
        full_name = f"{prefix}{(''.join(kept).rstrip('. _-') or 'file')}_{h}{ext_b}{suffix}"
    return os.path.join(directory, full_name)

_MULTIPART_EXTS = (".tar.gz", ".tar.bz2", ".tar.xz", ".tar.zst", ".tar.lz4")

def clean_display_filename(name: str, preserve_ext: bool = False) -> str:
    if not name:
        return "file.mp4" if preserve_ext else "file"
    raw_base = os.path.basename(str(name).strip())
    if raw_base.startswith(".") and raw_base.count(".") == 1 and re.fullmatch(r"\.[A-Za-z0-9_\-]+", raw_base):
        return raw_base
    sanitized = sanitize_filename(name)
    lower_s = sanitized.lower()
    ext = ""
    stem = sanitized
    for mp_ext in _MULTIPART_EXTS:
        if lower_s.endswith(mp_ext) and len(sanitized) > len(mp_ext):
            ext = sanitized[-len(mp_ext):]
            stem = sanitized[:-len(mp_ext)]
            break
    if not ext:
        stem, ext = os.path.splitext(sanitized)
    cleaned_stem = re.sub(r"[._\-–—]+", " ", stem)
    cleaned_stem = re.sub(r"\s{2,}", " ", cleaned_stem).strip() or stem
    if preserve_ext and ext:
        return sanitize_filename(f"{cleaned_stem}{ext}")
    return cleaned_stem

def md_to_telegram_html(text: str) -> str:
    if not text or not isinstance(text, str):
        return ""
    protected: List[str] = []

    def _stash(match: re.Match) -> str:
        protected.append(match.group(0))
        return f"\x00HTML{len(protected) - 1}\x00"

    out = re.sub(r"<(?:/?(?:b|strong|i|em|u|ins|s|strike|del|code|pre|blockquote|tg-spoiler|a)\b[^>]*)>", _stash, text, flags=re.I)

    lines = out.splitlines()
    merged_lines: List[str] = []
    idx = 0
    while idx < len(lines):
        ln = lines[idx]
        if re.match(r"^\s*(?:\*\*>|>>)\s*", ln):
            q_buf = []
            while idx < len(lines) and re.match(r"^\s*(?:\*\*>|>>)\s*", lines[idx]):
                q_buf.append(re.sub(r"^\s*(?:\*\*>|>>)\s*", "", lines[idx]))
                idx += 1
            joined_q = "\n".join(q_buf)
            merged_lines.append(f"<blockquote expandable>{joined_q}</blockquote>")
            continue
        if re.match(r"^\s*>\s+", ln):
            q_buf = []
            while idx < len(lines) and re.match(r"^\s*>\s*", lines[idx]):
                q_buf.append(re.sub(r"^\s*>\s?", "", lines[idx]))
                idx += 1
            joined_q = "\n".join(q_buf)
            merged_lines.append(f"<blockquote>{joined_q}</blockquote>")
            continue
        merged_lines.append(ln)
        idx += 1
    out = "\n".join(merged_lines)

    out = re.sub(r"```(?:\w+)?\n([\s\S]+?)```", r"<pre>\1</pre>", out)
    out = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", out)
    out = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", out, flags=re.S)
    out = re.sub(r"__(.+?)__", r"<u>\1</u>", out, flags=re.S)
    out = re.sub(r"~~(.+?)~~", r"<s>\1</s>", out, flags=re.S)
    out = re.sub(r"(?<!\w)\*([^\n*]+?)\*(?!\w)", r"<i>\1</i>", out)

    for i_p, orig_tag in enumerate(protected):
        out = out.replace(f"\x00HTML{i_p}\x00", orig_tag)
    return out

def clean_temp_files(*files):
    for f in files:
        if isinstance(f, (list, tuple, set)):
            for sub_f in f:
                clean_temp_files(sub_f)
            continue
        if f and isinstance(f, (str, bytes, os.PathLike)):
            try:
                if os.path.exists(f):
                    if os.path.isdir(f):
                        shutil.rmtree(f, ignore_errors=True)
                    else:
                        os.remove(f)
            except Exception:
                pass

_PROGRESS_THROTTLE: Dict[Tuple[int, int, str], float] = {}
_PROGRESS_STEP: Dict[Tuple[int, int, str], int] = {}
_ACTIVE_PROGRESS_TASKS: Dict[Tuple[int, int], asyncio.Task] = {}
_PROGRESS_TRACKERS: Dict[Tuple[int, int, str], "ProgressTracker"] = {}

def render_progress_bar(percentage: float, width: int = 10) -> str:
    pct = min(100.0, max(0.0, float(percentage or 0.0)))
    if pct >= 100.0:
        filled = width
    elif pct <= 0.0:
        filled = 0
    else:
        filled = min(width - 1, max(0, int(round((pct / 100.0) * width))))
    return ("▰" * filled) + ("▱" * (width - filled))

class ProgressTracker:
    def __init__(self, total: float = 0.0, initial_processed: float = 0.0, window: int = 8):
        self.start_mono: float = time.monotonic()
        self.last_sample_mono: float = self.start_mono
        self.total: float = max(0.0, float(total or 0.0))
        self.initial_processed: float = max(0.0, float(initial_processed or 0.0))
        self.processed: float = self.initial_processed
        self.last_sample_work: float = self.initial_processed
        self.samples: deque = deque(maxlen=max(2, int(window)))
        self.last_speed: float = 0.0
        self.last_eta: float = 0.0
        self.last_fps: float = 0.0
        self.last_encoded_bytes: int = 0
        self.last_edit_mono: float = 0.0

    def update(
        self,
        processed: Optional[float] = None,
        total: Optional[float] = None,
        reported_speed: Optional[float] = None,
        fps: Optional[float] = None,
        encoded_bytes: Optional[int] = None,
    ) -> Dict[str, Any]:
        now = time.monotonic()
        if total is not None and float(total) > 0:
            self.total = float(total)
        if processed is not None and float(processed) >= 0:
            new_proc = max(self.initial_processed, float(processed))
            self.processed = max(self.processed, new_proc)
            sample_work = self.processed - self.last_sample_work
            delta_t = now - self.last_sample_mono
            if sample_work > 0 and delta_t >= 0.05:
                self.samples.append((sample_work, delta_t))
                self.last_sample_mono = now
                self.last_sample_work = self.processed
        if fps is not None and float(fps) > 0:
            self.last_fps = float(fps)
        if encoded_bytes is not None and int(encoded_bytes) > 0:
            self.last_encoded_bytes = int(encoded_bytes)

        elapsed = max(0.001, now - self.start_mono)
        cumulative_work = max(0.0, self.processed - self.initial_processed)
        avg_speed = cumulative_work / elapsed

        if len(self.samples) >= 2:
            win_work = sum(w for w, _ in self.samples)
            win_time = sum(t for _, t in self.samples)
            rolling_speed = (win_work / win_time) if win_time > 0.01 else avg_speed
        elif len(self.samples) == 1:
            w0, t0 = self.samples[0]
            rolling_speed = (w0 / t0) if t0 > 0.01 else avg_speed
        else:
            rolling_speed = avg_speed

        if reported_speed is not None and float(reported_speed) > 0:
            if rolling_speed > 0:
                speed = (0.65 * float(reported_speed)) + (0.35 * rolling_speed)
            else:
                speed = float(reported_speed)
        elif rolling_speed > 0:
            speed = (0.70 * rolling_speed) + (0.30 * avg_speed) if avg_speed > 0 else rolling_speed
        elif avg_speed > 0:
            speed = avg_speed
        else:
            speed = self.last_speed

        if speed > 0:
            self.last_speed = speed

        if self.total > 0:
            pct = min(100.0, max(0.0, (self.processed / self.total) * 100.0))
            remaining = max(0.0, self.total - self.processed)
            if remaining <= 0:
                eta = 0.0
            elif self.last_speed > 0:
                eta = max(0.0, remaining / max(1e-6, self.last_speed))
            else:
                eta = self.last_eta
            self.last_eta = eta
        else:
            pct = 0.0
            eta = self.last_eta

        return {
            "processed": self.processed,
            "total": self.total,
            "elapsed": elapsed,
            "speed": self.last_speed,
            "eta": self.last_eta,
            "percentage": pct,
            "bar": render_progress_bar(pct, width=10),
            "fps": self.last_fps,
            "encoded_bytes": self.last_encoded_bytes,
            "now_mono": now,
        }

    def dynamic_interval(self, active_jobs: int = 1, is_ffmpeg: bool = False) -> float:
        jobs = max(1, int(active_jobs or 1))
        floor_gap = max(3.0, float(getattr(Config, "PROGRESS_EDIT_MIN_INTERVAL_SEC", 4.0) or 4.0))
        if is_ffmpeg:
            base = 3.5 if self.last_speed >= 1.0 else 4.5
        else:
            base = 3.0 if self.last_speed >= 4 * 1024 * 1024 else 4.0
        return min(8.0, max(3.0, max(floor_gap, base) + (jobs - 1) * 0.5))

async def progress_for_pyrogram(
    current: int,
    total: int,
    ud_type: str,
    message: Any,
    start_time: Any = None
):
    if message is None:
        return
    chat_id, msg_id = _extract_msg_identity(message)
    if rate_limit_manager.is_in_cooldown(chat_id):
        return

    if len(_PROGRESS_TRACKERS) > 2000:
        _PROGRESS_TRACKERS.clear()
        _PROGRESS_THROTTLE.clear()
        _PROGRESS_STEP.clear()

    msg_pair = (chat_id, msg_id)
    msg_key = (chat_id, msg_id, str(ud_type))
    is_done = total > 0 and current >= total
    prev_task = _ACTIVE_PROGRESS_TASKS.get(msg_pair)
    if prev_task is not None and not prev_task.done():
        if is_done:
            prev_task.cancel()
        else:
            return

    tracker = _PROGRESS_TRACKERS.get(msg_key)
    if tracker is None:
        tracker = ProgressTracker(total=float(total or 0), initial_processed=0.0, window=8)
        _PROGRESS_TRACKERS[msg_key] = tracker

    snap = tracker.update(processed=float(current), total=float(total or 0))
    now_mono = snap["now_mono"]
    percentage = 100.0 if is_done else snap["percentage"]
    active_jobs = max(1, task_manager.active_count)
    min_time_gap = tracker.dynamic_interval(active_jobs=active_jobs, is_ffmpeg=False)

    if not is_done:
        if tracker.last_edit_mono > 0 and (now_mono - tracker.last_edit_mono) < min_time_gap:
            return
    else:
        _PROGRESS_TRACKERS.pop(msg_key, None)
        _PROGRESS_THROTTLE.pop(msg_key, None)
        _PROGRESS_STEP.pop(msg_key, None)

    tracker.last_edit_mono = now_mono
    _PROGRESS_THROTTLE[msg_key] = now_mono

    speed = snap["speed"]
    elapsed_sec = int(snap["elapsed"])
    eta_sec = 0 if is_done else int(round(snap["eta"]))

    if total > 0:
        bar = render_progress_bar(percentage, width=10)
        progress = f"📊 <code>[{bar}] {percentage:.1f}%</code>\n"
        done_line = f"💾 <b>{to_smallcaps('done')}</b> : <code>{humanbytes(current)} / {humanbytes(total)}</code>\n"
        if is_done:
            eta_disp = "0s"
        elif eta_sec > 0:
            eta_disp = time_formatter(seconds=eta_sec)
        elif speed > 0 and current < total:
            eta_disp = "< 1s"
        else:
            eta_disp = "Calculating..."
        eta_line = f"⏳ <b>{to_smallcaps('eta')}</b> : <code>{eta_disp}</code>\n"
    else:
        progress = f"📊 <code>[▰▰▰▰▰▱▱▱▱▱] {to_smallcaps('streaming')}</code>\n"
        done_line = f"💾 <b>{to_smallcaps('transferred')}</b> : <code>{humanbytes(current)}</code>\n"
        eta_line = ""

    tmp = (
        f"⚡ <b>{to_smallcaps(ud_type)}</b>...\n\n"
        f"{progress}"
        f"🚀 <b>{to_smallcaps('speed')}</b> : <code>{format_speed_mbps(speed)}</code>\n"
        f"{done_line}"
        f"⏱ <b>{to_smallcaps('elapsed')}</b> : <code>{time_formatter(seconds=elapsed_sec)}</code>\n"
        f"{eta_line}".rstrip("\n")
        + f"{format_watermark()}"
    )

    async def _do_edit():
        try:
            await safe_edit_text(message, tmp)
        except Exception:
            pass
        finally:
            if _ACTIVE_PROGRESS_TASKS.get(msg_pair) is asyncio.current_task():
                _ACTIVE_PROGRESS_TASKS.pop(msg_pair, None)

    _ACTIVE_PROGRESS_TASKS[msg_pair] = asyncio.create_task(_do_edit())

class MediaTask:
    def __init__(
        self,
        task_id: str,
        user_id: int,
        task_type: str,
        work_dir: str,
        asyncio_task: Optional[asyncio.Task] = None,
        process: Optional[asyncio.subprocess.Process] = None,
        stage: str = "initialized",
        status: str = "running",
        params: Optional[Dict[str, Any]] = None,
    ):
        self.task_id = task_id
        self.user_id = user_id
        self.task_type = task_type
        self.work_dir = work_dir
        self.asyncio_task = asyncio_task
        self.process = process
        self.stage = stage
        self.status = status
        self.params = dict(params or {})
        self.created_at = time.time()
        self.updated_at = time.time()
        self.is_cancelled = False

class TaskManager:
    """
    Fault-tolerant, unlimited-concurrency TaskManager with persistent recovery telemetry.
    Tracks all active media jobs (<code>compress</code>, <code>rename</code>, <code>file_pro</code>, <code>stream</code>), subprocesses,
    recovery metrics, and execution reports.
    """
    def __init__(self):
        self._tasks: Dict[str, MediaTask] = {}
        self._background_tasks: set = set()
        self._lock = asyncio.Lock()
        self._recovery_metrics: Dict[str, Any] = {
            "total_detected": 0,
            "completed_tasks": 0,
            "recovered_tasks": 0,
            "failed_tasks": 0,
            "skipped_tasks": 0,
            "total_retries": 0,
            "in_progress_tasks": 0,
            "remaining_errors": [],
            "last_recovery_run_ts": 0.0,
            "status": "ready",
        }

    @property
    def active_count(self) -> int:
        return sum(1 for t in self._tasks.values() if not t.is_cancelled and t.status in ("queued", "running", "retrying"))

    def generate_task_id(self, user_id: int, prefix: str = "task") -> str:
        return f"{prefix}_{user_id}_{int(time.time())}_{uuid.uuid4().hex[:6]}"

    def create_workspace(self, user_id: int, task_id: str) -> str:
        work_dir = os.path.abspath(os.path.join(Config.DOWNLOAD_DIR, str(user_id), task_id))
        os.makedirs(work_dir, exist_ok=True)
        return work_dir

    async def register_task(
        self,
        task_id: str,
        user_id: int,
        task_type: str,
        work_dir: str,
        asyncio_task: Optional[asyncio.Task] = None,
        stage: str = "initialized",
        params: Optional[Dict[str, Any]] = None,
    ) -> MediaTask:
        async with self._lock:
            media_task = MediaTask(
                task_id=task_id,
                user_id=user_id,
                task_type=task_type,
                work_dir=work_dir,
                asyncio_task=asyncio_task,
                stage=stage,
                status="running",
                params=params,
            )
            self._tasks[task_id] = media_task
            self._recovery_metrics["in_progress_tasks"] = self.active_count
            return media_task

    def set_subprocess(self, task_id: str, process: asyncio.subprocess.Process) -> None:
        if task_id and task_id in self._tasks:
            self._tasks[task_id].process = process
            self._tasks[task_id].updated_at = time.time()

    def update_stage(self, task_id: str, stage: str, status: str = "running") -> None:
        if task_id and task_id in self._tasks:
            self._tasks[task_id].stage = stage
            self._tasks[task_id].status = status
            self._tasks[task_id].updated_at = time.time()

    def get_task(self, task_id: str) -> Optional[MediaTask]:
        return self._tasks.get(task_id)

    def get_user_tasks(self, user_id: int) -> list:
        return [task for task in self._tasks.values() if task.user_id == user_id]

    def is_user_busy(self, user_id: int) -> bool:
        return any(not task.is_cancelled for task in self._tasks.values() if task.user_id == user_id)

    async def cancel_user_tasks(self, user_id: int) -> int:
        user_tasks = self.get_user_tasks(user_id)
        count = 0
        for t in user_tasks:
            if await self.cancel_task(t.task_id):
                count += 1
        return count

    async def cancel_task(self, task_id: str) -> bool:
        async with self._lock:
            task = self._tasks.get(task_id)
            if not task:
                return False
            task.is_cancelled = True
            task.status = "cancelled"
            if task.process and task.process.returncode is None:
                try:
                    task.process.kill()
                except Exception:
                    pass
            if task.asyncio_task and not task.asyncio_task.done():
                task.asyncio_task.cancel()
            self._recovery_metrics["in_progress_tasks"] = self.active_count
        try:
            from plugins.core_db import task_repo
            await task_repo.update_task(task_id, {"status": "cancelled", "stage": "cancelled"})
        except Exception:
            pass
        return True

    async def cleanup_task(self, task_id: str, preserve_workspace: bool = False) -> None:
        async with self._lock:
            task = self._tasks.pop(task_id, None)
            self._recovery_metrics["in_progress_tasks"] = self.active_count
        if not preserve_workspace and task and task.work_dir and os.path.exists(task.work_dir):
            try:
                await asyncio.to_thread(shutil.rmtree, task.work_dir, True)
            except Exception:
                pass

    def record_metric(
        self,
        detected: int = 0,
        completed: int = 0,
        recovered: int = 0,
        failed: int = 0,
        skipped: int = 0,
        retries: int = 0,
        error: Optional[str] = None,
        status: Optional[str] = None,
    ) -> None:
        self._recovery_metrics["total_detected"] += int(detected)
        self._recovery_metrics["completed_tasks"] += int(completed)
        self._recovery_metrics["recovered_tasks"] += int(recovered)
        self._recovery_metrics["failed_tasks"] += int(failed)
        self._recovery_metrics["skipped_tasks"] += int(skipped)
        self._recovery_metrics["total_retries"] += int(retries)
        self._recovery_metrics["in_progress_tasks"] = self.active_count
        if error:
            errs = self._recovery_metrics["remaining_errors"]
            errs.append(str(error)[:300])
            if len(errs) > 25:
                del errs[:-25]
        if status:
            self._recovery_metrics["status"] = status

    def spawn_background_task(self, coro, name: str = "mmw-user-task") -> asyncio.Task:
        task = asyncio.create_task(coro, name=name)
        self._background_tasks.add(task)

        def _on_done(done_task: asyncio.Task) -> None:
            self._background_tasks.discard(done_task)
            if done_task.cancelled():
                return
            exc = done_task.exception()
            if exc is not None:
                tb_txt = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
                record_bug_event(f"task:{name}", exc, level="ERROR", tb_text=tb_txt)

        task.add_done_callback(_on_done)
        return task

    async def cancel_all_background_tasks(self) -> int:
        pending = [t for t in list(self._background_tasks) if not t.done()]
        for t in pending:
            t.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        self._background_tasks.clear()
        return len(pending)

    def get_recovery_report(self) -> Dict[str, Any]:
        self._recovery_metrics["in_progress_tasks"] = self.active_count
        self._recovery_metrics["background_tasks"] = len(self._background_tasks)
        return dict(self._recovery_metrics)

task_manager = TaskManager()

def spawn_mega_task(coro, name: str = "mmw-user-task") -> asyncio.Task:
    return task_manager.spawn_background_task(coro, name=name)

_max_cfg = int(getattr(Config, "MAX_CONCURRENT_TASKS", 0) or 0)
_ffmpeg_pool = int(getattr(Config, "FFMPEG_PARALLEL_JOBS", 4) or 4)
MEDIA_JOB_SEMAPHORE = asyncio.Semaphore(_max_cfg if _max_cfg > 0 else 1024)

def bounded_media_job(func):
    """
    Supports unlimited concurrent tasks per user when MAX_CONCURRENT_TASKS == 0,
    or bounded concurrency when explicitly configured, and clears transient cache on completion.
    """
    @functools.wraps(func)
    async def wrapped(*args, **kwargs):
        try:
            max_limit = int(getattr(Config, "MAX_CONCURRENT_TASKS", 0) or 0)
            if max_limit > 0:
                async with MEDIA_JOB_SEMAPHORE:
                    return await func(*args, **kwargs)
            return await func(*args, **kwargs)
        finally:
            cache.auto_clear_after_response_sync()
    return wrapped

_BTN_STYLE_CHECKED = False
_BTN_SUPPORTS_STYLE = False
_BTN_STYLE_ENUM = None

def _resolve_button_style(style_name):
    global _BTN_STYLE_CHECKED, _BTN_SUPPORTS_STYLE, _BTN_STYLE_ENUM
    if not _BTN_STYLE_CHECKED:
        _BTN_STYLE_CHECKED = True
        try:
            import inspect
            from pyrogram import enums as _p_enums
            from pyrogram.types import InlineKeyboardButton as _IKB
            sig = inspect.signature(_IKB.__init__)
            _BTN_SUPPORTS_STYLE = "style" in sig.parameters
            try:
                from pyrogram.enums import ButtonStyle as _DirectButtonStyle
                _BTN_STYLE_ENUM = _DirectButtonStyle
            except Exception:
                _BTN_STYLE_ENUM = getattr(_p_enums, "ButtonStyle", None)
        except Exception:
            _BTN_SUPPORTS_STYLE = False
            _BTN_STYLE_ENUM = None
    if not _BTN_SUPPORTS_STYLE or not style_name:
        return None
    key = str(style_name).strip().lower()
    alias = {"blue": "primary", "green": "success", "red": "danger", "grey": "default", "gray": "default"}.get(key, key)
    if _BTN_STYLE_ENUM is not None:
        return getattr(_BTN_STYLE_ENUM, alias.upper(), None)
    if alias in ("primary", "success", "danger"):
        return alias
    return None

def styled_button(text: str, callback_data=None, url=None, style=None, icon_custom_emoji_id=None, **kwargs):
    from pyrogram.types import InlineKeyboardButton as _IKB
    kw = dict(kwargs)
    if callback_data is not None:
        kw["callback_data"] = callback_data
    if url is not None:
        kw["url"] = url
    inferred_style, inferred_icon = _infer_button_style_and_icon(text, callback_data, url)
    eff_style = style if style is not None else inferred_style
    resolved = _resolve_button_style(eff_style)
    if resolved is not None:
        kw["style"] = resolved
    eff_icon = _coerce_icon_id(icon_custom_emoji_id)
    if eff_icon is None and getattr(Config, "BTN_ICON_AUTO_ENABLED", True):
        icon_map = getattr(Config, "BTN_ICON_MAP", None) or {}
        st_key = str(eff_style).strip().lower() if isinstance(eff_style, str) else getattr(eff_style, "name", "").lower()
        st_key = {"blue": "primary", "green": "success", "red": "danger"}.get(st_key, st_key)
        eff_icon = _coerce_icon_id(inferred_icon) or _coerce_icon_id(icon_map.get(st_key))
    if eff_icon is not None:
        kw["icon_custom_emoji_id"] = int(eff_icon)
    try:
        return _IKB(text, **kw)
    except TypeError:
        kw.pop("icon_custom_emoji_id", None)
        try:
            return _IKB(text, **kw)
        except TypeError:
            kw.pop("style", None)
            return _IKB(text, **kw)

_GLOBAL_BTN_HOOK_INSTALLED = False

def install_global_kurigram_button_styler() -> bool:
    """Wrap Kurigram 2.2.28 InlineKeyboardButton.__init__ so every button across all plugins
    automatically gets semantic ButtonStyle (PRIMARY/SUCCESS/DANGER) and int icon_custom_emoji_id."""
    global _GLOBAL_BTN_HOOK_INSTALLED
    if _GLOBAL_BTN_HOOK_INSTALLED:
        return True
    try:
        import inspect
        from pyrogram.types import InlineKeyboardButton as _IKB
        orig_init = _IKB.__init__
        if getattr(orig_init, "_mmw_styled_wrapped", False):
            _GLOBAL_BTN_HOOK_INSTALLED = True
            return True
        sig = inspect.signature(orig_init)
        supports_style = "style" in sig.parameters
        supports_icon = "icon_custom_emoji_id" in sig.parameters
        if not supports_style and not supports_icon:
            return False

        @functools.wraps(orig_init)
        def _mmw_styled_init(self, *args, **kwargs):
            if getattr(Config, "BTN_COLOR_AUTO_ENABLED", True):
                txt = args[0] if args else kwargs.get("text", "")
                cb = kwargs.get("callback_data")
                url = kwargs.get("url")
                inferred_style, inferred_icon = _infer_button_style_and_icon(txt, cb, url)
                if supports_style:
                    cur_st = kwargs.get("style")
                    if cur_st is None:
                        resolved = _resolve_button_style(inferred_style)
                        if resolved is not None:
                            kwargs["style"] = resolved
                    elif isinstance(cur_st, str):
                        resolved = _resolve_button_style(cur_st)
                        if resolved is not None:
                            kwargs["style"] = resolved
                if supports_icon and getattr(Config, "BTN_ICON_AUTO_ENABLED", True):
                    cur_ic = _coerce_icon_id(kwargs.get("icon_custom_emoji_id"))
                    if cur_ic is not None:
                        kwargs["icon_custom_emoji_id"] = cur_ic
                    elif kwargs.get("icon_custom_emoji_id") is None:
                        icon_map = getattr(Config, "BTN_ICON_MAP", None) or {}
                        st_obj = kwargs.get("style")
                        st_key = getattr(st_obj, "name", "").lower() if st_obj is not None else inferred_style
                        eff_ic = _coerce_icon_id(icon_map.get(st_key)) or _coerce_icon_id(inferred_icon)
                        if eff_ic is not None:
                            kwargs["icon_custom_emoji_id"] = eff_ic
            return orig_init(self, *args, **kwargs)

        _mmw_styled_init._mmw_styled_wrapped = True
        _IKB.__init__ = _mmw_styled_init
        try:
            from pyrogram.types import Message as _PyroMsg
            for _mname in (
                "reply",
                "reply_text",
                "reply_photo",
                "reply_video",
                "reply_document",
                "reply_audio",
                "reply_animation",
                "reply_sticker",
                "reply_voice",
                "reply_video_note",
                "reply_media_group",
            ):
                _orig_m = getattr(_PyroMsg, _mname, None)
                if _orig_m is None or getattr(_orig_m, "_mmw_quote_compat", False):
                    continue
                try:
                    _msig = inspect.signature(_orig_m)
                    if "quote" in _msig.parameters:
                        continue
                except Exception:
                    continue

                def _make_quote_safe(_fn):
                    @functools.wraps(_fn)
                    def _wrapped(self, *a, **kw):
                        kw.pop("quote", None)
                        return _fn(self, *a, **kw)
                    _wrapped._mmw_quote_compat = True
                    return _wrapped

                setattr(_PyroMsg, _mname, _make_quote_safe(_orig_m))
        except Exception:
            pass
        _GLOBAL_BTN_HOOK_INSTALLED = True
        try:
            logger.info(
                "✨ ᴋᴜʀɪɢʀᴀᴍ ʙᴜᴛᴛᴏɴ sᴛʏʟᴇʀ ᴀᴄᴛɪᴠᴇ: sᴛʏʟᴇ=%s ɪᴄᴏɴ=%s ᴋᴇʏs=%s",
                supports_style,
                supports_icon,
                list((getattr(Config, "BTN_ICON_MAP", None) or {}).keys()),
            )
        except Exception:
            pass
        return True
    except Exception:
        return False

install_global_kurigram_button_styler()
try:
    from plugins.custom_emoji_system import install_global_reply_keyboard_styler as _install_kb_styler
    _install_kb_styler()
except Exception:
    pass

_URL_STRIP_RE = re.compile(
    r"""(?:<a\s+[^>]*href=['"][^'"]+['"][^>]*>(.*?)</a>)"""
    r"|(?:\[([^\]]+)\]\((?:https?://|t\.me/|telegram\.me/|www\.)[^)]+\))"
    r"|(?:https?://\S+|www\.\S+|(?:t\.me|telegram\.me|telegram\.dog)/\S+)",
    re.IGNORECASE,
)

def remove_urls_from_text(text: str) -> str:
    if not text:
        return ""
    cleaned = _URL_STRIP_RE.sub(lambda m: (m.group(1) or m.group(2) or ""), str(text))
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()

def replace_usernames_in_text(text: str, old_username: str, new_username: str = "") -> str:
    if not text or not old_username:
        return str(text or "")
    target = str(old_username).strip().lstrip("@")
    if not target:
        return str(text)
    repl = str(new_username or "").strip()
    if repl and not repl.startswith("@"):
        repl = f"@{repl}"
    pattern = re.compile(rf"(?<![A-Za-z0-9_.])@{re.escape(target)}(?![A-Za-z0-9_])", re.IGNORECASE)
    return pattern.sub(repl, str(text))

_CUSTOM_BTN_RE = re.compile(
    r"\[([^\]]+)\]\[buttonurl:([^\]\s]+?)(?::(same))?(?:\|(primary|success|danger|blue|green|red|default))?\]",
    re.IGNORECASE,
)

def parse_custom_buttons(raw_text: str, default_style: str = "primary"):
    from pyrogram.types import InlineKeyboardMarkup as _IKM
    if not raw_text:
        return None
    rows = []
    for match in _CUSTOM_BTN_RE.finditer(str(raw_text)):
        label = match.group(1).strip()
        url = match.group(2).strip()
        same_row = bool(match.group(3))
        st = match.group(4) or default_style
        if not url.startswith(("http://", "https://", "tg://")):
            continue
        btn = styled_button(label, url=url, style=st)
        if same_row and rows:
            rows[-1].append(btn)
        else:
            rows.append([btn])
    return _IKM(rows) if rows else None

async def fast_cached_get_chat(client, chat_id, ttl: float = 120.0):
    key = f"fast_chat_{chat_id}"
    cached = await cache.get(key)
    if cached is not None:
        return cached
    chat_obj = await client.get_chat(chat_id)
    if chat_obj is not None:
        await cache.set(key, chat_obj, ttl=ttl)
    return chat_obj

async def fast_cached_get_chat_member(client, chat_id, user_id, ttl: float = 60.0):
    key = f"fast_member_{chat_id}_{user_id}"
    cached = await cache.get(key)
    if cached is not None:
        return cached
    member = await client.get_chat_member(chat_id, user_id)
    if member is not None:
        await cache.set(key, member, ttl=ttl)
    return member

async def fast_cached_get_me(client, ttl: float = 600.0):
    key = f"fast_me_{id(client)}"
    cached = await cache.get(key)
    if cached is not None:
        return cached
    me = await client.get_me()
    if me is not None:
        await cache.set(key, me, ttl=ttl)
    return me

def fast_lru_cache(maxsize: int = 2048):
    return functools.lru_cache(maxsize=maxsize)


_HTML_PROTECT_RE = re.compile(
    r"(<(?:code|pre|emoji|tg-emoji)\b[^>]*>.*?</(?:code|pre|emoji|tg-emoji)>|<[^>]+>)",
    re.IGNORECASE | re.DOTALL,
)
_HTML_TAG_DETECT_RE = re.compile(
    r"<(?:b|strong|i|em|u|ins|s|strike|del|code|pre|a|blockquote|tg-spoiler|emoji|tg-emoji)(?:\s[^>]*)?>",
    re.IGNORECASE,
)
_STRIP_EMOJI_TAG_RE = re.compile(
    r"<(?:emoji|tg-emoji)\b[^>]*>(.*?)</(?:emoji|tg-emoji)>",
    re.IGNORECASE | re.DOTALL,
)
_TEXT_EMOJI_COMPILED_RE = None
_TEXT_EMOJI_MAP_SIG = None

def _get_text_emoji_regex():
    global _TEXT_EMOJI_COMPILED_RE, _TEXT_EMOJI_MAP_SIG
    emap = getattr(Config, "TEXT_EMOJI_MAP", None) or {}
    if not emap:
        return None, {}
    sig = tuple(sorted(emap.items()))
    if _TEXT_EMOJI_COMPILED_RE is None or _TEXT_EMOJI_MAP_SIG != sig:
        keys = sorted(emap.keys(), key=len, reverse=True)
        pattern = "|".join(re.escape(k) + r"\ufe0f?" for k in keys)
        _TEXT_EMOJI_COMPILED_RE = re.compile(pattern)
        _TEXT_EMOJI_MAP_SIG = sig
    return _TEXT_EMOJI_COMPILED_RE, emap

def strip_animated_text_emojis(text: Any) -> Any:
    if not isinstance(text, str) or "<emoji" not in text.lower() and "<tg-emoji" not in text.lower():
        return text
    return _STRIP_EMOJI_TAG_RE.sub(lambda m: m.group(1), text)

def apply_animated_text_emojis(text: Any, parse_mode: Any = None, max_len: int = 4096):
    if not isinstance(text, str) or not text or not getattr(Config, "TEXT_EMOJI_AUTO_ENABLED", True):
        return text, False
    if parse_mode is not None:
        pm_name = str(getattr(parse_mode, "name", parse_mode) or "").strip().upper()
        if "MARKDOWN" in pm_name or "DISABLED" in pm_name:
            return text, False
    rx, emap = _get_text_emoji_regex()
    if rx is None or not rx.search(text):
        return text, False

    has_html = bool(_HTML_TAG_DETECT_RE.search(text))
    if not has_html and ("<" in text or ">" in text):
        import html as _html
        work_text = _html.escape(text)
    else:
        work_text = text

    changed = False

    def _repl(match):
        nonlocal changed
        raw = match.group(0)
        eid = emap.get(raw) or emap.get(raw.rstrip("\ufe0f"))
        if not eid:
            return raw
        changed = True
        return f'<emoji id="{eid}">{raw}</emoji>'

    parts = _HTML_PROTECT_RE.split(work_text)
    for idx in range(0, len(parts), 2):
        seg = parts[idx]
        if seg and rx.search(seg):
            parts[idx] = rx.sub(_repl, seg)

    if not changed:
        return text, False
    out = "".join(parts)
    if len(out) > max_len:
        return text, False
    return out, True

def get_forward_origin_info(message: Any):
    """Kurigram 2.2.28 forward_origin extractor without deprecated forward_from_chat/forward_from_message_id warnings."""
    if message is None:
        return None, None, False
    origin = getattr(message, "forward_origin", None)
    if origin is not None:
        chat = getattr(origin, "chat", None) or getattr(origin, "sender_chat", None)
        msg_id = getattr(origin, "message_id", None)
        return chat, msg_id, True
    if hasattr(message, "forward_origin"):
        return None, None, False
    chat = getattr(message, "forward_from_chat", None)
    msg_id = getattr(message, "forward_from_message_id", None)
    is_fwd = bool(chat or getattr(message, "forward_date", None) or getattr(message, "forward_from", None))
    return chat, msg_id, is_fwd


def is_torrent_message(message: Any) -> bool:
    if not message:
        return False
    doc = getattr(message, "document", None)
    if not doc:
        return False
    fname = str(getattr(doc, "file_name", "") or "").strip().lower()
    mime = str(getattr(doc, "mime_type", "") or "").strip().lower()
    return fname.endswith(".torrent") or mime == "application/x-bittorrent"

_HTTP_CIRCUIT_UNTIL: Dict[str, float] = {}

def http_circuit_remaining(endpoint: str) -> float:
    host = urlparse(str(endpoint or "")).netloc or str(endpoint or "http")
    now = time.monotonic()
    exp = _HTTP_CIRCUIT_UNTIL.get(host, 0.0)
    if exp > now:
        return exp - now
    if exp > 0.0:
        _HTTP_CIRCUIT_UNTIL.pop(host, None)
    return 0.0

def record_http_rate_limit(endpoint: str, wait_s: float = 30.0) -> float:
    host = urlparse(str(endpoint or "")).netloc or str(endpoint or "http")
    eff = max(5.0, min(300.0, float(wait_s or 30.0)))
    _HTTP_CIRCUIT_UNTIL[host] = max(_HTTP_CIRCUIT_UNTIL.get(host, 0.0), time.monotonic() + eff)
    if len(_HTTP_CIRCUIT_UNTIL) > 512:
        now = time.monotonic()
        for k in [k for k, v in _HTTP_CIRCUIT_UNTIL.items() if v <= now]:
            _HTTP_CIRCUIT_UNTIL.pop(k, None)
    log_action("http_429_circuit", status="floodwait", detail=f"host={host} wait={int(eff)}s")
    return eff
