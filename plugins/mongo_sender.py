"""Admin-confirmed, throttled MongoDB catalog-to-channel distribution for MMW Pro Bot."""
import asyncio
from dataclasses import dataclass, field
import html
import logging
import secrets
import time
from typing import Any, Dict, List, Optional, Tuple

from pyrogram import Client, enums, filters
from pyrogram.errors import FloodWait, MediaEmpty, FileIdInvalid
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from info import ADMINS, COMMAND_PREFIXES, LOG_CHANNEL, OWNER_ID
from plugins.core_db import mongo
from plugins.core_utils import (
    humanbytes,
    log_action,
    safe_edit_text,
    safe_reply_text,
    to_smallcaps,
)
from utils import format_watermark_html, is_admin_sync

logger = logging.getLogger("MMWMongoSender")

_job: Optional["SendJob"] = None
_task: Optional[asyncio.Task] = None
_SEND_INTERVAL = 1.5  # Safe pacing interval between sends (seconds)


def _is_mongo_admin(user_id: Optional[int]) -> bool:
    if not user_id:
        return False
    try:
        uid = int(user_id)
    except (ValueError, TypeError):
        return False
    if OWNER_ID and uid == int(OWNER_ID):
        return True
    return bool(is_admin_sync(uid))


@dataclass
class SendJob:
    owner: int
    token: str
    targets: Tuple[Tuple[int, Optional[int]], ...]  # ((chat_id, optional_per_channel_limit), ...)
    limit: Optional[int]  # Optional global cap on attempted files
    source_col: str = "files"
    created: float = field(default_factory=time.monotonic)
    phase: str = "awaiting confirmation"
    attempted: int = 0
    sent: int = 0
    failed: int = 0
    skipped: int = 0
    counts: Dict[int, int] = field(default_factory=dict)
    errors: str = ""
    stop: asyncio.Event = field(default_factory=asyncio.Event)
    last_oid: str = ""
    position: int = 0
    total_available: int = 0


def _sc(text: str) -> str:
    """Apply MMW stylish smallcaps while preserving HTML tags, numbers, and commands."""
    return to_smallcaps(str(text))


async def _emit_log(
    client: Client,
    event: str,
    job: Optional[SendJob] = None,
    user_id: int = 0,
    detail: str = "",
    to_channel: bool = False,
) -> None:
    """Write structured logs to MMW action log, Python logger, and optionally LOG_CHANNEL."""
    uid = int(user_id or (job.owner if job else 0) or 0)
    clean_detail = str(detail or "").strip()
    extra: Dict[str, Any] = {}
    if job:
        extra = {
            "job_token": job.token,
            "col": job.source_col,
            "sent": job.sent,
            "failed": job.failed,
            "attempted": job.attempted,
        }
    log_action(
        action=f"mongo_sender:{event}",
        user_id=uid,
        chat_id=int(LOG_CHANNEL or 0),
        status="error" if "fail" in event or "error" in event else "ok",
        detail=clean_detail,
        extra=extra,
    )
    logger.info("[mongo_sender:%s] owner=%s %s", event, uid, clean_detail)

    if to_channel and LOG_CHANNEL:
        try:
            target_ch = int(LOG_CHANNEL)
            summary = ""
            if job:
                dest_summary = ", ".join(
                    f"<code>{cid}</code>:{job.counts.get(cid, 0)}" for cid, _ in job.targets
                )
                summary = (
                    f"\n• 🗄️ <b>{_sc('collection')}:</b> <code>{html.escape(job.source_col)}</code>"
                    f"\n• ✅ <b>{_sc('sent')}:</b> <code>{job.sent}</code>"
                    f" | ❌ <b>{_sc('failed')}:</b> <code>{job.failed}</code>"
                    f" | ⏭️ <b>{_sc('skipped')}:</b> <code>{job.skipped}</code>"
                    f"\n• 🎯 <b>{_sc('channels')}:</b> {dest_summary}"
                )
            msg = (
                f"📜 <b>{_sc('mongo sender log')} › {_sc(event)}</b>"
                f"\n• 👤 <b>{_sc('admin')}:</b> <code>{uid}</code>"
                f"{summary}"
                + (f"\n• 📝 <b>{_sc('detail')}:</b> <code>{_sc(html.escape(clean_detail[:300]))}</code>" if clean_detail else "")
            )
            await client.send_message(
                target_ch,
                msg,
                parse_mode=enums.ParseMode.HTML,
                disable_notification=True,
            )
        except Exception as log_exc:
            logger.debug("Failed sending /mongo log to LOG_CHANNEL %s: %s", LOG_CHANNEL, log_exc)


def _parse_args(command: List[str]) -> Tuple[Tuple[Tuple[int, Optional[int]], ...], Optional[int], Optional[str]]:
    targets: List[Tuple[int, Optional[int]]] = []
    total_limit: Optional[int] = None
    source_col: Optional[str] = None

    args = iter(command[1:])
    for arg in args:
        if arg == "--limit":
            value = next(args, None)
            if total_limit is not None or not value or not value.isdecimal() or int(value) < 1:
                raise ValueError("give --limit once with a positive number (e.g., --limit 150).")
            total_limit = int(value)
            continue

        if arg in ("--col", "--collection"):
            value = next(args, None)
            if not value or not value.strip():
                raise ValueError("give a valid mongodb collection name after --col (e.g., --col files).")
            source_col = value.strip()
            continue

        chat_str, sep, limit_str = arg.partition(":")
        if (
            not chat_str.startswith("-100")
            or not chat_str[1:].isdigit()
            or (sep and (not limit_str.isdecimal() or int(limit_str) < 1))
        ):
            raise ValueError(
                "use numeric channel ids like -1001234567890 or -1001234567890:100."
            )

        target_id = int(chat_str)
        if any(prev_id == target_id for prev_id, _ in targets):
            raise ValueError(f"duplicate channel id listed: {target_id}")

        targets.append((target_id, int(limit_str) if sep else None))

    if not targets or len(targets) > 10:
        raise ValueError("provide between 1 and 10 destination channel ids.")

    return tuple(targets), total_limit, source_col


def _controls(job: SendJob, *, confirm: bool = False, stop: bool = False) -> InlineKeyboardMarkup:
    rows: List[List[InlineKeyboardButton]] = [
        [InlineKeyboardButton(f"📊 {_sc('live status')}", callback_data=f"mongo:status:{job.token}")]
    ]
    if confirm:
        rows.append([
            InlineKeyboardButton(f"🚀 {_sc('start sending')}", callback_data=f"mongo:start:{job.token}"),
            InlineKeyboardButton(f"❌ {_sc('cancel')}", callback_data=f"mongo:cancel:{job.token}"),
        ])
    if stop:
        rows[0].append(InlineKeyboardButton(f"🛑 {_sc('stop job')}", callback_data=f"mongo:stop:{job.token}"))
    return InlineKeyboardMarkup(rows)


def _stats(job: SendJob) -> str:
    per_channel_lines = []
    for chat_id, quota in job.targets:
        sent_count = job.counts.get(chat_id, 0)
        quota_str = f" / {quota}" if quota is not None else ""
        per_channel_lines.append(
            f"• 📢 <code>{chat_id}</code> › <b>{sent_count}{quota_str}</b> {_sc('sent')}"
        )
    per_channel = "\n".join(per_channel_lines)

    elapsed = int(time.monotonic() - job.created)
    limit_str = f" / {job.limit}" if job.limit is not None else ""
    avail_str = f" ({_sc('catalog')}: <code>{job.total_available}</code>)" if job.total_available else ""

    text = (
        f"📦 <b>{_sc('mongo channel distributor')}</b>\n\n"
        f"• ⚡ <b>{_sc('state')}:</b> <code>{_sc(job.phase)}</code>\n"
        f"• 🗄️ <b>{_sc('collection')}:</b> <code>{html.escape(job.source_col)}</code>{avail_str}\n"
        f"• 🔄 <b>{_sc('attempted')}:</b> <code>{job.attempted}{limit_str}</code>\n"
        f"• ✅ <b>{_sc('sent')}:</b> <code>{job.sent}</code> | ❌ <b>{_sc('failed')}:</b> <code>{job.failed}</code> | ⏭️ <b>{_sc('skipped')}:</b> <code>{job.skipped}</code>\n"
        f"• ⏱️ <b>{_sc('elapsed')}:</b> <code>{elapsed}s</code>\n\n"
        f"🎯 <b>{_sc('destinations (round-robin)')}:</b>\n{per_channel}"
    )
    if job.errors:
        text += f"\n\n⚠️ <b>{_sc('note')}:</b> <code>{_sc(html.escape(job.errors))}</code>"
    text += (
        f"\n\n💾 <i>{_sc('progress saved in mongodb after each file. after restart use')} "
        f"<code>/mongo resume</code>.</i>"
        f"{format_watermark_html()}"
    )
    return text


def _get_active_db():
    if mongo.is_connected and mongo.db is not None:
        return mongo.db
    return None


def _checkpoint_col():
    db = _get_active_db()
    if db is None:
        raise RuntimeError("mongodb is not connected.")
    return db["mongo_send_jobs"]


async def _detect_catalog_collection(preferred: Optional[str] = None) -> Tuple[str, int]:
    """Find the active file collection in MMW MongoDB (`files` by default, or fallback auto-detect)."""
    db = _get_active_db()
    if db is None:
        raise RuntimeError("mongodb is not connected.")

    if preferred:
        count = await db[preferred].count_documents({"is_revoked": {"$ne": True}})
        return preferred, count

    files_count = await db["files"].count_documents({"is_revoked": {"$ne": True}})
    if files_count > 0:
        return "files", files_count

    for candidate in ("Telegram_files", "mmw_pro_data", "media", "catalog"):
        try:
            c = await db[candidate].count_documents({})
            if c > 0:
                return candidate, c
        except Exception:
            continue

    return "files", 0


async def _save_checkpoint(job: SendJob) -> None:
    doc = {
        "owner": job.owner,
        "targets": [[chat, limit] for chat, limit in job.targets],
        "limit": job.limit,
        "source_col": job.source_col,
        "phase": job.phase,
        "attempted": job.attempted,
        "sent": job.sent,
        "failed": job.failed,
        "skipped": job.skipped,
        "counts": {str(k): v for k, v in job.counts.items()},
        "last_oid": job.last_oid,
        "position": job.position,
        "updated_at": float(time.time()),
    }
    await _checkpoint_col().update_one({"_id": "active"}, {"$set": doc}, upsert=True)


def _restore_job(doc: Dict[str, Any]) -> SendJob:
    job = SendJob(
        owner=int(doc["owner"]),
        token=secrets.token_urlsafe(8),
        targets=tuple((int(chat), limit) for chat, limit in doc["targets"]),
        limit=doc.get("limit"),
        source_col=str(doc.get("source_col") or "files"),
    )
    job.attempted = int(doc.get("attempted", 0))
    job.sent = int(doc.get("sent", 0))
    job.failed = int(doc.get("failed", 0))
    job.skipped = int(doc.get("skipped", 0))
    job.counts = {int(k): int(v) for k, v in doc.get("counts", {}).items()}
    job.last_oid = str(doc.get("last_oid") or "")
    job.position = int(doc.get("position", 0))
    return job


async def _iter_mongo_catalog(col_name: str, after_oid: str = ""):
    """Stream documents deterministically by `_id` ascending, deduplicating by Telegram file_id."""
    db = _get_active_db()
    if db is None:
        return
    col = db[col_name]

    query: Dict[str, Any] = {"is_revoked": {"$ne": True}}
    if after_oid:
        try:
            from bson import ObjectId
            query["_id"] = {"$gt": ObjectId(after_oid)}
        except Exception:
            query["_id"] = {"$gt": after_oid}

    seen_media_keys = set()
    cursor = col.find(query).sort("_id", 1)
    async for doc in cursor:
        tg_fid = (
            doc.get("tg_file_id")
            or (doc.get("file_id") if str(doc.get("file_id", "")).startswith(("BQAC", "BAAC", "AwAC", "AgAC", "CQAC", "DQAC")) else None)
            or (doc.get("_id") if isinstance(doc.get("_id"), str) else None)
        )
        dedup_key = tg_fid or f"{doc.get('chat_id')}:{doc.get('message_id')}"
        if dedup_key in seen_media_keys:
            continue
        seen_media_keys.add(dedup_key)
        yield doc


def _build_caption(doc: Dict[str, Any]) -> str:
    file_name = str(doc.get("file_name") or "Media File").strip()
    file_size = int(doc.get("file_size") or 0)
    size_str = f"\n📦 <b>{_sc('size')}:</b> <code>{humanbytes(file_size)}</code>" if file_size > 0 else ""
    safe_name = html.escape(file_name)
    return f"🎬 <b>{safe_name}</b>{size_str}"[:1024]


async def _dispatch_single_doc(client: Client, chat_id: int, doc: Dict[str, Any]) -> bool:
    """
    Send a MongoDB file record to `chat_id` using the best available reference:
    1. Cached Telegram `tg_file_id` (fastest, works across channels)
    2. `copy_message` from stored `(chat_id, message_id)` in BIN_CHANNEL / source chat
    """
    caption = _build_caption(doc)

    tg_file_id = doc.get("tg_file_id")
    if not tg_file_id and isinstance(doc.get("_id"), str) and len(doc["_id"]) > 20:
        tg_file_id = doc["_id"]

    if tg_file_id:
        try:
            await client.send_cached_media(
                chat_id=chat_id,
                file_id=str(tg_file_id),
                caption=caption,
                parse_mode=enums.ParseMode.HTML,
            )
            return True
        except (MediaEmpty, FileIdInvalid):
            logger.debug("Cached tg_file_id invalid/expired for %s; falling back to copy_message", doc.get("file_id"))
        except FloodWait:
            raise
        except Exception as e:
            if not (doc.get("chat_id") and doc.get("message_id")):
                raise e
            logger.debug("send_cached_media failed (%s); trying copy_message fallback", e)

    src_chat = int(doc.get("chat_id") or 0)
    src_msg = int(doc.get("message_id") or 0)
    if src_chat and src_msg:
        await client.copy_message(
            chat_id=chat_id,
            from_chat_id=src_chat,
            message_id=src_msg,
            caption=caption,
            parse_mode=enums.ParseMode.HTML,
        )
        return True

    return False


async def _wait_or_stop(job: SendJob, seconds: float) -> None:
    try:
        await asyncio.wait_for(job.stop.wait(), timeout=seconds)
    except asyncio.TimeoutError:
        return


async def _run_send_worker(client: Client, status_msg: Message, job: SendJob) -> None:
    try:
        _, total_avail = await _detect_catalog_collection(job.source_col)
        job.total_available = total_avail
        await _save_checkpoint(job)
        await _emit_log(client, "started", job=job, user_id=job.owner, detail=f"targets={job.targets}", to_channel=True)

        consecutive_errors = 0
        last_ui_update = time.monotonic()

        async for doc in _iter_mongo_catalog(job.source_col, after_oid=job.last_oid):
            if job.stop.is_set() or (job.limit is not None and job.attempted >= job.limit):
                break

            previous_position = job.position
            chosen_chat: Optional[int] = None
            for _ in range(len(job.targets)):
                chat_id, quota = job.targets[job.position % len(job.targets)]
                job.position += 1
                if quota is None or job.counts.get(chat_id, 0) < quota:
                    chosen_chat = chat_id
                    break

            if chosen_chat is None:
                break

            job.attempted += 1
            resolved = False

            while not job.stop.is_set():
                try:
                    sent_ok = await _dispatch_single_doc(client, chosen_chat, doc)
                    if sent_ok:
                        job.sent += 1
                        job.counts[chosen_chat] = job.counts.get(chosen_chat, 0) + 1
                    else:
                        job.skipped += 1
                    consecutive_errors = 0
                    resolved = True
                    break
                except FloodWait as fw:
                    wait_sec = max(1, int(getattr(fw, "value", 5)))
                    job.errors = f"telegram floodwait: pausing {wait_sec}s..."
                    await _emit_log(client, "floodwait", job=job, user_id=job.owner, detail=f"sleep {wait_sec}s on {chosen_chat}")
                    await _wait_or_stop(job, wait_sec)
                    job.errors = ""
                except Exception as exc:
                    logger.exception("Failed sending MongoDB file %s to %s", doc.get("file_id") or doc.get("_id"), chosen_chat)
                    job.failed += 1
                    resolved = True
                    consecutive_errors += 1
                    await _emit_log(
                        client,
                        "send_error",
                        job=job,
                        user_id=job.owner,
                        detail=f"chat={chosen_chat} doc={doc.get('file_id') or doc.get('_id')} err={type(exc).__name__}: {exc}",
                    )
                    if consecutive_errors >= 5:
                        job.errors = f"stopped after 5 consecutive errors ({type(exc).__name__}). check bot admin rights."
                        job.stop.set()
                    break

            if resolved:
                job.last_oid = str(doc.get("_id", ""))
            else:
                job.attempted -= 1
                job.position = previous_position

            await _save_checkpoint(job)

            if time.monotonic() - last_ui_update >= 8.0 and not job.stop.is_set():
                last_ui_update = time.monotonic()
                try:
                    await safe_edit_text(
                        status_msg,
                        _stats(job),
                        reply_markup=_controls(job, stop=True),
                        parse_mode=enums.ParseMode.HTML,
                    )
                except Exception:
                    pass

            await _wait_or_stop(job, _SEND_INTERVAL)

        job.phase = "stopped" if job.stop.is_set() else "complete"
        await _save_checkpoint(job)
        await _emit_log(client, job.phase, job=job, user_id=job.owner, detail=job.errors or "finished", to_channel=True)

    except Exception as fatal:
        logger.exception("/mongo background worker crashed")
        job.phase = "failed"
        job.errors = f"{type(fatal).__name__}: {fatal}"
        await _emit_log(client, "worker_failed", job=job, user_id=job.owner, detail=job.errors, to_channel=True)

    try:
        await safe_edit_text(
            status_msg,
            _stats(job),
            reply_markup=_controls(job),
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception:
        logger.exception("Could not edit final /mongo status message")


@Client.on_message(filters.command("mongo", prefixes=COMMAND_PREFIXES) & filters.private & filters.incoming)
async def mongo_send_command(client: Client, message: Message):
    global _job

    if not message.from_user or not _is_mongo_admin(message.from_user.id):
        return await safe_reply_text(
            message,
            f"⛔ <b>{_sc('admins only!')}</b>{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
        )

    if _job and (
        _job.phase in ("running", "stopping")
        or (_job.phase == "awaiting confirmation" and time.monotonic() - _job.created < 600)
    ):
        return await safe_reply_text(
            message,
            f"⚠️ <b>{_sc('a /mongo job or preview is already active.')}</b>{format_watermark_html()}",
            reply_markup=_controls(_job, stop=_job.phase == "running"),
            parse_mode=enums.ParseMode.HTML,
        )

    if _get_active_db() is None:
        await _emit_log(client, "db_disconnected", user_id=message.from_user.id, detail="MONGO_URI not connected")
        return await safe_reply_text(
            message,
            f"❌ <b>{_sc('mongodb is not connected.')}</b> {_sc('set a valid')} <code>MONGO_URI</code> {_sc('to use')} <code>/mongo</code>.{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
        )

    try:
        checkpoint = await _checkpoint_col().find_one({"_id": "active"})
    except Exception as exc:
        logger.exception("Could not read /mongo checkpoint")
        await _emit_log(client, "checkpoint_error", user_id=message.from_user.id, detail=str(exc))
        return await safe_reply_text(
            message,
            f"❌ <b>{_sc('could not read the /mongo checkpoint from mongodb.')}</b>{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
        )

    sub_args = [a.lower() for a in message.command[1:]]

    if checkpoint and checkpoint.get("phase") != "complete":
        if int(checkpoint.get("owner", 0)) != message.from_user.id:
            return await safe_reply_text(
                message,
                f"⛔ <b>{_sc('another admin owns an unfinished /mongo job.')}</b> {_sc('ask them to resume or discard it.')}{format_watermark_html()}",
                parse_mode=enums.ParseMode.HTML,
            )
        if sub_args == ["discard"]:
            await _checkpoint_col().delete_one({"_id": "active"})
            await _emit_log(client, "discarded", user_id=message.from_user.id, detail="checkpoint removed", to_channel=True)
            return await safe_reply_text(
                message,
                f"🗑️ <b>{_sc('saved /mongo checkpoint discarded.')}</b> {_sc('already-sent channel posts were kept.')}{format_watermark_html()}",
                parse_mode=enums.ParseMode.HTML,
            )
        if sub_args != ["resume"]:
            return await safe_reply_text(
                message,
                f"⏸️ <b>{_sc('an unfinished /mongo job exists in mongodb.')}</b>\n"
                f"▶️ {_sc('use')} <code>/mongo resume</code> {_sc('to continue or')} <code>/mongo discard</code> {_sc('to clear it.')}"
                f"{format_watermark_html()}",
                parse_mode=enums.ParseMode.HTML,
            )
        _job = _restore_job(checkpoint)
        _, total_avail = await _detect_catalog_collection(_job.source_col)
        _job.total_available = total_avail
        await _emit_log(client, "resume_preview", job=_job, user_id=message.from_user.id)
        intro = f"🔄 <b>{_sc('resume preview')}:</b> {_sc('continuing from last saved mongodb checkpoint.')}\n"
    else:
        if sub_args in (["resume"], ["discard"]):
            return await safe_reply_text(
                message,
                f"ℹ️ <b>{_sc('no unfinished /mongo checkpoint found.')}</b>{format_watermark_html()}",
                parse_mode=enums.ParseMode.HTML,
            )
        try:
            targets, limit, requested_col = _parse_args(message.command)
            col_name, total_avail = await _detect_catalog_collection(requested_col)
        except ValueError as err:
            return await safe_reply_text(
                message,
                f"⚠️ <b>{_sc(html.escape(str(err)))}</b>\n\n"
                f"📌 <b>{_sc('usage examples')}:</b>\n"
                f"• 📢 {_sc('single channel (all files)')}:\n<code>/mongo -1001234567890</code>\n"
                f"• 🎯 {_sc('multi-channel quotas & limit')}:\n"
                f"<code>/mongo -1001234567890:100 -1009876543210:50 --limit 150</code>\n"
                f"• 🗄️ {_sc('custom collection name')}:\n"
                f"<code>/mongo -1001234567890 --col files</code>"
                f"{format_watermark_html()}",
                parse_mode=enums.ParseMode.HTML,
            )

        if total_avail == 0:
            return await safe_reply_text(
                message,
                f"📭 <b>{_sc('no sendable files found in mongodb collection')}</b> <code>{html.escape(col_name)}</code>.{format_watermark_html()}",
                parse_mode=enums.ParseMode.HTML,
            )

        _job = SendJob(
            owner=message.from_user.id,
            token=secrets.token_urlsafe(8),
            targets=targets,
            limit=limit,
            source_col=col_name,
            total_available=total_avail,
        )
        await _emit_log(client, "preview", job=_job, user_id=message.from_user.id, detail=f"targets={targets} limit={limit}")
        intro = f"📋 <b>{_sc('distribution preview')}:</b> {_sc('files are sent once each in round-robin order across channels.')}\n"

    return await safe_reply_text(
        message,
        f"{intro}🛡️ <i>{_sc('ensure the bot is an admin with post messages permission in every target channel.')}</i>\n\n"
        f"{_stats(_job)}\n\n⏳ <b>{_sc('confirm within 10 minutes to start.')}</b>",
        reply_markup=_controls(_job, confirm=True),
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_callback_query(filters.regex(r"^mongo:(start|cancel|status|stop):"))
async def handle_mongo_callback(client: Client, query: CallbackQuery):
    global _task
    parts = (query.data or "").split(":", 2)
    job = _job

    if (
        len(parts) != 3
        or parts[1] not in ("start", "cancel", "status", "stop")
        or not job
        or not query.message
        or query.message.chat.type != enums.ChatType.PRIVATE
        or not query.from_user
        or not _is_mongo_admin(query.from_user.id)
        or query.from_user.id != job.owner
        or parts[2] != job.token
    ):
        return await query.answer(f"⛔ {_sc('this /mongo session is invalid or belongs to another admin.')}", show_alert=True)

    action = parts[1]

    if action == "status":
        await query.answer(f"📊 {_sc('fetching live status...')}")
        return await safe_reply_text(
            query.message,
            _stats(job),
            reply_markup=_controls(job, stop=job.phase == "running"),
            parse_mode=enums.ParseMode.HTML,
        )

    if action == "stop":
        if job.phase == "running":
            job.phase = "stopping"
            job.stop.set()
            await _emit_log(client, "stop_requested", job=job, user_id=query.from_user.id)
        return await query.answer(f"🛑 {_sc('stopping job after current file...')}", show_alert=True)

    if job.phase != "awaiting confirmation" or time.monotonic() - job.created >= 600:
        return await query.answer(f"⏳ {_sc('preview expired or already started. run /mongo again.')}", show_alert=True)

    if action == "cancel":
        job.phase = "canceled"
        await _emit_log(client, "canceled", job=job, user_id=query.from_user.id, to_channel=True)
        await query.answer(f"❌ {_sc('canceled!')}")
        return await safe_edit_text(
            query.message,
            f"❌ <b>{_sc('/mongo job canceled. no files were sent.')}</b>{format_watermark_html()}",
            parse_mode=enums.ParseMode.HTML,
        )

    job.phase = "running"
    try:
        await query.answer(f"🚀 {_sc('sending started!')}")
        await safe_edit_text(
            query.message,
            _stats(job),
            reply_markup=_controls(job, stop=True),
            parse_mode=enums.ParseMode.HTML,
        )
    finally:
        _task = asyncio.create_task(_run_send_worker(client, query.message, job), name="mmw-mongo-sender")
