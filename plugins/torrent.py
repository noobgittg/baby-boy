import asyncio
import html
import math
import os
import secrets
import shutil
import time
from typing import Any, Dict, List, Optional, Tuple

from pyrogram import Client, enums, filters
from pyrogram.errors import FloodWait
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

try:
    from pyrogram.types import ReplyParameters
except ImportError:
    ReplyParameters = None

from config import Config
from info import COMMAND_PREFIXES
from plugins.core_services import FFMPEG_BIN, get_media_attributes, resolve_thumbnail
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

TG_PART_SIZE_BYTES = 1900 * 1024 * 1024
TG_HARD_PART_LIMIT = 1980 * 1024 * 1024
TG_RETRY_PART_BYTES = 1800 * 1024 * 1024
SPLIT_IO_CHUNK_BYTES = 4 * 1024 * 1024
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


def _make_reply_kwargs(reply_to_id: Optional[int]) -> Dict[str, Any]:
    if not reply_to_id:
        return {}
    if ReplyParameters is not None:
        return {"reply_parameters": ReplyParameters(message_id=int(reply_to_id))}
    return {"reply_to_message_id": int(reply_to_id)}


def _is_size_limit_error(err: BaseException) -> bool:
    msg = str(err or "").lower()
    return (
        "bigger than" in msg
        or "2000 mib" in msg
        or "4000 mib" in msg
        or "file_parts_invalid" in msg
        or "entity_too_large" in msg
    )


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
    for dirpath, dirnames, filenames in os.walk(root_dir):
        dirnames[:] = [d for d in dirnames if not d.startswith("_split_parts")]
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


def _split_binary_parts_sync(file_path: str, out_dir: str, part_size_bytes: int = TG_PART_SIZE_BYTES) -> List[str]:
    os.makedirs(out_dir, exist_ok=True)
    base_name = sanitize_filename(os.path.basename(file_path))
    safe_part_bytes = max(1024, min(int(part_size_bytes), TG_HARD_PART_LIMIT))
    parts: List[str] = []
    part_idx = 1
    with open(file_path, "rb") as src:
        while True:
            remaining = safe_part_bytes
            chunk = src.read(min(SPLIT_IO_CHUNK_BYTES, remaining))
            if not chunk:
                break
            part_path = os.path.join(out_dir, f"{base_name}.{part_idx:03d}")
            with open(part_path, "wb") as dst:
                while chunk:
                    dst.write(chunk)
                    remaining -= len(chunk)
                    if remaining <= 0:
                        break
                    chunk = src.read(min(SPLIT_IO_CHUNK_BYTES, remaining))
            parts.append(part_path)
            part_idx += 1
    return parts


async def _split_video_lossless(
    file_path: str,
    out_dir: str,
    part_size_bytes: int = TG_PART_SIZE_BYTES,
) -> List[str]:
    ffmpeg_bin = FFMPEG_BIN if shutil.which(str(FFMPEG_BIN or "")) else shutil.which("ffmpeg")
    if not ffmpeg_bin:
        return []
    file_size = os.path.getsize(file_path)
    attrs = await get_media_attributes(file_path)
    duration = int(getattr(attrs, "duration", 0) or (attrs.get("duration", 0) if isinstance(attrs, dict) else 0) or 0)
    if duration <= 10 or file_size <= part_size_bytes:
        return []

    os.makedirs(out_dir, exist_ok=True)
    stem, ext = os.path.splitext(sanitize_filename(os.path.basename(file_path)))
    ext = ext.lower() or ".mkv"
    safe_target = int(min(part_size_bytes, TG_HARD_PART_LIMIT) * 0.88)
    est_parts = max(2, int(math.ceil(file_size / float(safe_target))))
    seg_time = max(30, int(duration // est_parts))
    pattern = os.path.join(out_dir, f"{stem}.Part%02d{ext}")

    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel", "error",
        "-y",
        "-i", file_path,
        "-c", "copy",
        "-map", "0",
        "-f", "segment",
        "-segment_time", str(seg_time),
        "-segment_start_number", "1",
        "-reset_timestamps", "1",
        pattern,
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    _, stderr_bytes = await proc.communicate()
    if proc.returncode != 0:
        logger.warning("Lossless video split failed (%s), using binary parts", stderr_bytes.decode("utf-8", errors="ignore")[:160])
        clean_temp_files(out_dir)
        return []

    produced = sorted(
        os.path.join(out_dir, fn)
        for fn in os.listdir(out_dir)
        if fn.startswith(f"{stem}.Part") and os.path.isfile(os.path.join(out_dir, fn))
    )
    if not produced or any(os.path.getsize(p) <= 0 or os.path.getsize(p) > TG_HARD_PART_LIMIT for p in produced):
        clean_temp_files(out_dir)
        return []
    return produced


async def _prepare_upload_parts(
    file_path: str,
    split_root: str,
    part_size_bytes: int = TG_PART_SIZE_BYTES,
) -> Tuple[List[str], bool]:
    file_size = os.path.getsize(file_path)
    hard_cap = min(int(part_size_bytes), TG_HARD_PART_LIMIT)
    if file_size <= hard_cap:
        return [file_path], False

    ext = os.path.splitext(file_path)[1].lower()
    part_dir = os.path.join(split_root, f"parts_{secrets.token_hex(4)}")
    if ext in VIDEO_EXTENSIONS:
        video_parts = await _split_video_lossless(file_path, part_dir, part_size_bytes=hard_cap)
        if video_parts:
            return video_parts, True

    binary_parts = await asyncio.to_thread(_split_binary_parts_sync, file_path, part_dir, hard_cap)
    return binary_parts, True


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


async def _upload_single_path(
    client: Client,
    chat_id: int,
    reply_to_id: int,
    file_path: str,
    status_msg: Message,
    label_index: str,
    part_label: str = "",
) -> bool:
    file_name = sanitize_filename(os.path.basename(file_path))
    file_size = os.path.getsize(file_path)
    if file_size > TG_HARD_PART_LIMIT:
        raise ValueError(f"File exceeds safe Telegram chunk size ({file_size} bytes)")
    ext = os.path.splitext(file_name)[1].lower()
    part_line = f" │ 🧩 <b>{to_smallcaps('part')}</b> : <code>{part_label}</code>" if part_label else ""
    caption = (
        f"📁 <b><code>{html.escape(file_name)}</code></b>\n"
        f"💾 <b>{to_smallcaps('size')}</b> : <code>{humanbytes(file_size)}</code> │ "
        f"📦 <b>{to_smallcaps('file')}</b> : <code>{label_index}</code>{part_line}"
        f"{format_watermark()}"
    )
    ud_type = f"📤 {to_smallcaps('uploading')} ({label_index}) : {file_name[:32]}"
    start_ts = time.time()
    reply_kw = _make_reply_kwargs(reply_to_id)

    if ext in VIDEO_EXTENSIONS:
        duration, width, height = 0, 0, 0
        thumb_path = None
        try:
            attrs = await get_media_attributes(file_path)
            if isinstance(attrs, dict):
                duration = int(attrs.get("duration", 0) or 0)
                width = int(attrs.get("width", 0) or 0)
                height = int(attrs.get("height", 0) or 0)
            elif attrs is not None and hasattr(attrs, "duration"):
                duration = int(getattr(attrs, "duration", 0) or 0)
                width = int(getattr(attrs, "width", 0) or 0)
                height = int(getattr(attrs, "height", 0) or 0)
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
                progress=progress_for_pyrogram,
                progress_args=(ud_type, status_msg, start_ts),
                **reply_kw,
            )
            return True
        except Exception as vid_err:
            if _is_size_limit_error(vid_err):
                raise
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
                progress=progress_for_pyrogram,
                progress_args=(ud_type, status_msg, start_ts),
                **reply_kw,
            )
            return True
        except Exception as aud_err:
            if _is_size_limit_error(aud_err):
                raise
            logger.warning("send_audio fallback to document for %s: %s", file_name, aud_err)

    await safe_send_document(
        client,
        chat_id=chat_id,
        document=file_path,
        caption=caption,
        parse_mode=enums.ParseMode.HTML,
        file_name=file_name,
        progress=progress_for_pyrogram,
        progress_args=(ud_type, status_msg, start_ts),
        **reply_kw,
    )
    return True


async def _upload_original_file(
    client: Client,
    chat_id: int,
    reply_to_id: int,
    file_path: str,
    status_msg: Message,
    index: int,
    total_files: int,
    split_root: str,
    cancel_event: asyncio.Event,
    part_size_bytes: int = TG_PART_SIZE_BYTES,
) -> int:
    file_size = os.path.getsize(file_path)
    fname = os.path.basename(file_path)
    if file_size > min(int(part_size_bytes), TG_HARD_PART_LIMIT):
        await safe_edit_text(
            status_msg,
            f"✂️ <b>{to_smallcaps('preparing large file for telegram upload')}</b>\n\n"
            f"📁 <b>{to_smallcaps('file')}</b> : <code>{html.escape(fname[:80])}</code>\n"
            f"💾 <b>{to_smallcaps('size')}</b> : <code>{humanbytes(file_size)}</code>\n"
            f"⚙️ <b>{to_smallcaps('mode')}</b> : <code>{to_smallcaps('lossless auto-split')}</code>"
            f"{format_watermark()}",
            parse_mode=enums.ParseMode.HTML,
        )

    parts, is_split = await _prepare_upload_parts(file_path, split_root, part_size_bytes=part_size_bytes)
    uploaded_parts = 0
    total_parts = len(parts)
    try:
        for p_idx, p_path in enumerate(parts, 1):
            if cancel_event.is_set():
                break
            p_name = os.path.basename(p_path)
            p_size = os.path.getsize(p_path)
            part_label = f"{p_idx}/{total_parts}" if is_split else ""
            await safe_edit_text(
                status_msg,
                f"📤 <b>{to_smallcaps('uploading original file')} ({index}/{total_files})</b>\n\n"
                f"📁 <b>{to_smallcaps('file')}</b> : <code>{html.escape(p_name[:80])}</code>\n"
                f"💾 <b>{to_smallcaps('size')}</b> : <code>{humanbytes(p_size)}</code>"
                + (f"\n🧩 <b>{to_smallcaps('part')}</b> : <code>{part_label}</code>" if is_split else "")
                + format_watermark(),
                parse_mode=enums.ParseMode.HTML,
            )
            try:
                await _upload_single_path(
                    client=client,
                    chat_id=chat_id,
                    reply_to_id=reply_to_id,
                    file_path=p_path,
                    status_msg=status_msg,
                    label_index=f"{index}/{total_files}",
                    part_label=part_label,
                )
                uploaded_parts += 1
            except FloodWait as fw:
                await asyncio.sleep(max(1, int(getattr(fw, "value", 1) or 1)))
                await _upload_single_path(
                    client=client,
                    chat_id=chat_id,
                    reply_to_id=reply_to_id,
                    file_path=p_path,
                    status_msg=status_msg,
                    label_index=f"{index}/{total_files}",
                    part_label=part_label,
                )
                uploaded_parts += 1
            except Exception as size_err:
                if _is_size_limit_error(size_err) and p_size > 1024 * 1024:
                    smaller_chunk = min(TG_RETRY_PART_BYTES, max(500 * 1024 * 1024, p_size // 2))
                    sub_dir = os.path.join(split_root, f"retry_{secrets.token_hex(4)}")
                    sub_parts = await asyncio.to_thread(_split_binary_parts_sync, p_path, sub_dir, smaller_chunk)
                    try:
                        for sp_idx, sp_path in enumerate(sub_parts, 1):
                            if cancel_event.is_set():
                                break
                            await _upload_single_path(
                                client=client,
                                chat_id=chat_id,
                                reply_to_id=reply_to_id,
                                file_path=sp_path,
                                status_msg=status_msg,
                                label_index=f"{index}/{total_files}",
                                part_label=f"{sp_idx}/{len(sub_parts)}",
                            )
                            uploaded_parts += 1
                            clean_temp_files(sp_path)
                    finally:
                        clean_temp_files(sub_dir)
                else:
                    raise
            finally:
                if is_split and os.path.isfile(p_path):
                    clean_temp_files(p_path)
    finally:
        if is_split and parts:
            parent_part_dir = os.path.dirname(parts[0])
            if parent_part_dir and parent_part_dir.startswith(split_root):
                clean_temp_files(parent_part_dir)
    return uploaded_parts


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
            f"• <b>{to_smallcaps('output')}</b> : {to_smallcaps('downloads and uploads original')} <code>.mkv, .mp4, .mp3, .avi</code> {to_smallcaps('and any-size files')}"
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
    split_dir = os.path.join(work_dir, "_split_parts")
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

            uploaded_files = 0
            uploaded_parts_total = 0
            reply_anchor = replied.id if replied else message.id

            for idx, fpath in enumerate(files, 1):
                if cancel_event.is_set():
                    break
                fname = os.path.basename(fpath)
                try:
                    sent_parts = await _upload_original_file(
                        client=client,
                        chat_id=chat_id,
                        reply_to_id=reply_anchor,
                        file_path=fpath,
                        status_msg=status_msg,
                        index=idx,
                        total_files=len(files),
                        split_root=split_dir,
                        cancel_event=cancel_event,
                    )
                    if sent_parts > 0:
                        uploaded_files += 1
                        uploaded_parts_total += sent_parts
                except Exception as up_err:
                    logger.exception("Torrent upload failed for %s: %s", fname, up_err)

            summary_lines = [
                f"✅ <b>{to_smallcaps('torrent completed!')}</b>",
                "",
                f"📁 <b>{to_smallcaps('torrent')}</b> : <code>{html.escape(torrent_name[:80])}</code>",
                f"📤 <b>{to_smallcaps('files uploaded')}</b> : <code>{uploaded_files}/{len(files)}</code>",
            ]
            if uploaded_parts_total > uploaded_files:
                summary_lines.append(
                    f"🧩 <b>{to_smallcaps('total parts sent')}</b> : <code>{uploaded_parts_total}</code>"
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
                detail=f"{torrent_name} files={uploaded_files}/{len(files)} parts={uploaded_parts_total}",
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
