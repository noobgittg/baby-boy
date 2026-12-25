import asyncio
import html
import math
import os
import re
import secrets
import shutil
import time
import zipfile
from typing import Any, Dict, List, Optional, Tuple

from pyrogram import Client, ContinuePropagation, StopPropagation, enums, filters
from pyrogram.errors import FloodWait
from pyrogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message

try:
    from pyrogram.types import ReplyParameters
except ImportError:
    ReplyParameters = None

from config import Config
from plugins.core_db import task_repo, new_task_dict
from plugins.core_utils import task_manager
from info import COMMAND_PREFIXES
from plugins.core_services import FFMPEG_BIN, get_media_attributes, resolve_thumbnail
from plugins.core_utils import (
    clean_temp_files,
    execute_with_floodwait,
    format_watermark,
    humanbytes,
    log_action,
    logger,
    ProgressTracker,
    format_speed_mbps,
    progress_for_pyrogram,
    render_progress_bar,
    spawn_mega_task,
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
ADDER_COMPRESS_TARGET_BYTES = 1880 * 1024 * 1024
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
_ADDER_SESSIONS: Dict[Tuple[int, int], Dict[str, Any]] = {}
_tor_max = int(getattr(Config, "MAX_CONCURRENT_TASKS", 0) or 0)
_TORRENT_SEMAPHORE = asyncio.Semaphore(_tor_max if _tor_max > 0 else 1024)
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
        "connections_limit": 250,
        "active_downloads": 32,
        "active_seeds": 0,
        "active_limit": 48,
        "max_queued_disk_bytes": 16 * 1024 * 1024,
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


def _resolve_ffmpeg() -> Optional[str]:
    if FFMPEG_BIN and shutil.which(str(FFMPEG_BIN)):
        return str(FFMPEG_BIN)
    return shutil.which("ffmpeg")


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
    ffmpeg_bin = _resolve_ffmpeg()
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
    tracker = ProgressTracker(total=0.0, initial_processed=0.0, window=8)
    last_edit = 0.0
    def _dir_bytes() -> int:
        tot = 0
        for dp, _, fns in os.walk(save_dir):
            for f in fns:
                if f.endswith(".torrent") or f.endswith(".aria2"):
                    continue
                try:
                    tot += os.path.getsize(os.path.join(dp, f))
                except OSError:
                    pass
        return tot
    try:
        while proc.returncode is None:
            if cancel_event.is_set():
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=5.0)
                except asyncio.TimeoutError:
                    proc.kill()
                return False
            cur_bytes = await asyncio.to_thread(_dir_bytes)
            snap = tracker.update(processed=float(cur_bytes))
            now = snap["now_mono"]
            gap = tracker.dynamic_interval(active_jobs=max(1, len(_ACTIVE_TORRENT_TASKS)), is_ffmpeg=False)
            if now - last_edit >= gap:
                elapsed = time_formatter(seconds=int(snap["elapsed"]))
                await safe_edit_text(
                    status_msg,
                    f"⚡ <b>{to_smallcaps('downloading torrent via aria2')}</b>\n\n"
                    f"📊 <b>{to_smallcaps('progress')}</b> : <code>[▰▰▰▰▰▱▱▱▱▱] {to_smallcaps('active')}</code>\n"
                    f"💾 <b>{to_smallcaps('downloaded')}</b> : <code>{humanbytes(cur_bytes)}</code>\n"
                    f"⚡ <b>{to_smallcaps('speed')}</b> : <code>{format_speed_mbps(snap['speed'])}</code>\n"
                    f"⏱ <b>{to_smallcaps('elapsed')}</b> : <code>{elapsed}</code>"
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
    tracker = ProgressTracker(total=0.0, initial_processed=0.0, window=8)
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

            snap = tracker.update(
                processed=float(total_done),
                total=float(total_wanted),
                reported_speed=dl_rate if dl_rate > 0 else None,
            )
            dyn_gap = tracker.dynamic_interval(active_jobs=max(1, len(_ACTIVE_TORRENT_TASKS)), is_ffmpeg=False)
            if now - last_edit >= max(edit_interval, dyn_gap):
                pct_disp = snap["percentage"] if total_wanted > 0 else pct
                bar = render_progress_bar(pct_disp, width=10)
                smooth_speed = snap["speed"]
                eta_sec = int(round(snap["eta"]))
                if pct_disp >= 99.99:
                    eta_str = "0s"
                elif eta_sec > 0:
                    eta_str = time_formatter(seconds=eta_sec)
                elif smooth_speed > 0 and total_wanted > total_done:
                    eta_str = "< 1s"
                else:
                    eta_str = "Calculating..."
                elapsed_str = time_formatter(seconds=int(snap["elapsed"]))
                await safe_edit_text(
                    status_msg,
                    f"📥 <b>{to_smallcaps('downloading torrent')}</b>\n\n"
                    f"📁 <b>{to_smallcaps('name')}</b> : <code>{html.escape(torrent_name[:80])}</code>\n"
                    f"📊 <b>{to_smallcaps('progress')}</b> : <code>[{bar}] {pct_disp:.1f}%</code>\n"
                    f"💾 <b>{to_smallcaps('size')}</b> : <code>{humanbytes(total_done)} / {humanbytes(total_wanted)}</code>\n"
                    f"⚡ <b>{to_smallcaps('speed')}</b> : <code>{format_speed_mbps(smooth_speed)}</code>\n"
                    f"👥 <b>{to_smallcaps('peers / seeds')}</b> : <code>{peers} / {seeds}</code>\n"
                    f"⏱ <b>{to_smallcaps('elapsed')}</b> : <code>{elapsed_str}</code> │ ⏳ <b>{to_smallcaps('eta')}</b> : <code>{eta_str}</code>"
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
                _fw_wait = max(1, int(getattr(fw, "value", 1) or 1))
                if _fw_wait > 20:
                    raise
                await asyncio.sleep(_fw_wait + 0.15)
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
    try:
        await task_repo.update_task(task_id, {"status": "cancelled", "stage": "cancelled", "last_error": "Cancelled by user"})
    except Exception as exc:
        logger.debug("tor_cancel db update note: %s", exc)
    await query.answer(f"🛑 {to_smallcaps('cancelling task...')}", show_alert=True)


@Client.on_message(filters.command(["torrent", "leech", "t2f"], prefixes=COMMAND_PREFIXES))
async def torrent_to_file_handler(client: Client, message: Message):
    user_id = getattr(message.from_user, "id", 0) or 0
    chat_id = message.chat.id
    replied = message.reply_to_message

    torrent_msg = replied if _is_torrent_document(replied) else (_is_torrent_document(message) and message or None)
    magnet_uri = ""
    if not torrent_msg:
        if len(getattr(message, "command", None) or []) > 1:
            magnet_uri = _extract_magnet_link(message.text)
        if not magnet_uri and replied:
            magnet_uri = _extract_magnet_link(replied.text or replied.caption)

    if not torrent_msg and not magnet_uri:
        return await safe_reply_text(
            message,
            f"📥 <b>{to_smallcaps('torrent to original file downloader')}</b>\n\n"
            f"• <b>{to_smallcaps('usage')}</b> : {to_smallcaps('reply to any')} <code>.torrent</code> {to_smallcaps('file with')} <code>/torrent</code> {to_smallcaps('or')} <code>/leech</code>\n"
            f"• <b>{to_smallcaps('magnet')}</b> : <code>/torrent magnet:?xt=...</code>\n"
            f"• <b>{to_smallcaps('join files')}</b> : <code>/adderfile</code> → {to_smallcaps('send files')} → <code>/dadderfile [name]</code>\n"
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
        "task_type": "torrent",
        "user_id": user_id,
        "chat_id": chat_id,
        "cancel_event": cancel_event,
        "task": asyncio.current_task(),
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
    _tor_doc_name = getattr(getattr(torrent_msg, "document", None), "file_name", None) or "magnet.torrent"
    _tor_msg_id = int(getattr(torrent_msg, "id", 0) or getattr(message, "id", 0) or 0)
    _tor_chat_id = int(getattr(getattr(torrent_msg, "chat", None), "id", 0) or chat_id)
    try:
        await task_repo.create_task(new_task_dict(
            task_id=task_id,
            task_type="torrent",
            user_id=user_id,
            chat_id=chat_id,
            original_message_id=_tor_msg_id,
            status_chat_id=chat_id,
            status_message_id=int(getattr(status_msg, "id", 0) or 0),
            file_name=str(_tor_doc_name),
            work_dir=work_dir,
            params={
                "magnet_uri": magnet_uri,
                "torrent_msg_id": int(getattr(torrent_msg, "id", 0) or 0),
                "torrent_chat_id": _tor_chat_id,
            },
        ))
        await task_repo.update_task(task_id, {"status": "running", "stage": "downloading"})
    except Exception as _tdb_err:
        logger.warning("⚠️ ᴛᴏʀʀᴇɴᴛ ᴛᴀsᴋ ᴘᴇʀsɪsᴛ ᴡᴀʀɴ │ %s", _tdb_err)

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
                try:
                    await task_repo.update_task(task_id, {
                        "status": "cancelled" if reason == "cancelled" else "failed",
                        "stage": reason,
                        "last_error": str(reason),
                    })
                except Exception:
                    pass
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
            try:
                await task_repo.update_task(task_id, {
                    "status": "cancelled" if cancel_event.is_set() else "completed",
                    "stage": "cancelled" if cancel_event.is_set() else "completed",
                    "progress_pct": 100.0,
                    "completed_at": float(time.time()),
                })
            except Exception:
                pass
            log_action(
                "torrent_download",
                user_id=user_id,
                chat_id=chat_id,
                status="ok",
                detail=f"{torrent_name} files={uploaded_files}/{len(files)} parts={uploaded_parts_total}",
            )
    except asyncio.CancelledError:
        try:
            await task_repo.update_task(task_id, {"status": "cancelled", "stage": "cancelled", "last_error": "Cancelled by user"})
        except Exception:
            pass
        await safe_edit_text(
            status_msg,
            f"🛑 <b>{to_smallcaps('torrent task cancelled by user.')}</b>{format_watermark()}",
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception as exc:
        try:
            await task_repo.update_task(task_id, {"status": "failed", "stage": "error", "last_error": str(exc)[:220]})
        except Exception:
            pass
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


def _extract_media_meta(msg: Optional[Message]) -> Optional[Dict[str, Any]]:
    if not msg:
        return None
    media = getattr(msg, "video", None) or getattr(msg, "document", None) or getattr(msg, "audio", None)
    if not media:
        return None
    raw_name = getattr(media, "file_name", None)
    if not raw_name:
        if getattr(msg, "video", None):
            raw_name = f"video_{msg.id}.mp4"
        elif getattr(msg, "audio", None):
            raw_name = f"audio_{msg.id}.mp3"
        else:
            raw_name = f"file_{msg.id}.bin"
    return {
        "chat_id": msg.chat.id,
        "msg_id": msg.id,
        "file_name": str(raw_name),
        "file_size": int(getattr(media, "file_size", 0) or 0),
    }


def _extract_command_arg(text: Optional[str]) -> str:
    if not text:
        return ""
    parts = str(text).strip().split(None, 1)
    return parts[1].strip() if len(parts) > 1 else ""


def _is_numeric_split_parts(paths: List[str]) -> bool:
    return bool(paths) and all(bool(re.search(r"\.\d{3}$", os.path.basename(p))) for p in paths)


def _resolve_joined_filename(custom_name: str, input_paths: List[str], join_mode: str) -> str:
    first_name = os.path.basename(input_paths[0]) if input_paths else "merged_file"
    if join_mode == "binary":
        default_name = re.sub(r"\.\d{3}$", "", first_name) or "joined_file.bin"
        default_ext = os.path.splitext(default_name)[1] or ".bin"
    elif join_mode == "video":
        clean_stem = re.sub(r"[._\-\s]*part\s*\d+$", "", os.path.splitext(first_name)[0], flags=re.IGNORECASE).strip("._- ")
        default_ext = os.path.splitext(first_name)[1].lower()
        if default_ext not in VIDEO_EXTENSIONS:
            default_ext = ".mkv"
        default_name = f"{clean_stem or 'merged_video'}_merged{default_ext}"
    elif join_mode == "audio":
        clean_stem = re.sub(r"[._\-\s]*part\s*\d+$", "", os.path.splitext(first_name)[0], flags=re.IGNORECASE).strip("._- ")
        default_ext = os.path.splitext(first_name)[1].lower()
        if default_ext not in AUDIO_EXTENSIONS:
            default_ext = ".mp3"
        default_name = f"{clean_stem or 'merged_audio'}_merged{default_ext}"
    else:
        default_ext = ".zip"
        default_name = f"{os.path.splitext(first_name)[0] or 'merged_bundle'}_merged.zip"

    if custom_name:
        cleaned = sanitize_filename(custom_name)
        stem, ext = os.path.splitext(cleaned)
        if not ext:
            cleaned = f"{stem}{default_ext}"
        return cleaned
    return sanitize_filename(default_name)


def _join_binary_files_sync(input_paths: List[str], output_path: str) -> str:
    with open(output_path, "wb") as dst:
        for p in input_paths:
            with open(p, "rb") as src:
                while True:
                    chunk = src.read(SPLIT_IO_CHUNK_BYTES)
                    if not chunk:
                        break
                    dst.write(chunk)
    return output_path


def _pack_zip_files_sync(input_paths: List[str], output_path: str) -> str:
    with zipfile.ZipFile(output_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        used_names: Dict[str, int] = {}
        for p in input_paths:
            base = os.path.basename(p)
            cnt = used_names.get(base, 0)
            used_names[base] = cnt + 1
            arc = base if cnt == 0 else f"{os.path.splitext(base)[0]}_{cnt}{os.path.splitext(base)[1]}"
            zf.write(p, arcname=arc)
    return output_path


async def _concat_media_ffmpeg(input_paths: List[str], output_path: str, is_video: bool) -> bool:
    ffmpeg_bin = _resolve_ffmpeg()
    if not ffmpeg_bin:
        return False
    list_path = os.path.join(os.path.dirname(output_path), f"concat_{secrets.token_hex(4)}.txt")
    with open(list_path, "w", encoding="utf-8") as fh:
        for p in input_paths:
            escaped = os.path.abspath(p).replace("'", "'\\''")
            fh.write(f"file '{escaped}'\n")
    try:
        cmd_copy = [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel", "error",
            "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", list_path,
            "-c", "copy",
            output_path,
        ]
        proc = await asyncio.create_subprocess_exec(
            *cmd_copy,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        await proc.communicate()
        if proc.returncode == 0 and os.path.isfile(output_path) and os.path.getsize(output_path) > 0:
            return True

        cmd_reencode = [
            ffmpeg_bin,
            "-hide_banner",
            "-loglevel", "error",
            "-y",
            "-f", "concat",
            "-safe", "0",
            "-i", list_path,
        ]
        if is_video:
            cmd_reencode.extend(["-c:v", "libx264", "-preset", "ultrafast", "-crf", "24", "-c:a", "aac", "-b:a", "128k", output_path])
        else:
            cmd_reencode.extend(["-c:a", "aac", "-b:a", "192k", output_path])
        proc2 = await asyncio.create_subprocess_exec(
            *cmd_reencode,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        await proc2.communicate()
        return proc2.returncode == 0 and os.path.isfile(output_path) and os.path.getsize(output_path) > 0
    finally:
        clean_temp_files(list_path)


async def _compress_video_to_target(
    input_path: str,
    output_path: str,
    target_bytes: int = ADDER_COMPRESS_TARGET_BYTES,
) -> Optional[str]:
    ffmpeg_bin = _resolve_ffmpeg()
    if not ffmpeg_bin or not os.path.isfile(input_path):
        return None
    attrs = await get_media_attributes(input_path)
    duration = int(getattr(attrs, "duration", 0) or (attrs.get("duration", 0) if isinstance(attrs, dict) else 0) or 0)
    if duration <= 0:
        duration = 3600

    audio_bps = 128_000
    total_target_bps = int((target_bytes * 8 * 0.94) / max(1, duration))
    video_bps = max(300_000, min(8_000_000, total_target_bps - audio_bps))
    v_kbps = max(300, video_bps // 1000)

    cmd = [
        ffmpeg_bin,
        "-hide_banner",
        "-loglevel", "error",
        "-y",
        "-i", input_path,
        "-c:v", "libx264",
        "-preset", "ultrafast",
        "-b:v", f"{v_kbps}k",
        "-maxrate", f"{int(v_kbps * 1.15)}k",
        "-bufsize", f"{int(v_kbps * 2)}k",
        "-c:a", "aac",
        "-b:a", "128k",
        "-movflags", "+faststart",
        output_path,
    ]
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.PIPE,
    )
    await proc.communicate()
    if proc.returncode == 0 and os.path.isfile(output_path) and os.path.getsize(output_path) > 0:
        return output_path
    clean_temp_files(output_path)
    return None


def _build_adder_markup(user_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton(
                f"✅ {to_smallcaps('merge now')}",
                callback_data=f"adder_done|{user_id}",
            ),
            InlineKeyboardButton(
                f"❌ {to_smallcaps('cancel')}",
                callback_data=f"adder_cancel|{user_id}",
            ),
        ]
    ])


async def _run_adder_merge(
    client: Client,
    chat_id: int,
    user_id: int,
    anchor_msg: Message,
    custom_name_override: str = "",
) -> None:
    session_key = (chat_id, user_id)
    session = _ADDER_SESSIONS.get(session_key)
    if not session:
        await safe_reply_text(
            anchor_msg,
            f"⚠️ <b>{to_smallcaps('no active /adderfile session found.')}</b>\n\n"
            f"• {to_smallcaps('start one first with')} <code>/adderfile</code>"
            f"{format_watermark()}",
            parse_mode=enums.ParseMode.HTML,
        )
        return

    items: List[Dict[str, Any]] = list(session.get("files", []))
    if len(items) < 2:
        await safe_reply_text(
            anchor_msg,
            f"⚠️ <b>{to_smallcaps('please add at least 2 files before merging!')}</b>\n\n"
            f"• <b>{to_smallcaps('currently added')}</b> : <code>{len(items)}</code>"
            f"{format_watermark()}",
            parse_mode=enums.ParseMode.HTML,
            reply_markup=_build_adder_markup(user_id),
        )
        return

    _ADDER_SESSIONS.pop(session_key, None)
    custom_name = custom_name_override.strip() or str(session.get("custom_name") or "").strip()
    task_id = secrets.token_hex(6)
    work_dir = os.path.join(Config.DOWNLOAD_DIR, f"adder_{task_id}")
    split_dir = os.path.join(work_dir, "_split_parts")
    os.makedirs(work_dir, exist_ok=True)
    cancel_event = asyncio.Event()
    _ACTIVE_TORRENT_TASKS[task_id] = {
        "task_type": "adderfile",
        "user_id": user_id,
        "chat_id": chat_id,
        "cancel_event": cancel_event,
        "task": asyncio.current_task(),
        "started_at": time.time(),
    }

    status_msg = await safe_reply_text(
        anchor_msg,
        f"⏳ <b>{to_smallcaps('starting file join & compressor pipeline...')}</b>\n\n"
        f"📦 <b>{to_smallcaps('files')}</b> : <code>{len(items)}</code>\n"
        f"💾 <b>{to_smallcaps('total size')}</b> : <code>{humanbytes(sum(i['file_size'] for i in items))}</code>\n"
        f"🆔 <b>{to_smallcaps('task id')}</b> : <code>{task_id}</code>"
        f"{format_watermark()}",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=_build_cancel_markup(task_id),
    )
    try:
        await task_repo.create_task(new_task_dict(
            task_id=task_id,
            task_type="adderfile",
            user_id=user_id,
            chat_id=chat_id,
            original_message_id=int(getattr(anchor_msg, "id", 0) or 0),
            status_chat_id=chat_id,
            status_message_id=int(getattr(status_msg, "id", 0) or 0),
            file_name=custom_name or "merged_output",
            file_size=int(sum(i["file_size"] for i in items)),
            work_dir=work_dir,
            params={"items": list(items), "custom_name": custom_name},
        ))
        await task_repo.update_task(task_id, {"status": "running", "stage": "downloading"})
    except Exception as _adb_err:
        logger.warning("⚠️ ᴀᴅᴅᴇʀꜰɪʟᴇ ᴛᴀsᴋ ᴘᴇʀsɪsᴛ ᴡᴀʀɴ │ %s", _adb_err)

    try:
        async with _TORRENT_SEMAPHORE:
            downloaded_paths: List[str] = []
            for idx, item in enumerate(items, 1):
                if cancel_event.is_set():
                    await safe_edit_text(
                        status_msg,
                        f"🛑 <b>{to_smallcaps('file join task cancelled by user.')}</b>"
                        f"{format_watermark()}",
                        parse_mode=enums.ParseMode.HTML,
                    )
                    try:
                        await task_repo.update_task(task_id, {"status": "cancelled", "stage": "cancelled"})
                    except Exception:
                        pass
                    return
                await safe_edit_text(
                    status_msg,
                    f"📥 <b>{to_smallcaps('downloading file')} ({idx}/{len(items)})</b>\n\n"
                    f"📁 <b>{to_smallcaps('name')}</b> : <code>{html.escape(item['file_name'][:80])}</code>\n"
                    f"💾 <b>{to_smallcaps('size')}</b> : <code>{humanbytes(item['file_size'])}</code>"
                    f"{format_watermark()}",
                    parse_mode=enums.ParseMode.HTML,
                )
                src_msg = await execute_with_floodwait(client.get_messages, item["chat_id"], item["msg_id"])
                if not src_msg:
                    continue
                target_dl = os.path.join(work_dir, f"{idx:03d}_{sanitize_filename(item['file_name'])}")
                dl_path = await execute_with_floodwait(
                    client.download_media,
                    src_msg,
                    file_name=target_dl,
                    progress=progress_for_pyrogram,
                    progress_args=(f"📥 {to_smallcaps('downloading')} ({idx}/{len(items)})", status_msg, time.time()),
                )
                if dl_path and os.path.isfile(dl_path):
                    downloaded_paths.append(dl_path)

            if len(downloaded_paths) < 2:
                await safe_edit_text(
                    status_msg,
                    f"❌ <b>{to_smallcaps('failed to download enough files to join.')}</b>"
                    f"{format_watermark()}",
                    parse_mode=enums.ParseMode.HTML,
                )
                return

            exts = [os.path.splitext(p)[1].lower() for p in downloaded_paths]
            if _is_numeric_split_parts(downloaded_paths):
                join_mode = "binary"
            elif all(e in VIDEO_EXTENSIONS for e in exts):
                join_mode = "video"
            elif all(e in AUDIO_EXTENSIONS for e in exts):
                join_mode = "audio"
            else:
                join_mode = "zip"

            out_name = _resolve_joined_filename(custom_name, downloaded_paths, join_mode)
            joined_path = os.path.join(work_dir, out_name)

            await safe_edit_text(
                status_msg,
                f"🔗 <b>{to_smallcaps('joining files into single output...')}</b>\n\n"
                f"📁 <b>{to_smallcaps('output')}</b> : <code>{html.escape(out_name[:80])}</code>\n"
                f"⚙️ <b>{to_smallcaps('mode')}</b> : <code>{to_smallcaps(join_mode)}</code>"
                f"{format_watermark()}",
                parse_mode=enums.ParseMode.HTML,
            )

            if join_mode == "binary":
                await asyncio.to_thread(_join_binary_files_sync, downloaded_paths, joined_path)
            elif join_mode in ("video", "audio"):
                merged_ok = await _concat_media_ffmpeg(downloaded_paths, joined_path, is_video=(join_mode == "video"))
                if not merged_ok:
                    out_name = _resolve_joined_filename(custom_name, downloaded_paths, "zip")
                    joined_path = os.path.join(work_dir, out_name)
                    await asyncio.to_thread(_pack_zip_files_sync, downloaded_paths, joined_path)
            else:
                await asyncio.to_thread(_pack_zip_files_sync, downloaded_paths, joined_path)

            for dp in downloaded_paths:
                if dp != joined_path:
                    clean_temp_files(dp)

            final_path = joined_path
            joined_ext = os.path.splitext(final_path)[1].lower()
            joined_size = os.path.getsize(final_path)
            compressed_used = False

            if joined_size > TG_PART_SIZE_BYTES and joined_ext in VIDEO_EXTENSIONS:
                await safe_edit_text(
                    status_msg,
                    f"🗜 <b>{to_smallcaps('compressing joined video to fit under 2gb...')}</b>\n\n"
                    f"📁 <b>{to_smallcaps('output')}</b> : <code>{html.escape(out_name[:80])}</code>\n"
                    f"💾 <b>{to_smallcaps('joined size')}</b> : <code>{humanbytes(joined_size)}</code>\n"
                    f"🎯 <b>{to_smallcaps('target')}</b> : <code>≤ 1.90 GB ({to_smallcaps('single file')})</code>"
                    f"{format_watermark()}",
                    parse_mode=enums.ParseMode.HTML,
                )
                comp_path = os.path.join(work_dir, f"compressed_{out_name}")
                comp_res = await _compress_video_to_target(final_path, comp_path, target_bytes=ADDER_COMPRESS_TARGET_BYTES)
                if comp_res and os.path.isfile(comp_res):
                    clean_temp_files(final_path)
                    os.replace(comp_res, joined_path)
                    final_path = joined_path
                    compressed_used = True

            sent_parts = await _upload_original_file(
                client=client,
                chat_id=chat_id,
                reply_to_id=anchor_msg.id,
                file_path=final_path,
                status_msg=status_msg,
                index=1,
                total_files=1,
                split_root=split_dir,
                cancel_event=cancel_event,
            )

            final_size = os.path.getsize(final_path) if os.path.isfile(final_path) else 0
            await safe_edit_text(
                status_msg,
                f"✅ <b>{to_smallcaps('files joined & uploaded!')}</b>\n\n"
                f"📁 <b>{to_smallcaps('file')}</b> : <code>{html.escape(os.path.basename(final_path)[:80])}</code>\n"
                f"💾 <b>{to_smallcaps('final size')}</b> : <code>{humanbytes(final_size)}</code>\n"
                f"📦 <b>{to_smallcaps('merged')}</b> : <code>{len(items)} {to_smallcaps('files')}</code>"
                + (f" │ 🗜 <code>{to_smallcaps('compressed to <2gb')}</code>" if compressed_used else "")
                + (f"\n🧩 <b>{to_smallcaps('parts sent')}</b> : <code>{sent_parts}</code>" if sent_parts > 1 else "")
                + format_watermark(),
                parse_mode=enums.ParseMode.HTML,
            )
            try:
                await task_repo.update_task(task_id, {
                    "status": "cancelled" if cancel_event.is_set() else "completed",
                    "stage": "cancelled" if cancel_event.is_set() else "completed",
                    "progress_pct": 100.0,
                    "completed_at": float(time.time()),
                })
            except Exception:
                pass
            log_action(
                "adderfile_merge",
                user_id=user_id,
                chat_id=chat_id,
                status="ok",
                detail=f"{out_name} inputs={len(items)} size={humanbytes(final_size)} compressed={compressed_used}",
            )
    except Exception as exc:
        try:
            await task_repo.update_task(task_id, {"status": "failed", "stage": "error", "last_error": str(exc)[:220]})
        except Exception:
            pass
        logger.exception("Adderfile merge error: %s", exc)
        log_action("adderfile_merge", user_id=user_id, chat_id=chat_id, status="error", detail=str(exc)[:180])
        await safe_edit_text(
            status_msg,
            f"❌ <b>{to_smallcaps('file join error')}</b>\n\n"
            f"<code>{html.escape(str(exc)[:220])}</code>"
            f"{format_watermark()}",
            parse_mode=enums.ParseMode.HTML,
        )
    finally:
        _ACTIVE_TORRENT_TASKS.pop(task_id, None)
        clean_temp_files(work_dir)


@Client.on_message(filters.command(["adderfile"], prefixes=COMMAND_PREFIXES))
async def adderfile_start_handler(client: Client, message: Message):
    user_id = getattr(message.from_user, "id", 0) or 0
    chat_id = message.chat.id
    custom_name = _extract_command_arg(message.text)
    session_key = (chat_id, user_id)

    files_list: List[Dict[str, Any]] = []
    replied_meta = _extract_media_meta(message.reply_to_message)
    if replied_meta:
        files_list.append(replied_meta)

    _ADDER_SESSIONS[session_key] = {
        "files": files_list,
        "custom_name": custom_name,
        "created_at": time.time(),
    }

    extra_line = (
        f"📁 <b>{to_smallcaps('added #1')}</b> : <code>{html.escape(replied_meta['file_name'][:60])}</code>\n"
        if replied_meta
        else ""
    )
    name_line = (
        f"✏️ <b>{to_smallcaps('custom name')}</b> : <code>{html.escape(custom_name[:60])}</code>\n"
        if custom_name
        else ""
    )
    await safe_reply_text(
        message,
        f"➕ <b>{to_smallcaps('file adder session started!')}</b>\n\n"
        f"{name_line}{extra_line}"
        f"• {to_smallcaps('send your files one by one (video, audio, split parts, or documents).')}\n"
        f"• {to_smallcaps('when done, send')} <code>/dadderfile</code> {to_smallcaps('or')} <code>/dadderfile CustomName.mkv</code>\n"
        f"• {to_smallcaps('large joined videos (>2gb) are auto-compressed into a single file up to 2gb!')}"
        f"{format_watermark()}",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=_build_adder_markup(user_id),
    )


@Client.on_message(filters.command(["dadderfile"], prefixes=COMMAND_PREFIXES))
async def dadderfile_done_handler(client: Client, message: Message):
    user_id = getattr(message.from_user, "id", 0) or 0
    chat_id = message.chat.id
    custom_name = _extract_command_arg(message.text)
    await _run_adder_merge(client, chat_id, user_id, message, custom_name_override=custom_name)


@Client.on_message(filters.command(["canceladder"], prefixes=COMMAND_PREFIXES))
async def canceladder_handler(client: Client, message: Message):
    user_id = getattr(message.from_user, "id", 0) or 0
    chat_id = message.chat.id
    removed = _ADDER_SESSIONS.pop((chat_id, user_id), None)
    if not removed:
        return await safe_reply_text(
            message,
            f"⚠️ <b>{to_smallcaps('no active /adderfile session to cancel.')}</b>{format_watermark()}",
            parse_mode=enums.ParseMode.HTML,
        )
    await safe_reply_text(
        message,
        f"🛑 <b>{to_smallcaps('file adder session cancelled.')}</b>{format_watermark()}",
        parse_mode=enums.ParseMode.HTML,
    )


@Client.on_callback_query(filters.regex(r"^adder_(done|cancel)\|(\d+)$"))
async def adderfile_callback_handler(client: Client, query: CallbackQuery):
    action = query.matches[0].group(1)
    owner_uid = int(query.matches[0].group(2))
    uid = getattr(query.from_user, "id", 0) or 0
    if uid != owner_uid and uid not in Config.ADMINS:
        return await query.answer(f"🚫 {to_smallcaps('only the session owner can use this button!')}", show_alert=True)

    chat_id = query.message.chat.id
    if action == "cancel":
        _ADDER_SESSIONS.pop((chat_id, owner_uid), None)
        await query.answer(f"🛑 {to_smallcaps('file adder cancelled!')}", show_alert=True)
        await safe_edit_text(
            query.message,
            f"🛑 <b>{to_smallcaps('file adder session cancelled.')}</b>{format_watermark()}",
            parse_mode=enums.ParseMode.HTML,
        )
        return

    await query.answer(f"⚡ {to_smallcaps('merging your files...')}", show_alert=True)
    await _run_adder_merge(client, chat_id, owner_uid, query.message)


@Client.on_message((filters.document | filters.video | filters.audio) & filters.incoming, group=-1)
async def adderfile_collect_incoming(client: Client, message: Message):
    if _is_torrent_document(message):
        raise ContinuePropagation
    user_id = getattr(message.from_user, "id", 0) or 0
    chat_id = message.chat.id
    session = _ADDER_SESSIONS.get((chat_id, user_id))
    if not session:
        raise ContinuePropagation

    meta = _extract_media_meta(message)
    if not meta:
        raise ContinuePropagation

    session["files"].append(meta)
    total_cnt = len(session["files"])
    total_sz = sum(i["file_size"] for i in session["files"])
    await safe_reply_text(
        message,
        f"➕ <b>{to_smallcaps('added file')} #{total_cnt}</b>\n\n"
        f"📁 <b>{to_smallcaps('name')}</b> : <code>{html.escape(meta['file_name'][:70])}</code>\n"
        f"💾 <b>{to_smallcaps('file size')}</b> : <code>{humanbytes(meta['file_size'])}</code> │ "
        f"📦 <b>{to_smallcaps('total')}</b> : <code>{humanbytes(total_sz)}</code>\n\n"
        f"• {to_smallcaps('send next file or send')} <code>/dadderfile CustomName.mkv</code> {to_smallcaps('to join!')}"
        f"{format_watermark()}",
        parse_mode=enums.ParseMode.HTML,
        reply_markup=_build_adder_markup(user_id),
    )
    raise StopPropagation


@Client.on_message(filters.private & filters.document & filters.incoming, group=-1)
async def auto_torrent_file_handler(client: Client, message: Message):
    if not _is_torrent_document(message):
        raise ContinuePropagation
    uid = getattr(getattr(message, "from_user", None), "id", 0) or 0
    fname = getattr(getattr(message, "document", None), "file_name", "") or "file.torrent"
    logger.info("🧲 ᴀᴜᴛᴏ-ᴛᴏʀʀᴇɴᴛ ᴅᴇᴛᴇᴄᴛᴇᴅ │ user=%s │ file=%s │ msg=%s", uid, fname, getattr(message, "id", 0))
    spawn_mega_task(
        torrent_to_file_handler(client, message),
        name=f"mmw-auto-torrent-{uid}-{getattr(message, 'id', 0)}",
    )
    raise StopPropagation


async def stop_user_torrent_tasks(user_id: int, task_id: str = "") -> int:
    stopped = 0
    target_tid = str(task_id or "").strip()
    for tid, info in list(_ACTIVE_TORRENT_TASKS.items()):
        if target_tid and tid != target_tid:
            continue
        if not target_tid and int(info.get("user_id", 0) or 0) != int(user_id) and int(user_id) not in getattr(Config, "ADMINS", []):
            continue
        ev = info.get("cancel_event")
        if ev is not None and not ev.is_set():
            ev.set()
        t_obj = info.get("task")
        if t_obj is not None and isinstance(t_obj, asyncio.Task) and not t_obj.done() and t_obj is not asyncio.current_task():
            t_obj.cancel()
        stopped += 1
        try:
            await task_repo.update_task(tid, {"status": "cancelled", "stage": "cancelled", "last_error": "Stopped by user"})
        except Exception:
            pass
    if not target_tid:
        for skey in [k for k in list(_ADDER_SESSIONS.keys()) if int(k[1]) == int(user_id)]:
            _ADDER_SESSIONS.pop(skey, None)
            stopped += 1
    return stopped


async def checkpoint_torrent_tasks_before_shutdown(reason: str = "restart") -> int:
    count = 0
    for tid, info in list(_ACTIVE_TORRENT_TASKS.items()):
        ev = info.get("cancel_event")
        if ev is not None and not ev.is_set():
            ev.set()
        try:
            await task_repo.update_task(tid, {
                "status": "interrupted",
                "stage": str(info.get("task_type") or "torrent"),
                "last_error": f"Interrupted by {reason}; queued for recovery",
            })
            count += 1
        except Exception as exc:
            logger.warning("⚠️ ᴛᴏʀʀᴇɴᴛ ᴄʜᴇᴄᴋᴘᴏɪɴᴛ ᴡᴀʀɴ │ %s │ %s", tid, exc)
    return count


async def recover_torrent_task(bot: Any, doc: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    tid = str(doc.get("task_id", ""))
    uid = int(doc.get("user_id", 0) or 0)
    chat_id = int(doc.get("chat_id", 0) or uid)
    params = dict(doc.get("params") or {})
    magnet_uri = str(params.get("magnet_uri") or "").strip()
    tor_chat = int(params.get("torrent_chat_id", 0) or chat_id)
    tor_mid = int(params.get("torrent_msg_id", 0) or doc.get("original_message_id", 0) or 0)
    if not bot or not getattr(bot, "is_connected", False) or not chat_id:
        return None
    await task_repo.update_task(tid, {
        "status": "running",
        "recovered": True,
        "recovery_count": int(doc.get("recovery_count", 0) or 0) + 1,
        "stage": "recovering",
    })
    src_msg = None
    if tor_mid:
        try:
            src_msg = await bot.get_messages(tor_chat, tor_mid)
        except Exception as exc:
            logger.warning("⚠️ ᴛᴏʀʀᴇɴᴛ ʀᴇᴄᴏᴠᴇʀ ꜰᴇᴛᴄʜ ᴡᴀʀɴ │ %s │ %s", tid, exc)
    if src_msg and _is_torrent_document(src_msg):
        await torrent_to_file_handler(bot, src_msg)
        await task_repo.update_task(tid, {"status": "completed", "stage": "recovered_dispatched", "completed_at": float(time.time())})
        return await task_repo.get_task(tid)
    if magnet_uri:
        try:
            note = await bot.send_message(
                chat_id,
                f"🔄 <b>{to_smallcaps('recovering interrupted magnet torrent task...')}</b>\n"
                f"🆔 <code>{tid}</code>{format_watermark()}",
                parse_mode=enums.ParseMode.HTML,
            )
            note.text = f"/torrent {magnet_uri}"
            note.command = ["torrent", magnet_uri]
            note.from_user = type("U", (), {"id": uid})()
            await torrent_to_file_handler(bot, note)
            await task_repo.update_task(tid, {"status": "completed", "stage": "recovered_dispatched", "completed_at": float(time.time())})
            return await task_repo.get_task(tid)
        except Exception as exc:
            await task_repo.update_task(tid, {"status": "failed", "stage": "recovery_error", "last_error": str(exc)[:200]})
            return await task_repo.get_task(tid)
    await task_repo.update_task(tid, {"status": "failed", "stage": "recovery_source_missing", "last_error": "Original torrent source unavailable"})
    return await task_repo.get_task(tid)


async def recover_adderfile_task(bot: Any, doc: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    tid = str(doc.get("task_id", ""))
    uid = int(doc.get("user_id", 0) or 0)
    chat_id = int(doc.get("chat_id", 0) or uid)
    params = dict(doc.get("params") or {})
    items = list(params.get("items") or [])
    custom_name = str(params.get("custom_name") or "").strip()
    if not bot or not getattr(bot, "is_connected", False) or not chat_id or len(items) < 2:
        await task_repo.update_task(tid, {"status": "failed", "stage": "recovery_source_missing", "last_error": "Adderfile items unavailable"})
        return await task_repo.get_task(tid)
    await task_repo.update_task(tid, {
        "status": "running",
        "recovered": True,
        "recovery_count": int(doc.get("recovery_count", 0) or 0) + 1,
        "stage": "recovering",
    })
    try:
        anchor = await bot.send_message(
            chat_id,
            f"🔄 <b>{to_smallcaps('recovering interrupted file join task...')}</b>\n"
            f"🆔 <code>{tid}</code> │ 📦 <code>{len(items)}</code> {to_smallcaps('files')}{format_watermark()}",
            parse_mode=enums.ParseMode.HTML,
        )
        _ADDER_SESSIONS[(chat_id, uid)] = {
            "files": items,
            "custom_name": custom_name,
            "created_at": time.time(),
        }
        await _run_adder_merge(bot, chat_id, uid, anchor, custom_name_override=custom_name)
        await task_repo.update_task(tid, {"status": "completed", "stage": "recovered_dispatched", "completed_at": float(time.time())})
    except Exception as exc:
        await task_repo.update_task(tid, {"status": "failed", "stage": "recovery_error", "last_error": str(exc)[:200]})
    return await task_repo.get_task(tid)


@Client.on_message(filters.command(["stoptorrent", "stoptask"], prefixes=COMMAND_PREFIXES))
async def stop_torrent_or_task_handler(client: Client, message: Message):
    uid = getattr(getattr(message, "from_user", None), "id", 0) or 0
    arg_tid = _extract_command_arg(message.text)
    tor_stopped = await stop_user_torrent_tasks(uid, task_id=arg_tid)
    mgr_stopped = 0 if arg_tid else await task_manager.cancel_user_tasks(uid)
    total = tor_stopped + mgr_stopped
    if total > 0:
        await safe_reply_text(
            message,
            f"🛑 <b>{to_smallcaps('tasks stopped successfully!')}</b>\n\n"
            f"• 🧲 <b>{to_smallcaps('torrent / join tasks')}</b> : <code>{tor_stopped}</code>\n"
            f"• ⚙️ <b>{to_smallcaps('media / background tasks')}</b> : <code>{mgr_stopped}</code>"
            f"{format_watermark()}",
            parse_mode=enums.ParseMode.HTML,
        )
    else:
        await safe_reply_text(
            message,
            f"ℹ️ <b>{to_smallcaps('no active torrent or media tasks found to stop.')}</b>"
            f"{format_watermark()}",
            parse_mode=enums.ParseMode.HTML,
        )
