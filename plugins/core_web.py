import os
import re
import time
import math
import random
import asyncio
import hashlib
import mimetypes
import shutil
from collections import defaultdict, OrderedDict
from contextlib import asynccontextmanager
from urllib.parse import quote
from typing import Optional, Dict, Any, AsyncGenerator, List, Tuple

import uvicorn
from fastapi import FastAPI, APIRouter, Request, HTTPException, Header
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse, Response
from fastapi.templating import Jinja2Templates

try:
    import orjson as _orjson
except ImportError:
    _orjson = None

try:
    import aiofiles
except ImportError:
    aiofiles = None

from config import Config
from plugins.core_utils import cache, humanbytes, task_manager
from plugins.core_db import mongo, user_repo, chat_repo, file_repo, task_repo
from plugins.media_types import media_kind, normalize_mime, browser_media_supported


def _detect_container_ram_mb() -> int:
    for cg_path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            if os.path.exists(cg_path):
                with open(cg_path, "r", encoding="utf-8") as fh:
                    raw = fh.read().strip()
                if raw.isdigit():
                    val = int(raw)
                    if 64 * 1024 * 1024 <= val < 1024 * 1024 * 1024 * 1024:
                        return max(256, val // (1024 * 1024))
        except Exception:
            pass
    try:
        import psutil as _ps
        return max(256, int(_ps.virtual_memory().total // (1024 * 1024)))
    except Exception:
        return 512


_DETECTED_RAM_MB = _detect_container_ram_mb()
_IS_LOW_RAM_HOST = _DETECTED_RAM_MB <= 768

CHUNK_SIZE = 1024 * 1024
FIRST_FRAME_SLICE = 64 * 1024
STREAM_READAHEAD_CHUNKS = 4 if _IS_LOW_RAM_HOST else 6
STREAM_PREFETCH_CHUNKS = STREAM_READAHEAD_CHUNKS
LOCAL_READ_CHUNK = 512 * 1024 if _IS_LOW_RAM_HOST else 1024 * 1024
MAX_CONCURRENT_STREAMS = 64 if _IS_LOW_RAM_HOST else 128
AUTO_CACHE_CLEAR_INTERVAL = 30.0
MAX_LOCK_ENTRIES = 512

PRIME_TIMEOUT_S = 15.0
PREFETCH_GET_TIMEOUT_S = 1.5
STREAM_STALL_TIMEOUT_S = 25.0
STREAM_WRITE_TIMEOUT_S = 30.0


class FastORJSONResponse(Response):
    media_type = "application/json"

    def render(self, content: Any) -> bytes:
        if _orjson is not None:
            return _orjson.dumps(content, option=_orjson.OPT_NON_STR_KEYS)
        return JSONResponse(content=content).render(content)


def _json_resp(data: Any, status_code: int = 200, headers: Optional[Dict[str, str]] = None) -> Response:
    if _orjson is not None:
        return Response(
            content=_orjson.dumps(data, option=_orjson.OPT_NON_STR_KEYS),
            status_code=status_code,
            media_type="application/json",
            headers=headers or {},
        )
    return JSONResponse(content=data, status_code=status_code, headers=headers or {})


def _etag_matches(request: Request, etag: str) -> bool:
    if_none_match = request.headers.get("if-none-match")
    if not if_none_match or not etag:
        return False
    norm_target = etag.strip()
    if norm_target.startswith("W/"):
        norm_target = norm_target[2:].strip()
    for candidate in if_none_match.split(","):
        tok = candidate.strip()
        if not tok:
            continue
        if tok == "*":
            return True
        if tok.startswith("W/"):
            tok = tok[2:].strip()
        if tok == norm_target:
            return True
    return False


class StreamChunkLRUCache:
    __slots__ = (
        "_max_edge_items", "_max_edge_bytes", "_edge_ttl",
        "_max_roll_items", "_max_roll_bytes", "_roll_ttl",
        "_edge_store", "_roll_store", "_inflight",
        "_edge_bytes", "_roll_bytes",
        "_hits", "_misses", "_evictions",
    )

    def __init__(
        self,
        max_edge_items: int = 32,
        max_edge_bytes: int = 32 * 1024 * 1024,
        edge_ttl: float = 600.0,
        max_roll_items: int = 32,
        max_roll_bytes: int = 32 * 1024 * 1024,
        roll_ttl: float = 180.0,
    ):
        self._max_edge_items = max(8, int(max_edge_items))
        self._max_edge_bytes = max(8 * 1024 * 1024, int(max_edge_bytes))
        self._edge_ttl = max(60.0, float(edge_ttl))
        self._max_roll_items = max(8, int(max_roll_items))
        self._max_roll_bytes = max(8 * 1024 * 1024, int(max_roll_bytes))
        self._roll_ttl = max(30.0, float(roll_ttl))
        self._edge_store: OrderedDict[str, Tuple[bytes, float]] = OrderedDict()
        self._roll_store: OrderedDict[str, Tuple[bytes, float]] = OrderedDict()
        self._inflight: Dict[str, asyncio.Future] = {}
        self._edge_bytes: int = 0
        self._roll_bytes: int = 0
        self._hits: int = 0
        self._misses: int = 0
        self._evictions: int = 0

    def get(self, key: str) -> Optional[bytes]:
        now = time.monotonic()
        entry = self._edge_store.get(key)
        if entry is not None:
            data, exp = entry
            if now <= exp:
                self._edge_store.move_to_end(key)
                self._hits += 1
                return data
            self._edge_store.pop(key, None)
            self._edge_bytes = max(0, self._edge_bytes - len(data))

        entry = self._roll_store.get(key)
        if entry is not None:
            data, exp = entry
            if now <= exp:
                self._roll_store.move_to_end(key)
                self._hits += 1
                return data
            self._roll_store.pop(key, None)
            self._roll_bytes = max(0, self._roll_bytes - len(data))

        self._misses += 1
        return None

    def contains(self, key: str) -> bool:
        now = time.monotonic()
        entry = self._edge_store.get(key)
        if entry is not None and now <= entry[1]:
            return True
        entry = self._roll_store.get(key)
        return entry is not None and now <= entry[1]

    def set(self, key: str, data: bytes, ttl: Optional[float] = None, pinned: bool = False) -> None:
        if not isinstance(data, (bytes, bytearray, memoryview)) or not data:
            return
        raw = bytes(data) if not isinstance(data, bytes) else data
        size = len(raw)

        if pinned:
            if size > self._max_edge_bytes:
                return
            old_r = self._roll_store.pop(key, None)
            if old_r is not None:
                self._roll_bytes = max(0, self._roll_bytes - len(old_r[0]))
            old_e = self._edge_store.pop(key, None)
            if old_e is not None:
                self._edge_bytes = max(0, self._edge_bytes - len(old_e[0]))
            exp = time.monotonic() + (float(ttl) if ttl is not None else self._edge_ttl)
            self._edge_store[key] = (raw, exp)
            self._edge_bytes += size
            while len(self._edge_store) > self._max_edge_items or self._edge_bytes > self._max_edge_bytes:
                _, (evicted, _) = self._edge_store.popitem(last=False)
                self._edge_bytes = max(0, self._edge_bytes - len(evicted))
                self._evictions += 1
            return

        if key in self._edge_store:
            return
        if size > self._max_roll_bytes:
            return
        old = self._roll_store.pop(key, None)
        if old is not None:
            self._roll_bytes = max(0, self._roll_bytes - len(old[0]))
        exp = time.monotonic() + (float(ttl) if ttl is not None else self._roll_ttl)
        self._roll_store[key] = (raw, exp)
        self._roll_bytes += size
        while len(self._roll_store) > self._max_roll_items or self._roll_bytes > self._max_roll_bytes:
            _, (evicted, _) = self._roll_store.popitem(last=False)
            self._roll_bytes = max(0, self._roll_bytes - len(evicted))
            self._evictions += 1

    def delete_prefix(self, prefix: str) -> int:
        removed = 0
        for k in list(self._edge_store.keys()):
            if k.startswith(prefix):
                old = self._edge_store.pop(k, None)
                if old is not None:
                    self._edge_bytes = max(0, self._edge_bytes - len(old[0]))
                removed += 1
        for k in list(self._roll_store.keys()):
            if k.startswith(prefix):
                old = self._roll_store.pop(k, None)
                if old is not None:
                    self._roll_bytes = max(0, self._roll_bytes - len(old[0]))
                removed += 1
        return removed

    def prune_expired(self) -> int:
        now = time.monotonic()
        removed = 0
        for k, (data, exp) in list(self._edge_store.items()):
            if now > exp:
                self._edge_store.pop(k, None)
                self._edge_bytes = max(0, self._edge_bytes - len(data))
                removed += 1
        for k, (data, exp) in list(self._roll_store.items()):
            if now > exp:
                self._roll_store.pop(k, None)
                self._roll_bytes = max(0, self._roll_bytes - len(data))
                removed += 1
        for k, fut in list(self._inflight.items()):
            if fut.done():
                self._inflight.pop(k, None)
        return removed

    def clear(self) -> int:
        cnt = len(self._edge_store) + len(self._roll_store)
        self._edge_store.clear()
        self._roll_store.clear()
        self._inflight.clear()
        self._edge_bytes = 0
        self._roll_bytes = 0
        return cnt

    def stats(self) -> Dict[str, Any]:
        total = self._hits + self._misses
        hit_ratio = round((self._hits / total) * 100.0, 1) if total > 0 else 100.0
        total_items = len(self._edge_store) + len(self._roll_store)
        max_items = self._max_edge_items + self._max_roll_items
        total_bytes = self._edge_bytes + self._roll_bytes
        max_bytes = self._max_edge_bytes + self._max_roll_bytes
        return {
            "items": total_items,
            "entries": total_items,
            "edge_items": len(self._edge_store),
            "rolling_items": len(self._roll_store),
            "max_items": max_items,
            "bytes": total_bytes,
            "used_mb": round(total_bytes / (1024 * 1024), 2),
            "max_mb": round(max_bytes / (1024 * 1024), 2),
            "size_formatted": humanbytes(total_bytes),
            "max_bytes_formatted": humanbytes(max_bytes),
            "usage_percent": round((total_bytes / max_bytes) * 100.0, 1) if max_bytes else 0.0,
            "hits": self._hits,
            "misses": self._misses,
            "evictions": self._evictions,
            "hit_ratio_percent": hit_ratio,
        }


STREAM_CHUNK_CACHE = StreamChunkLRUCache(
    max_edge_items=16 if _IS_LOW_RAM_HOST else 40,
    max_edge_bytes=(12 if _IS_LOW_RAM_HOST else 36) * 1024 * 1024,
    edge_ttl=480.0,
    max_roll_items=16 if _IS_LOW_RAM_HOST else 64,
    max_roll_bytes=(12 if _IS_LOW_RAM_HOST else 48) * 1024 * 1024,
    roll_ttl=150.0,
)

_L1_META_CACHE: OrderedDict[str, Tuple[Any, float]] = OrderedDict()
_L1_MAX_ITEMS = 1024


def _l1_get(key: str) -> Any:
    item = _L1_META_CACHE.get(key)
    if item is None:
        return None
    val, exp = item
    if time.monotonic() > exp:
        _L1_META_CACHE.pop(key, None)
        return None
    _L1_META_CACHE.move_to_end(key)
    return val


def _l1_set(key: str, val: Any, ttl: float = 45.0) -> None:
    if val is None:
        _L1_META_CACHE.pop(key, None)
        return
    _L1_META_CACHE[key] = (val, time.monotonic() + ttl)
    _L1_META_CACHE.move_to_end(key)
    while len(_L1_META_CACHE) > _L1_MAX_ITEMS:
        _L1_META_CACHE.popitem(last=False)


class _BoundedLockMap(dict):
    def __init__(self, max_items: int = 512):
        super().__init__()
        self._max_items = max(64, int(max_items))
    def __missing__(self, key):
        if len(self) >= self._max_items:
            for k in [k for k, v in list(self.items()) if not v.locked()][:128]:
                self.pop(k, None)
        lk = asyncio.Lock()
        self[key] = lk
        return lk

_MSG_RESOLVE_LOCKS: Dict[str, asyncio.Lock] = _BoundedLockMap(MAX_LOCK_ENTRIES)
_FILE_DOC_LOCKS: Dict[str, asyncio.Lock] = _BoundedLockMap(MAX_LOCK_ENTRIES)
_CHUNK_FETCH_LOCKS: Dict[str, asyncio.Lock] = _BoundedLockMap(MAX_LOCK_ENTRIES)
_STATS_LOCK = asyncio.Lock()
_STREAM_SEMAPHORE = asyncio.Semaphore(MAX_CONCURRENT_STREAMS)
_AUDIO_REMUX_SEMAPHORE = asyncio.Semaphore(4)
_SUB_SEMAPHORE = asyncio.Semaphore(2)
_CACHE_CLEANER_TASK: Optional[asyncio.Task] = None
_FLOOD_UNTIL_MONO: float = 0.0

_EXT_MIME_FALLBACK = {
    ".mp4": "video/mp4", ".m4v": "video/mp4", ".mkv": "video/x-matroska",
    ".mk3d": "video/x-matroska", ".webm": "video/webm", ".mov": "video/quicktime",
    ".qt": "video/quicktime", ".avi": "video/x-msvideo", ".ts": "video/mp2t",
    ".m2ts": "video/mp2t", ".mts": "video/mp2t", ".trp": "video/mp2t",
    ".tp": "video/mp2t", ".flv": "video/x-flv", ".f4v": "video/x-f4v",
    ".3gp": "video/3gpp", ".3g2": "video/3gpp2", ".wmv": "video/x-ms-wmv",
    ".asf": "video/x-ms-asf", ".ogv": "video/ogg", ".mpg": "video/mpeg",
    ".mpeg": "video/mpeg", ".vob": "video/x-vob", ".rm": "video/vnd.rn-realvideo",
    ".rmvb": "video/vnd.rn-realvideo", ".divx": "video/x-divx", ".xvid": "video/xvid",
    ".mxf": "video/mxf", ".m3u8": "application/vnd.apple.mpegurl", ".mpd": "application/dash+xml",
    ".mp3": "audio/mpeg", ".mp2": "audio/mp2", ".m4a": "audio/mp4",
    ".m4b": "audio/mp4", ".m4r": "audio/mp4", ".aac": "audio/aac",
    ".flac": "audio/flac", ".wav": "audio/wav", ".ogg": "audio/ogg",
    ".oga": "audio/ogg", ".opus": "audio/opus", ".wma": "audio/x-ms-wma",
    ".ac3": "audio/ac3", ".eac3": "audio/eac3", ".dts": "audio/dts",
    ".dtshd": "audio/dtshd", ".mka": "audio/x-matroska", ".aiff": "audio/aiff",
    ".aif": "audio/aiff", ".amr": "audio/amr", ".mid": "audio/midi",
    ".midi": "audio/midi", ".ape": "audio/ape", ".wv": "audio/wavpack",
    ".dsf": "audio/dsf", ".dff": "audio/dff", ".caf": "audio/caf",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
    ".webp": "image/webp", ".gif": "image/gif", ".svg": "image/svg+xml",
    ".bmp": "image/bmp", ".avif": "image/avif", ".heic": "image/heic",
    ".heif": "image/heif", ".ico": "image/x-icon", ".tiff": "image/tiff",
    ".tif": "image/tiff", ".pdf": "application/pdf", ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xls": "application/vnd.ms-excel",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".ppt": "application/vnd.ms-powerpoint",
    ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    ".odt": "application/vnd.oasis.opendocument.text",
    ".ods": "application/vnd.oasis.opendocument.spreadsheet",
    ".odp": "application/vnd.oasis.opendocument.presentation",
    ".rtf": "application/rtf", ".epub": "application/epub+zip",
    ".mobi": "application/x-mobipocket-ebook", ".azw3": "application/vnd.amazon.ebook",
    ".cbz": "application/x-cbz", ".cbr": "application/x-cbr",
    ".djvu": "image/vnd.djvu", ".zip": "application/zip",
    ".rar": "application/x-rar-compressed", ".7z": "application/x-7z-compressed",
    ".tar": "application/x-tar", ".gz": "application/gzip",
    ".bz2": "application/x-bzip2", ".xz": "application/x-xz",
    ".zst": "application/zstd", ".apk": "application/vnd.android.package-archive",
    ".iso": "application/x-iso9660-image", ".dmg": "application/x-apple-diskimage",
    ".txt": "text/plain", ".md": "text/markdown", ".json": "application/json",
    ".xml": "application/xml", ".csv": "text/csv", ".tsv": "text/tab-separated-values",
    ".html": "text/html", ".css": "text/css", ".js": "application/javascript",
    ".py": "text/x-python", ".srt": "text/srt", ".vtt": "text/vtt",
    ".ass": "text/x-ass", ".ssa": "text/x-ssa",
}


def _guess_mime_from_name(file_name: Optional[str], raw_mime: Optional[str]) -> str:
    norm = normalize_mime(raw_mime)
    if norm and norm != "application/octet-stream":
        return norm
    name = str(file_name or "").strip().lower()
    if name:
        _, ext = os.path.splitext(name)
        if ext in _EXT_MIME_FALLBACK:
            return _EXT_MIME_FALLBACK[ext]
        guessed = mimetypes.guess_type(name)[0]
        if guessed:
            return normalize_mime(guessed)
    return norm or "application/octet-stream"


def _detect_real_media_kind(mime_type: str, file_name: Optional[str], raw_kind: Optional[str] = None) -> str:
    guessed_mime = _guess_mime_from_name(file_name, mime_type)
    detected = media_kind(guessed_mime, file_name)
    if detected in ("video", "audio", "image", "code"):
        return detected
    if raw_kind in ("video", "audio", "image", "code"):
        return raw_kind
    return detected or "document"


def _trim_unlocked_locks(lock_map: Dict[str, asyncio.Lock]) -> int:
    if len(lock_map) <= MAX_LOCK_ENTRIES:
        return 0
    removed = 0
    for key in list(lock_map.keys()):
        lock = lock_map.get(key)
        if lock is not None and not lock.locked():
            lock_map.pop(key, None)
            removed += 1
    return removed


async def auto_sweep_stream_cache_once() -> int:
    removed = 0
    try:
        removed += STREAM_CHUNK_CACHE.prune_expired()
    except Exception:
        pass
    now = time.monotonic()
    for k, (_, exp) in list(_L1_META_CACHE.items()):
        if now > exp:
            _L1_META_CACHE.pop(k, None)
            removed += 1
    removed += _trim_unlocked_locks(_FILE_DOC_LOCKS)
    removed += _trim_unlocked_locks(_MSG_RESOLVE_LOCKS)
    removed += _trim_unlocked_locks(_CHUNK_FETCH_LOCKS)
    return removed


async def _auto_cache_cleaner_loop():
    _stop = asyncio.Event()
    while True:
        try:
            await asyncio.wait_for(_stop.wait(), timeout=AUTO_CACHE_CLEAR_INTERVAL)
            break
        except asyncio.TimeoutError:
            await auto_sweep_stream_cache_once()
        except asyncio.CancelledError:
            break
        except Exception:
            pass


def start_auto_cache_cleaner() -> Optional[asyncio.Task]:
    global _CACHE_CLEANER_TASK
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return None
    if _CACHE_CLEANER_TASK is None or _CACHE_CLEANER_TASK.done():
        _CACHE_CLEANER_TASK = loop.create_task(_auto_cache_cleaner_loop())
    return _CACHE_CLEANER_TASK


async def stop_auto_cache_cleaner() -> None:
    global _CACHE_CLEANER_TASK
    if _CACHE_CLEANER_TASK is not None and not _CACHE_CLEANER_TASK.done():
        _CACHE_CLEANER_TASK.cancel()
        try:
            await _CACHE_CLEANER_TASK
        except asyncio.CancelledError:
            pass
    _CACHE_CLEANER_TASK = None


async def _respect_flood_cooldown(endpoint: str = "web_stream") -> None:
    from plugins.core_utils import rate_limit_manager
    if rate_limit_manager.is_circuit_open(endpoint=endpoint):
        raise HTTPException(
            status_code=429,
            detail="⏳ ᴛᴇʟᴇɢʀᴀᴍ ꜰʟᴏᴏᴅᴡᴀɪᴛ ᴄɪʀᴄᴜɪᴛ-ʙʀᴇᴀᴋᴇʀ ᴏᴘᴇɴ",
        )
    remaining = _FLOOD_UNTIL_MONO - time.monotonic()
    if remaining > 20.0:
        rate_limit_manager.open_circuit(endpoint=endpoint, wait_s=remaining, reason="web_cooldown_over_cap")
        raise HTTPException(
            status_code=429,
            detail="⏳ ᴛᴇʟᴇɢʀᴀᴍ ꜰʟᴏᴏᴅᴡᴀɪᴛ ᴄɪʀᴄᴜɪᴛ-ʙʀᴇᴀᴋᴇʀ ᴏᴘᴇɴ",
        )
    if remaining > 0:
        await asyncio.sleep(remaining)


def _record_flood_cooldown(wait_seconds: float, endpoint: str = "web_stream") -> float:
    global _FLOOD_UNTIL_MONO
    from plugins.core_utils import rate_limit_manager
    exact = max(1.0, float(wait_seconds))
    if exact > 20.0:
        rate_limit_manager.open_circuit(endpoint=endpoint, wait_s=exact, reason="web_long_floodwait")
        target = time.monotonic() + exact
        if target > _FLOOD_UNTIL_MONO:
            _FLOOD_UNTIL_MONO = target
        return exact
    jitter = random.uniform(0.10, 0.25)
    target = time.monotonic() + exact + jitter
    if target > _FLOOD_UNTIL_MONO:
        _FLOOD_UNTIL_MONO = target
    return exact + jitter


def _extract_flood_seconds(exc: Exception) -> Optional[int]:
    val = getattr(exc, "value", None)
    err_txt = f"{type(exc).__name__} {exc}".upper()
    if "FLOOD" not in err_txt and not isinstance(val, (int, float)):
        return None
    if isinstance(val, (int, float)) and val > 0:
        return int(math.ceil(val))
    try:
        from plugins.core_utils import _flood_wait_seconds
        return max(1, int(_flood_wait_seconds(exc)))
    except Exception:
        match = re.search(r"(\d+)", str(exc))
        return max(1, int(match.group(1))) if match else 3


def _parse_range_strict(value: Optional[str], file_size: int) -> Tuple[str, Optional[Tuple[int, int]]]:
    if not value or file_size <= 0:
        return "none", None
    raw_val = value.strip()
    if "=" not in raw_val:
        return "none", None
    unit, raw = raw_val.split("=", 1)
    if unit.strip().lower() != "bytes":
        return "none", None
    if "," in raw:
        raw = raw.split(",", 1)[0].strip()
    if "-" not in raw:
        return "invalid", None
    first, last = raw.split("-", 1)
    first, last = first.strip(), last.strip()
    if not first and not last:
        return "invalid", None
    try:
        if not first:
            suffix = int(last)
            if suffix <= 0:
                return "unsatisfiable", None
            length = min(suffix, file_size)
            return "ok", (max(0, file_size - length), file_size - 1)
        start = int(first)
        if start < 0:
            return "invalid", None
        if start >= file_size:
            return "unsatisfiable", None
        if not last:
            return "ok", (start, file_size - 1)
        end = int(last)
        if end < start:
            return "unsatisfiable", None
        return "ok", (start, min(end, file_size - 1))
    except (TypeError, ValueError):
        return "invalid", None


def parse_range_header(value: Optional[str], file_size: int) -> Optional[Tuple[int, int]]:
    status, bounds = _parse_range_strict(value, file_size)
    return bounds if status == "ok" else None


def content_disposition(disposition: str, file_name: str) -> str:
    from plugins.core_utils import sanitize_filename
    safe = sanitize_filename(file_name or "download.bin", max_bytes=180)
    safe = "".join(ch if ch.isprintable() and ch not in '"\r\n' else "_" for ch in safe)
    return f'{disposition}; filename="{safe}"; filename*=UTF-8\'\'{quote(safe)}'


def compute_etag(file_id: str, file_size: int) -> str:
    digest = hashlib.md5(f"{file_id}:{file_size}".encode("utf-8")).hexdigest()[:16]
    return f'"{digest}"'


EIGHT_EXTERNAL_PLAYERS = [
    {"id": "playit", "name": "PLAYit", "badge": "Video-Audio Sync"},
    {"id": "mxplayer", "name": "MX Player", "badge": "HW+ Decoder"},
    {"id": "vlc", "name": "VLC Player", "badge": "4K / DTS / All"},
    {"id": "nplayer", "name": "nPlayer", "badge": "iOS / Android"},
    {"id": "kmplayer", "name": "KMPlayer", "badge": "4K / HEVC"},
    {"id": "potplayer", "name": "PotPlayer", "badge": "Windows / PC"},
    {"id": "splayer", "name": "S Player", "badge": "Ultra Smooth"},
    {"id": "mpv", "name": "MPV / Infuse", "badge": "Desktop / Apple"},
]


def _resolve_public_base_url(request: Request) -> str:
    raw = str(request.base_url).rstrip("/")
    fwd_proto = str(request.headers.get("x-forwarded-proto") or "").split(",")[0].strip().lower()
    if fwd_proto == "https" and raw.startswith("http://"):
        return "https://" + raw[7:]
    if str(getattr(Config, "BASE_URL", "")).startswith("https://") and raw.startswith("http://"):
        if "127.0.0.1" not in raw and "localhost" not in raw:
            return "https://" + raw[7:]
    return raw


def build_8_external_player_links(stream_url: str, file_name: str = "video.mp4") -> Dict[str, str]:
    clean_url_no_scheme = stream_url.replace("https://", "").replace("http://", "")
    scheme = "https" if stream_url.startswith("https://") else "http"
    safe_title = quote(file_name or "video.mp4")
    encoded_stream_url = quote(stream_url, safe="")
    return {
        "playit": f"playit://playerv2/video?url={encoded_stream_url}&title={safe_title}",
        "playit_intent": f"intent:{stream_url}#Intent;package=com.playit.videoplayer;type=video/*;S.title={safe_title};end",
        "mxplayer": f"intent:{stream_url}#Intent;package=com.mxtech.videoplayer.ad;type=video/*;S.title={safe_title};b.decode_mode=2;end",
        "mxplayer_pro": f"intent:{stream_url}#Intent;package=com.mxtech.videoplayer.pro;type=video/*;S.title={safe_title};b.decode_mode=2;end",
        "vlc": f"vlc://{stream_url}",
        "vlc_intent": f"intent://{clean_url_no_scheme}#Intent;scheme={scheme};package=org.videolan.vlc;type=video/*;S.title={safe_title};end",
        "nplayer": f"nplayer-{stream_url}",
        "nplayer_intent": f"intent:{stream_url}#Intent;package=com.newin.nplayer.pro;type=video/*;S.title={safe_title};end",
        "kmplayer": f"kmplayer://{stream_url}",
        "kmplayer_intent": f"intent:{stream_url}#Intent;package=com.kmplayer;type=video/*;S.title={safe_title};end",
        "potplayer": f"potplayer://{stream_url}",
        "splayer": f"intent:{stream_url}#Intent;package=com.young.simple.player;type=video/*;S.title={safe_title};end",
        "splayer_alt": f"intent:{stream_url}#Intent;package=com.splayer.video;type=video/*;S.title={safe_title};end",
        "mpv": f"mpv://{stream_url}",
        "infuse": f"infuse://x-callback-url/play?url={encoded_stream_url}",
    }


def _safe_metadata_int(value: Any) -> int:
    try:
        return max(0, int(float(value or 0)))
    except (TypeError, ValueError):
        return 0


def media_metadata_view(file_doc: Dict[str, Any]) -> Dict[str, Any]:
    raw = dict(file_doc.get("metadata") or {})
    file_id = str(file_doc.get("file_id", ""))
    file_name = str(file_doc.get("file_name") or "")
    mime_type = _guess_mime_from_name(file_name, file_doc.get("mime_type") or raw.get("mime_type"))
    kind = _detect_real_media_kind(mime_type, file_name, raw.get("media_kind"))

    audio_tracks = []
    for idx, aud in enumerate(raw.get("audio_tracks") or raw.get("audio_streams") or []):
        item = dict(aud) if isinstance(aud, dict) else {"title": str(aud or "")}
        lang_val = str(item.get("language") or item.get("lang") or "Undetermined").strip()
        if not lang_val or lang_val.lower() in ("und", "unknown", "none"):
            lang_val = "Undetermined"
        item["index"] = idx
        item["language"] = lang_val
        item["lang"] = lang_val
        codec_u = str(item.get("codec") or "Audio").upper()
        ch_n = _safe_metadata_int(item.get("channels") or 0)
        item["codec"] = codec_u
        item["channels"] = ch_n
        item["channel_layout"] = str(item.get("channel_layout") or (f"{ch_n}ch" if ch_n > 0 else "Auto"))
        item["title"] = str(item.get("title") or f"Track {idx + 1}")
        item["default"] = bool(item.get("default", idx == 0))
        if "browser_supported" not in item:
            c_low = codec_u.lower()
            item["browser_supported"] = (
                c_low in {"aac", "mp3", "opus", "vorbis", "flac", "pcm_s16le", "pcm_f32le"} and ch_n <= 2
            )
        item["needs_transcode"] = not bool(item["browser_supported"])
        if file_id and not item.get("url"):
            item["url"] = f"/api/audio/{file_id}/{idx}"
        audio_tracks.append(item)

    subtitle_tracks = []
    for idx, sub in enumerate(raw.get("subtitle_tracks") or raw.get("subtitle_streams") or []):
        item = dict(sub) if isinstance(sub, dict) else {"title": str(sub or "")}
        lang_val = str(item.get("language") or item.get("lang") or "Undetermined").strip()
        if not lang_val or lang_val.lower() in ("und", "unknown", "none"):
            lang_val = "Undetermined"
        item["index"] = idx
        item["language"] = lang_val
        item["lang"] = lang_val
        codec_u = str(item.get("codec") or "SUB").upper()
        item["codec"] = codec_u
        item["lang_code"] = str(item.get("lang_code") or "und").lower()
        item["title"] = str(item.get("title") or f"Subtitle {idx + 1}")
        item["default"] = bool(item.get("default", False))
        if "is_text_subtitle" not in item:
            item["is_text_subtitle"] = codec_u.lower() not in {
                "hdmv_pgs_subtitle", "pgssub", "dvd_subtitle", "dvdsub", "dvb_subtitle", "xsub"
            }
        if file_id and not item.get("url"):
            item["url"] = f"/api/subtitles/{file_id}/{idx}.vtt"
        subtitle_tracks.append(item)

    language = str(raw.get("language") or "").strip()
    if not language or language.lower() in ("und", "unknown", "none"):
        language = "Undetermined"
    if language == "Undetermined" and audio_tracks:
        langs = [a["language"] for a in audio_tracks if a.get("language") and a["language"] != "Undetermined"]
        if langs:
            language = ", ".join(dict.fromkeys(langs))

    audio_track = str(raw.get("audio_track") or "").strip()
    if not audio_track or audio_track.lower() in ("default audio", "unknown", "none"):
        audio_track = "Default Audio"
    if audio_tracks:
        auds = [
            f"{a['codec']} {a['channels']}ch ({a['language']})" if a["channels"] > 0 else f"{a['codec']} ({a['language']})"
            for a in audio_tracks
        ]
        if auds:
            audio_track = ", ".join(auds)

    _, ext = os.path.splitext(file_name)
    return {
        "media_kind": kind,
        "mime_type": mime_type,
        "extension": ext.lstrip(".").upper() if ext else "FILE",
        "browser_supported": True if kind in ("video", "audio", "image", "code") else browser_media_supported(mime_type, file_name),
        "duration": _safe_metadata_int(raw.get("duration")),
        "width": _safe_metadata_int(raw.get("width")),
        "height": _safe_metadata_int(raw.get("height")),
        "language": language,
        "audio_track": audio_track,
        "audio_tracks": audio_tracks,
        "subtitle_tracks": subtitle_tracks,
        "caption": str(raw.get("caption") or "").strip(),
    }


async def _cache_remove(key: str) -> None:
    _l1_set(key, None)
    delete_fn = getattr(cache, "delete", None)
    if callable(delete_fn):
        await delete_fn(key)
    else:
        await cache.set(key, None, ttl=1)


_SAFE_FILE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SAFE_LOCAL_ROOTS = (
    os.path.realpath(getattr(Config, "DOWNLOAD_DIR", os.path.join(os.getcwd(), "downloads"))),
    os.path.realpath(os.getcwd()),
)
_STREAM_METRICS: Dict[str, Any] = {
    "bytes_sent": 0,
    "stream_seconds": 0.0,
    "active_streams": 0,
}


def _is_safe_local_path(file_path: Optional[str]) -> bool:
    if not file_path or not isinstance(file_path, str):
        return False
    try:
        real_target = os.path.realpath(file_path)
        return any(
            real_target == root or real_target.startswith(root + os.sep)
            for root in _SAFE_LOCAL_ROOTS
        )
    except Exception:
        return False


def _validate_file_id(file_id: str) -> str:
    fid = str(file_id or "").strip()
    if (
        not fid
        or fid in (".", "..")
        or fid.startswith(".")
        or ".." in fid
        or "/" in fid
        or "\\" in fid
        or "\x00" in fid
        or not _SAFE_FILE_ID_RE.match(fid)
    ):
        raise HTTPException(status_code=400, detail="Invalid file identifier.")
    return fid


async def get_cached_file_doc(file_id: str, force_refresh: bool = False) -> Optional[Dict[str, Any]]:
    file_id = _validate_file_id(file_id)
    cache_key = f"file_doc_{file_id}"
    if not force_refresh:
        l1_doc = _l1_get(cache_key)
        if l1_doc is not None:
            return l1_doc
        cached_doc = await cache.get(cache_key)
        if cached_doc is not None:
            _l1_set(cache_key, cached_doc, ttl=60.0)
            return cached_doc

    async with _FILE_DOC_LOCKS[file_id]:
        if not force_refresh:
            l1_doc = _l1_get(cache_key)
            if l1_doc is not None:
                return l1_doc
            cached_doc = await cache.get(cache_key)
            if cached_doc is not None:
                _l1_set(cache_key, cached_doc, ttl=60.0)
                return cached_doc
        doc = await file_repo.get_file(file_id)
        if doc is not None:
            _l1_set(cache_key, doc, ttl=60.0)
            await cache.set(cache_key, doc, ttl=300)
        return doc


async def invalidate_file_cache(file_id: str) -> None:
    STREAM_CHUNK_CACHE.delete_prefix(f"{file_id}:")
    await asyncio.gather(
        _cache_remove(f"file_doc_{file_id}"),
        _cache_remove(f"file_{file_id}"),
        _cache_remove(f"meta_view_{file_id}"),
        _cache_remove(f"api_info_{file_id}"),
        _cache_remove(f"tg_msg_{file_id}"),
    )


async def get_cached_metadata_view(file_doc: Dict[str, Any]) -> Dict[str, Any]:
    if not file_doc:
        return {}
    file_id = str(file_doc.get("file_id", ""))
    if not file_id:
        return media_metadata_view(file_doc)
    cache_key = f"meta_view_{file_id}"
    l1_view = _l1_get(cache_key)
    if l1_view is not None:
        return l1_view
    cached_view = await cache.get(cache_key)
    if cached_view is not None:
        _l1_set(cache_key, cached_view, ttl=60.0)
        return cached_view
    view = media_metadata_view(file_doc)
    _l1_set(cache_key, view, ttl=60.0)
    await cache.set(cache_key, view, ttl=180)
    return view


async def get_cached_health_payload() -> Dict[str, Any]:
    cached_val = _l1_get("web_health_payload") or await cache.get("web_health_payload")
    if cached_val is not None:
        return cached_val
    payload = {
        "status": "healthy",
        "service": "MMW-BOT-PRO",
        "stream_speed": "Ultra Direct HTTP 206 Zero-Buffer Stream",
        "external_players": 8,
        "timestamp": float(time.time()),
        "watermark": Config.WATERMARK,
    }
    _l1_set("web_health_payload", payload, ttl=2.0)
    await cache.set("web_health_payload", payload, ttl=2, transient=True)
    return payload


async def get_cached_home_stats():
    cached_stats = _l1_get("web_home_stats") or await cache.get("web_home_stats")
    if cached_stats is not None:
        return cached_stats
    async with _STATS_LOCK:
        cached_stats = _l1_get("web_home_stats") or await cache.get("web_home_stats")
        if cached_stats is not None:
            return cached_stats
        users_count, chats_count, files_count = await asyncio.gather(
            user_repo.get_total_users(),
            chat_repo.get_total_chats(),
            file_repo.get_total_files(),
        )
        result = (users_count, chats_count, files_count)
        _l1_set("web_home_stats", result, ttl=15.0)
        await cache.set("web_home_stats", result, ttl=15)
        return result


async def get_cached_api_info(file_id: str, force_refresh: bool = False) -> Optional[Dict[str, Any]]:
    file_id = _validate_file_id(file_id)
    cache_key = f"api_info_{file_id}"
    if not force_refresh:
        cached_info = _l1_get(cache_key) or await cache.get(cache_key)
        if cached_info is not None:
            return cached_info
    file_doc = await get_cached_file_doc(file_id, force_refresh=force_refresh)
    if not file_doc:
        return None
    stream_url = f"{Config.BASE_URL}/stream/{file_id}"
    fname = file_doc.get("file_name", "video.mp4")
    metadata = media_metadata_view(file_doc) if force_refresh else await get_cached_metadata_view(file_doc)
    payload = {
        "file_id": file_doc["file_id"],
        "file_name": fname,
        "file_size": file_doc.get("file_size"),
        "file_size_formatted": humanbytes(file_doc.get("file_size", 0)),
        "mime_type": metadata.get("mime_type") or file_doc.get("mime_type"),
        "created_at": file_doc.get("created_at"),
        "stream_speed": "Ultra Direct HTTP 206 Zero-Buffer Stream",
        "stream_url": stream_url,
        "watch_url": f"{Config.BASE_URL}/watch/{file_id}",
        "download_url": f"{Config.BASE_URL}/download/{file_id}",
        "direct_download_url": f"{Config.BASE_URL}/file/{file_id}",
        "external_players": build_8_external_player_links(stream_url, fname),
        "metadata": metadata,
        "watermark": Config.WATERMARK,
    }
    _l1_set(cache_key, payload, ttl=45.0)
    await cache.set(cache_key, payload, ttl=60)
    return payload


async def get_cached_user_files(user_id: int, skip: int, limit: int) -> Dict[str, Any]:
    cache_key = f"user_files_{user_id}_{skip}_{limit}"
    cached_payload = _l1_get(cache_key) or await cache.get(cache_key)
    if cached_payload is not None:
        return cached_payload
    files, total = await asyncio.gather(
        file_repo.get_user_files(user_id, skip=skip, limit=limit),
        file_repo.get_user_files_count(user_id),
    )
    items = []
    for f in files:
        fid = f.get("file_id")
        fname = f.get("file_name", "Media.mp4")
        s_url = f"{Config.BASE_URL}/stream/{fid}"
        items.append({
            "file_id": fid,
            "file_name": fname,
            "file_size": f.get("file_size", 0),
            "file_size_formatted": humanbytes(f.get("file_size", 0)),
            "mime_type": _guess_mime_from_name(fname, f.get("mime_type")),
            "created_at": f.get("created_at"),
            "watch_url": f"{Config.BASE_URL}/watch/{fid}",
            "download_url": f"{Config.BASE_URL}/download/{fid}",
            "stream_url": s_url,
            "external_players": build_8_external_player_links(s_url, fname),
        })
    payload = {"user_id": user_id, "total": total, "skip": skip, "limit": limit, "files": items}
    _l1_set(cache_key, payload, ttl=20.0)
    await cache.set(cache_key, payload, ttl=20)
    return payload


async def get_cached_search_results(query: str) -> List[Dict[str, Any]]:
    q_hash = hashlib.md5(query.lower().encode("utf-8")).hexdigest()[:16]
    cache_key = f"search_q_{q_hash}"
    cached_res = _l1_get(cache_key) or await cache.get(cache_key)
    if cached_res is not None:
        return cached_res
    files = await file_repo.search_files(query, limit=20)
    results = []
    for f in files:
        fid = f.get("file_id")
        fname = f.get("file_name", "Media")
        results.append({
            "file_id": fid,
            "file_name": fname,
            "file_size": f.get("file_size", 0),
            "file_size_formatted": humanbytes(f.get("file_size", 0)),
            "mime_type": _guess_mime_from_name(fname, f.get("mime_type")),
            "created_at": f.get("created_at"),
            "stream_url": f"{Config.BASE_URL}/stream/{fid}",
            "watch_url": f"{Config.BASE_URL}/watch/{fid}",
            "download_url": f"{Config.BASE_URL}/download/{fid}",
            "direct_download_url": f"{Config.BASE_URL}/file/{fid}",
        })
    _l1_set(cache_key, results, ttl=20.0)
    await cache.set(cache_key, results, ttl=20)
    return results


async def resolve_telegram_message(bot: Any, file_doc: Dict[str, Any], force_refresh: bool = False):
    file_id = str(file_doc.get("file_id", ""))
    cache_key = f"tg_msg_{file_id}"
    if not force_refresh:
        cached_msg = _l1_get(cache_key) or await cache.get(cache_key)
        if cached_msg is not None:
            return cached_msg
    if not bot or not getattr(bot, "is_connected", False):
        return None
    chat_id = file_doc.get("chat_id")
    message_id = file_doc.get("message_id")
    if not chat_id or not message_id:
        return None
    async with _MSG_RESOLVE_LOCKS[file_id]:
        if not force_refresh:
            cached_msg = _l1_get(cache_key) or await cache.get(cache_key)
            if cached_msg is not None:
                return cached_msg
        fw_attempt = 0
        for attempt in range(4):
            await _respect_flood_cooldown("web_resolve_msg")
            try:
                msg = await bot.get_messages(int(chat_id), int(message_id))
                if msg and msg.media:
                    _l1_set(cache_key, msg, ttl=300.0)
                    await cache.set(cache_key, msg, ttl=900)
                    return msg
                return None
            except asyncio.CancelledError:
                raise
            except Exception as e:
                flood_s = _extract_flood_seconds(e)
                if flood_s is not None:
                    _record_flood_cooldown(flood_s, "web_resolve_msg")
                    from plugins.core_utils import pro_floodwait_sleep
                    can_retry = await pro_floodwait_sleep(
                        flood_s,
                        f"resolve_msg({file_id})",
                        attempt=fw_attempt,
                        endpoint="web_resolve_msg",
                    )
                    fw_attempt += 1
                    if not can_retry:
                        raise HTTPException(status_code=429, detail="⏳ ᴛᴇʟᴇɢʀᴀᴍ ꜰʟᴏᴏᴅᴡᴀɪᴛ ʟɪᴍɪᴛ ʀᴇᴀᴄʜᴇᴅ")
                    continue
                if attempt < 2 and any(x in f"{type(e).__name__} {e}".upper() for x in ("TIMEOUT", "CONNECTION", "RESET", "BROKEN")):
                    continue
                break
        return None


def _slice_chunk(chunk: bytes, current_part: int, part_count: int, first_part_cut: int, last_part_cut: int) -> bytes:
    mv = memoryview(chunk)
    if part_count == 1:
        return bytes(mv[first_part_cut:last_part_cut])
    if current_part == 1:
        return bytes(mv[first_part_cut:])
    if current_part == part_count:
        return bytes(mv[:last_part_cut])
    return chunk


def _is_pinned_edge_chunk(chunk_idx: int, last_chunk_index: int) -> bool:
    if chunk_idx <= 1:
        return True
    if last_chunk_index >= 0 and chunk_idx >= max(0, last_chunk_index - 1):
        return True
    return False


def _extract_tg_file_id(msg_obj: Any) -> Optional[str]:
    media_ref = (
        getattr(msg_obj, "video", None)
        or getattr(msg_obj, "document", None)
        or getattr(msg_obj, "audio", None)
        or getattr(msg_obj, "animation", None)
        or getattr(msg_obj, "voice", None)
        or getattr(msg_obj, "video_note", None)
        or getattr(msg_obj, "sticker", None)
    )
    if media_ref is None:
        photo = getattr(msg_obj, "photo", None)
        if isinstance(photo, (list, tuple)) and photo:
            media_ref = photo[-1]
        else:
            media_ref = photo
    return getattr(media_ref, "file_id", None)


async def _get_or_fetch_edge_chunk(
    bot: Any,
    file_doc: Dict[str, Any],
    chunk_idx: int,
    request: Optional[Request] = None,
) -> Optional[bytes]:
    file_id = str(file_doc.get("file_id", ""))
    cache_key = f"{file_id}:{chunk_idx}"
    cached = STREAM_CHUNK_CACHE.get(cache_key)
    if cached:
        return cached

    inflight_fut = STREAM_CHUNK_CACHE._inflight.get(cache_key)
    if inflight_fut is not None and not inflight_fut.done():
        try:
            return await asyncio.shield(inflight_fut)
        except Exception:
            pass

    async with _CHUNK_FETCH_LOCKS[cache_key]:
        cached = STREAM_CHUNK_CACHE.get(cache_key)
        if cached:
            return cached
        if request is not None and await request.is_disconnected():
            return None

        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        STREAM_CHUNK_CACHE._inflight[cache_key] = fut
        try:
            msg = await resolve_telegram_message(bot, file_doc)
            if not msg:
                if not fut.done():
                    fut.set_result(None)
                return None

            active_msg = msg
            fw_attempt = 0
            for attempt in range(4):
                await _respect_flood_cooldown("web_edge_chunk")
                try:
                    async for raw_chunk in bot.stream_media(active_msg, offset=chunk_idx, limit=1):
                        if raw_chunk:
                            data = bytes(raw_chunk) if not isinstance(raw_chunk, bytes) else raw_chunk
                            STREAM_CHUNK_CACHE.set(cache_key, data, ttl=600.0, pinned=True)
                            if not fut.done():
                                fut.set_result(data)
                            return data
                    if not fut.done():
                        fut.set_result(None)
                    return None
                except asyncio.CancelledError:
                    raise
                except Exception as err:
                    flood_s = _extract_flood_seconds(err)
                    if flood_s is not None:
                        _record_flood_cooldown(flood_s, "web_edge_chunk")
                        from plugins.core_utils import pro_floodwait_sleep
                        can_retry = await pro_floodwait_sleep(
                            flood_s,
                            f"edge_chunk({file_id}:{chunk_idx})",
                            attempt=fw_attempt,
                            endpoint="web_edge_chunk",
                        )
                        fw_attempt += 1
                        if not can_retry:
                            raise HTTPException(status_code=429, detail="⏳ ᴛᴇʟᴇɢʀᴀᴍ ᴇᴅɢᴇ ᴄʜᴜɴᴋ ꜰʟᴏᴏᴅ ʟɪᴍɪᴛ")
                        continue
                    err_txt = f"{type(err).__name__} {err}".upper()
                    if any(x in err_txt for x in ("AUTH_BYTES_INVALID", "AUTHBYTESINVALID", "AUTH_KEY_UNREGISTERED")):
                        tg_fid = _extract_tg_file_id(active_msg)
                        target_dc = bot._resolve_target_dc(tg_fid) if (tg_fid and hasattr(bot, "_resolve_target_dc")) else None
                        reset_fn = getattr(bot, "reset_media_sessions", None)
                        if callable(reset_fn):
                            await reset_fn(dc_id=target_dc)
                    if attempt < 2:
                        refreshed = await resolve_telegram_message(bot, file_doc, force_refresh=True)
                        if refreshed is not None:
                            active_msg = refreshed
                            continue
                    if not fut.done():
                        fut.set_result(None)
                    return None
        finally:
            STREAM_CHUNK_CACHE._inflight.pop(cache_key, None)
            if not fut.done():
                fut.set_result(None)
    return None


def _schedule_sliding_lookahead(bot: Any, file_doc: Dict[str, Any], next_idx: int, last_chunk_index: int) -> None:
    return None


async def iter_12mbps_file_stream(
    file_path: Optional[str],
    bot: Any,
    file_doc: Dict[str, Any],
    start: int,
    end: int,
    request: Optional[Request] = None,
) -> AsyncGenerator[bytes, None]:
    content_length = (end - start) + 1
    file_id = str(file_doc.get("file_id", ""))
    total_file_size = _safe_metadata_int(file_doc.get("file_size", 0))
    last_chunk_index = max(0, (total_file_size - 1) // CHUNK_SIZE) if total_file_size > 0 else -1

    async with _STREAM_SEMAPHORE:
        if file_path and _is_safe_local_path(file_path) and os.path.exists(file_path):
            if aiofiles is not None:
                async with aiofiles.open(file_path, "rb") as f:
                    await f.seek(start)
                    remaining = content_length
                    first_read = True
                    while remaining > 0:
                        if request is not None and await request.is_disconnected():
                            return
                        read_size = min(FIRST_FRAME_SLICE if first_read else LOCAL_READ_CHUNK, remaining)
                        first_read = False
                        data = await f.read(read_size)
                        if not data:
                            break
                        remaining -= len(data)
                        yield data
            else:
                def _open_and_seek():
                    fh = open(file_path, "rb")
                    fh.seek(start)
                    return fh

                f = await asyncio.to_thread(_open_and_seek)
                try:
                    remaining = content_length
                    first_read = True
                    while remaining > 0:
                        if request is not None and await request.is_disconnected():
                            return
                        read_size = min(FIRST_FRAME_SLICE if first_read else LOCAL_READ_CHUNK, remaining)
                        first_read = False
                        data = await asyncio.to_thread(f.read, read_size)
                        if not data:
                            break
                        remaining -= len(data)
                        yield data
                finally:
                    await asyncio.to_thread(f.close)
            return

        offset_chunks = start // CHUNK_SIZE
        end_chunk = end // CHUNK_SIZE
        first_part_cut = start % CHUNK_SIZE
        last_part_cut = (end % CHUNK_SIZE) + 1
        part_count = (end_chunk - offset_chunks) + 1

        if part_count == 1 and _is_pinned_edge_chunk(offset_chunks, last_chunk_index):
            edge_chunk = await _get_or_fetch_edge_chunk(bot, file_doc, offset_chunks, request=request)
            if edge_chunk:
                sliced = edge_chunk[first_part_cut:last_part_cut]
                if len(sliced) > content_length:
                    sliced = sliced[:content_length]
                if sliced:
                    yield sliced
                return

        current_part = 1
        remaining_bytes = content_length
        while current_part <= part_count and remaining_bytes > 0:
            chunk_idx_now = offset_chunks + current_part - 1
            cached_chunk = STREAM_CHUNK_CACHE.get(f"{file_id}:{chunk_idx_now}")
            if not cached_chunk:
                break
            if request is not None and await request.is_disconnected():
                return
            sliced = _slice_chunk(cached_chunk, current_part, part_count, first_part_cut, last_part_cut)
            if len(sliced) > remaining_bytes:
                sliced = sliced[:remaining_bytes]
            if current_part == 1 and len(sliced) > FIRST_FRAME_SLICE:
                yield sliced[:FIRST_FRAME_SLICE]
                remaining_bytes -= FIRST_FRAME_SLICE
                rest = sliced[FIRST_FRAME_SLICE:]
                if rest:
                    yield rest
                    remaining_bytes -= len(rest)
            elif sliced:
                yield sliced
                remaining_bytes -= len(sliced)
            current_part += 1

        if current_part > part_count or remaining_bytes <= 0:
            return

        msg = await resolve_telegram_message(bot, file_doc)
        if not msg:
            return
        active_msg = msg
        transient_retries = 0
        max_transient_retries = 4
        flood_retries = 0
        max_flood_retries = 2

        while current_part <= part_count and remaining_bytes > 0:
            await _respect_flood_cooldown("web_stream_media")
            prefetch_q: asyncio.Queue = asyncio.Queue(maxsize=STREAM_READAHEAD_CHUNKS)
            _SENTINEL = object()

            async def _sequential_producer(m_obj, start_off, lim):
                emitted_error = False
                try:
                    async for raw_chunk in bot.stream_media(m_obj, offset=start_off, limit=lim):
                        if not raw_chunk:
                            break
                        chunk_b = bytes(raw_chunk) if not isinstance(raw_chunk, bytes) else raw_chunk
                        await prefetch_q.put((chunk_b, None))
                except asyncio.CancelledError:
                    return
                except Exception as prod_err:
                    emitted_error = True
                    try:
                        await prefetch_q.put((None, prod_err))
                    except BaseException:
                        pass
                finally:
                    if not emitted_error:
                        try:
                            await prefetch_q.put((_SENTINEL, None))
                        except BaseException:
                            pass

            prod_task = asyncio.create_task(
                _sequential_producer(
                    active_msg,
                    offset_chunks + current_part - 1,
                    part_count - current_part + 1,
                )
            )
            last_data_ts = time.monotonic()
            try:
                while current_part <= part_count and remaining_bytes > 0:
                    if request is not None and await request.is_disconnected():
                        return
                    try:
                        item, prod_err = await asyncio.wait_for(prefetch_q.get(), timeout=PREFETCH_GET_TIMEOUT_S)
                    except asyncio.TimeoutError:
                        if request is not None and await request.is_disconnected():
                            return
                        if (time.monotonic() - last_data_ts) > STREAM_STALL_TIMEOUT_S:
                            raise TimeoutError("Upstream Telegram chunk stalled")
                        continue
                    if prod_err is not None:
                        raise prod_err
                    if item is _SENTINEL or not item:
                        break
                    last_data_ts = time.monotonic()
                    chunk = item
                    chunk_index = offset_chunks + current_part - 1
                    is_pinned = _is_pinned_edge_chunk(chunk_index, last_chunk_index)
                    STREAM_CHUNK_CACHE.set(
                        f"{file_id}:{chunk_index}",
                        chunk,
                        ttl=600.0 if is_pinned else 180.0,
                        pinned=is_pinned,
                    )
                    sliced = _slice_chunk(chunk, current_part, part_count, first_part_cut, last_part_cut)
                    if len(sliced) > remaining_bytes:
                        sliced = sliced[:remaining_bytes]
                    if current_part == 1 and len(sliced) > FIRST_FRAME_SLICE:
                        yield sliced[:FIRST_FRAME_SLICE]
                        remaining_bytes -= FIRST_FRAME_SLICE
                        rest = sliced[FIRST_FRAME_SLICE:]
                        if rest:
                            yield rest
                            remaining_bytes -= len(rest)
                    elif sliced:
                        yield sliced
                        remaining_bytes -= len(sliced)
                    current_part += 1
                    transient_retries = 0
                break
            except asyncio.CancelledError:
                raise
            except Exception as inner_err:
                flood_s = _extract_flood_seconds(inner_err)
                if flood_s is not None:
                    flood_retries += 1
                    _record_flood_cooldown(flood_s, "web_stream_media")
                    from plugins.core_utils import pro_floodwait_sleep
                    if flood_retries > max_flood_retries or not await pro_floodwait_sleep(
                        flood_s,
                        f"stream_media({file_id})",
                        attempt=flood_retries - 1,
                        endpoint="web_stream_media",
                    ):
                        raise RuntimeError("Telegram media stream flood limit") from inner_err
                    continue
                if getattr(bot, "_stopping", False) or not getattr(bot, "is_connected", True):
                    return
                err_txt = f"{type(inner_err).__name__} {inner_err}".upper()
                transient_retries += 1
                if transient_retries <= max_transient_retries:
                    if "FILE_REFERENCE" in err_txt:
                        refreshed = await resolve_telegram_message(bot, file_doc, force_refresh=True)
                        if refreshed is not None:
                            active_msg = refreshed
                            continue
                    if any(x in err_txt for x in ("AUTH_BYTES_INVALID", "AUTHBYTESINVALID", "AUTH_KEY_UNREGISTERED")):
                        tg_fid = _extract_tg_file_id(active_msg)
                        target_dc = bot._resolve_target_dc(tg_fid) if (tg_fid and hasattr(bot, "_resolve_target_dc")) else None
                        reset_fn = getattr(bot, "reset_media_sessions", None)
                        if callable(reset_fn):
                            await reset_fn(dc_id=target_dc)
                        else:
                            try:
                                from plugins.core_services import _clear_stale_media_sessions
                                await _clear_stale_media_sessions(bot, dc_id=target_dc)
                            except Exception:
                                pass
                    refreshed = await resolve_telegram_message(bot, file_doc, force_refresh=True)
                    if refreshed is not None:
                        active_msg = refreshed
                        continue
                raise RuntimeError("Telegram media stream failed") from inner_err
            finally:
                if not prod_task.done():
                    prod_task.cancel()
                    try:
                        await prod_task
                    except BaseException:
                        pass


class SafeStreamingResponse(StreamingResponse):
    async def stream_response(self, send) -> None:
        await asyncio.wait_for(
            send({
                "type": "http.response.start",
                "status": self.status_code,
                "headers": self.raw_headers,
            }),
            timeout=STREAM_WRITE_TIMEOUT_S,
        )
        t_start = time.monotonic()
        _STREAM_METRICS["active_streams"] += 1
        sent_bytes = 0
        try:
            async for chunk in self.body_iterator:
                if not isinstance(chunk, (bytes, memoryview)):
                    chunk = chunk.encode(self.charset)
                if chunk:
                    sent_bytes += len(chunk)
                    await asyncio.wait_for(
                        send({"type": "http.response.body", "body": chunk, "more_body": True}),
                        timeout=STREAM_WRITE_TIMEOUT_S,
                    )
            await asyncio.wait_for(
                send({"type": "http.response.body", "body": b"", "more_body": False}),
                timeout=STREAM_WRITE_TIMEOUT_S,
            )
        except (RuntimeError, ConnectionResetError, BrokenPipeError, asyncio.CancelledError, asyncio.TimeoutError) as exc:
            msg = str(exc)
            if "Response content shorter than Content-Length" in msg or isinstance(
                exc, (ConnectionResetError, BrokenPipeError, asyncio.CancelledError, asyncio.TimeoutError)
            ):
                return
            raise
        finally:
            _STREAM_METRICS["active_streams"] = max(0, _STREAM_METRICS["active_streams"] - 1)
            elapsed = max(0.0, time.monotonic() - t_start)
            if sent_bytes > 0:
                _STREAM_METRICS["bytes_sent"] += sent_bytes
                _STREAM_METRICS["stream_seconds"] += elapsed
            aclose = getattr(self.body_iterator, "aclose", None)
            if callable(aclose):
                try:
                    await aclose()
                except Exception:
                    pass


async def _prime_stream_iterator(
    iterator: AsyncGenerator[bytes, None],
    timeout_s: float = PRIME_TIMEOUT_S,
):
    try:
        first_chunk = await asyncio.wait_for(iterator.__anext__(), timeout=timeout_s)
    except Exception:
        aclose = getattr(iterator, "aclose", None)
        if callable(aclose):
            try:
                await aclose()
            except Exception:
                pass
        return None

    async def _chained():
        try:
            if first_chunk:
                yield first_chunk
            async for chunk in iterator:
                yield chunk
        finally:
            aclose = getattr(iterator, "aclose", None)
            if callable(aclose):
                try:
                    await aclose()
                except Exception:
                    pass

    return _chained()


pages_router = APIRouter()
stream_router = APIRouter()
api_router = APIRouter(prefix="/api")

_CURRENT_DIR = os.path.dirname(os.path.abspath(__file__))
_ROOT_DIR = os.path.dirname(_CURRENT_DIR)
_CANDIDATE_TEMPLATE_DIRS = [
    _CURRENT_DIR,
    os.path.join(_CURRENT_DIR, "templates"),
    os.path.join(_ROOT_DIR, "app", "web", "templates"),
]
_TEMPLATE_DIR = next((c for c in _CANDIDATE_TEMPLATE_DIRS if os.path.exists(os.path.join(c, "watch.html"))), _CURRENT_DIR)
templates = Jinja2Templates(directory=_TEMPLATE_DIR)
try:
    templates.env.auto_reload = False
    templates.env.cache_size = 400
except Exception:
    pass


def _render_template(request: Request, name: str, context: Dict[str, Any]):
    ctx = dict(context)
    ctx.setdefault("request", request)
    fid = ctx.get("file_id")
    base_url = _resolve_public_base_url(request) if fid else ""
    cache_key = f"html:{name}:{fid}:{base_url}" if fid else ""
    if cache_key:
        cached_html = _l1_get(cache_key)
        if isinstance(cached_html, str) and cached_html:
            return HTMLResponse(content=cached_html, status_code=200)
    try:
        tmpl = templates.env.get_template(name)
        rendered = tmpl.render(ctx)
        if cache_key and isinstance(rendered, str) and rendered:
            _l1_set(cache_key, rendered, ttl=60.0)
        return HTMLResponse(content=rendered, status_code=200)
    except Exception:
        try:
            return templates.TemplateResponse(request=request, name=name, context=ctx)
        except TypeError:
            return templates.TemplateResponse(name, ctx)


_FAVICON_SVG = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
    '<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
    '<stop offset="0%" stop-color="#3b82f6"/><stop offset="100%" stop-color="#06b6d4"/>'
    '</linearGradient></defs>'
    '<rect width="64" height="64" rx="16" fill="url(#g)"/>'
    '<polygon points="24,18 24,46 48,32" fill="#ffffff"/>'
    '</svg>'
)


@pages_router.get("/favicon.ico")
@pages_router.head("/favicon.ico")
async def favicon_ico(request: Request):
    headers = {"Content-Type": "image/svg+xml", "Cache-Control": "public, max-age=86400"}
    if request.method == "HEAD":
        return Response(status_code=200, headers=headers)
    return Response(content=_FAVICON_SVG, status_code=200, media_type="image/svg+xml", headers=headers)


@pages_router.get("/alive")
@pages_router.head("/alive")
async def alive_text_check(request: Request):
    headers = {"Content-Type": "text/plain; charset=utf-8", "Cache-Control": "no-store"}
    if request.method == "HEAD":
        return Response(status_code=200, headers=headers)
    return Response(content="I am Alive...!!!", status_code=200, media_type="text/plain", headers=headers)


@pages_router.get("/health")
@pages_router.head("/health")
async def health_check(request: Request):
    if request.method == "HEAD":
        return Response(status_code=200, headers={"Cache-Control": "no-store"})
    rss_mb = 0.0
    try:
        import psutil as _ps_h
        rss_mb = round(_ps_h.Process(os.getpid()).memory_info().rss / (1024 * 1024), 1)
    except Exception:
        rss_mb = 0.0
    cstats = cache.stats() if hasattr(cache, "stats") else {}
    s_bytes = int(_STREAM_METRICS.get("bytes_sent", 0))
    s_secs = float(_STREAM_METRICS.get("stream_seconds", 0.0))
    avg_mb_s = round((s_bytes / (1024 * 1024)) / s_secs, 2) if s_secs > 0 else 0.0
    db_ok = bool(getattr(mongo, "is_connected", False))
    return _json_resp(
        {
            "status": "ok",
            "bot": Config.BOT_NAME,
            "uptime_s": round(max(0.0, time.time() - getattr(request.app.state, "start_time", time.time())), 1),
            "ram_mb": rss_mb,
            "low_ram_mode": _IS_LOW_RAM_HOST,
            "db_status": "mongodb" if db_ok else "in_memory_fallback",
            "db_connected": db_ok,
            "cache_hit_pct": cstats.get("hit_ratio_percent", cstats.get("hit_rate", 0.0)),
            "throughput_mb_s": avg_mb_s,
            "stream_total_mb": round(s_bytes / (1024 * 1024), 2),
            "active_streams": int(_STREAM_METRICS.get("active_streams", 0)),
            "stream_cache": STREAM_CHUNK_CACHE.stats() if hasattr(STREAM_CHUNK_CACHE, "stats") else {},
        },
        headers={"Cache-Control": "no-store"},
    )


@pages_router.get("/")
@pages_router.head("/")
async def index_page(request: Request):
    stats = await get_cached_home_stats()
    etag = f'W/"idx-{stats[0]}-{stats[1]}-{stats[2]}"'
    cache_headers = {"ETag": etag, "Cache-Control": "public, max-age=60, stale-while-revalidate=300", "Vary": "Accept-Encoding"}
    if _etag_matches(request, etag):
        return Response(status_code=304, headers=cache_headers)
    if request.method == "HEAD":
        return Response(status_code=200, headers={**cache_headers, "Content-Type": "text/html; charset=utf-8"})
    response = _render_template(request, "index.html", {
        "request": request,
        "stats": stats,
        "users_count": stats[0],
        "chats_count": stats[1],
        "files_count": stats[2],
        "base_url": _resolve_public_base_url(request),
        "watermark": Config.WATERMARK,
        "watermark_url": Config.WATERMARK_URL,
        "bot_name": Config.BOT_NAME,
    })
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=300"
    response.headers["Vary"] = "Accept-Encoding"
    return response


async def _serve_raw_media(
    request: Request,
    file_doc: dict,
    file_id: str,
    range_header: Optional[str],
    disposition: str = "inline",
):
    file_path = file_doc.get("file_path")
    if file_path and not _is_safe_local_path(file_path):
        file_path = None
    bot = getattr(request.app.state, "bot", None)

    if file_path and os.path.exists(file_path):
        file_size = os.path.getsize(file_path)
    else:
        file_size = _safe_metadata_int(file_doc.get("file_size", 0))

    if file_size <= 0 and bot is not None:
        try:
            resolved_msg = await resolve_telegram_message(bot, file_doc)
            if resolved_msg is not None:
                m_obj = (
                    getattr(resolved_msg, "video", None)
                    or getattr(resolved_msg, "document", None)
                    or getattr(resolved_msg, "audio", None)
                    or getattr(resolved_msg, "animation", None)
                    or getattr(resolved_msg, "voice", None)
                    or getattr(resolved_msg, "video_note", None)
                    or getattr(resolved_msg, "sticker", None)
                )
                if m_obj is None:
                    photo = getattr(resolved_msg, "photo", None)
                    m_obj = photo[-1] if isinstance(photo, (list, tuple)) and photo else photo
                file_size = _safe_metadata_int(getattr(m_obj, "file_size", 0))
        except Exception:
            pass

    if file_size <= 0:
        raise HTTPException(status_code=404, detail="File size invalid or source unavailable.")

    file_name = file_doc.get("file_name", "media.mp4")
    mime_type = _guess_mime_from_name(file_name, file_doc.get("mime_type"))
    etag = compute_etag(file_id, file_size)

    if_range = request.headers.get("if-range")
    if if_range is not None:
        clean_ir = if_range.strip()
        if clean_ir.startswith("W/"):
            clean_ir = clean_ir[2:].strip()
        if clean_ir.startswith('"') and clean_ir != etag:
            range_header = None

    if not range_header and _etag_matches(request, etag):
        return Response(
            status_code=304,
            headers={"ETag": etag, "Cache-Control": "public, max-age=3600, no-transform"},
        )

    range_status, parsed_range = _parse_range_strict(range_header, file_size)
    if range_status == "unsatisfiable":
        return Response(
            status_code=416,
            headers={
                "Content-Range": f"bytes */{file_size}",
                "Accept-Ranges": "bytes",
                "Access-Control-Allow-Origin": "*",
                "Access-Control-Expose-Headers": "Content-Length, Content-Range, Accept-Ranges, ETag",
            },
        )
    if parsed_range is None:
        start, end = 0, max(0, file_size - 1)
        is_partial = False
    else:
        start, end = parsed_range
        is_partial = True

    content_length = (end - start) + 1
    status_code = 206 if is_partial else 200
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Type": mime_type,
        "Content-Length": str(content_length),
        "Content-Disposition": content_disposition(disposition, file_name),
        "ETag": etag,
        "X-Stream-Mode": "ultra-direct-http-206",
        "X-Accel-Buffering": "no",
        "Cache-Control": "public, max-age=3600, no-transform",
        "Connection": "keep-alive",
        "Vary": "Range",
        "Access-Control-Allow-Origin": "*",
        "Access-Control-Expose-Headers": "Content-Length, Content-Range, Accept-Ranges, ETag, Content-Disposition",
    }
    if is_partial:
        headers["Content-Range"] = f"bytes {start}-{end}/{file_size}"

    if request.method == "HEAD":
        return Response(status_code=status_code, headers=headers)

    primed = await _prime_stream_iterator(
        iter_12mbps_file_stream(file_path, bot, file_doc, start, end, request),
        timeout_s=PRIME_TIMEOUT_S,
    )
    if primed is None and bot is not None:
        await resolve_telegram_message(bot, file_doc, force_refresh=True)
        primed = await _prime_stream_iterator(
            iter_12mbps_file_stream(file_path, bot, file_doc, start, end, request),
            timeout_s=PRIME_TIMEOUT_S,
        )
    if primed is None:
        raise HTTPException(
            status_code=503,
            detail="Upstream media stream temporarily unavailable. Please retry.",
            headers={"Retry-After": "2"},
        )

    return SafeStreamingResponse(
        primed,
        status_code=status_code,
        headers=headers,
        media_type=mime_type,
    )


async def _warmup_stream_edges(bot: Any, file_doc: Dict[str, Any]) -> None:
    if not bot or not file_doc:
        return
    file_path = file_doc.get("file_path")
    if file_path and os.path.exists(file_path):
        return
    file_id = str(file_doc.get("file_id", ""))
    if not file_id:
        return
    key0 = f"{file_id}:0"
    if STREAM_CHUNK_CACHE.contains(key0) or key0 in STREAM_CHUNK_CACHE._inflight:
        return
    try:
        await _get_or_fetch_edge_chunk(bot, file_doc, 0)
    except Exception:
        pass


@pages_router.get("/watch/{file_id}")
@pages_router.head("/watch/{file_id}")
async def watch_page(request: Request, file_id: str):
    file_id = _validate_file_id(file_id)
    file_doc = await get_cached_file_doc(file_id)
    if not file_doc:
        raise HTTPException(status_code=404, detail="Stream link expired or file not found.")

    file_name = str(file_doc.get("file_name") or file_doc.get("name") or "Media Stream.mp4")
    file_size = _safe_metadata_int(file_doc.get("file_size") or file_doc.get("size", 0))
    etag_digest = hashlib.md5(f"watch:{file_id}:{file_size}:{file_name}".encode("utf-8")).hexdigest()[:16]
    etag = f'W/"{etag_digest}"'
    cache_headers = {"ETag": etag, "Cache-Control": "public, max-age=60, stale-while-revalidate=300", "Vary": "Accept-Encoding"}
    if _etag_matches(request, etag):
        return Response(status_code=304, headers=cache_headers)
    if request.method == "HEAD":
        return Response(status_code=200, headers={**cache_headers, "Content-Type": "text/html; charset=utf-8"})

    file_size_str = humanbytes(file_size)
    mime_type = _guess_mime_from_name(file_name, file_doc.get("mime_type"))
    try:
        metadata = await get_cached_metadata_view(file_doc)
        if not isinstance(metadata, dict):
            metadata = {}
    except Exception:
        metadata = {
            "media_kind": "video" if str(mime_type).startswith("video/") else "audio" if str(mime_type).startswith("audio/") else "file",
            "mime_type": mime_type,
            "extension": os.path.splitext(file_name)[1].lstrip(".").upper() or "MEDIA",
            "subtitle_tracks": [],
        }

    bot = getattr(request.app.state, "bot", None)
    if bot is not None:
        try:
            asyncio.create_task(_warmup_stream_edges(bot, file_doc))
        except Exception:
            pass

    base_url = _resolve_public_base_url(request)
    stream_url = f"{base_url}/stream/{file_id}"
    download_url = f"{base_url}/dl/{file_id}?raw=1"
    dl_page_url = f"{base_url}/dl/{file_id}"
    try:
        player_links = build_8_external_player_links(stream_url, file_name)
    except Exception:
        player_links = []

    try:
        response = _render_template(request, "watch.html", {
            "request": request,
            "file_id": file_id,
            "file_name": file_name,
            "file_size": file_size_str,
            "file_size_bytes": file_size,
            "mime_type": mime_type,
            "metadata": metadata,
            "stream_url": stream_url,
            "download_url": download_url,
            "dl_page_url": dl_page_url,
            "dl_hub_url": dl_page_url,
            "player_links": player_links,
            "stream_speed": "Ultra Direct HTTP 206 Zero-Buffer Stream",
            "watermark": Config.WATERMARK,
            "watermark_url": Config.WATERMARK_URL,
            "bot_name": Config.BOT_NAME,
        })
    except Exception as exc:
        logger.warning(f"⚠️ ᴡᴀᴛᴄʜ ᴛᴇᴍᴘʟᴀᴛᴇ ғᴀʟʟʙᴀᴄᴋ ({file_id}): {exc}")
        from html import escape as _html_escape
        safe_name = _html_escape(file_name)
        safe_stream = _html_escape(stream_url)
        safe_dl = _html_escape(download_url)
        fallback_html = (
            "<!doctype html><html><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'><title>{safe_name}</title>"
            "<style>body{margin:0;background:#090d16;color:#e2e8f0;font-family:system-ui,sans-serif;display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:100vh;padding:20px;box-sizing:border-box}"
            "video{max-width:100%;max-height:72vh;border-radius:12px;background:#000}a{color:#38bdf8;text-decoration:none;margin-top:16px;padding:10px 18px;border:1px solid #38bdf8;border-radius:8px;font-weight:600}</style>"
            f"</head><body><h3 style='text-align:center;word-break:break-word'>{safe_name}</h3>"
            f"<video controls autoplay playsinline src='{safe_stream}'></video>"
            f"<a href='{safe_dl}'>⬇️ ᴅᴏᴡɴʟᴏᴀᴅ ({_html_escape(file_size_str)})</a></body></html>"
        )
        response = HTMLResponse(content=fallback_html, status_code=200)
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=300"
    response.headers["Vary"] = "Accept-Encoding"
    return response


@pages_router.options("/dl/{file_id}")
async def download_page_options(file_id: str):
    _validate_file_id(file_id)
    return Response(
        status_code=204,
        headers={
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
            "Access-Control-Allow-Headers": "Range, Content-Type, Accept, Origin",
            "Access-Control-Expose-Headers": "Content-Length, Content-Range, Accept-Ranges, ETag, Content-Disposition",
            "Access-Control-Max-Age": "86400",
        },
    )


@pages_router.get("/dl/{file_id}")
@pages_router.head("/dl/{file_id}")
async def download_page(
    request: Request,
    file_id: str,
    raw: Optional[str] = None,
    stream: Optional[str] = None,
    download: Optional[str] = None,
    range: str = Header(None),
):
    file_id = _validate_file_id(file_id)
    file_doc = await get_cached_file_doc(file_id)
    if not file_doc:
        raise HTTPException(status_code=404, detail="File not found or link expired.")

    is_raw = str(raw or "").lower() in ("1", "true", "yes") or str(download or "").lower() in ("1", "true", "yes")
    is_stream = str(stream or "").lower() in ("1", "true", "yes") or bool(range)
    if is_raw or is_stream:
        disp = "attachment" if is_raw else "inline"
        return await _serve_raw_media(request, file_doc, file_id, range, disposition=disp)

    file_name = str(file_doc.get("file_name") or file_doc.get("name") or "download.mp4")
    file_size_bytes = _safe_metadata_int(file_doc.get("file_size") or file_doc.get("size", 0))
    etag_digest = hashlib.md5(f"dl:{file_id}:{file_size_bytes}:{file_name}".encode("utf-8")).hexdigest()[:16]
    etag = f'W/"{etag_digest}"'
    cache_headers = {"ETag": etag, "Cache-Control": "public, max-age=60, stale-while-revalidate=300", "Vary": "Accept-Encoding"}
    if _etag_matches(request, etag):
        return Response(status_code=304, headers=cache_headers)
    if request.method == "HEAD":
        return Response(status_code=200, headers={**cache_headers, "Content-Type": "text/html; charset=utf-8"})

    file_size = humanbytes(file_size_bytes)
    fallback_mime = _guess_mime_from_name(file_name, file_doc.get("mime_type"))
    try:
        metadata = await get_cached_metadata_view(file_doc)
        if not isinstance(metadata, dict):
            metadata = {}
    except Exception:
        metadata = {
            "media_kind": "video" if str(fallback_mime).startswith("video/") else "audio" if str(fallback_mime).startswith("audio/") else "file",
            "mime_type": fallback_mime,
            "extension": os.path.splitext(file_name)[1].lstrip(".").upper() or "FILE",
            "subtitle_tracks": [],
        }
    mime_type = metadata.get("mime_type") or fallback_mime

    base_url = _resolve_public_base_url(request)
    stream_url = f"{base_url}/stream/{file_id}"
    download_url = f"{base_url}/dl/{file_id}?raw=1"
    watch_url = f"{base_url}/watch/{file_id}"
    try:
        player_links = build_8_external_player_links(stream_url, file_name)
    except Exception:
        player_links = []

    try:
        response = _render_template(request, "dl.html", {
            "request": request,
            "file_id": file_id,
            "file_name": file_name,
            "file_size": file_size,
            "file_size_bytes": file_size_bytes,
            "mime_type": mime_type,
            "metadata": metadata,
            "stream_url": stream_url,
            "download_url": download_url,
            "watch_url": watch_url,
            "player_links": player_links,
            "stream_speed": "Ultra Direct HTTP 206 Zero-Buffer Stream",
            "watermark": Config.WATERMARK,
            "watermark_url": Config.WATERMARK_URL,
            "bot_name": Config.BOT_NAME,
        })
    except Exception as exc:
        logger.warning(f"⚠️ ᴅᴏᴡɴʟᴏᴀᴅ ᴛᴇᴍᴘʟᴀᴛᴇ ғᴀʟʟʙᴀᴄᴋ ({file_id}): {exc}")
        from html import escape as _html_escape
        safe_name = _html_escape(file_name)
        safe_dl = _html_escape(download_url)
        safe_watch = _html_escape(watch_url)
        fallback_html = (
            "<!doctype html><html><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width,initial-scale=1'><title>{safe_name}</title>"
            "<style>body{margin:0;background:#090d16;color:#e2e8f0;font-family:system-ui,sans-serif;display:flex;flex-direction:column;align-items:center;justify-content:center;min-height:100vh;padding:20px;box-sizing:border-box}"
            "a{color:#38bdf8;text-decoration:none;margin:8px;padding:12px 22px;border:1px solid #38bdf8;border-radius:8px;font-weight:600}</style>"
            f"</head><body><h3 style='text-align:center;word-break:break-word'>{safe_name}</h3>"
            f"<p>{_html_escape(file_size)}</p>"
            f"<a href='{safe_dl}'>⬇️ ᴅᴏᴡɴʟᴏᴀᴅ ɴᴏᴡ</a>"
            f"<a href='{safe_watch}'>🎬 ᴡᴀᴛᴄʜ ᴏɴʟɪɴᴇ</a></body></html>"
        )
        response = HTMLResponse(content=fallback_html, status_code=200)
    response.headers["ETag"] = etag
    response.headers["Cache-Control"] = "public, max-age=60, stale-while-revalidate=300"
    response.headers["Vary"] = "Accept-Encoding"
    return response


@stream_router.options("/stream/{file_id}")
@stream_router.options("/download/{file_id}")
@stream_router.options("/file/{file_id}")
async def stream_media_options(file_id: str):
    _validate_file_id(file_id)
    return Response(
        status_code=204,
        headers={
            "Access-Control-Allow-Origin": "*",
            "Access-Control-Allow-Methods": "GET, HEAD, OPTIONS",
            "Access-Control-Allow-Headers": "Range, Content-Type, Accept, Origin",
            "Access-Control-Expose-Headers": "Content-Length, Content-Range, Accept-Ranges, ETag, Content-Disposition",
            "Access-Control-Max-Age": "86400",
        },
    )


@stream_router.get("/stream/{file_id}")
@stream_router.head("/stream/{file_id}")
async def stream_media_endpoint(request: Request, file_id: str, range: str = Header(None)):
    file_id = _validate_file_id(file_id)
    file_doc = await get_cached_file_doc(file_id)
    if not file_doc:
        raise HTTPException(status_code=404, detail="File not found or link expired.")
    return await _serve_raw_media(request, file_doc, file_id, range, disposition="inline")


@stream_router.get("/download/{file_id}")
@stream_router.head("/download/{file_id}")
@stream_router.get("/file/{file_id}")
@stream_router.head("/file/{file_id}")
async def direct_download_endpoint(request: Request, file_id: str, range: str = Header(None)):
    file_id = _validate_file_id(file_id)
    file_doc = await get_cached_file_doc(file_id)
    if not file_doc:
        raise HTTPException(status_code=404, detail="File not found or link expired.")
    return await _serve_raw_media(request, file_doc, file_id, range, disposition="attachment")


@pages_router.get("/code/{file_id}")
@pages_router.head("/code/{file_id}")
async def code_studio_page(request: Request, file_id: str):
    return await watch_page(request, file_id)


@pages_router.get("/stats")
@pages_router.head("/stats")
async def stats_endpoint(request: Request):
    users_count, chats_count, files_count = await get_cached_home_stats()
    sc_stats = STREAM_CHUNK_CACHE.stats()
    etag = f'W/"stats-{users_count}-{chats_count}-{files_count}-{sc_stats.get("hits", 0)}-{sc_stats.get("misses", 0)}"'
    cache_headers = {
        "ETag": etag,
        "Cache-Control": "public, max-age=5, stale-while-revalidate=15",
        "Vary": "Accept-Encoding",
    }
    if _etag_matches(request, etag):
        return Response(status_code=304, headers=cache_headers)
    if request.method == "HEAD":
        return Response(status_code=200, headers={**cache_headers, "Content-Type": "application/json"})
    c_stats = await cache.get_stats()
    return _json_resp(
        {
            "status": "ok",
            "bot": Config.BOT_NAME,
            "users": users_count,
            "chats": chats_count,
            "files": files_count,
            "uptime_s": round(max(0.0, time.time() - getattr(request.app.state, "start_time", time.time())), 1),
            "cache": c_stats,
            "stream_cache": sc_stats,
        },
        headers=cache_headers,
    )


@api_router.get("/health")
@api_router.head("/health")
async def api_health_endpoint(request: Request):
    return await health_check(request)


@api_router.get("/ping")
@api_router.head("/ping")
async def api_ping_endpoint(request: Request):
    if request.method == "HEAD":
        return Response(status_code=200, headers={"Cache-Control": "no-store"})
    return _json_resp({"status": "pong", "timestamp": float(time.time())}, headers={"Cache-Control": "no-store"})


@api_router.get("/status")
@api_router.head("/status")
async def api_status_endpoint(request: Request):
    if request.method == "HEAD":
        return Response(status_code=200, headers={"Content-Type": "application/json"})
    users_count, chats_count, files_count = await get_cached_home_stats()
    return _json_resp({
        "status": "ok",
        "bot": Config.BOT_NAME,
        "users": users_count,
        "chats": chats_count,
        "files": files_count,
        "active_tasks": getattr(task_manager, "active_count", 0),
        "uptime_s": round(max(0.0, time.time() - getattr(request.app.state, "start_time", time.time())), 1),
        "stream_cache": STREAM_CHUNK_CACHE.stats(),
        "watermark": Config.WATERMARK,
    })


@api_router.get("/info/{file_id}")
async def api_file_info_endpoint(file_id: str):
    payload = await get_cached_api_info(file_id)
    if not payload:
        raise HTTPException(status_code=404, detail="File not found.")
    return _json_resp(payload)


@api_router.get("/search")
async def api_search_endpoint(q: str = ""):
    query = str(q or "").strip()
    if not query:
        return _json_resp({"query": "", "count": 0, "results": []})
    results = await get_cached_search_results(query)
    return _json_resp({"query": query, "count": len(results), "results": results})


@api_router.get("/files/{user_id}")
async def api_user_files_endpoint(user_id: int, skip: int = 0, limit: int = 20):
    payload = await get_cached_user_files(int(user_id), skip=max(0, int(skip)), limit=max(1, min(100, int(limit))))
    return _json_resp(payload)


@api_router.get("/tasks/report")
async def api_tasks_report_endpoint():
    cached_rep = _l1_get("web_tasks_report") or await cache.get("web_tasks_report")
    if cached_rep is not None:
        return _json_resp(cached_rep)
    try:
        tasks = await task_repo.get_all_tasks(limit=100)
    except Exception:
        tasks = []
    completed = recovered = active = failed = 0
    for t in tasks:
        st = str(t.get("status", "")).lower()
        if st in ("completed", "done", "success"):
            completed += 1
        elif st in ("running", "processing", "queued", "downloading", "uploading"):
            active += 1
        elif st in ("failed", "error"):
            failed += 1
        if t.get("recovered") or int(t.get("retry_count", 0) or 0) > 0:
            recovered += 1
    payload = {
        "status": "ok",
        "total_tasks": len(tasks),
        "completed_tasks": completed,
        "recovered_tasks": recovered,
        "active_tasks": max(active, int(getattr(task_manager, "active_count", 0) or 0)),
        "failed_tasks": failed,
        "tasks": [
            {
                "task_id": t.get("task_id"),
                "task_type": t.get("task_type"),
                "status": t.get("status"),
                "stage": t.get("stage"),
                "updated_at": t.get("updated_at"),
            }
            for t in tasks[:25]
        ],
    }
    _l1_set("web_tasks_report", payload, ttl=15.0)
    await cache.set("web_tasks_report", payload, ttl=15)
    return _json_resp(payload)


def _resolve_ffmpeg_bin() -> Optional[str]:
    ff = shutil.which("ffmpeg")
    if ff:
        return ff
    try:
        import static_ffmpeg
        static_ffmpeg.add_paths()
        return shutil.which("ffmpeg")
    except Exception:
        return None


@api_router.get("/audio/{file_id}/{track_idx}")
@api_router.head("/audio/{file_id}/{track_idx}")
async def api_audio_track_endpoint(request: Request, file_id: str, track_idx: int, start: float = 0.0):
    file_id = _validate_file_id(file_id)
    idx = max(0, min(32, int(track_idx)))
    start_sec = max(0.0, float(start or 0.0))
    file_doc = await get_cached_file_doc(file_id)
    if not file_doc:
        raise HTTPException(status_code=404, detail="File not found.")
    ffmpeg_bin = _resolve_ffmpeg_bin()
    if not ffmpeg_bin:
        raise HTTPException(status_code=503, detail="Audio transcoder unavailable.")
    if request.method == "HEAD":
        return Response(status_code=200, headers={
            "Content-Type": "audio/aac", "Cache-Control": "no-store", "Access-Control-Allow-Origin": "*",
        })
    local_path = file_doc.get("file_path")
    src_input = local_path if (local_path and os.path.exists(local_path)) else f"http://127.0.0.1:{Config.PORT}/stream/{file_id}"

    async def _audio_iter():
        async with _AUDIO_REMUX_SEMAPHORE:
            cmd = [ffmpeg_bin, "-hide_banner", "-loglevel", "error"]
            if start_sec > 0.5:
                cmd.extend(["-ss", f"{start_sec:.3f}"])
            cmd.extend([
                "-i", src_input,
                "-map", f"0:a:{idx}",
                "-vn", "-c:a", "aac", "-ac", "2", "-b:a", "192k", "-f", "adts", "pipe:1",
            ])
            proc = await asyncio.create_subprocess_exec(
                *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
            )
            try:
                while True:
                    if await request.is_disconnected():
                        break
                    try:
                        chunk = await asyncio.wait_for(proc.stdout.read(65536), timeout=20.0)
                    except asyncio.TimeoutError:
                        break
                    if not chunk:
                        break
                    yield chunk
            finally:
                if proc.returncode is None:
                    try:
                        proc.kill()
                    except Exception:
                        pass
                try:
                    await proc.wait()
                except Exception:
                    pass

    return SafeStreamingResponse(
        _audio_iter(),
        media_type="audio/aac",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no", "Access-Control-Allow-Origin": "*"},
    )


@api_router.get("/subtitles/{file_id}/{track_idx}.vtt")
@api_router.head("/subtitles/{file_id}/{track_idx}.vtt")
async def api_subtitle_vtt_endpoint(request: Request, file_id: str, track_idx: int):
    file_id = _validate_file_id(file_id)
    idx = max(0, min(64, int(track_idx)))
    cache_key = f"sub_vtt_{file_id}_{idx}"
    vtt_headers = {"Content-Type": "text/vtt; charset=utf-8", "Cache-Control": "public, max-age=600", "Access-Control-Allow-Origin": "*"}

    file_doc = await get_cached_file_doc(file_id)
    if not file_doc:
        raise HTTPException(status_code=404, detail="File not found.")

    if request.method == "HEAD":
        return Response(status_code=200, headers=vtt_headers)

    cached_vtt = _l1_get(cache_key) or await cache.get(cache_key)
    if isinstance(cached_vtt, str) and cached_vtt:
        return Response(content=cached_vtt, media_type="text/vtt; charset=utf-8", headers=vtt_headers)

    ffmpeg_bin = _resolve_ffmpeg_bin()
    if not ffmpeg_bin:
        raise HTTPException(status_code=503, detail="Subtitle extractor unavailable.")
    local_path = file_doc.get("file_path")
    src_input = local_path if (local_path and os.path.exists(local_path)) else f"http://127.0.0.1:{Config.PORT}/stream/{file_id}"

    async with _SUB_SEMAPHORE:
        proc = await asyncio.create_subprocess_exec(
            ffmpeg_bin, "-hide_banner", "-loglevel", "error", "-i", src_input, "-map", f"0:s:{idx}", "-f", "webvtt", "pipe:1",
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        try:
            out_bytes, _ = await asyncio.wait_for(proc.communicate(), timeout=35.0)
        except asyncio.TimeoutError:
            try:
                proc.kill()
                await proc.wait()
            except Exception:
                pass
            raise HTTPException(status_code=504, detail="Subtitle extraction timed out.")
        if proc.returncode != 0 or not out_bytes:
            raise HTTPException(status_code=404, detail="Subtitle track not available.")
        vtt_text = out_bytes.decode("utf-8", errors="replace")
        _l1_set(cache_key, vtt_text, ttl=300.0)
        await cache.set(cache_key, vtt_text, ttl=600)
        return Response(content=vtt_text, media_type="text/vtt; charset=utf-8", headers=vtt_headers)


def create_app(bot_instance=None) -> FastAPI:
    @asynccontextmanager
    async def _lifespan(_app: FastAPI):
        start_auto_cache_cleaner()
        try:
            yield
        finally:
            await stop_auto_cache_cleaner()

    fastapi_app = FastAPI(
        title="MULTI TASK BOT – MMW BOTZ ™ Turbo Stream Server",
        version="10.0.0",
        docs_url=None,
        openapi_url=None,
        redoc_url=None,
        lifespan=_lifespan,
        default_response_class=FastORJSONResponse,
    )
    fastapi_app.state.bot = bot_instance
    fastapi_app.state.start_time = float(time.time())

    fastapi_app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["Content-Length", "Content-Range", "Accept-Ranges", "Content-Disposition", "ETag"],
    )

    class SelectiveGZipMiddleware:
        def __init__(self, app, minimum_size: int = 500):
            self.app = app
            self.gzip = GZipMiddleware(app, minimum_size=minimum_size)

        async def __call__(self, scope, receive, send):
            if scope["type"] == "http":
                path = scope.get("path", "")
                qs = scope.get("query_string", b"")
                has_range = any(k.lower() == b"range" for k, _ in scope.get("headers", []))
                if (
                    path.startswith(("/stream/", "/file/", "/download/", "/api/audio/"))
                    or (path.startswith("/dl/") and (b"raw=" in qs or b"stream=" in qs or has_range))
                ):
                    return await self.app(scope, receive, send)
            return await self.gzip(scope, receive, send)

    fastapi_app.add_middleware(SelectiveGZipMiddleware, minimum_size=500)

    class PureASGICacheHeadersMiddleware:
        def __init__(self, app):
            self.app = app

        async def __call__(self, scope, receive, send):
            if scope["type"] != "http":
                return await self.app(scope, receive, send)
            path = scope.get("path", "")

            async def _send_with_headers(message):
                if message["type"] == "http.response.start":
                    raw_headers = list(message.get("headers", []))
                    existing = {k.lower() for k, _ in raw_headers}
                    if b"cache-control" not in existing:
                        if path in {"/", "/stats"}:
                            raw_headers.append((b"cache-control", b"public, max-age=30, stale-while-revalidate=300"))
                        elif path.startswith(("/watch/", "/dl/", "/code/")):
                            raw_headers.append((b"cache-control", b"public, max-age=30, stale-while-revalidate=120"))
                        elif path.startswith(("/api/info/", "/api/search")):
                            raw_headers.append((b"cache-control", b"private, max-age=10"))
                        elif path == "/api/status":
                            raw_headers.append((b"cache-control", b"private, max-age=5, stale-while-revalidate=15"))
                    if b"x-content-type-options" not in existing:
                        raw_headers.append((b"x-content-type-options", b"nosniff"))
                    if b"referrer-policy" not in existing:
                        raw_headers.append((b"referrer-policy", b"strict-origin-when-cross-origin"))
                    message = {**message, "headers": raw_headers}
                await send(message)

            qs = scope.get("query_string", b"")
            has_range = any(k.lower() == b"range" for k, _ in scope.get("headers", []))
            is_media_stream = (
                path.startswith(("/stream/", "/file/", "/download/", "/api/audio/"))
                or (path.startswith("/dl/") and (b"raw=" in qs or b"stream=" in qs or has_range))
            )
            if is_media_stream:
                await self.app(scope, receive, _send_with_headers)
            else:
                async with cache.response_scope(f"http:{path}"):
                    await self.app(scope, receive, _send_with_headers)

    fastapi_app.add_middleware(PureASGICacheHeadersMiddleware)

    @fastapi_app.api_route("/preview/{token}", methods=["GET", "HEAD"])
    @fastapi_app.api_route("/webviewer/{token}", methods=["GET", "HEAD"])
    async def runner_html_preview(token: str, request: Request):
        try:
            from plugins.runner_help import get_html_preview
            doc = get_html_preview(token)
        except Exception:
            doc = None
        if not doc:
            expired_html = (
                "<!DOCTYPE html><html><head><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                "<title>⏳ ᴡᴇʙ ᴠɪᴇᴡᴇʀ — ᴇxᴘɪʀᴇᴅ</title></head>"
                "<body style='font-family:system-ui,sans-serif;padding:48px;background:#0f172a;color:#f8fafc;text-align:center'>"
                "<h2>⏳ ᴡᴇʙ ᴠɪᴇᴡᴇʀ ᴘʀᴇᴠɪᴇᴡ ᴇxᴘɪʀᴇᴅ ᴏʀ ɴᴏᴛ ꜰᴏᴜɴᴅ ⚠️</h2>"
                "<p style='color:#94a3b8'>🚀 ʀᴜɴ ʏᴏᴜʀ ʜᴛᴍʟ ᴄᴏᴅᴇ ᴀɢᴀɪɴ ɪɴ ᴛʜᴇ ʙᴏᴛ ᴛᴏ ɢᴇɴᴇʀᴀᴛᴇ ᴀ ꜰʀᴇꜱʜ ʟɪᴠᴇ ᴘʀᴇᴠɪᴇᴡ ʟɪɴᴋ ✨</p>"
                "</body></html>"
            )
            return HTMLResponse(expired_html, status_code=404, headers={"Cache-Control": "no-store"})
        etag = f'W/"pv-{hashlib.md5(doc.encode("utf-8", errors="ignore")).hexdigest()[:16]}"'
        headers = {
            "ETag": etag,
            "Cache-Control": "public, max-age=60, stale-while-revalidate=300",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "SAMEORIGIN",
            "Vary": "Accept-Encoding",
        }
        if _etag_matches(request, etag):
            return Response(status_code=304, headers=headers)
        if request.method == "HEAD":
            return Response(status_code=200, media_type="text/html; charset=utf-8", headers=headers)
        return HTMLResponse(doc, status_code=200, headers=headers)

    fastapi_app.include_router(pages_router)
    fastapi_app.include_router(stream_router)
    fastapi_app.include_router(api_router)
    return fastapi_app


class WebSupport:
    def __init__(self, bot=None):
        self.bot = bot
        self.start_time = float(time.time())
        self.app = create_app(bot)
        self.app.state.start_time = self.start_time
        self.server = None

    def get_server(self) -> uvicorn.Server:
        config = uvicorn.Config(
            app=self.app,
            host=Config.BIND_ADDRESS,
            port=Config.PORT,
            log_level="critical",
            access_log=False,
            ws="none",
            timeout_keep_alive=30 if _IS_LOW_RAM_HOST else 65,
            limit_concurrency=None,
            backlog=4096,
            server_header=False,
            date_header=False,
            proxy_headers=True,
            forwarded_allow_ips="*",
        )
        self.server = uvicorn.Server(config)
        return self.server

    async def start(self):
        server = self.get_server()
        await server.serve()
