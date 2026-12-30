
import asyncio
import inspect
import logging
import os
import re
import time
from collections import OrderedDict
from typing import Any, Dict, List, Optional, Tuple, Union

from pyrogram import enums
from pyrogram.errors import (
    FloodWait,
    InputUserDeactivated,
    MessageNotModified,
    PeerIdInvalid,
    UserIsBlocked,
)
from pyrogram.types import InlineKeyboardMarkup, Message

from config import Config
from database.users_chats_db import db
from info import *
from plugins.core_utils import (
    ERROR_LOG_FILE_PATH,
    EXTENDED_ISSUE_LOGS,
    make_link_preview_options,
    cache,
    LOG_FILE_PATH,
    MEMORY_LOGS,
    pro_floodwait_sleep,
    _flood_wait_seconds,
    _compute_edit_signature,
    _extract_msg_identity,
    _normalize_reply_markup,
    get_msg_text,
    rate_limit_manager,
    redact_secrets,
    setup_logger,
    to_smallcaps,
    format_watermark,
    format_watermark_html,
    humanbytes,
    is_admin,
    task_manager,
    render_progress_bar,
)

def setup_logging() -> logging.Logger:
    return setup_logger("MMWCore")


logger = setup_logging()

to_small_caps = to_smallcaps
to_smallcap = to_smallcaps
stylish = to_smallcaps
sc = to_smallcaps


def make_progress_bar(percent: float, length: int = 10) -> str:
    try:
        percent = max(0.0, min(100.0, float(percent)))
    except (ValueError, TypeError):
        percent = 0.0

    return render_progress_bar(percent, width=length)


def build_safe_type(cls, **kwargs):
    try:
        sig = inspect.signature(cls.__init__)

        has_var_kw = any(
            p.kind == inspect.Parameter.VAR_KEYWORD
            for p in sig.parameters.values()
        )

        if has_var_kw:
            return cls(**kwargs)

        valid_kwargs = {
            k: v for k, v in kwargs.items()
            if k in sig.parameters
        }

        return cls(**valid_kwargs)

    except Exception:
        try:
            fallback_keys = (
                "can_send_messages",
                "can_send_polls",
                "can_add_web_page_previews",
                "can_change_info",
                "can_invite_users",
                "can_pin_messages",
                "can_manage_chat",
                "can_delete_messages",
                "can_restrict_members",
                "can_promote_members",
                "can_manage_video_chats",
                "can_post_messages",
                "can_edit_messages",
            )

            return cls(**{
                k: v for k, v in kwargs.items()
                if k in fallback_keys
            })

        except Exception:
            return cls()


def is_admin_sync(
    user_id: Optional[Union[int, str]]
) -> bool:
    if user_id is None:
        return False

    try:
        uid = int(user_id)

        return (
            uid in ADMINS
            or str(uid) in ADMINS
            or uid in Config.ADMINS
        )

    except (ValueError, TypeError, AttributeError):
        return str(user_id) in ADMINS


async def is_chat_or_global_admin(
    client,
    chat_id: int,
    user_id: Optional[int] = None,
    sender_chat_id: Optional[int] = None,
) -> bool:

    if sender_chat_id and int(sender_chat_id) == int(chat_id):
        return True

    if user_id and (
        is_admin_sync(user_id)
        or int(user_id) in (777000, 1087968824)
    ):
        return True

    if not user_id:
        return False

    try:
        mem = await client.get_chat_member(
            int(chat_id),
            int(user_id),
        )

        return mem.status in (
            enums.ChatMemberStatus.OWNER,
            enums.ChatMemberStatus.ADMINISTRATOR,
        )

    except Exception:
        return False


async def safe_edit_message(
    message: Message,
    text: str = "",
    reply_markup: Optional[InlineKeyboardMarkup] = None,
    parse_mode: Optional[enums.ParseMode] = enums.ParseMode.HTML,
    disable_web_page_preview: bool = True,
) -> bool:

    if not message:
        return False

    if isinstance(message, str) and not isinstance(text, str):
        if hasattr(text, "chat"):
            message, text = text, message

    if isinstance(message, (str, bytes, int, float, bool)):
        return False

    if not isinstance(text, str):
        text = get_msg_text(text)

    if reply_markup is not None:
        reply_markup = _normalize_reply_markup(reply_markup)

    chat_id, msg_id = _extract_msg_identity(message)

    sig = _compute_edit_signature(text, reply_markup)

    if rate_limit_manager.is_circuit_open(chat_id=chat_id, endpoint="safe_edit_message"):
        return False

    if rate_limit_manager.check_and_record_signature(
        chat_id, msg_id, sig
    ):
        return True

    rate_limit_manager._ensure_loop()

    msg_key = (chat_id, msg_id)
    msg_lock = rate_limit_manager._msg_locks[msg_key]

    if msg_lock.locked():
        rate_limit_manager._msg_pending_edit[msg_key] = {
            "text": text,
            "reply_markup": reply_markup,
            "parse_mode": parse_mode,
            "sig": sig,
        }

    async with msg_lock:
        pending = rate_limit_manager._msg_pending_edit.pop(msg_key, None)
        if pending is not None:
            text = pending["text"]
            reply_markup = pending["reply_markup"]
            parse_mode = pending["parse_mode"]
            sig = pending["sig"]

        if rate_limit_manager.check_and_record_signature(
            chat_id, msg_id, sig
        ):
            return True

        use_preview_opts = True
        use_markup = reply_markup
        use_parse_mode = parse_mode
        fw_attempt = 0

        for attempt in range(4):
            if rate_limit_manager.is_circuit_open(chat_id=chat_id, endpoint="safe_edit_message"):
                return False

            try:
                lpo = (
                    make_link_preview_options(disable_web_page_preview)
                    if use_preview_opts else None
                )

                edit_kw = {}

                if use_markup is not None:
                    edit_kw["reply_markup"] = use_markup

                if use_parse_mode is not None:
                    edit_kw["parse_mode"] = use_parse_mode

                if lpo is not None:
                    edit_kw["link_preview_options"] = lpo

                has_media = (
                    getattr(message, "media", None) is not None
                    and getattr(message, "text", None) is None
                )

                if has_media:

                    client = getattr(message, "_client", None)

                    if client and getattr(message, "chat", None):

                        sent = await client.send_message(
                            chat_id=message.chat.id,
                            text=text,
                            **edit_kw,
                        )

                        try:
                            await message.delete()
                        except Exception:
                            pass

                        rate_limit_manager.record_rpc_success()

                        if sent:
                            s_chat, s_id = _extract_msg_identity(sent)

                            rate_limit_manager.commit_signature(
                                s_chat,
                                s_id,
                                sig,
                            )

                        return bool(sent)

                    cap_kw = {}

                    if use_markup is not None:
                        cap_kw["reply_markup"] = use_markup

                    if use_parse_mode is not None:
                        cap_kw["parse_mode"] = use_parse_mode

                    await message.edit_caption(
                        caption=text[:1024],
                        **cap_kw,
                    )

                    rate_limit_manager.record_rpc_success()

                    rate_limit_manager.commit_signature(
                        chat_id,
                        msg_id,
                        sig,
                    )

                    return True

                await message.edit_text(
                    text=text,
                    **edit_kw,
                )

                rate_limit_manager.record_rpc_success()

                rate_limit_manager.commit_signature(
                    chat_id,
                    msg_id,
                    sig,
                )

                cache.auto_clear_after_response_sync()

                return True

            except MessageNotModified:

                rate_limit_manager.record_rpc_success()

                rate_limit_manager.commit_signature(
                    chat_id,
                    msg_id,
                    sig,
                )

                cache.auto_clear_after_response_sync()

                return True

            except FloodWait as fw:

                wait_s = _flood_wait_seconds(fw)

                can_retry = await pro_floodwait_sleep(
                    wait_s,
                    f"safe_edit_message#{fw_attempt + 1}",
                    chat_id=chat_id,
                    attempt=fw_attempt,
                    endpoint="safe_edit_message",
                )
                fw_attempt += 1

                if can_retry:
                    continue

                return False

            except TypeError:

                if use_preview_opts:
                    use_preview_opts = False
                    continue

                return False

            except Exception as e:

                err_up = str(e).upper()

                if (
                    (
                        "PARSE" in err_up
                        or "CAN'T PARSE ENTITIES" in err_up
                        or "UNSUPPORTED START TAG" in err_up
                    )
                    and use_parse_mode is not None
                ):
                    use_parse_mode = None
                    continue

                if (
                    "BUTTON_URL_INVALID" in err_up
                    and use_markup is not None
                ):
                    use_markup = None
                    continue

                if attempt < 2:
                    continue

                logger.exception("💥 sᴀғᴇ_ᴇᴅɪᴛ_ᴍᴇssᴀɢᴇ ғᴀɪʟᴇᴅ")
                return False

        return False


_LOG_LINES_CACHE: Dict[str, Any] = {
    "ts": 0.0,
    "size": -1,
    "mem_len": -1,
    "lines": [],
}


def _read_all_log_lines() -> List[str]:

    now = time.monotonic()

    try:
        fsize = (
            os.path.getsize(LOG_FILE_PATH)
            if os.path.isfile(LOG_FILE_PATH)
            else 0
        )
    except OSError:
        fsize = 0

    mlen = len(MEMORY_LOGS)

    if (
        (now - _LOG_LINES_CACHE["ts"]) < 0.8
        and _LOG_LINES_CACHE["size"] == fsize
        and _LOG_LINES_CACHE["mem_len"] == mlen
        and _LOG_LINES_CACHE["lines"]
    ):
        return list(_LOG_LINES_CACHE["lines"])

    lines: List[str] = []

    if fsize > 0:

        try:
            with open(
                LOG_FILE_PATH,
                "r",
                encoding="utf-8",
                errors="ignore",
            ) as f:

                if fsize > 2 * 1024 * 1024:
                    f.seek(max(0, fsize - 1024 * 1024))
                    f.readline()

                lines = [
                    ln.rstrip("\r\n")
                    for ln in f.readlines()
                    if ln.strip()
                ]

        except Exception:
            logger.exception("💥 ᴜɴᴀʙʟᴇ ᴛᴏ ʀᴇᴀᴅ ᴍᴀɪɴ ʟᴏɢ")

    try:
        if (
            os.path.isfile(ERROR_LOG_FILE_PATH)
            and os.path.getsize(ERROR_LOG_FILE_PATH) > 0
        ):

            esize = os.path.getsize(ERROR_LOG_FILE_PATH)

            with open(
                ERROR_LOG_FILE_PATH,
                "r",
                encoding="utf-8",
                errors="ignore",
            ) as ef:

                if esize > 1024 * 1024:
                    ef.seek(max(0, esize - 512 * 1024))
                    ef.readline()

                err_lines = [
                    ln.rstrip("\r\n")
                    for ln in ef.readlines()
                    if ln.strip()
                ]

            seen = set(lines[-800:])

            for eln in err_lines:
                if eln not in seen:
                    lines.append(eln)
                    seen.add(eln)

    except Exception:
        logger.exception("💥 ᴜɴᴀʙʟᴇ ᴛᴏ ʀᴇᴀᴅ ᴇʀʀᴏʀ ʟᴏɢ")

    if not lines and MEMORY_LOGS:
        lines = [
            ln.strip()
            for ln in MEMORY_LOGS
            if ln.strip()
        ]

    _LOG_LINES_CACHE.update({
        "ts": now,
        "size": fsize,
        "mem_len": mlen,
        "lines": lines,
    })

    return list(lines)


def get_expanded_logs(
    lines_count: int = 45,
    mode: str = "all",
    search_query: str = "",
    max_chars: int = 3650,
) -> str:

    lines = _read_all_log_lines()

    if not lines:
        return "ɴᴏ ʟᴏɢ ᴇɴᴛʀɪᴇꜱ ʏᴇᴛ."

    m = (mode or "all").lower().strip()

    if m in ("mega", "megalogs", "bugs"):

        mega_lines: List[str] = []

        try:
            if (
                os.path.isfile(ERROR_LOG_FILE_PATH)
                and os.path.getsize(ERROR_LOG_FILE_PATH) > 0
            ):

                esize = os.path.getsize(ERROR_LOG_FILE_PATH)

                with open(
                    ERROR_LOG_FILE_PATH,
                    "r",
                    encoding="utf-8",
                    errors="ignore",
                ) as ef:

                    if esize > 1024 * 1024:
                        ef.seek(max(0, esize - 512 * 1024))
                        ef.readline()

                    mega_lines.extend([
                        ln.rstrip("\r\n")
                        for ln in ef.readlines()
                        if ln.strip()
                    ])

        except Exception:
            logger.exception("💥 ᴍᴇɢᴀ ʟᴏɢ ʀᴇᴀᴅ ғᴀɪʟᴇᴅ")

        for item in list(EXTENDED_ISSUE_LOGS)[-300:]:

            if isinstance(item, dict) and item.get("message"):

                entry = str(item["message"]).strip()

                if entry and entry not in mega_lines[-200:]:
                    mega_lines.append(entry)

        if not mega_lines:
            mega_lines = [
                ln for ln in lines
                if any(
                    k in ln.upper()
                    for k in (
                        "ERROR",
                        "WARNING",
                        "CRITICAL",
                        "TRACEBACK",
                        "EXCEPTION",
                        "FAILED",
                    )
                )
            ]

        lines = mega_lines

    elif m in ("err", "error", "errors", "warn", "warning"):

        lines = [
            ln for ln in lines
            if any(
                k in ln.upper()
                for k in (
                    "ERROR",
                    "WARNING",
                    "CRITICAL",
                    "TRACEBACK",
                    "EXCEPTION",
                    "FAILED",
                )
            )
        ]

    elif m in ("flood", "floodwait"):

        lines = [
            ln for ln in lines
            if any(
                k in ln.lower()
                for k in (
                    "floodwait",
                    "flood_wait",
                    "420",
                    "cooldown",
                    "rate_limit",
                    "rate limit",
                )
            )
        ]

    elif m in ("media", "ffmpeg", "stream", "rename", "compress"):

        lines = [
            ln for ln in lines
            if any(
                k in ln.lower()
                for k in (
                    "ffmpeg",
                    "compress",
                    "rename",
                    "stream",
                    "download",
                    "upload",
                    "media",
                )
            )
        ]

    elif m in ("tasks", "recovery", "recover"):

        lines = [
            ln for ln in lines
            if any(
                k in ln.lower()
                for k in (
                    "recovery",
                    "task",
                    "checkpoint",
                    "watchdog",
                    "queue",
                )
            )
        ]

    if search_query:
        q_low = search_query.lower().strip()
        lines = [
            ln for ln in lines
            if q_low in ln.lower()
        ]

    if not lines:
        return (
            f"ɴᴏ ʟᴏɢ ᴇɴᴛʀɪᴇꜱ ᴍᴀᴛᴄʜɪɴɢ ꜰɪʟᴛᴇʀ '{mode}'."
        )

    tail = lines[-max(1, int(lines_count)):]

    redacted = redact_secrets(
        "\n".join(tail).strip()
    )

    if len(redacted) > max_chars:
        redacted = "...\n" + redacted[-max_chars:]

    return redacted or "ʟᴏɢ ꜰɪʟᴇ ɪꜱ ᴄᴜʀʀᴇɴᴛʟʏ ᴇᴍᴘᴛʏ."


def get_log_analytics() -> Dict[str, Any]:

    lines = _read_all_log_lines()

    info_cnt = 0
    warn_cnt = 0
    err_cnt = 0
    flood_cnt = 0
    media_cnt = 0

    for ln in lines:

        ln_up = ln.upper()
        ln_low = ln.lower()

        if "INFO" in ln_up:
            info_cnt += 1

        if "WARNING" in ln_up:
            warn_cnt += 1

        if "ERROR" in ln_up or "TRACEBACK" in ln_up:
            err_cnt += 1

        if (
            "FLOOD" in ln_up
            or "ꜰʟᴏᴏᴅᴡᴀɪᴛ" in ln_low
            or "420" in ln
        ):
            flood_cnt += 1

        if any(
            k in ln_up
            for k in (
                "FFMPEG",
                "RENAME",
                "COMPRESS",
                "STREAM",
            )
        ):
            media_cnt += 1

    try:
        file_kb = (
            round(os.path.getsize(LOG_FILE_PATH) / 1024.0, 2)
            if os.path.isfile(LOG_FILE_PATH)
            else 0.0
        )
    except OSError:
        file_kb = 0.0

    return {
        "total_lines": len(lines),
        "info_count": info_cnt,
        "warning_count": warn_cnt,
        "error_count": err_cnt,
        "flood_log_lines": flood_cnt,
        "media_log_lines": media_cnt,
        "file_size_kb": file_kb,
        "memory_buffer_count": len(MEMORY_LOGS),
        "floodwait_solver": rate_limit_manager.get_stats(),
        "active_media_tasks": task_manager.active_count,
        "task_recovery": task_manager.get_recovery_report(),
    }


def get_recent_logs_preview(
    lines_count: int = 45,
    max_chars: int = 3650,
) -> str:

    return get_expanded_logs(
        lines_count=lines_count,
        mode="all",
        max_chars=max_chars,
    )


class UserDynamicCache:

    def __init__(
        self,
        ttl: int = CACHE_TTL,
        max_entries: int = CACHE_MAX_ENTRIES,
    ):

        self.ttl = max(10, int(ttl))
        self.max_entries = max(100, int(max_entries))

        self._store: "OrderedDict[Tuple[int, str], Tuple[float, int, Any]]" = OrderedDict()

        self.hits = 0
        self.misses = 0
        self.evictions = 0
        self.invalidations = 0

    def _purge_expired(self) -> None:

        now = time.monotonic()

        expired = [
            k
            for k, (ts, ttl, _) in self._store.items()
            if (now - ts) >= ttl
        ]

        for k in expired:
            del self._store[k]
            self.evictions += 1

    def get(
        self,
        user_id: int,
        subkey: str = "default",
    ) -> Any:

        now = time.monotonic()

        ck = (int(user_id), str(subkey))

        entry = self._store.get(ck)

        if entry is None:
            self.misses += 1
            return None

        ts, custom_ttl, val = entry

        if (now - ts) >= custom_ttl:

            del self._store[ck]

            self.evictions += 1
            self.misses += 1

            return None

        self._store.move_to_end(ck)

        self.hits += 1

        return val

    def set(
        self,
        user_id: int,
        subkey: str,
        value: Any,
        ttl: Optional[int] = None,
    ) -> None:

        ck = (int(user_id), str(subkey))

        custom_ttl = (
            max(1, int(ttl))
            if ttl is not None
            else self.ttl
        )

        if ck in self._store:
            del self._store[ck]

        self._store[ck] = (
            time.monotonic(),
            custom_ttl,
            value,
        )

        self._store.move_to_end(ck)

        self._purge_expired()

        while len(self._store) > self.max_entries:

            self._store.popitem(last=False)

            self.evictions += 1

    def invalidate_user(
        self,
        user_id: int,
        subkey: Optional[str] = None,
    ) -> int:

        uid = int(user_id)

        if subkey is not None:

            removed = (
                1
                if self._store.pop(
                    (uid, str(subkey)),
                    None,
                ) is not None
                else 0
            )

            self.invalidations += removed

            return removed

        keys = [
            k for k in self._store.keys()
            if k[0] == uid
        ]

        for k in keys:
            del self._store[k]

        self.invalidations += len(keys)

        return len(keys)

    def clear(self) -> int:

        count = len(self._store)

        self._store.clear()

        self.invalidations += count

        return count

    def stats(self) -> Dict[str, Any]:

        self._purge_expired()

        unique_users = len({
            uid for uid, _ in self._store.keys()
        })

        total_reqs = self.hits + self.misses

        hit_rate = (
            round((self.hits / total_reqs) * 100, 1)
            if total_reqs > 0
            else 0.0
        )

        return {
            "entries": len(self._store),
            "unique_users": unique_users,
            "max_entries": self.max_entries,
            "ttl": self.ttl,
            "hits": self.hits,
            "misses": self.misses,
            "hit_rate": hit_rate,
            "evictions": self.evictions,
            "invalidations": self.invalidations,
        }


USER_CACHE = UserDynamicCache(
    ttl=CACHE_TTL,
    max_entries=CACHE_MAX_ENTRIES,
)


BANNED = {}


class temp(object):

    BANNED_USERS = []
    BANNED_CHATS = []
    ME = None
    U_NAME = "MMWProBot"
    B_NAME = "MULTI TASK BOT – MMW BOTZ ™"
    MELCOW = {}
    SETTINGS = {}
    DEVIL_MODE = False
    MAINTENANCE_MODE = False
    ACTIVE_TASKS = {}

    BOT_CONFIG: Dict[str, Any] = {
        "maintenance_mode": False,
        "protect_content": PROTECT_CONTENT,
        "welcome_new_users": MELCOW_NEW_USERS,
        "auto_clean_service": False,
        "global_antispam": False,
        "log_new_users": True,
        "log_new_groups": True,
        "public_uptime": True,
        "channel_auto_sign": False,
        "auto_stream_global": True,
        "auto_caption_global": True,
        "auto_forward_global": True,
    }


async def auto_clean_expired_cache_job() -> None:
    _stop = asyncio.Event()
    while not _stop.is_set():
        try:
            try:
                await asyncio.wait_for(_stop.wait(), timeout=30.0)
                break
            except asyncio.TimeoutError:
                pass

            USER_CACHE._purge_expired()

            await cache.auto_clear_after_response(
                preserve_workflows=True
            )

        except asyncio.CancelledError:
            raise

        except Exception:
            logger.exception("💥 ᴀᴜᴛᴏᴍᴀᴛɪᴄ ᴄᴀᴄʜᴇ ᴄʟᴇᴀɴᴜᴘ ғᴀɪʟᴇᴅ")


def get_readable_time(
    seconds: Union[int, float]
) -> str:

    seconds = max(0, int(seconds))

    days, remainder = divmod(seconds, 86400)
    hours, remainder = divmod(remainder, 3600)
    minutes, secs = divmod(remainder, 60)

    parts = []

    if days:
        parts.append(f"{days}ᴅ")

    if hours:
        parts.append(f"{hours}ʜ")

    if minutes:
        parts.append(f"{minutes}ᴍ")

    if secs or not parts:
        parts.append(f"{secs}s")

    return " ".join(parts)


format_uptime_short = get_readable_time


async def get_bot_uptime() -> str:

    return format_uptime_short(
        max(0, int(time.time() - BOT_START_TIME))
    )


async def broadcast_messages(
    user_id: int,
    message: Message,
    pin: bool = False,
    is_chat: bool = False,
) -> Tuple[bool, str]:

    retries = 0
    fw_attempt = 0
    target_id = int(user_id)

    if rate_limit_manager.is_circuit_open(chat_id=target_id, endpoint="broadcast_messages"):
        return False, "FloodLimit"

    while retries < 4:

        if rate_limit_manager.is_circuit_open(chat_id=target_id, endpoint="broadcast_messages"):
            return False, "FloodLimit"

        try:
            await rate_limit_manager.wait_for_write_slot(
                rpc_name="SendMessage",
                chat_id=target_id,
            )

            sent = await message.copy(
                chat_id=target_id
            )

            rate_limit_manager.record_rpc_success()

            if pin and sent:

                pin_fw_attempt = 0
                for attempt in range(2):

                    try:
                        await sent.pin(
                            both_sides=True
                        )
                        break

                    except FloodWait as fw:

                        wait_s = _flood_wait_seconds(fw)

                        if not await pro_floodwait_sleep(
                            wait_s,
                            "broadcast_pin",
                            chat_id=target_id,
                            attempt=pin_fw_attempt,
                            endpoint="broadcast_pin",
                        ):
                            break
                        pin_fw_attempt += 1

                    except TypeError:

                        try:
                            await sent.pin()
                        except Exception:
                            logger.exception("💥 ʙʀᴏᴀᴅᴄᴀsᴛ ᴘɪɴ ғᴀɪʟᴇᴅ")

                        break

                    except Exception:

                        logger.exception("💥 ʙʀᴏᴀᴅᴄᴀsᴛ ᴘɪɴ ғᴀɪʟᴇᴅ")

                        try:
                            await sent.pin()
                        except Exception:
                            pass

                        break

            return True, "Success"

        except FloodWait as e:

            wait_s = _flood_wait_seconds(e)

            if not await pro_floodwait_sleep(
                wait_s,
                "broadcast_messages",
                chat_id=target_id,
                attempt=fw_attempt,
                endpoint="broadcast_messages",
            ):
                return False, "FloodLimit"

            fw_attempt += 1
            retries += 1

        except InputUserDeactivated:

            if not is_chat:
                await db.delete_user(target_id)

            return False, "Deleted"

        except UserIsBlocked:
            return False, "Blocked"

        except PeerIdInvalid:

            if not is_chat:
                await db.delete_user(target_id)

            return (
                False,
                "Deleted" if not is_chat else "Error",
            )

        except Exception as e:

            err_l = (
                f"{type(e).__name__} {e}"
            ).lower()

            if (
                "deactivated" in err_l
                and not is_chat
            ):

                await db.delete_user(target_id)

                return False, "Deleted"

            if "blocked" in err_l:
                return False, "Blocked"

            logger.exception("💥 ʙʀᴏᴀᴅᴄᴀsᴛ ғᴀɪʟᴇᴅ")

            return False, "Error"

    return False, "Error"


async def get_settings(group_id):

    settings = temp.SETTINGS.get(group_id)

    if settings is None:

        settings = await db.get_settings(group_id)

        temp.SETTINGS[group_id] = settings

    return settings


def get_file_id(msg: Message):

    if msg and msg.media:

        for message_type in (
            "photo",
            "animation",
            "audio",
            "document",
            "video",
            "video_note",
            "voice",
            "sticker",
        ):

            obj = getattr(
                msg,
                message_type,
                None,
            )

            if obj:

                setattr(
                    obj,
                    "message_type",
                    message_type,
                )

                return obj

    return None


def extract_user(
    message: Message
) -> Tuple[Union[int, str, None], Optional[str]]:

    user_id = None
    user_first_name = None

    if (
        message.reply_to_message
        and message.reply_to_message.from_user
    ):

        user_id = message.reply_to_message.from_user.id

        user_first_name = (
            message.reply_to_message.from_user.first_name
        )

    elif message.command and len(message.command) > 1:

        if (
            message.entities
            and len(message.entities) > 1
            and message.entities[1].type
            == enums.MessageEntityType.TEXT_MENTION
            and message.entities[1].user
        ):

            required_entity = message.entities[1]

            user_id = required_entity.user.id

            user_first_name = (
                required_entity.user.first_name
            )

        else:

            user_id = message.command[1]

            user_first_name = user_id

        try:
            user_id = int(user_id)
        except (ValueError, TypeError):
            pass

    elif message.from_user:

        user_id = message.from_user.id

        user_first_name = (
            message.from_user.first_name
        )

    return user_id, user_first_name


def last_online(from_user):

    if not from_user:
        return "ɴ/ᴀ"

    status_str = ""

    if from_user.is_bot:

        status_str += " ʙᴏᴛ"

    elif from_user.status == enums.UserStatus.RECENTLY:

        status_str += "ʀᴇᴄᴇɴᴛʟʏ"

    elif from_user.status == enums.UserStatus.LAST_WEEK:

        status_str += "ᴡɪᴛʜɪɴ ᴛʜᴇ ʟᴀꜱᴛ ᴡᴇᴇᴋ"

    elif from_user.status == enums.UserStatus.LAST_MONTH:

        status_str += "ᴡɪᴛʜɪɴ ᴛʜᴇ ʟᴀꜱᴛ ᴍᴏɴᴛʜ"

    elif from_user.status == enums.UserStatus.LONG_AGO:

        status_str += "ᴀ ʟᴏɴɢ ᴛɪᴍᴇ ᴀɢᴏ"

    elif from_user.status == enums.UserStatus.ONLINE:

        status_str += " ᴄᴜʀʀᴇɴᴛʟʏ ᴏɴʟɪɴᴇ"

    elif (
        from_user.status == enums.UserStatus.OFFLINE
        and from_user.last_online_date
    ):

        status_str += (
            from_user.last_online_date.strftime(
                "%a, %d %b %Y, %H:%M:%S"
            )
        )

    else:

        status_str += "ᴀᴄᴛɪᴠᴇ"

    return status_str


_BUTTON_URL_RE = re.compile(
    r"\[([^\[\]]+)\]"
    r"\(buttonurl:(https?://[^\s\)]+?)(:same)?\)"
)


def parse_Inline_buttons_from_text(
    raw_text: str
) -> Tuple[str, Optional[InlineKeyboardMarkup]]:

    from pyrogram.types import InlineKeyboardButton

    if not raw_text:
        return "", None

    rows: List[List[InlineKeyboardButton]] = []

    for match in _BUTTON_URL_RE.finditer(raw_text):

        label = match.group(1).strip()
        url = match.group(2).strip()
        same_line = bool(match.group(3))

        btn = InlineKeyboardButton(
            label,
            url=url,
        )

        if same_line and rows:
            rows[-1].append(btn)
        else:
            rows.append([btn])

    cleaned = _BUTTON_URL_RE.sub(
        "",
        raw_text,
    ).strip()

    return (
        cleaned,
        InlineKeyboardMarkup(rows) if rows else None,
    )
