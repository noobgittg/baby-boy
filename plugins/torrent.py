import asyncio
import html
import os
import secrets
import shutil
import time
from typing import Any, Dict, List, Optional, Tuple

from pyrogram import Client, enums, filters
from pyrogram.errors import FloodWait
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

from config import Config
from info import COMMAND_PREFIXES
from plugins.core_services import get_media_attributes, resolve_thumbnail
from plugins.core_utils import (
    clean_temp_files,
    execute_with_floodwait,
    format_watermark,
    humanbytes,
    log_action,
    logger,
    progress_for_pyrogram,
    render_progress_bar,
    safe_edit_text,
    safe_reply_text,
    safe_send_document,
    sanitize_filename,
    time_formatter,
    to_smallcaps,
)

try:
    import libtorrent as lt
except ImportError:
    lt = None

MAX_TG_UPLOAD_BYTES = 12000 * 1024 * 1024
TORRENT_METADATA_TIMEOUT_SEC = 120
TORRENT_STALL_TIMEOUT_SEC = 240
TORRENT_POLL_INTERVAL_SEC = 2.0

VIDEO_EXTENSIONS = {
    ".mkv", ".mp4", ".avi", ".mov", ".webm", ".m4v", ".flv",
    ".ts", ".m2ts", ".wmv", ".mpg", ".mpeg", ".3gp", ".ogv",
}
AUDIO_EXTENSIONS = {
    ".mp3", ".flac", ".aac", ".m4a", ".wav", ".ogg", ".opus", ".wma", ".alac",
}
IMAGE_EXTENSIONS = {
    ".jpg", ".jpeg", ".png", ".webp", ".bmp", ".gif",
}
JUNK_EXTENSIONS = {
    ".nfo", ".sfv", ".md5", ".sha1", ".url", ".lnk", ".part", ".!ut",
}

_ACTIVE_TORRENT_TASKS: Dict[str, Dict[str, Any]] = {}
_TORRENT_SEMAPHORE = asyncio.Semaphore(max(1, min(4, int(getattr(Config, "MAX_CONCURRENT_TASKS", 4) or 4))))
_LT_SESSION: Any = None
_LT_SESSION_LOCK = asyncio.Lock()


def _is_torrent_document(msg: Optional[Message]) -> bool:
    if not msg or not getattr(msg, "document", None):
        return False
    doc = msg.document
    fname = str(getattr(doc, "file_name", "") or "").lower().strip()
    mime = str(getattr(doc, "mime_type", "") or "").lower().strip()
    return fname.endswith(".torrent") or mime == "application/x-bittorrent"


def _extract_magnet_link(text: Optional[str]) -> str:
    if not text:
        return ""
    for token in str(text).split():
        cleaned = token.strip().strip("<>\"'")
        if cleaned.lower().startswith("magnet:?"):
            return cleaned
    return ""


def _create_lt_session() -> Any:
    settings = {
        "user_agent": "MMWProTorrent/2.1",
        "listen_interfaces": "0.0.0.0:6881,[::]:6881",
        "enable_dht": True,
        "enable_lsd": True,
        "enable_upnp": True,
        "enable_natpmp": True,
        "announce_to_all_trackers": True,
        "announce_to_all_tiers": True,
        "connections_limit": 200,
        "active_downloads": 8,
        "active_seeds": 0,
        "active_limit": 12,
        "download_rate_limit": 0,
        "upload_rate_limit": 0,
        "dht_bootstrap_nodes": (
            "router.bittorrent.com:6881,"
            "router.utorrent.com:6881,"
            "dht.transmissionbt.com:6881,"
            "dht.aelitis.com:6881"
        ),
    }
    ses = lt.session(settings)
    try:
        ses.start_dht()
    except Exception:
        pass
    return ses


async def _get_lt_session() -> Any:
    global _LT_SESSION
    async with _LT_SESSION_LOCK:
        if _LT_SESSION is None:
            _LT_SESSION = await asyncio.to_thread(_create_lt_session)
        return _LT_SESSION


def _add_torrent_sync(ses: Any, save_dir: str, torrent_path: str = "", magnet_uri: str = "") -> Any:
    params = lt.add_torrent_params()
    if torrent_path:
        info = lt.torrent_info(torrent_path)
        params.ti = info
    elif magnet_uri:
        params = lt.parse_magnet_uri(magnet_uri)
    else:
        raise ValueError("Missing torrent file path or magnet link")
    params.save_path = save_dir
    params.storage_mode = lt.storage_mode_t.storage_mode_sparse
    return ses.add_torrent(params)


def _remove_torrent_sync(ses: Any, handle: Any) -> None:
    if ses is None or handle is None:
        return
    try:
        if handle.is_valid():
            ses.remove_torrent(handle)
    except Exception:
        pass


def _collect_downloaded_files(root_dir: str) -> List[str]:
    found: List[str] = []
    for dirpath, _, filenames in os.walk(root_dir):
        for fn in sorted(filenames):
            if fn.endswith(".torrent") or fn.startswith(".pad"):
                continue
            full = os.path.join(dirpath, fn)
            try:
                if os.path.isfile(full) and os.path.getsize(full) > 0:
                    found.append(full)
            except OSError:
                continue
    if not found:
        return []
    primary = [
        p for p in found
        if os.path.splitext(p)[1].lower() not in JUNK_EXTENSIONS
        and not os.path.basename(p).lower().startswith("sample")
    ]
    selected = primary if primary else found
    selected.sort(key=lambda p: (
        0 if os.path.splitext(p)[1].lower() in VIDEO_EXTENSIONS else (
            1 if os.path.splitext(p)[1].lower() in AUDIO_EXTENSIONS else 2
        ),
        -os.path.getsize(p),
    ))
    return selected


def _format_speed_mbps(bytes_per_sec: float) -> str:
    mb_s = max(0.0, float(bytes_per_sec or 0.0)) / (1024.0 * 1024.0)
    return f"{mb_s:.2f} MB/s"


def _build_cancel_markup(task_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                f"❌ {to_smallcaps('cancel torrent')}",
                callback_data=f"tor_cancel|{task_id}",
            )
        ]
    ])


async def _run_aria2_fallback(
    source: str,
    save_dir: str,
    status_msg: Message,
    task_id: str,
    cancel_event: asyncio.Event,
) -> bool:
    aria2_bin = shutil.which("aria2c")
    if not aria2_bin:
        return False
    cmd = [
        aria2_bin,
        "--seed-time=0",
        "--max-overall-upload-limit=1K",
        "--bt-stop-timeout=180",
        "--summary-interval=5",
        "--dir", save_dir,
        source,
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    start_ts = time.monotonic()
    last_edit = 0.0
    try:
        while proc.returncode is None:
            if cancel_event.is_set():
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    proc.kill()
                return False
            now = time.monotonic()
            if now - last_edit >= max(4.0, float(getattr(Config, "PROGRESS_EDIT_MIN_INTERVAL_SEC", 4.0))):
                elapsed = time_formatter(seconds=int(now - start_ts))
                await safe_edit_text(
                    status_msg,
                    f"⚡ <b>{to_smallcaps('downloading torrent via aria2')}</b>\n\n"
                    f"⏱ <b>{to_smallcaps('elapsed')}</b> : <code>{elapsed}</code>\n"
                    f"📦 <b>{to_smallcaps('status')}</b> : <code>{to_smallcaps('fetching files...')}</code>"
                    f"{format_watermark()}",
                    parse_mode=enums.ParseMode.HTML,
                    reply_markup=_build_cancel_markup(task_id),
                )
                last_edit = now
            try:
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            except asyncio.TimeoutError:
                continue
        return proc.returncode == 0
    finally:
        if proc.returncode is None:
            try:
                proc.kill()
            except Exception:
                pass


async def _download_with_libtorrent(
    save_dir: str,
    status_msg: Message,
    task_id: str,
    cancel_event: asyncio.Event,
    torrent_path: str = "",
    magnet_uri: str = "",
) -> Tuple[bool, str, str]:
    ses = await _get_lt_session()
    handle = await asyncio.to_thread(_add_torrent_sync, ses, save_dir, torrent_path, magnet_uri)
    edit_interval = max(4.0, float(getattr(Config, "PROGRESS_EDIT_MIN_INTERVAL_SEC", 4.0)))
    last_edit = 0.0
    start_mono = time.monotonic()
    last_progress_mono = start_mono
    last_bytes = 0
    torrent_name = "Torrent"

    try:
        while True:
            if cancel_event.is_set():
                return False, torrent_name, "cancelled"

            st = await asyncio.to_thread(handle.status)
            has_meta = bool(getattr(st, "has_metadata", False))
            if getattr(st, "name", ""):
                torrent_name = str(st.name)

            now = time.monotonic()
            if not has_meta:
                if now - start_mono > TORRENT_METADATA_TIMEOUT_SEC:
                    return False, torrent_name, "metadata_timeout"
                if now - last_edit >= edit_interval:
                    elapsed = time_formatter(seconds=int(now - start_mono))
                    await safe_edit_text(
                        status_msg,
                        f"🔍 <b>{to_smallcaps('fetching torrent metadata')}</b>\n\n"
                        f"📁 <b>{to_smallcaps('name')}</b> : <code>{html.escape(torrent_name[:80])}</code>\n"
                        f"👥 <b>{to_smallcaps('peers')}</b> : <code>{int(getattr(st, 'num_peers', 0))}</code>\n"
                        f"⏱ <b>{to_smallcaps('elapsed')}</b> : <code>{elapsed}</code>"
                        f"{format_watermark()}",
                        parse_mode=enums.ParseMode.HTML,
                        reply_markup=_build_cancel_markup(task_id),
                    )
                    last_edit = now
                await asyncio.sleep(TORRENT_POLL_INTERVAL_SEC)
                continue

            total_wanted = int(getattr(st, "total_wanted", 0) or 0)
            total_done = int(getattr(st, "total_wanted_done", 0) or 0)
            dl_rate = float(getattr(st, "download_rate", 0.0) or 0.0)
            pct = float(getattr(st, "progress", 0.0) or 0.0) * 100.0
            peers = int(getattr(st, "num_peers", 0) or 0)
            seeds = int(getattr(st, "num_seeds", 0) or 0)
            is_finished = bool(getattr(st, "is_seeding", False) or getattr(st, "is_finished", False))

            if total_done > last_bytes or dl_rate > 0:
                last_bytes = total_done
                last_progress_mono = now
            elif (now - last_progress_mono) > TORRENT_STALL_TIMEOUT_SEC:
                return False, torrent_name, "stalled"

            if is_finished or (total_wanted > 0 and total_done >= total_wanted and pct >= 99.99):
                return True, torrent_name, "completed"

            if now - last_edit >= edit_interval:
                bar = render_progress_bar(pct, width=10)
                eta_sec = int((total_wanted - total_done) / dl_rate) if (dl_rate > 0 and total_wanted > total_done) else 0
                eta_str = time_formatter(seconds=eta_sec) if eta_sec > 0 else "—"
                await safe_edit_text(
                    status_msg,
                    f"📥 <b>{to_smallcaps('downloading torrent')}</b>\n\n"
                    f"📁 <b>{to_smallcaps('name')}</b> : <code>{html.escape(torrent_name[:80])}</code>\n"
                    f"📊 <b>{to_smallcaps('progress')}</b> : <code>[{bar}] {pct:.1f}%</code>\n"
                    f"💾 <b>{to_smallcaps('size')}</b> : <code>{humanbytes(total_done)} / {humanbytes(total_wanted)}</code>\n"
                    f"⚡ <b>{to_smallcaps('speed')}</b> : <code>{_format_speed_mbps(dl_rate)}</code>\n"
                    f"👥 <b>{to_smallcaps('peers / seeds')}</b> : <code>{peers} / {seeds}</code>\n"
                    f"⏱ <b>{to_smallcaps('eta')}</b> : <code>{eta_str}</code>"
                    f"{format_watermark()}",
                    parse_mode=enums.ParseMode.HTML,
                    reply_markup=_build_cancel_markup(task_id),
                )
                last_edit = now

            await asyncio.sleep(TORRENT_POLL_INTERVAL_SEC)
    finally:
        await asyncio.to_thread(_remove_torrent_sync, ses, handle)


async def _upload_original_file(
    client: Client,
    chat_id: int,
    reply_to_id: int,
    file_path: str,
    status_msg: Message,
    index: int,
    total_files: int,
) -> bool:
    file_name = sanitize_filename(os.path.basename(file_path))
    file_size = os.path.getsize(file_path)
    ext = os.path.splitext(file_name)[1].lower()
    caption = (
        f"📁 <b><code>{html.escape(file_name)}</code></b>\n"
        f"💾 <b>{to_smallcaps('size')}</b> : <code>{humanbytes(file_size)}</code> │ "
        f"📦 <b>{to_smallcaps('file')}</b> : <code>{index}/{total_files}</code>"
        f"{format_watermark()}"
    )
    ud_type = f"📤 {to_smallcaps('uploading')} ({index}/{total_files}) : {file_name[:32]}"
    start_ts = time.time()

    if ext in VIDEO_EXTENSIONS:
        duration, width, height = 0, 0, 0
        thumb_path = None
        try:
            attrs = await get_media_attributes(file_path)
            if isinstance(attrs, dict):
                duration = int(attrs.get("duration", 0) or 0)
                width = int(attrs.get("width", 0) or 0)
                height = int(attrs.get("height", 0) or 0)
            elif isinstance(attrs, (tuple, list)) and len(attrs) >= 3:
                duration, width, height = int(attrs[0] or 0), int(attrs[1] or 0), int(attrs[2] or 0)
        except Exception:
            pass
        try:
            thumb_path = await resolve_thumbnail(client, None, file_path)
        except Exception:
            thumb_path = None
        try:
            await execute_with_floodwait(
                client.send_video,
                chat_id=chat_id,
                video=file_path,
                caption=caption,
                parse_mode=enums.ParseMode.HTML,
                file_name=file_name,
                duration=duration,
                width=width,
                height=height,
                thumb=thumb_path,
                supports_streaming=True,
                reply_to_message_id=reply_to_id,
                progress=progress_for_pyrogram,
                progress_args=(ud_type, status_msg, start_ts),
            )
            return True
        except Exception as vid_err:
            logger.warning("send_video fallback to document for %s: %s", file_name, vid_err)
        finally:
            if thumb_path and os.path.isfile(thumb_path):
                clean_temp_files(thumb_path)

    if ext in AUDIO_EXTENSIONS:
        try:
            await execute_with_floodwait(
                client.send_audio,
                chat_id=chat_id,
                audio=file_path,
                caption=caption,
                parse_mode=enums.ParseMode.HTML,
                file_name=file_name,
                reply_to_message_id=reply_to_id,
                progress=progress_for_pyrogram,
                progress_args=(ud_type, status_msg, start_ts),
            )
            return True
        except Exception as aud_err:
            logger.warning("send_audio fallback to document for %s: %s", file_name, aud_err)

    await safe_send_document(
        client,
        chat_id=chat_id,
        document=file_path,
        caption=caption,
        parse_mode=enums.ParseMode.HTML,
        file_name=file_name,
        reply_to_message_id=reply_to_id,
        progress=progress_for_pyrogram,
        progress_args=(ud_type, status_msg, start_ts),
    )
    return True


@Client.on_callback_query(filters.regex(r"^tor_cancel\|([A-Za-z0-9_-]+)$"))
async def torrent_cancel_callback(client: Client, query: CallbackQuery):
    task_id = query.matches[0].group(1)
    task_info = _ACTIVE_TORRENT_TASKS.get(task_id)
    if not task_info:
        return await query.answer(f"⚠️ {to_smallcaps('torrent task already finished or expired!')}", show_alert=True)
    uid = getattr(query.from_user, "id", 0) or 0
    if uid != task_info.get("user_id") and uid not in Config.ADMINS:
        return await query.answer(f"🚫 {to_smallcaps('only the task owner or admin can cancel this!')}", show_alert=True)
    task_info["cancel_event"].set()
    await query.answer(f"🛑 {to_smallcaps('cancelling torrent download...')}", show_alert=True)


@Client.on_message(filters.command(["torrent", "leech", "t2f"], prefixes=COMMAND_PREFIXES))
async def torrent_to_file_handler(client: Client, message: Message):
    user_id = getattr(message.from_user, "id", 0) or 0
    chat_id = message.chat.id
    replied = message.reply_to_message

    torrent_msg = replied if _is_torrent_document(replied) else (_is_torrent_document(message) and message or None)
    magnet_uri = ""
    if not torrent_msg:
        if len(message.command) > 1:
            magnet_uri = _extract_magnet_link(message.text)
        if not magnet_uri and replied:
            magnet_uri = _extract_magnet_link(replied.text or replied.caption)

    if not torrent_msg and not magnet_uri:
        return await safe_reply_text(
            message,
            f"📥 <b>{to_smallcaps('torrent to original file downloader')}</b>\n\n"
            f"• <b>{to_smallcaps('usage')}</b> : {to_smallcaps('reply to any')} <code>.torrent</code> {to_smallcaps('file with')} <code>/torrent</code> {to_smallcaps('or')} <code>/leech</code>\n"
            f"• <b>{to_smallcaps('magnet')}</b> : <code>/torrent magnet:?xt=...</code>\n"
            f"• <b>{to_smallcaps('output')}</b> : {to_smallcaps('downloads and uploads original')} <code>.mkv, .mp4, .mp3, .avi</code> {to_smallcaps('and other files')}"
            f"{format_watermark()}",
            parse_mode=enums.ParseMode.HTML,
        )

    if lt is None and not shutil.which("aria2c"):
        return await safe_reply_text(
            message,
            f"⚠️ <b>{to_smallcaps('torrent engine not installed')}</b>\n\n"
            f"• {to_smallcaps('please install')} <code>libtorrent</code> {to_smallcaps('from')} <code>requirements.txt</code> {to_smallcaps('and restart the bot.')}"
            f"{format_watermark()}",
            parse_mode=enums.ParseMode.HTML,
        )

    task_id = secrets.token_hex(6)
    work_dir = os.path.join(Config.DOWNLOAD_DIR, f"torrent_{task_id}")
    os.makedirs(work_dir, exist_ok=True)
    cancel_event = asyncio.Event()
    _ACTIVE_TORRENT_TASKS[task_id] = {
        "user_id": user_id,
        "chat_id": chat_id,
        "cancel_event": cancel_event,
        "started_at": time.time(),
    }

    status_msg = await safe_reply_text(
        message,
        f"⏳ <b>{to_smallcaps('preparing torrent download...')}</b>\n\n"
        f"• <b>{to_smallcaps('task id')}</b> : <code>{task_id}</code>"
        f"{format_watermark()}",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=_build_cancel_markup(task_id),
    )

    try:
        async with _TORRENT_SEMAPHORE:
            torrent_path = ""
            if torrent_msg:
                torrent_path = os.path.join(work_dir, f"{task_id}.torrent")
                downloaded_t = await execute_with_floodwait(
                    client.download_media,
                    torrent_msg,
                    file_name=torrent_path,
                )
                if not downloaded_t or not os.path.isfile(downloaded_t):
                    await safe_edit_text(
                        status_msg,
                        f"❌ <b>{to_smallcaps('failed to download the .torrent file from telegram.')}</b>"
                        f"{format_watermark()}",
                        parse_mode=enums.ParseMode.HTML,
                    )
                    return
                torrent_path = downloaded_t

            if lt is not None:
                ok, torrent_name, reason = await _download_with_libtorrent(
                    save_dir=work_dir,
                    status_msg=status_msg,
                    task_id=task_id,
                    cancel_event=cancel_event,
                    torrent_path=torrent_path,
                    magnet_uri=magnet_uri,
                )
            else:
                torrent_name = os.path.basename(torrent_path) if torrent_path else "Magnet"
                ok = await _run_aria2_fallback(
                    source=torrent_path or magnet_uri,
                    save_dir=work_dir,
                    status_msg=status_msg,
                    task_id=task_id,
                    cancel_event=cancel_event,
                )
                reason = "completed" if ok else ("cancelled" if cancel_event.is_set() else "failed")

            if not ok:
                reason_map = {
                    "cancelled": to_smallcaps("torrent download cancelled by user."),
                    "metadata_timeout": to_smallcaps("timed out while fetching torrent metadata (no active peers)."),
                    "stalled": to_smallcaps("torrent download stalled with 0 MB/s speed (no active seeds)."),
                }
                err_txt = reason_map.get(reason, to_smallcaps("torrent download failed."))
                await safe_edit_text(
                    status_msg,
                    f"❌ <b>{err_txt}</b>"
                    f"{format_watermark()}",
                    parse_mode=enums.ParseMode.HTML,
                )
                log_action("torrent_download", user_id=user_id, chat_id=chat_id, status="failed", detail=f"{torrent_name} ({reason})")
                return

            files = _collect_downloaded_files(work_dir)
            if not files:
                await safe_edit_text(
                    status_msg,
                    f"⚠️ <b>{to_smallcaps('no downloadable media or files were found inside this torrent.')}</b>"
                    f"{format_watermark()}",
                    parse_mode=enums.ParseMode.HTML,
                )
                return

            uploaded_count = 0
            skipped_oversize: List[str] = []
            reply_anchor = replied.id if replied else message.id

            for idx, fpath in enumerate(files, 1):
                if cancel_event.is_set():
                    break
                fsize = os.path.getsize(fpath)
                fname = os.path.basename(fpath)
                if fsize > MAX_TG_UPLOAD_BYTES:
                    skipped_oversize.append(f"{fname} ({humanbytes(fsize)})")
                    continue
                await safe_edit_text(
                    status_msg,
                    f"📤 <b>{to_smallcaps('uploading original file')} ({idx}/{len(files)})</b>\n\n"
                    f"📁 <b>{to_smallcaps('file')}</b> : <code>{html.escape(fname[:80])}</code>\n"
                    f"💾 <b>{to_smallcaps('size')}</b> : <code>{humanbytes(fsize)}</code>"
                    f"{format_watermark()}",
                    parse_mode=enums.ParseMode.HTML,
                )
                try:
                    await _upload_original_file(
                        client=client,
                        chat_id=chat_id,
                        reply_to_id=reply_anchor,
                        file_path=fpath,
                        status_msg=status_msg,
                        index=idx,
                        total_files=len(files),
                    )
                    uploaded_count += 1
                except FloodWait as fw:
                    await asyncio.sleep(max(1, int(getattr(fw, "value", 1) or 1)))
                    await _upload_original_file(
                        client=client,
                        chat_id=chat_id,
                        reply_to_id=reply_anchor,
                        file_path=fpath,
                        status_msg=status_msg,
                        index=idx,
                        total_files=len(files),
                    )
                    uploaded_count += 1
                except Exception as up_err:
                    logger.exception("Torrent upload failed for %s: %s", fname, up_err)

            summary_lines = [
                f"✅ <b>{to_smallcaps('torrent completed!')}</b>",
                "",
                f"📁 <b>{to_smallcaps('torrent')}</b> : <code>{html.escape(torrent_name[:80])}</code>",
                f"📤 <b>{to_smallcaps('uploaded')}</b> : <code>{uploaded_count}/{len(files)}</code>",
            ]
            if skipped_oversize:
                skipped_preview = ", ".join(html.escape(x) for x in skipped_oversize[:5])
                summary_lines.append(
                    f"⚠️ <b>{to_smallcaps('skipped (>2gb telegram limit)')}</b> : <code>{skipped_preview}</code>"
                )
            await safe_edit_text(
                status_msg,
                "\n".join(summary_lines) + format_watermark(),
                parse_mode=enums.ParseMode.HTML,
            )
            log_action(
                "torrent_download",
                user_id=user_id,
                chat_id=chat_id,
                status="ok",
                detail=f"{torrent_name} uploaded={uploaded_count}/{len(files)}",
            )
    except Exception as exc:
        logger.exception("Torrent handler error: %s", exc)
        log_action("torrent_download", user_id=user_id, chat_id=chat_id, status="error", detail=str(exc)[:180])
        await safe_edit_text(
            status_msg,
            f"❌ <b>{to_smallcaps('torrent processing error')}</b>\n\n"
            f"<code>{html.escape(str(exc)[:220])}</code>"
            f"{format_watermark()}",
            parse_mode=enums.ParseMode.HTML,
        )
    finally:
        _ACTIVE_TORRENT_TASKS.pop(task_id, None)
        clean_temp_files(work_dir)
