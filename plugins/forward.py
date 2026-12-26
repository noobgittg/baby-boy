import asyncio
import html
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple, Union

from pyrogram import Client, enums, filters
from pyrogram.errors import (
    ChannelInvalid,
    ChannelPrivate,
    ChatForwardsRestricted,
    ChatWriteForbidden,
    FloodWait,
    PeerIdInvalid,
    UserNotParticipant,
)
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from info import COMMAND_PREFIXES, LOG_CHANNEL
from plugins.core_db import task_repo
from plugins.core_utils import (
    _flood_wait_seconds,
    log_action,
    make_link_preview_options,
    pro_floodwait_sleep,
    safe_answer_callback,
    safe_reply_text,
    spawn_mega_task,
    to_smallcaps,
)
from plugins.session import get_connected_user_client
from utils import (
    format_watermark_html,
    get_readable_time,
    is_admin_sync,
    make_progress_bar,
    safe_edit_message,
)

logger = logging.getLogger("MMWShiftForward")

SHIFT_SEP = "|"

_TG_CHAT_LINK_RE = re.compile(
    r"(?:https?://)?(?:t\.me|telegram\.me)/(?:c/(\d+)(?:/\d+)?|([A-Za-z0-9_]+)(?:/\d+)?)",
    re.IGNORECASE,
)

BLOCKED_EXTENSIONS = {
    ".mp4",
    ".m4v",
    ".f4v",
    ".mp3",
    ".m4a",
    ".aac",
    ".ogg",
    ".opus",
    ".wav",
    ".flac",
    ".wma",
    ".amr",
    ".oga",
    ".mka",
    ".ac3",
    ".dts",
    ".eac3",
    ".alac",
    ".aiff",
    ".mid",
    ".midi",
    ".tgs",
}

BLOCKED_MIMES = {
    "video/mp4",
    "application/mp4",
    "video/x-m4v",
    "audio/mpeg",
    "audio/mp3",
    "audio/mp4",
    "audio/aac",
    "audio/ogg",
    "audio/opus",
    "audio/wav",
    "audio/flac",
    "audio/x-wav",
    "audio/x-m4a",
    "application/x-tgsticker",
}

MKV_MIMES = {
    "video/x-matroska",
    "application/x-matroska",
    "video/matroska",
    "application/matroska",
    "video/mkv",
    "video/x-mkv",
}

@dataclass
class ShiftJob:
    job_id: str
    owner_id: int
    status_chat_id: int
    source_id: int
    source_title: str
    source_is_private: bool
    target_id: int
    target_title: str
    engine_mode: str
    session_label: str
    active_client: Any
    copy_mode: bool = True
    skip_count: int = 0
    phase: str = "ready"
    scanned: int = 0
    matched: int = 0
    forwarded: int = 0
    skipped_filter: int = 0
    skipped_offset: int = 0
    failed: int = 0
    total_estimate: int = 0
    last_msg_id: int = 0
    last_error: str = ""
    created_at: float = field(default_factory=time.monotonic)
    started_at: float = 0.0
    stop_event: asyncio.Event = field(default_factory=asyncio.Event)
    pause_event: asyncio.Event = field(default_factory=asyncio.Event)
    worker_task: Optional[asyncio.Task] = None

    def __post_init__(self):
        self.pause_event.set()

SHIFT_JOBS: Dict[str, ShiftJob] = {}
USER_ACTIVE_SHIFT: Dict[int, str] = {}

def parse_chat_identifier(raw: str) -> Optional[Union[int, str]]:
    cleaned = str(raw or "").strip().strip("<>()[]")
    if not cleaned:
        return None
    if cleaned.lstrip("-").isdigit():
        return int(cleaned)
    m = _TG_CHAT_LINK_RE.search(cleaned)
    if m:
        priv_id, pub_uname = m.group(1), m.group(2)
        if priv_id:
            return int(f"-100{priv_id}")
        if pub_uname and pub_uname.lower() not in ("c", "joinchat", "addlist"):
            return f"@{pub_uname}"
    if cleaned.startswith("@") and len(cleaned) >= 4:
        return cleaned
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{3,31}", cleaned):
        return f"@{cleaned}"
    return None

def parse_forward_arguments(
    args: List[str],
) -> Tuple[Optional[Union[int, str]], Optional[Union[int, str]], int, bool, bool, Optional[str]]:
    if len(args) < 2:
        return None, None, 0, True, False, "Missing source or target chat ID."

    src_ref = parse_chat_identifier(args[0])
    dst_ref = parse_chat_identifier(args[1])
    if src_ref is None:
        return None, None, 0, True, False, f"Invalid source chat ID or username: {args[0]}"
    if dst_ref is None:
        return None, None, 0, True, False, f"Invalid target chat ID or username: {args[1]}"

    skip_count = 0
    copy_mode = True
    auto_start = False

    idx = 2
    while idx < len(args):
        tok = args[idx].strip()
        low = tok.lower()
        if low in ("skip", "--skip", "-s"):
            if idx + 1 < len(args) and args[idx + 1].strip().isdigit():
                skip_count = max(0, int(args[idx + 1].strip()))
                idx += 2
                continue
            idx += 1
            continue
        if low.startswith(("skip=", "--skip=")):
            val = low.split("=", 1)[1].strip()
            if val.isdigit():
                skip_count = max(0, int(val))
            idx += 1
            continue
        if low.isdigit():
            skip_count = max(0, int(low))
            idx += 1
            continue
        if low in ("forward", "fwd", "--forward"):
            copy_mode = False
            idx += 1
            continue
        if low in ("copy", "--copy"):
            copy_mode = True
            idx += 1
            continue
        if low in ("now", "--now", "start"):
            auto_start = True
            idx += 1
            continue
        idx += 1

    return src_ref, dst_ref, skip_count, copy_mode, auto_start, None

def should_forward_shift_message(msg: Any) -> Tuple[bool, str]:
    if msg is None or getattr(msg, "empty", False) or getattr(msg, "service", False):
        return False, "empty_or_service"

    if (
        getattr(msg, "sticker", None) is not None
        or getattr(msg, "audio", None) is not None
        or getattr(msg, "voice", None) is not None
        or getattr(msg, "photo", None) is not None
        or getattr(msg, "animation", None) is not None
        or getattr(msg, "video_note", None) is not None
        or getattr(msg, "poll", None) is not None
    ):
        return False, "blocked_media_type"

    doc = getattr(msg, "document", None)
    vid = getattr(msg, "video", None)
    media = doc or vid
    if media is None:
        return False, "text_or_other"

    fname = str(getattr(media, "file_name", None) or "").strip().lower()
    raw_mime = str(getattr(media, "mime_type", None) or "").strip().lower()
    mime = raw_mime.split(";", 1)[0].strip()
    ext = os.path.splitext(fname)[1].lower() if fname else ""

    if ext == ".mkv" or mime in MKV_MIMES:
        return True, "mkv"

    if mime.startswith("audio/") or mime in BLOCKED_MIMES or ext in BLOCKED_EXTENSIONS:
        return False, f"blocked:{ext or mime}"

    if vid is not None:
        return True, "video"

    if doc is not None:
        return True, "document"

    return False, "unsupported"

async def _resolve_chat_safe(cli: Client, chat_ref: Union[int, str], warm_dialogs: bool = False):
    try:
        return await cli.get_chat(chat_ref)
    except (PeerIdInvalid, ChannelInvalid, ChannelPrivate, KeyError, ValueError):
        if not warm_dialogs:
            raise
    try:
        async for dialog in cli.get_dialogs():
            if dialog.chat and (
                dialog.chat.id == chat_ref
                or (
                    isinstance(chat_ref, str)
                    and dialog.chat.username
                    and dialog.chat.username.lower() == chat_ref.lstrip("@").lower()
                )
            ):
                break
    except Exception as e:
        pass
    return await cli.get_chat(chat_ref)

async def _check_bot_admin_status(
    bot: Client,
    chat_ref: Union[int, str],
    require_post: bool = False,
) -> Tuple[bool, Optional[Any], str]:
    try:
        chat_obj = await bot.get_chat(chat_ref)
    except Exception as e:
        return False, None, f"Bot cannot access chat ({type(e).__name__})"

    is_public = bool(getattr(chat_obj, "username", None))
    try:
        bot_id = getattr(getattr(bot, "me", None), "id", None) or "me"
        member = await bot.get_chat_member(chat_obj.id, bot_id)
    except Exception as e:
        if is_public and not require_post:
            return True, chat_obj, "Public channel readable by bot"
        return False, chat_obj, f"Bot is not in chat ({type(e).__name__})"

    status = getattr(member, "status", None)
    is_admin = status in (enums.ChatMemberStatus.OWNER, enums.ChatMemberStatus.ADMINISTRATOR)
    if not is_admin:
        if is_public and not require_post:
            return True, chat_obj, "Public channel readable by bot"
        return False, chat_obj, "Bot is not an administrator"

    if require_post and chat_obj.type == enums.ChatType.CHANNEL and status != enums.ChatMemberStatus.OWNER:
        privs = getattr(member, "privileges", None)
        if privs and not getattr(privs, "can_post_messages", False):
            return False, chat_obj, "Bot admin is missing Post Messages permission"

    return True, chat_obj, "Bot Admin OK"

async def _check_user_session_access(
    user_cli: Client,
    chat_ref: Union[int, str],
    require_post: bool = False,
) -> Tuple[bool, Optional[Any], str]:
    try:
        chat_obj = await _resolve_chat_safe(user_cli, chat_ref, warm_dialogs=True)
    except Exception as e:
        return False, None, f"User session cannot access chat ({type(e).__name__}: {e})"

    is_private = not bool(getattr(chat_obj, "username", None))
    try:
        me = await user_cli.get_me()
        member = await user_cli.get_chat_member(chat_obj.id, me.id)
    except UserNotParticipant:
        if not is_private and not require_post:
            return True, chat_obj, "Public channel readable by user session"
        return False, chat_obj, "User session account is not a member of this channel/chat"
    except Exception as e:
        if not require_post:
            try:
                async for _ in user_cli.get_chat_history(chat_obj.id, limit=1):
                    break
                return True, chat_obj, "Channel readable by user session member"
            except Exception:
                pass
        return False, chat_obj, f"Membership check failed ({type(e).__name__})"

    status = getattr(member, "status", None)
    if status in (enums.ChatMemberStatus.LEFT, enums.ChatMemberStatus.BANNED):
        if not is_private and not require_post:
            return True, chat_obj, "Public channel readable by user session"
        return False, chat_obj, "User session account is not an active member of this chat"

    if require_post:
        if chat_obj.type == enums.ChatType.CHANNEL:
            if status == enums.ChatMemberStatus.OWNER:
                return True, chat_obj, "User Session Owner OK"
            if status == enums.ChatMemberStatus.ADMINISTRATOR:
                privs = getattr(member, "privileges", None)
                if privs is None or getattr(privs, "can_post_messages", False):
                    return True, chat_obj, "User Session Admin OK"
                return False, chat_obj, "User session admin lacks Post Messages permission in target channel"
            return False, chat_obj, "User session account must be admin/owner in target channel to post"
        return True, chat_obj, "User Session Member OK"

    return True, chat_obj, "User Session Member OK"

async def _find_latest_message_id_bot(bot: Client, chat_id: int) -> int:
    async def _probe_window(start_id: int, size: int = 100) -> int:
        ids = list(range(max(1, start_id), max(1, start_id) + size))
        try:
            msgs = await bot.get_messages(chat_id, ids)
            if not isinstance(msgs, list):
                msgs = [msgs]
            valid = [m.id for m in msgs if m and not getattr(m, "empty", False)]
            return max(valid) if valid else 0
        except FloodWait as fw:
            await pro_floodwait_sleep(min(_flood_wait_seconds(fw), 60), "shift_probe_win", chat_id=chat_id)
            return 0
        except Exception:
            return 0

    best = await _probe_window(1, 100)
    if best == 0:
        for cp in (101, 300, 1000, 5000, 20000, 100000):
            found = await _probe_window(cp, 100)
            if found > 0:
                best = found
                break
        if best == 0:
            return 0

    high = max(100, best + 1)
    while high < 2_000_000:
        found = await _probe_window(high, 100)
        if found > best:
            best = found
            high = max(high * 2, found + 100)
        else:
            break

    lo = max(1, best)
    hi = high
    while hi - lo > 100:
        mid = (lo + hi) // 2
        found = await _probe_window(mid, 100)
        if found > 0:
            best = max(best, found)
            lo = found
        else:
            hi = mid

    tail = await _probe_window(max(1, best), 150)
    return max(best, tail)

async def _emit_shift_log(client: Client, event: str, job: ShiftJob, detail: str = "") -> None:
    log_action(
        f"shift_{event}",
        user_id=job.owner_id,
        chat_id=job.source_id,
        status="error" if event == "failed" else "ok",
        detail=(
            f"job={job.job_id} mode={job.engine_mode} src={job.source_id} dst={job.target_id} "
            f"fwd={job.forwarded} skip={job.skipped_filter + job.skipped_offset} fail={job.failed} {detail}"
        ).strip(),
    )
    if LOG_CHANNEL and event in ("started", "completed", "stopped", "failed"):
        try:
            await client.send_message(
                int(LOG_CHANNEL),
                f"📡 <b>{to_smallcaps('shift forward log')} › {to_smallcaps(event)}</b>\n"
                f"• 👤 <b>{to_smallcaps('user')}:</b> <code>{job.owner_id}</code>\n"
                f"• ⚙️ <b>{to_smallcaps('engine')}:</b> <code>{html.escape(job.session_label)}</code>\n"
                f"• 📥 <b>{to_smallcaps('source')}:</b> {html.escape(job.source_title)} (<code>{job.source_id}</code>)\n"
                f"• 📤 <b>{to_smallcaps('target')}:</b> {html.escape(job.target_title)} (<code>{job.target_id}</code>)\n"
                f"• ✅ <b>{to_smallcaps('forwarded')}:</b> <code>{job.forwarded}</code> │ "
                f"⏭ <b>{to_smallcaps('skipped')}:</b> <code>{job.skipped_filter + job.skipped_offset}</code> │ "
                f"❌ <b>{to_smallcaps('failed')}:</b> <code>{job.failed}</code>"
                + (f"\n• 📝 <b>{to_smallcaps('note')}:</b> <code>{html.escape(detail[:250])}</code>" if detail else ""),
                parse_mode=enums.ParseMode.HTML,
                disable_notification=True,
                link_preview_options=make_link_preview_options(True),
            )
        except Exception as e:
            pass

def _render_shift_card(job: ShiftJob) -> Tuple[str, InlineKeyboardMarkup]:
    src_vis = "🔒 Private" if job.source_is_private else "🌐 Public"
    mode_lbl = "📋 Copy (No Tag)" if job.copy_mode else "⏩ Forward (With Tag)"
    elapsed_f = max(0.001, time.monotonic() - (job.started_at or job.created_at))
    elapsed = int(elapsed_f)
    elapsed_str = get_readable_time(elapsed)

    pct = 0.0
    done_units = 0
    total_units = 0
    if job.phase == "completed":
        pct = 100.0
        done_units = job.forwarded + job.failed
        total_units = done_units
    elif job.engine_mode == "user_session" and job.phase in ("running", "paused", "stopping"):
        total_units = max(1, job.matched - job.skipped_offset)
        done_units = job.forwarded + job.failed
        pct = min(100.0, (done_units / total_units) * 100.0)
    elif job.total_estimate > 0:
        total_units = max(1, job.total_estimate)
        done_units = job.scanned
        pct = min(100.0, (done_units / total_units) * 100.0)
    rate_ps = (done_units / elapsed_f) if done_units > 0 else 0.0
    speed_str = f"{rate_ps:.2f} msg/s"
    if job.phase == "completed":
        eta_str = "0s"
    elif rate_ps > 0 and total_units > done_units:
        eta_str = get_readable_time(int(round((total_units - done_units) / rate_ps)))
    else:
        eta_str = "Calculating..."
    bar = make_progress_bar(pct, length=12)

    state_icons = {
        "ready": "🟡 Ready to Start",
        "scanning": "🔎 Scanning Source Channel",
        "running": "🚀 Forwarding Active",
        "paused": "⏸ Paused",
        "stopping": "🛑 Stopping...",
        "stopped": "⏹ Stopped by User",
        "completed": "✅ Completed",
        "failed": "❌ Failed",
    }
    state_str = state_icons.get(job.phase, job.phase.upper())

    text = (
        f"🚀 <b>{to_smallcaps('shift pro channel forwarder')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• ⚡ <b>{to_smallcaps('status')}:</b> <code>{state_str}</code>\n"
        f"• 🔑 <b>{to_smallcaps('session')}:</b> <code>{html.escape(job.session_label)}</code>\n"
        f"• 📥 <b>{to_smallcaps('source')}:</b> {html.escape(job.source_title)} (<code>{job.source_id}</code> · {src_vis})\n"
        f"• 📤 <b>{to_smallcaps('target')}:</b> {html.escape(job.target_title)} (<code>{job.target_id}</code>)\n"
        f"• 🔀 <b>{to_smallcaps('delivery')}:</b> <code>{mode_lbl}</code> │ ⏭ <b>{to_smallcaps('skip')}:</b> <code>{job.skip_count}</code>\n"
        f"• 🎯 <b>{to_smallcaps('allow')}:</b> <code>MKV · Documents · Videos</code>\n"
        f"• 🚫 <b>{to_smallcaps('block')}:</b> <code>MP4 · MP3 · Audio · Text · Stickers</code>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• 📊 <b>{to_smallcaps('progress')}:</b> <code>[{bar}] {pct:.1f}%</code>\n"
        f"• 🔎 <b>{to_smallcaps('scanned')}:</b> <code>{job.scanned}</code> │ ✅ <b>{to_smallcaps('forwarded')}:</b> <code>{job.forwarded}</code>\n"
        f"• ⏭ <b>{to_smallcaps('skipped')}:</b> <code>{job.skipped_filter + job.skipped_offset}</code> │ ❌ <b>{to_smallcaps('failed')}:</b> <code>{job.failed}</code>\n"
        f"• ⚡ <b>{to_smallcaps('speed')}:</b> <code>{speed_str}</code> │ ⏳ <b>{to_smallcaps('eta')}:</b> <code>{eta_str}</code>\n"
        f"• ⏱ <b>{to_smallcaps('elapsed')}:</b> <code>{elapsed_str}</code>"
    )
    if job.last_error:
        text += f"\n\n⚠️ <b>{to_smallcaps('note')}:</b> <code>{html.escape(job.last_error[:240])}</code>"
    text += format_watermark_html()

    rows: List[List[InlineKeyboardButton]] = []
    if job.phase == "ready":
        rows.append([
            InlineKeyboardButton(f"🚀 {to_smallcaps('start forward')}", callback_data=f"shift{SHIFT_SEP}start{SHIFT_SEP}{job.job_id}"),
            InlineKeyboardButton(f"❌ {to_smallcaps('cancel')}", callback_data=f"shift{SHIFT_SEP}cancel{SHIFT_SEP}{job.job_id}"),
        ])
        rows.append([
            InlineKeyboardButton(
                f"🔀 {to_smallcaps('mode')}: {'Copy' if job.copy_mode else 'Fwd'}",
                callback_data=f"shift{SHIFT_SEP}mode{SHIFT_SEP}{job.job_id}",
            ),
            InlineKeyboardButton(
                f"⏭ {to_smallcaps('skip')} +10",
                callback_data=f"shift{SHIFT_SEP}skip10{SHIFT_SEP}{job.job_id}",
            ),
            InlineKeyboardButton(
                f"↺ {to_smallcaps('skip')} 0",
                callback_data=f"shift{SHIFT_SEP}skip0{SHIFT_SEP}{job.job_id}",
            ),
        ])
    elif job.phase in ("scanning", "running", "paused", "stopping"):
        toggle_btn = (
            InlineKeyboardButton(f"▶ {to_smallcaps('resume')}", callback_data=f"shift{SHIFT_SEP}resume{SHIFT_SEP}{job.job_id}")
            if job.phase == "paused"
            else InlineKeyboardButton(f"⏸ {to_smallcaps('pause')}", callback_data=f"shift{SHIFT_SEP}pause{SHIFT_SEP}{job.job_id}")
        )
        rows.append([
            toggle_btn,
            InlineKeyboardButton(f"🛑 {to_smallcaps('stop')}", callback_data=f"shift{SHIFT_SEP}stop{SHIFT_SEP}{job.job_id}"),
        ])
        rows.append([
            InlineKeyboardButton(f"📊 {to_smallcaps('refresh status')}", callback_data=f"shift{SHIFT_SEP}status{SHIFT_SEP}{job.job_id}"),
        ])
    else:
        rows.append([
            InlineKeyboardButton(f"🔄 {to_smallcaps('refresh')}", callback_data=f"shift{SHIFT_SEP}status{SHIFT_SEP}{job.job_id}"),
            InlineKeyboardButton(f"❌ {to_smallcaps('close')}", callback_data=f"shift{SHIFT_SEP}close{SHIFT_SEP}{job.job_id}"),
        ])

    return text, InlineKeyboardMarkup(rows)

async def _send_single_shift_message(bot: Client, job: ShiftJob, msg_id: int) -> Tuple[bool, Optional[str]]:
    cli = job.active_client
    for attempt in range(4):
        if job.stop_event.is_set():
            return False, "stopped"
        try:
            if job.copy_mode:
                await cli.copy_message(
                    chat_id=job.target_id,
                    from_chat_id=job.source_id,
                    message_id=msg_id,
                )
            else:
                await cli.forward_messages(
                    chat_id=job.target_id,
                    from_chat_id=job.source_id,
                    message_ids=msg_id,
                )
            return True, None
        except FloodWait as fw:
            wait_s = min(_flood_wait_seconds(fw), 180)
            job.last_error = f"FloodWait {wait_s}s — auto-resuming"
            await _emit_shift_log(bot, "floodwait", job, f"sleep={wait_s}s msg={msg_id}")
            try:
                await asyncio.wait_for(job.stop_event.wait(), timeout=wait_s + 0.5)
                return False, "stopped"
            except asyncio.TimeoutError:
                job.last_error = ""
                continue
        except ChatForwardsRestricted:
            return False, "CHAT_FORWARDS_RESTRICTED"
        except ChatWriteForbidden:
            return False, "CHAT_WRITE_FORBIDDEN"
        except Exception as exc:
            err_s = f"{type(exc).__name__}: {exc}"
            if attempt < 2 and any(
                k in err_s.lower()
                for k in ("timeout", "connection", "network", "transport", "closed", "internal", "nontype", "iterable")
            ):
                continue
            return False, err_s
    return False, "max_retries_exceeded"

def _shift_task_params(job: ShiftJob) -> Dict[str, Any]:
    return {
        "job_id": job.job_id,
        "source_id": job.source_id,
        "source_title": job.source_title,
        "source_is_private": bool(job.source_is_private),
        "target_id": job.target_id,
        "target_title": job.target_title,
        "engine_mode": job.engine_mode,
        "session_label": job.session_label,
        "copy_mode": bool(job.copy_mode),
        "skip_count": int(job.skip_count),
        "last_msg_id": int(job.last_msg_id),
        "scanned": int(job.scanned),
        "matched": int(job.matched),
        "forwarded": int(job.forwarded),
        "total_estimate": int(job.total_estimate),
    }


async def _run_shift_worker(
    bot: Client,
    status_msg: Message,
    job: ShiftJob,
    task_id: Optional[str] = None,
    is_recovery: bool = False,
) -> Optional[Dict[str, Any]]:
    job.started_at = time.monotonic()
    job.phase = "scanning"
    last_ui_ts = 0.0
    last_db_ts = 0.0
    consecutive_errors = 0
    rec_tid = str(task_id or f"fwd_{job.job_id}")
    status_msg_id = int(getattr(status_msg, "id", 0) or 0)
    label_name = f"{job.source_title} -> {job.target_title}"[:96]
    try:
        existing_rec = await task_repo.get_task(rec_tid)
        if not existing_rec:
            await task_repo.create_task(
                task_id=rec_tid,
                task_type="forward",
                user_id=job.owner_id,
                chat_id=job.status_chat_id,
                original_message_id=status_msg_id,
                status_chat_id=job.status_chat_id,
                status_message_id=status_msg_id,
                file_name=label_name,
                file_size=0,
                mime_type="forward/channel",
                params=_shift_task_params(job),
            )
        else:
            await task_repo.update_task(
                rec_tid,
                {
                    "status": "running",
                    "stage": "forwarding",
                    "status_chat_id": job.status_chat_id,
                    "status_message_id": status_msg_id,
                    "recovered": bool(is_recovery or existing_rec.get("recovered", False)),
                    "recovery_count": int(existing_rec.get("recovery_count", 0) or 0) + (1 if is_recovery else 0),
                    "params": _shift_task_params(job),
                },
            )
    except Exception:
        pass

    async def _checkpoint_task(status_val: str = "running", stage_val: str = "forwarding", force: bool = False):
        nonlocal last_db_ts
        now = time.monotonic()
        if not force and (now - last_db_ts) < 6.0:
            return
        last_db_ts = now
        est = max(1, int(job.total_estimate or 0))
        done_n = int(job.forwarded + job.failed)
        pct = min(99.0, round((done_n / est) * 100.0, 1)) if status_val == "running" else (100.0 if status_val == "completed" else 0.0)
        upd: Dict[str, Any] = {
            "status": status_val,
            "stage": stage_val,
            "progress_pct": pct,
            "params": _shift_task_params(job),
        }
        if job.last_error:
            upd["last_error"] = str(job.last_error)[:400]
        if status_val == "completed":
            upd["completed_at"] = float(time.time())
        try:
            await task_repo.update_task(rec_tid, upd)
        except Exception:
            pass

    async def _maybe_refresh_ui(force: bool = False):
        nonlocal last_ui_ts
        now = time.monotonic()
        if force or (now - last_ui_ts) >= 3.5:
            last_ui_ts = now
            txt, kb = _render_shift_card(job)
            await safe_edit_message(status_msg, txt, reply_markup=kb, parse_mode=enums.ParseMode.HTML)
            if job.phase in ("running", "scanning"):
                await _checkpoint_task("running", job.phase, force=False)

    await _maybe_refresh_ui(force=True)
    await _emit_shift_log(bot, "started", job)

    try:
        if job.engine_mode == "user_session":
            cli = job.active_client
            matching_ids: List[int] = []
            async for msg in cli.get_chat_history(job.source_id):
                if job.stop_event.is_set():
                    break
                job.scanned += 1
                ok_media, _reason = should_forward_shift_message(msg)
                if ok_media:
                    matching_ids.append(int(msg.id))
                else:
                    job.skipped_filter += 1
                if job.scanned % 250 == 0:
                    await _maybe_refresh_ui()

            if job.stop_event.is_set():
                job.phase = "stopped"
                await _emit_shift_log(bot, "stopped", job, "Stopped during scan")
                await _maybe_refresh_ui(force=True)
                return

            matching_ids.reverse()
            job.matched = len(matching_ids)
            if job.skip_count > 0:
                to_skip = min(job.skip_count, len(matching_ids))
                job.skipped_offset = to_skip
                matching_ids = matching_ids[to_skip:]

            job.total_estimate = len(matching_ids)
            job.phase = "running"
            await _maybe_refresh_ui(force=True)

            for mid in matching_ids:
                if job.stop_event.is_set():
                    break
                await job.pause_event.wait()
                if job.stop_event.is_set():
                    break

                ok_send, err = await _send_single_shift_message(bot, job, mid)
                job.last_msg_id = mid
                if ok_send:
                    job.forwarded += 1
                    consecutive_errors = 0
                else:
                    if err == "stopped":
                        break
                    if err == "CHAT_FORWARDS_RESTRICTED":
                        job.last_error = "Source channel has Protect Content enabled; forwarding is blocked by Telegram."
                        job.phase = "failed"
                        break
                    if err == "CHAT_WRITE_FORBIDDEN":
                        job.last_error = "Missing permission to post messages in the target channel."
                        job.phase = "failed"
                        break
                    job.failed += 1
                    job.last_error = str(err or "Send error")
                    consecutive_errors += 1
                    if consecutive_errors >= 8:
                        job.last_error = f"Stopped after 8 consecutive errors ({err})"
                        job.phase = "failed"
                        break

                await _maybe_refresh_ui()
                if job.forwarded % 20 == 0:
                    pass
        else:
            max_id = await _find_latest_message_id_bot(bot, job.source_id)
            if max_id <= 0:
                job.phase = "completed"
                job.last_error = "No readable messages found in source channel."
                await _emit_shift_log(bot, "completed", job, "No readable messages")
                await _maybe_refresh_ui(force=True)
                return

            job.total_estimate = max_id
            job.phase = "running"
            await _maybe_refresh_ui(force=True)

            cur = 1
            while cur <= max_id and not job.stop_event.is_set():
                await job.pause_event.wait()
                if job.stop_event.is_set():
                    break

                batch_ids = list(range(cur, min(max_id + 1, cur + 200)))
                cur += len(batch_ids)
                try:
                    msgs = await bot.get_messages(job.source_id, batch_ids)
                except FloodWait as fw:
                    wait_s = min(_flood_wait_seconds(fw), 120)
                    job.last_error = f"FloodWait {wait_s}s while reading batch"
                    await _maybe_refresh_ui(force=True)
                    await pro_floodwait_sleep(wait_s, "shift_bot_read", chat_id=job.source_id)
                    job.last_error = ""
                    cur -= len(batch_ids)
                    continue
                except Exception as exc:
                    job.last_error = f"Batch read error: {exc}"
                    continue

                if not isinstance(msgs, list):
                    msgs = [msgs]

                for msg in msgs:
                    if job.stop_event.is_set():
                        break
                    await job.pause_event.wait()
                    if job.stop_event.is_set():
                        break

                    job.scanned += 1
                    ok_media, _reason = should_forward_shift_message(msg)
                    if not ok_media:
                        job.skipped_filter += 1
                        continue

                    job.matched += 1
                    if job.matched <= job.skip_count:
                        job.skipped_offset += 1
                        continue

                    ok_send, err = await _send_single_shift_message(bot, job, int(msg.id))
                    job.last_msg_id = int(msg.id)
                    if ok_send:
                        job.forwarded += 1
                        consecutive_errors = 0
                    else:
                        if err == "stopped":
                            break
                        if err == "CHAT_FORWARDS_RESTRICTED":
                            job.last_error = "Source channel has Protect Content enabled; forwarding is blocked by Telegram."
                            job.phase = "failed"
                            job.stop_event.set()
                            break
                        if err == "CHAT_WRITE_FORBIDDEN":
                            job.last_error = "Bot lacks permission to post messages in the target channel."
                            job.phase = "failed"
                            job.stop_event.set()
                            break
                        job.failed += 1
                        job.last_error = str(err or "Send error")
                        consecutive_errors += 1
                        if consecutive_errors >= 8:
                            job.last_error = f"Stopped after 8 consecutive errors ({err})"
                            job.phase = "failed"
                            job.stop_event.set()
                            break

                    await _maybe_refresh_ui()
                await _maybe_refresh_ui()

        if job.phase not in ("failed", "stopped"):
            job.phase = "stopped" if job.stop_event.is_set() else "completed"
        if job.phase == "completed":
            await _checkpoint_task("completed", "completed", force=True)
        elif job.phase == "stopped":
            await _checkpoint_task("cancelled", "cancelled", force=True)
        else:
            await _checkpoint_task("failed", "forwarding", force=True)
        await _emit_shift_log(bot, job.phase, job, job.last_error)
    except asyncio.CancelledError:
        job.phase = "stopped"
        await _checkpoint_task("interrupted", "forwarding", force=True)
        await _emit_shift_log(bot, "stopped", job, "Task interrupted for recovery")
        raise
    except Exception as fatal:
        job.phase = "failed"
        job.last_error = f"{type(fatal).__name__}: {fatal}"
        await _checkpoint_task("failed", "forwarding", force=True)
        await _emit_shift_log(bot, "failed", job, job.last_error)
    finally:
        if USER_ACTIVE_SHIFT.get(job.owner_id) == job.job_id:
            USER_ACTIVE_SHIFT.pop(job.owner_id, None)
        await _maybe_refresh_ui(force=True)
    try:
        return await task_repo.get_task(rec_tid)
    except Exception:
        return None


async def recover_shift_forward_task(bot: Client, doc: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    tid = str(doc.get("task_id") or "")
    uid = int(doc.get("user_id") or 0)
    params = dict(doc.get("params") or {})
    source_id = params.get("source_id")
    target_id = params.get("target_id")
    if not source_id or not target_id or not uid:
        await task_repo.update_task(tid, {"status": "failed", "last_error": "Missing source/target channel metadata"})
        return await task_repo.get_task(tid)

    engine_mode = str(params.get("engine_mode") or "bot")
    active_client: Any = bot
    session_label = str(params.get("session_label") or "MainBot")
    if engine_mode == "user_session":
        try:
            ucli, ulabel = await get_connected_user_client(uid)
            if ucli is not None:
                active_client = ucli
                session_label = ulabel or session_label
            elif not params.get("source_is_private"):
                engine_mode = "bot"
                active_client = bot
            else:
                await task_repo.update_task(tid, {"status": "failed", "last_error": "User session unavailable for private source channel"})
                return await task_repo.get_task(tid)
        except Exception:
            if params.get("source_is_private"):
                await task_repo.update_task(tid, {"status": "failed", "last_error": "User session unavailable for recovery"})
                return await task_repo.get_task(tid)
            engine_mode = "bot"
            active_client = bot

    prev_matched = int(params.get("matched") or 0)
    prev_skip = int(params.get("skip_count") or 0)
    resume_skip = max(prev_skip, prev_matched)
    job_id = str(params.get("job_id") or secrets.token_hex(4))
    status_chat = int(doc.get("status_chat_id") or doc.get("chat_id") or uid)
    job = ShiftJob(
        job_id=job_id,
        owner_id=uid,
        status_chat_id=status_chat,
        source_id=int(source_id),
        source_title=str(params.get("source_title") or source_id),
        source_is_private=bool(params.get("source_is_private", False)),
        target_id=int(target_id),
        target_title=str(params.get("target_title") or target_id),
        engine_mode=engine_mode,
        session_label=session_label,
        active_client=active_client,
        copy_mode=bool(params.get("copy_mode", True)),
        skip_count=resume_skip,
        forwarded=int(params.get("forwarded") or 0),
        last_msg_id=int(params.get("last_msg_id") or 0),
    )
    SHIFT_JOBS[job_id] = job
    USER_ACTIVE_SHIFT[uid] = job_id
    txt, kb = _render_shift_card(job)
    status_msg = None
    try:
        status_msg = await bot.send_message(
            chat_id=status_chat,
            text=f"♻️ <b>{to_smallcaps('recovering forward task')}...</b>\n\n{txt}",
            reply_markup=kb,
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception:
        status_msg = type("DummyStatus", (), {"id": int(doc.get("status_message_id") or 0), "chat": type("C", (), {"id": status_chat})()})()
    return await _run_shift_worker(bot, status_msg, job, task_id=tid, is_recovery=True)

@Client.on_message(filters.command(["forward"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def shift_forward_command(client: Client, message: Message):
    if not message.from_user:
        return await safe_reply_text(
            message,
            f"⚠️ <b>{to_smallcaps('please run /forward from your telegram user account.')}</b>",
            parse_mode=enums.ParseMode.HTML,
        )

    uid = message.from_user.id
    args = message.command[1:] if message.command else []

    if not args or len(args) < 2:
        usage = (
            f"🚀 <b>{to_smallcaps('shift pro channel forwarder')}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📌 <b>{to_smallcaps('usage')}:</b>\n"
            f"• <code>/forward &lt;source_chat_id&gt; &lt;target_chat_id&gt;</code>\n"
            f"• <code>/forward &lt;source_chat_id&gt; &lt;target_chat_id&gt; skip 25</code>\n"
            f"• <code>/forward &lt;source_chat_id&gt; &lt;target_chat_id&gt; skip documents&amp;&amp;video</code>\n"
            f"• <code>/stopforward</code> — {to_smallcaps('stop your active forward job')}\n\n"
            f"🎯 <b>{to_smallcaps('strict filter rules')}:</b>\n"
            f"• ✅ <b>{to_smallcaps('forwarded')}:</b> <code>MKV · Documents · Videos</code>\n"
            f"• 🚫 <b>{to_smallcaps('never forwarded')}:</b> <code>MP4 · MP3 · Audio · Text · Stickers</code>\n\n"
            f"🔑 <b>{to_smallcaps('dual session support (public & private channels)')}:</b>\n"
            f"• 🤖 {to_smallcaps('if bot is admin (or public source + bot admin target), uses bot session automatically.')}\n"
            f"• 👤 {to_smallcaps('otherwise uses your active session from /generate (no bot admin needed in source; your account must be a member of private source channel).')}"
            f"{format_watermark_html()}"
        )
        return await safe_reply_text(
            message,
            usage,
            parse_mode=enums.ParseMode.HTML,
            link_preview_options=make_link_preview_options(True),
        )

    active_jid = USER_ACTIVE_SHIFT.get(uid)
    if active_jid and active_jid in SHIFT_JOBS:
        existing = SHIFT_JOBS[active_jid]
        if existing.phase in ("scanning", "running", "paused", "stopping"):
            txt, kb = _render_shift_card(existing)
            return await safe_reply_text(
                message,
                f"⚠️ <b>{to_smallcaps('you already have an active forward job running!')}</b>\n\n{txt}",
                reply_markup=kb,
                parse_mode=enums.ParseMode.HTML,
                link_preview_options=make_link_preview_options(True),
            )

    src_ref, dst_ref, skip_count, copy_mode, auto_start, parse_err = parse_forward_arguments(args)
    if parse_err or src_ref is None or dst_ref is None:
        return await safe_reply_text(
            message,
            f"❌ <b>{to_smallcaps(parse_err or 'invalid arguments')}</b>\n\n"
            f"📌 <b>{to_smallcaps('example')}:</b> <code>/forward -1001234567890 -1009876543210</code>",
            parse_mode=enums.ParseMode.HTML,
        )

    status_msg = await safe_reply_text(
        message,
        f"🔎 <b>{to_smallcaps('checking channel connection & access permissions...')}</b>\n"
        f"• 📥 <b>{to_smallcaps('source')}:</b> <code>{html.escape(str(src_ref))}</code>\n"
        f"• 📤 <b>{to_smallcaps('target')}:</b> <code>{html.escape(str(dst_ref))}</code>",
        parse_mode=enums.ParseMode.HTML,
    )

    bot_src_ok, bot_src_chat, bot_src_note = await _check_bot_admin_status(client, src_ref, require_post=False)
    bot_dst_ok, bot_dst_chat, bot_dst_note = await _check_bot_admin_status(client, dst_ref, require_post=True)

    engine_mode = ""
    session_label = ""
    active_client: Any = None
    src_chat = None
    dst_chat = None
    user_check_note = ""

    if bot_src_ok and bot_dst_ok and bot_src_chat and bot_dst_chat:
        engine_mode = "bot"
        session_label = "Bot Session (Admin)"
        active_client = client
        src_chat = bot_src_chat
        dst_chat = bot_dst_chat
    else:
        try:
            user_cli = await get_connected_user_client(uid)
        except ValueError as ve:
            err_code = str(ve)
            if err_code == "NO_SESSION":
                user_check_note = "No active Telegram user session found. Run /generate to link your account."
            else:
                user_check_note = "Saved Telegram user session expired or revoked. Run /generate again."
            user_cli = None
        except Exception as e:
            user_check_note = f"User session connection failed: {e}"
            user_cli = None

        if user_cli is not None:
            usr_src_ok, usr_src_chat, usr_src_note = await _check_user_session_access(user_cli, src_ref, require_post=False)
            usr_dst_ok, usr_dst_chat, usr_dst_note = await _check_user_session_access(user_cli, dst_ref, require_post=True)
            if usr_src_ok and usr_dst_ok and usr_src_chat and usr_dst_chat:
                me = await user_cli.get_me()
                engine_mode = "user_session"
                session_label = f"User Session ({me.first_name or me.id})"
                active_client = user_cli
                src_chat = usr_src_chat
                dst_chat = usr_dst_chat
            else:
                user_check_note = f"Source: {usr_src_note} | Target: {usr_dst_note}"

    if not active_client or not src_chat or not dst_chat:
        log_action(
            "shift_check",
            user_id=uid,
            chat_id=message.chat.id,
            status="error",
            detail=f"src={src_ref} dst={dst_ref} bot=({bot_src_note};{bot_dst_note}) user=({user_check_note})",
        )
        fail_text = (
            f"❌ <b>{to_smallcaps('channel connection check failed')}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━\n"
            f"• 🤖 <b>{to_smallcaps('bot check (source)')}:</b> <code>{html.escape(bot_src_note)}</code>\n"
            f"• 🤖 <b>{to_smallcaps('bot check (target)')}:</b> <code>{html.escape(bot_dst_note)}</code>\n"
            f"• 👤 <b>{to_smallcaps('user session check')}:</b> <code>{html.escape(user_check_note or 'Not available')}</code>\n\n"
            f"💡 <b>{to_smallcaps('how to fix')}:</b>\n"
            f"1. {to_smallcaps('add the bot as admin in both source & target channels, OR')}\n"
            f"2. {to_smallcaps('link your telegram account with')} <code>/generate</code> {to_smallcaps('and make sure that account is a member of the source channel (no bot admin needed in source) and admin in the target channel.')}"
            f"{format_watermark_html()}"
        )
        return await safe_edit_message(status_msg, fail_text, parse_mode=enums.ParseMode.HTML)

    if int(src_chat.id) == int(dst_chat.id):
        return await safe_edit_message(
            status_msg,
            f"⚠️ <b>{to_smallcaps('source and target channels cannot be the same!')}</b>",
            parse_mode=enums.ParseMode.HTML,
        )

    job_id = secrets.token_hex(4)
    src_is_private = not bool(getattr(src_chat, "username", None))
    job = ShiftJob(
        job_id=job_id,
        owner_id=uid,
        status_chat_id=message.chat.id,
        source_id=int(src_chat.id),
        source_title=str(getattr(src_chat, "title", None) or src_chat.id),
        source_is_private=src_is_private,
        target_id=int(dst_chat.id),
        target_title=str(getattr(dst_chat, "title", None) or dst_chat.id),
        engine_mode=engine_mode,
        session_label=session_label,
        active_client=active_client,
        copy_mode=copy_mode,
        skip_count=skip_count,
    )
    SHIFT_JOBS[job_id] = job
    if len(SHIFT_JOBS) > 100:
        for old_id in list(SHIFT_JOBS.keys())[:-100]:
            if SHIFT_JOBS[old_id].phase in ("completed", "stopped", "failed", "ready"):
                SHIFT_JOBS.pop(old_id, None)

    log_action(
        "shift_check",
        user_id=uid,
        chat_id=job.source_id,
        status="ok",
        detail=f"job={job_id} engine={engine_mode} src={job.source_id} dst={job.target_id} skip={skip_count}",
    )

    if auto_start:
        USER_ACTIVE_SHIFT[uid] = job_id
        job.worker_task = spawn_mega_task(_run_shift_worker(client, status_msg, job), name=f"shift-{job_id}")
        return

    txt, kb = _render_shift_card(job)
    await safe_edit_message(status_msg, txt, reply_markup=kb, parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command(["stopforward"], prefixes=COMMAND_PREFIXES) & filters.incoming)
async def shift_stop_command(client: Client, message: Message):
    if not message.from_user:
        return
    uid = message.from_user.id
    jid = USER_ACTIVE_SHIFT.get(uid)
    job = SHIFT_JOBS.get(jid) if jid else None
    if not job or job.phase not in ("scanning", "running", "paused", "stopping"):
        return await safe_reply_text(
            message,
            f"ℹ️ <b>{to_smallcaps('you have no active /forward shift job running.')}</b>",
            parse_mode=enums.ParseMode.HTML,
        )
    job.phase = "stopped"
    job.stop_event.set()
    job.pause_event.set()
    if job.worker_task and not job.worker_task.done():
        job.worker_task.cancel()
    USER_ACTIVE_SHIFT.pop(uid, None)
    SHIFT_JOBS.pop(job.job_id, None)
    try:
        await task_repo.update_task(f"fwd_{job.job_id}", {"status": "cancelled", "stage": "cancelled", "last_error": "Stopped by user"})
    except Exception:
        pass
    log_action("shift_stop_cmd", user_id=uid, chat_id=job.source_id, status="ok", detail=f"job={job.job_id}")
    await safe_reply_text(
        message,
        f"🛑 <b>{to_smallcaps('shift forward job stopped!')}</b>\n"
        f"• ✅ <b>{to_smallcaps('forwarded so far')}:</b> <code>{job.forwarded}</code>",
        parse_mode=enums.ParseMode.HTML,
    )

@Client.on_callback_query(filters.regex(r"^shift\|"))
async def shift_callback_handler(client: Client, query: CallbackQuery):
    uid = query.from_user.id if query.from_user else 0
    parts = str(query.data or "").split(SHIFT_SEP)
    if len(parts) < 3:
        return await safe_answer_callback(query, "Invalid shift action.", show_alert=True)

    action, job_id = parts[1], parts[2]
    job = SHIFT_JOBS.get(job_id)

    if action == "close":
        await safe_answer_callback(query, "Closed")
        if query.message:
            try:
                await query.message.delete()
            except Exception:
                pass
        return

    if not job:
        return await safe_answer_callback(query, "Shift session expired. Run /forward again.", show_alert=True)

    if uid != job.owner_id and not is_admin_sync(uid):
        return await safe_answer_callback(query, "Only the job owner or bot admins can control this task.", show_alert=True)

    if action == "cancel":
        job.stop_event.set()
        job.pause_event.set()
        job.phase = "stopped"
        if job.worker_task and not job.worker_task.done():
            job.worker_task.cancel()
        USER_ACTIVE_SHIFT.pop(job.owner_id, None)
        SHIFT_JOBS.pop(job_id, None)
        try:
            await task_repo.update_task(f"fwd_{job_id}", {"status": "cancelled", "stage": "cancelled", "last_error": "Cancelled by user"})
        except Exception:
            pass
        await safe_answer_callback(query, f"🛑 {to_smallcaps('forward cancelled!')}", show_alert=True)
        await safe_edit_message(
            query.message,
            f"🛑 <b>{to_smallcaps('shift forward job cancelled.')}</b>{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
        )
        return

    if action == "mode" and job.phase == "ready":
        job.copy_mode = not job.copy_mode
        await safe_answer_callback(query, "Mode: Copy (No Tag)" if job.copy_mode else "Mode: Forward (With Tag)")
        txt, kb = _render_shift_card(job)
        await safe_edit_message(query.message, txt, reply_markup=kb, parse_mode=enums.ParseMode.HTML)
        return

    if action in ("skip10", "skip0") and job.phase == "ready":
        job.skip_count = (job.skip_count + 10) if action == "skip10" else 0
        await safe_answer_callback(query, f"Skip set to {job.skip_count}")
        txt, kb = _render_shift_card(job)
        await safe_edit_message(query.message, txt, reply_markup=kb, parse_mode=enums.ParseMode.HTML)
        return

    if action == "start":
        if job.phase != "ready":
            return await safe_answer_callback(query, "Job already started.", show_alert=True)
        existing_id = USER_ACTIVE_SHIFT.get(job.owner_id)
        if existing_id and existing_id != job_id and existing_id in SHIFT_JOBS:
            ex = SHIFT_JOBS[existing_id]
            if ex.phase in ("scanning", "running", "paused", "stopping"):
                return await safe_answer_callback(query, "Another forward job is already running!", show_alert=True)
        USER_ACTIVE_SHIFT[job.owner_id] = job_id
        await safe_answer_callback(query, "🚀 Forwarding started!")
        job.worker_task = spawn_mega_task(_run_shift_worker(client, query.message, job), name=f"shift-{job_id}")
        return

    if action == "pause" and job.phase in ("scanning", "running"):
        job.pause_event.clear()
        job.phase = "paused"
        log_action("shift_pause", user_id=uid, chat_id=job.source_id, status="ok", detail=f"job={job_id}")
        await safe_answer_callback(query, "⏸ Paused")
        txt, kb = _render_shift_card(job)
        await safe_edit_message(query.message, txt, reply_markup=kb, parse_mode=enums.ParseMode.HTML)
        return

    if action == "resume" and job.phase == "paused":
        job.phase = "running"
        job.pause_event.set()
        log_action("shift_resume", user_id=uid, chat_id=job.source_id, status="ok", detail=f"job={job_id}")
        await safe_answer_callback(query, "▶ Resumed")
        txt, kb = _render_shift_card(job)
        await safe_edit_message(query.message, txt, reply_markup=kb, parse_mode=enums.ParseMode.HTML)
        return

    if action == "stop":
        job.phase = "stopped"
        job.stop_event.set()
        job.pause_event.set()
        if job.worker_task and not job.worker_task.done():
            job.worker_task.cancel()
        USER_ACTIVE_SHIFT.pop(job.owner_id, None)
        SHIFT_JOBS.pop(job_id, None)
        try:
            await task_repo.update_task(f"fwd_{job_id}", {"status": "cancelled", "stage": "cancelled", "last_error": "Stopped by user"})
        except Exception:
            pass
        log_action("shift_stop", user_id=uid, chat_id=job.source_id, status="ok", detail=f"job={job_id}")
        await safe_answer_callback(query, f"🛑 {to_smallcaps('forward job stopped!')}", show_alert=True)
        txt, kb = _render_shift_card(job)
        await safe_edit_message(query.message, txt, reply_markup=kb, parse_mode=enums.ParseMode.HTML)
        return

    if action == "status":
        await safe_answer_callback(query, f"Forwarded: {job.forwarded} | Skipped: {job.skipped_filter + job.skipped_offset}")
        txt, kb = _render_shift_card(job)
        await safe_edit_message(query.message, txt, reply_markup=kb, parse_mode=enums.ParseMode.HTML)
        return

    await safe_answer_callback(query, "Unknown action")
