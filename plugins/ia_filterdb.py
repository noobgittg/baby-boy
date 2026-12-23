import asyncio
import base64
import html
import logging
import os
import re
import sys
import time
from collections import Counter
from struct import pack
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union

from cachetools import LRUCache, TTLCache
from marshmallow.exceptions import ValidationError
from motor.motor_asyncio import AsyncIOMotorClient
from pymongo import ASCENDING
from pymongo.errors import (
    AutoReconnect,
    BulkWriteError,
    DuplicateKeyError,
    ExecutionTimeout,
    NetworkTimeout,
    OperationFailure,
    PyMongoError,
    ServerSelectionTimeoutError,
)
from pyrogram import enums
from pyrogram.errors import FloodWait, RPCError
from pyrogram.file_id import FileId
from pyrogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from umongo import Document, Instance, fields

try:
    from info import *
except Exception:
    pass

try:
    from utils import USER_CACHE, get_hash_id, is_admin_sync, temp
except Exception:
    try:
        from utils import temp
    except Exception:
        class _TempFallback:
            U_NAME = ""
        temp = _TempFallback()
    USER_CACHE = None

    def is_admin_sync(user_id: int) -> bool:
        admins = globals().get("ADMINS", [])
        return int(user_id) in admins if admins else False

    def get_hash_id(value: Any, length: int = 8) -> str:
        return str(abs(hash(str(value))))[:length]

try:
    from sample_info import tempDict
except Exception:
    tempDict = {}

DATABASE_URI = str(globals().get("DATABASE_URI", "") or "").strip()
SECONDDB_URI = str(globals().get("SECONDDB_URI", "") or "").strip() or DATABASE_URI
THIRDDB_URI = str(globals().get("THIRDDB_URI", "") or "").strip() or DATABASE_URI
FOURTHDB_URI = str(globals().get("FOURTHDB_URI", "") or "").strip() or DATABASE_URI
FIFTHDB_URI = str(globals().get("FIFTHDB_URI", "") or "").strip() or DATABASE_URI
DATABASE_NAME = str(globals().get("DATABASE_NAME", "Cluster0") or "Cluster0")
COLLECTION_NAME = str(globals().get("COLLECTION_NAME", "Telegram_files") or "Telegram_files")
CACHE_TIME = int(globals().get("CACHE_TIME", 300) or 300)
CACHE_MAX_ENTRIES = int(globals().get("CACHE_MAX_ENTRIES", 500) or 500)
USE_CAPTION_FILTER = bool(globals().get("USE_CAPTION_FILTER", False))
CAPTION_LANGUAGES = globals().get(
    "CAPTION_LANGUAGES",
    [
        "Malayalam", "Tamil", "Telugu", "Hindi", "English", "Kannada",
        "Dual Audio", "Multi Audio", "Korean", "Japanese", "Spanish",
    ],
)
MOVIE_UPDATE_CHANNEL = globals().get("MOVIE_UPDATE_CHANNEL", 0)
PING_TARGET_MS = int(os.environ.get("PING_TARGET_MS", 100))

logger = logging.getLogger("🗄️ ɪᴀ_ғɪʟᴛᴇʀᴅʙ")
logger.setLevel(logging.INFO)

MAX_RESULTS_PER_PAGE = 8
MAX_PAGES = 150
TOTAL_FETCH_CAP = 1200
FETCH_CAP_PER_DB = 400
FAST_INITIAL_FETCH = 160
BG_CACHE_CAP = 1200
FETCH_CAP_PER_DB_BG = 400

DUPLICATE_CHECK_BATCH_SIZE = 10
CACHE_TTL_SECONDS: int = max(30, int(CACHE_TIME or 300))
CACHE_MAX_SIZE: int = max(100, int(CACHE_MAX_ENTRIES or 500))
SOFT_SLEEP = 0.01
MED_SLEEP = 0.02
HARD_SLEEP = 0.05
BATCH_SLEEP = 0.08

DB_READ_TIMEOUT = 7.0
DB_WRITE_TIMEOUT = 15.0
DB_COUNT_TIMEOUT = 3.5
DB_STATS_TIMEOUT = 4.0
DB_PING_TIMEOUT = 5.0
DB_MAX_TIME_MS = 5000
DB_BULK_MAX_TIME_MS = 25000

_TRANSIENT_MONGO_ERRORS = (AutoReconnect, NetworkTimeout, ExecutionTimeout, ServerSelectionTimeoutError)

_CLIENT_OPTS: Dict[str, Any] = {
    "maxPoolSize": 40,
    "minPoolSize": 0,
    "maxConnecting": 4,
    "maxIdleTimeMS": 120000,
    "serverSelectionTimeoutMS": 8000,
    "connectTimeoutMS": 8000,
    "socketTimeoutMS": 15000,
    "waitQueueTimeoutMS": 5000,
    "heartbeatFrequencyMS": 15000,
    "retryReads": True,
    "retryWrites": True,
    "compressors": "zlib",
}

_CLIENT_POOL: Dict[str, AsyncIOMotorClient] = {}

def _get_motor_client(uri: str) -> AsyncIOMotorClient:
    norm = (uri or "").strip()
    if norm in _CLIENT_POOL:
        return _CLIENT_POOL[norm]
    cli = AsyncIOMotorClient(norm, **_CLIENT_OPTS) if norm else AsyncIOMotorClient(**_CLIENT_OPTS)
    _CLIENT_POOL[norm] = cli
    return cli

client = _get_motor_client(DATABASE_URI)
db = client[DATABASE_NAME]
instance = Instance.from_db(db)

@instance.register
class Media(Document):
    file_id = fields.StrField(attribute="_id")
    file_ref = fields.StrField(allow_none=True)
    file_name = fields.StrField(required=True)
    file_size = fields.IntField(required=True)
    file_type = fields.StrField(allow_none=True)
    mime_type = fields.StrField(allow_none=True)
    caption = fields.StrField(allow_none=True)
    chat_id = fields.IntField(allow_none=True, default=None)
    msg_id = fields.IntField(allow_none=True, default=None)

    class Meta:
        indexes = ("$file_name",)
        collection_name = COLLECTION_NAME

client2 = _get_motor_client(SECONDDB_URI)
db2 = client2[DATABASE_NAME]
instance2 = Instance.from_db(db2)

@instance2.register
class Media2(Document):
    file_id = fields.StrField(attribute="_id")
    file_ref = fields.StrField(allow_none=True)
    file_name = fields.StrField(required=True)
    file_size = fields.IntField(required=True)
    file_type = fields.StrField(allow_none=True)
    mime_type = fields.StrField(allow_none=True)
    caption = fields.StrField(allow_none=True)
    chat_id = fields.IntField(allow_none=True, default=None)
    msg_id = fields.IntField(allow_none=True, default=None)

    class Meta:
        indexes = ("$file_name",)
        collection_name = COLLECTION_NAME

client3 = _get_motor_client(THIRDDB_URI)
db3 = client3[DATABASE_NAME]
instance3 = Instance.from_db(db3)

@instance3.register
class Media3(Document):
    file_id = fields.StrField(attribute="_id")
    file_ref = fields.StrField(allow_none=True)
    file_name = fields.StrField(required=True)
    file_size = fields.IntField(required=True)
    file_type = fields.StrField(allow_none=True)
    mime_type = fields.StrField(allow_none=True)
    caption = fields.StrField(allow_none=True)
    chat_id = fields.IntField(allow_none=True, default=None)
    msg_id = fields.IntField(allow_none=True, default=None)

    class Meta:
        indexes = ("$file_name",)
        collection_name = COLLECTION_NAME

client4 = _get_motor_client(FOURTHDB_URI)
db4 = client4[DATABASE_NAME]
instance4 = Instance.from_db(db4)

@instance4.register
class Media4(Document):
    file_id = fields.StrField(attribute="_id")
    file_ref = fields.StrField(allow_none=True)
    file_name = fields.StrField(required=True)
    file_size = fields.IntField(required=True)
    file_type = fields.StrField(allow_none=True)
    mime_type = fields.StrField(allow_none=True)
    caption = fields.StrField(allow_none=True)
    chat_id = fields.IntField(allow_none=True, default=None)
    msg_id = fields.IntField(allow_none=True, default=None)

    class Meta:
        indexes = ("$file_name",)
        collection_name = COLLECTION_NAME

client5 = _get_motor_client(FIFTHDB_URI)
db5 = client5[DATABASE_NAME]
instance5 = Instance.from_db(db5)

@instance5.register
class Media5(Document):
    file_id = fields.StrField(attribute="_id")
    file_ref = fields.StrField(allow_none=True)
    file_name = fields.StrField(required=True)
    file_size = fields.IntField(required=True)
    file_type = fields.StrField(allow_none=True)
    mime_type = fields.StrField(allow_none=True)
    caption = fields.StrField(allow_none=True)
    chat_id = fields.IntField(allow_none=True, default=None)
    msg_id = fields.IntField(allow_none=True, default=None)

    class Meta:
        indexes = ("$file_name",)
        collection_name = COLLECTION_NAME

ALL_COLLECTIONS = [Media, Media2, Media3, Media4, Media5]
DB_LABELS: Dict[int, Tuple[str, str, Any, Any]] = {
    1: ("DB1", "ᴘʀɪᴍᴀʀʏ ᴅʙ", Media, db),
    2: ("DB2", "sᴇᴄᴏɴᴅ ᴅʙ", Media2, db2),
    3: ("DB3", "ᴛʜɪʀᴅ ᴅʙ", Media3, db3),
    4: ("DB4", "ғᴏᴜʀᴛʜ ᴅʙ", Media4, db4),
    5: ("DB5", "ғɪғᴛʜ ᴅʙ", Media5, db5),
}

def _get_unique_active_collections() -> List[Any]:
    seen_uris: Set[str] = set()
    active: List[Any] = []
    uri_pairs = [
        (DATABASE_URI, Media),
        (SECONDDB_URI, Media2),
        (THIRDDB_URI, Media3),
        (FOURTHDB_URI, Media4),
        (FIFTHDB_URI, Media5),
    ]
    for uri, media_cls in uri_pairs:
        norm_uri = (uri or "").strip()
        if norm_uri and norm_uri not in seen_uris:
            seen_uris.add(norm_uri)
            active.append(media_cls)
    return active if active else [Media]

def _get_unique_db_slots() -> List[Tuple[int, str, str, Any, Any]]:
    seen_clients: Set[int] = set()
    unique_slots: List[Tuple[int, str, str, Any, Any]] = []
    for slot_no, (code, label, media_cls, motor_db) in DB_LABELS.items():
        cid = id(motor_db.client)
        if cid not in seen_clients:
            seen_clients.add(cid)
            unique_slots.append((slot_no, code, label, media_cls, motor_db))
    return unique_slots

ACTIVE_COLLECTIONS: List[Any] = _get_unique_active_collections()
saveMedia: Any = Media
_BG_TASKS: Set[asyncio.Task] = set()

def refresh_active_collections() -> List[Any]:
    global ACTIVE_COLLECTIONS
    ACTIVE_COLLECTIONS = _get_unique_active_collections()
    return ACTIVE_COLLECTIONS

def _spawn_bg(coro) -> asyncio.Task:
    task = asyncio.create_task(coro)
    _BG_TASKS.add(task)
    task.add_done_callback(_BG_TASKS.discard)
    return task

async def close_db_clients() -> None:
    for task in list(_BG_TASKS):
        if not task.done():
            task.cancel()
    _BG_TASKS.clear()
    for cli in list(_CLIENT_POOL.values()):
        try:
            cli.close()
        except Exception:
            pass

class FastMediaDoc:
    __slots__ = (
        "_id",
        "file_id",
        "file_ref",
        "file_name",
        "file_size",
        "file_type",
        "mime_type",
        "caption",
        "_col",
    )

    def __init__(self, raw: Dict[str, Any], col: Any = None):
        fid = raw.get("_id") or raw.get("file_id") or ""
        self._id: str = fid
        self.file_id: str = fid
        self.file_ref: Optional[str] = raw.get("file_ref")
        self.file_name: str = raw.get("file_name", "")
        self.file_size: int = int(raw.get("file_size", 0) or 0)
        self.file_type: Optional[str] = raw.get("file_type")
        self.mime_type: Optional[str] = raw.get("mime_type")
        self.caption: Optional[str] = raw.get("caption")
        self._col = col

    def __getitem__(self, key: str) -> Any:
        if key == "_id":
            return self._id
        return getattr(self, key)

    def get(self, key: str, default: Any = None) -> Any:
        if key == "_id":
            return self._id or default
        return getattr(self, key, default)

    def to_mongo(self) -> Dict[str, Any]:
        return {
            "_id": self._id,
            "file_ref": self.file_ref,
            "file_name": self.file_name,
            "file_size": self.file_size,
            "file_type": self.file_type,
            "mime_type": self.mime_type,
            "caption": self.caption,
        }

    async def delete(self) -> Any:
        if self._col is not None and self._id:
            res = await _db_exec(lambda: self._col.delete_one({"_id": self._id}), timeout=DB_WRITE_TIMEOUT)
            _invalidate_file_caches(self._id)
            return res
        deleted, _, _ = await delete_data(self._id)
        return deleted

    async def commit(self) -> bool:
        if self._col is not None and self._id:
            await _db_exec(
                lambda: self._col.replace_one({"_id": self._id}, self.to_mongo(), upsert=True),
                timeout=DB_WRITE_TIMEOUT,
            )
            _file_cache[self._id] = [self]
            _missing_file_cache.pop(self._id, None)
            _saved_id_cache[self._id] = True
            return True
        return False

_file_cache: TTLCache = TTLCache(maxsize=50000, ttl=CACHE_TTL_SECONDS * 4)
_missing_file_cache: TTLCache = TTLCache(maxsize=10000, ttl=min(60, CACHE_TTL_SECONDS))
_query_cache: TTLCache = TTLCache(maxsize=20000, ttl=CACHE_TTL_SECONDS * 2)
_lru_hot_cache: TTLCache = TTLCache(maxsize=10000, ttl=CACHE_TTL_SECONDS)
_count_cache: TTLCache = TTLCache(maxsize=30000, ttl=CACHE_TTL_SECONDS * 2)
_saved_id_cache: TTLCache = TTLCache(maxsize=250000, ttl=86400)
_saved_sig_cache: TTLCache = TTLCache(maxsize=250000, ttl=86400)
_stats_cache: TTLCache = TTLCache(maxsize=64, ttl=30)
_notified_names: TTLCache = TTLCache(maxsize=15000, ttl=86400)
_search_cache = _query_cache

_partial_cache_keys: Set[str] = set()
_inflight_bg_fetches: Dict[str, asyncio.Task] = {}
_inflight_searches: Dict[str, asyncio.Future] = {}
_inflight_file_lookups: Dict[str, asyncio.Future] = {}
_inflight_stats: Optional[asyncio.Future] = None
_last_cache_clear_ts: float = 0.0

_CACHE_METRICS: Dict[str, Union[int, float]] = {
    "query_hits": 0,
    "query_misses": 0,
    "file_hits": 0,
    "file_misses": 0,
    "lru_hits": 0,
    "total_search_time": 0.0,
    "total_db_calls": 0,
    "db_errors": 0,
    "db_timeouts": 0,
}

_INDEX_METRICS: Dict[str, int] = {
    "saved": 0,
    "duplicates": 0,
    "skipped": 0,
    "errors": 0,
}

_SEARCH_HISTORY: Counter = Counter()

SPAM_PATTERN = re.compile(
    r"(\[MM\]|\@TvSeriesBay|\@Cinema\s?Company|\@Cinema_Company|\@CC_?|\@MM_New|\@MM_Linkz|\@MOVIEHUNT|\@CL|\@FBM|\@CKMSERIES|www_DVDWap_Com_|MLM|\@WMR|\[CF\]\s?|\[CF\]|\@IndianMoviez|\@tamil_mm|\@infotainmentmedia|\@trolldcompany|\@Rarefilms|\@yamandanmovies|\[YM\]|\@Mallu_Movies|\@YTSLT|\@DailyMovieZhunt|\@I_M_D_B|\@CC_All|\@PM_Old|Dvdworld|\[KMH\]|\@FBM_HW|\@Film_Kottaka|\@CC_X265|\@CelluloidCineClub|\@cinemaheist|\@telugu_moviez|\@CR_Rockers|\@CCineClub|KC_|\[KC\])",
    re.IGNORECASE,
)

GENERIC_TOKENS = list(
    dict.fromkeys(
        [
            "[MCU]", "@WMR", "Dramaost", "@R A R B G", "AMZN", "WEBDL", "WEB DL", "DVDRip",
            "HDRip", "HDTV", "rarbg", "HSWEBDL", "10Bit", "WEBRip", "AAC", "DD5.1", "DD5 1",
            "6CH", "2CH", "DDP5.1", "DDP5 1", "Mp3", "ESub", "EAC3", "Uncut", "192Kbps", "HQ",
            "AVC", "UNTOUCHED", "mp4", "bluray", "@Ava", "384kbps", "192kbps", "WEB-DL", "ZEE5",
            "10 bit", "10bit", "XVid", "unrated", "avc", "Hswebdl", "@MM LINKZ", "[MZM]", "@IM",
            "IMAX", "EXTENDED", "viki", "iqiyi", "Seriesland4u", "DSNP", "DVDWO", "@MM OLD",
            "@CC", "Atmos", "Mubi", "AAC2.0", "AAC2 0", "Repack", "proper", "Seriesland",
            "Mallu hub", "Mallumovies", "Mallumv", "Tamilmv", "Tamilrockers", "www",
            "Directors cut", "FC_HEVC", "CDL", "Cdrama", "Kdrama", "Kdramaforyouall",
            "Ccineclub", "400MB", "250MB", "500mB", "700MB", "900MB", "1600MB", "950MB",
            "600MB", "intermedia", "Sample", "CPTN5DW", "JrRip", "SH3LBY", "Telly", "@TMG_HEVC",
            "[MS]", "[🅰🆂🅺]", "[CG]", "[]", "Ꮶᗞᗩᔑᕼ_ᕼᗴᐯᑕ", "[PFM]", "MN", "TMG_HEVC",
            "MMW", "BOTZ", "MMW BOTZ", "MMW BOT", "@MNTGX", "\x23mntgx", "mntgx", "@SMLINKZ",
            "SMLINKZ", "@KnMoviez", "KnMoviez", "Primefix", "mkvCinemas", "HEvcbay", "Mkvking",
            "Dramahub", "Dramaday", "NF Webdl", "Adrama Lovers", "TBPINDEX", "MZM",
            "MOVIEZ", "RAREFILMS", "Raremoviez", "backup", "Open matte", "AAC5.1", "AAC5.1 1",
            "MCU", "YTS", "FULLHD", "HDSECTOR", "Extended", "vmax", "yessma", "king.com",
            "Divxtotal", "Tuktukcinema", "Cimaclub.com", "Shahid4U.com", "Aflamfree", "DA Rips",
            "HDMovies", "kbps", "IMEDIASHARE", "Rickychannel", "mubimovies", "CC ALL",
            "Infotainment", "mkvcage", "movie mania", "[Dno]", "zeemarathimovies",
            "C C Channel", "WMR", "UCParadiso", "imovieshare", "Team HDT", "TeamHDT",
            "Toonsworld4all", "INTERNAL", "DnO", "Cinemavilla", "Ongoing", "MMAX", "MM OLD",
            "[MM]", "Cinema naab", "NSSS", "mkv", "@MM", "Adrama", "Toonworld4all", "SONYLIV",
            "SS DD 5 1", "DD 5 1", "CC Telugu", "Cc Tamil", "cc new", "hindimovies", "bm links",
            "mm links", "Piro", "DS4K", "Ddp 5 1", "voot", "Fanszz", "Tv2us",
            "Ddp2 0", "FBM ALL", "FB TAMIL", "FBM HW", "FBM NEW", "FBM x265", "FBM KOREAN",
            "FBM", "KICKASS", "TORRENTS", "Dubbed", "Tamilblasters", "dubb", "ssrreq",
            "VGCINEMAS", "SNXT", "TG SKY MOVIES HD", "@R_A_R_B_G", "R_A_R_B_G",
        ]
    )
)

KEYWORD_SET = {
    "mp4", "m4v", "avi", "mov", "wmv", "flv", "webm", "mpeg", "mpg", "1080p", "720p",
    "480p", "360p", "hdrip", "brrip", "dvdrip", "webrip", "bluray", "blu-ray", "camrip",
    "hdcam", "tsrip", "hdts", "hdtc", "x264", "x265", "h264", "h265", "hevc", "aac",
    "dual audio", "dubbed", "full movie", "watch online", "download movie",
    "free download", "torrent", "magnet link", "seed", "leech", "pirated", "crack",
    "cracked", "mod apk", "patched", "license key", "keygen", "netflix rip",
    "amazon rip", "disney rip", "hbo rip", "sex", "xxx", "porn", "xnxx", "xvideos",
    "redtube", "18+", "adult video", "nude", "naked", "desi", "hardcore",
}

RISK_KEYWORDS = {"mp4", "m4v", "mmw", "naked", "sex", "xxx", "xnxx", "porn", "desi"}

def _build_pattern(items: Union[List[str], Set[str]]) -> re.Pattern:
    escaped = sorted({re.escape(str(w)) for w in items if str(w).strip()}, key=len, reverse=True)
    return re.compile(r"(?:" + "|".join(escaped) + r")", re.IGNORECASE) if escaped else re.compile(r"(?!.*)", re.IGNORECASE)

GENERIC_PATTERN = _build_pattern(GENERIC_TOKENS)
KEYWORD_PATTERN = _build_pattern(KEYWORD_SET)
RISK_PATTERN = _build_pattern(RISK_KEYWORDS)
SPACE_PATTERN = re.compile(r"\s{2,}")
SEP_CLEAN_PATTERN = re.compile(r"[._\-()]+")
REGEX_CACHE: LRUCache = LRUCache(maxsize=4096)

SEARCH_PROJECTION = {
    "_id": 1,
    "file_ref": 1,
    "file_name": 1,
    "file_size": 1,
    "file_type": 1,
    "mime_type": 1,
    "caption": 1,
    "chat_id": 1,
    "msg_id": 1,
}

def get_motor_col(media_cls: Any) -> Any:
    col = getattr(media_cls, "collection", None)
    return col if col is not None else media_cls

def _make_cache_key(query: str, file_type: Optional[str], caption_filter: bool) -> str:
    return f"{(query or '').strip().lower()}|{file_type or ''}|{int(caption_filter)}"

async def safe_sleep(seconds: float = SOFT_SLEEP) -> None:
    try:
        if seconds and seconds > 0:
            await asyncio.sleep(seconds)
    except asyncio.CancelledError:
        raise
    except Exception:
        pass

async def _db_exec(
    coro_factory: Callable[[], Any],
    timeout: float = DB_READ_TIMEOUT,
    retries: int = 2,
) -> Any:
    last_exc: Optional[BaseException] = None
    attempts = max(1, int(retries))
    for attempt in range(attempts):
        try:
            return await asyncio.wait_for(coro_factory(), timeout=timeout)
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError as exc:
            _CACHE_METRICS["db_timeouts"] += 1
            last_exc = exc
            if attempt < attempts - 1:
                await safe_sleep(0.15 * (attempt + 1))
        except _TRANSIENT_MONGO_ERRORS as exc:
            _CACHE_METRICS["db_errors"] += 1
            last_exc = exc
            if attempt < attempts - 1:
                await safe_sleep(0.15 * (attempt + 1))
        except PyMongoError:
            _CACHE_METRICS["db_errors"] += 1
            raise
    if last_exc is not None:
        raise last_exc
    return None

async def flood_safe(coro_or_fn, retries: int = 3, base_delay: float = 0.5):
    is_factory = callable(coro_or_fn)
    max_attempts = max(1, retries) if is_factory else 1
    for attempt in range(max_attempts):
        try:
            target = coro_or_fn() if is_factory else coro_or_fn
            return await target
        except asyncio.CancelledError:
            raise
        except FloodWait as fw:
            wait = max(1, int(getattr(fw, "value", getattr(fw, "x", 3))) + 1)
            logger.warning("🌊 ғʟᴏᴏᴅᴡᴀɪᴛ %ss │ ʀᴇᴛʀʏ %d/%d", wait, attempt + 1, max_attempts)
            await safe_sleep(wait)
        except RPCError as e:
            logger.warning("⚠️ ʀᴘᴄ ᴇʀʀᴏʀ │ %s │ ʀᴇᴛʀʏ %d/%d", e, attempt + 1, max_attempts)
            if attempt < max_attempts - 1:
                await safe_sleep(base_delay * (attempt + 1))
            else:
                return None
        except Exception:
            if attempt == max_attempts - 1:
                raise
            await safe_sleep(base_delay * (attempt + 1))
    return None

def _cache_get(key: str, user_id: Optional[int] = None) -> Optional[List[FastMediaDoc]]:
    try:
        hot = _lru_hot_cache.get(key)
        if hot is not None:
            _CACHE_METRICS["lru_hits"] += 1
            _CACHE_METRICS["query_hits"] += 1
            return hot
        results = _query_cache.get(key)
        if results is None:
            _CACHE_METRICS["query_misses"] += 1
            return None
        _CACHE_METRICS["query_hits"] += 1
        _lru_hot_cache[key] = results
        return results
    except Exception:
        return None

def _cache_set(
    key: str,
    results: List[FastMediaDoc],
    user_id: Optional[int] = None,
    is_complete: bool = True,
) -> None:
    try:
        _query_cache[key] = results
        _lru_hot_cache[key] = results
        if is_complete:
            _partial_cache_keys.discard(key)
        else:
            _partial_cache_keys.add(key)
        term = key.split("|", 1)[0]
        if term:
            _SEARCH_HISTORY[term] += 1
            if len(_SEARCH_HISTORY) > 2000:
                top_items = dict(_SEARCH_HISTORY.most_common(500))
                _SEARCH_HISTORY.clear()
                _SEARCH_HISTORY.update(top_items)
    except Exception:
        pass

def _invalidate_file_caches(file_id: str) -> None:
    if not file_id:
        return
    _file_cache.pop(file_id, None)
    _missing_file_cache.pop(file_id, None)
    _saved_id_cache.pop(file_id, None)
    _stats_cache.clear()

def clear_search_cache(user_id: Optional[int] = None) -> int:
    try:
        if user_id is not None:
            if USER_CACHE is not None and hasattr(USER_CACHE, "invalidate_user"):
                return int(USER_CACHE.invalidate_user(int(user_id)) or 0)
            return 0
        user_cleared = 0
        if USER_CACHE is not None and hasattr(USER_CACHE, "clear"):
            res = USER_CACHE.clear()
            if isinstance(res, int):
                user_cleared = res
        count = len(_query_cache) + len(_lru_hot_cache) + user_cleared
        _query_cache.clear()
        _lru_hot_cache.clear()
        _count_cache.clear()
        _partial_cache_keys.clear()
        _pm_mod = sys.modules.get("plugins.pm_filter")
        if _pm_mod is not None and hasattr(_pm_mod, "clear_pm_filter_caches"):
            try:
                _pm_mod.clear_pm_filter_caches()
            except Exception:
                pass
        logger.debug("🧹 sᴇᴀʀᴄʜ ᴄᴀᴄʜᴇ ᴄʟᴇᴀʀᴇᴅ │ %d ᴇɴᴛʀɪᴇs", count)
        return count
    except Exception:
        return 0

def _maybe_clear_search_cache_throttled(min_interval: float = 15.0) -> None:
    global _last_cache_clear_ts
    now = time.monotonic()
    if now - _last_cache_clear_ts >= min_interval:
        _last_cache_clear_ts = now
        _query_cache.clear()
        _lru_hot_cache.clear()
        _count_cache.clear()
        _partial_cache_keys.clear()
        _stats_cache.clear()

def clear_file_cache() -> int:
    try:
        count = len(_file_cache) + len(_missing_file_cache)
        _file_cache.clear()
        _missing_file_cache.clear()
        logger.debug("🧹 ғɪʟᴇ ᴄᴀᴄʜᴇ ᴄʟᴇᴀʀᴇᴅ │ %d ᴇɴᴛʀɪᴇs", count)
        return count
    except Exception:
        return 0

def clear_all_caches() -> int:
    total = clear_search_cache() + clear_file_cache()
    total += len(_saved_id_cache) + len(_stats_cache)
    _saved_id_cache.clear()
    _stats_cache.clear()
    return total

def purge_expired_caches() -> Dict[str, int]:
    caches = {
        "query": _query_cache,
        "lru_hot": _lru_hot_cache,
        "file": _file_cache,
        "missing_file": _missing_file_cache,
        "count": _count_cache,
        "saved_id": _saved_id_cache,
        "stats": _stats_cache,
        "notified": _notified_names,
    }
    purged: Dict[str, int] = {}
    for name, cache_obj in caches.items():
        try:
            before = len(cache_obj)
            cache_obj.expire()
            purged[name] = max(0, before - len(cache_obj))
        except Exception:
            purged[name] = 0
    for key in list(_partial_cache_keys):
        if key not in _query_cache:
            _partial_cache_keys.discard(key)
    return purged

def get_ia_cache_stats() -> Dict[str, Any]:
    u_stats: Dict[str, Any] = {
        "entries": 0,
        "unique_users": 0,
        "max_entries": CACHE_MAX_ENTRIES,
        "ttl": globals().get("CACHE_TTL", 3600),
        "hits": 0,
        "misses": 0,
        "hit_rate": 0.0,
        "evictions": 0,
        "invalidations": 0,
    }
    if USER_CACHE is not None and hasattr(USER_CACHE, "stats"):
        try:
            fetched_u = USER_CACHE.stats()
            if isinstance(fetched_u, dict):
                u_stats.update(fetched_u)
        except Exception:
            pass
    q_hits = int(_CACHE_METRICS.get("query_hits", 0))
    q_misses = int(_CACHE_METRICS.get("query_misses", 0))
    total_q = q_hits + q_misses
    hit_ratio = (q_hits / total_q * 100.0) if total_q > 0 else 0.0
    db_calls = int(_CACHE_METRICS.get("total_db_calls", 0))
    total_time = float(_CACHE_METRICS.get("total_search_time", 0.0))
    return {
        "user_cache": u_stats,
        "query_cache_entries": len(_query_cache),
        "query_cache_max": getattr(_query_cache, "maxsize", 20000),
        "lru_hot_entries": len(_lru_hot_cache),
        "lru_hot_max": getattr(_lru_hot_cache, "maxsize", 10000),
        "file_cache_entries": len(_file_cache),
        "file_cache_max": getattr(_file_cache, "maxsize", 50000),
        "missing_file_cache_entries": len(_missing_file_cache),
        "count_cache_entries": len(_count_cache),
        "saved_id_cache_entries": len(_saved_id_cache),
        "query_hits": q_hits,
        "query_misses": q_misses,
        "file_hits": int(_CACHE_METRICS.get("file_hits", 0)),
        "file_misses": int(_CACHE_METRICS.get("file_misses", 0)),
        "lru_hits": int(_CACHE_METRICS.get("lru_hits", 0)),
        "hit_ratio_percent": round(hit_ratio, 2),
        "avg_search_ms": round(total_time / max(total_q, 1) * 1000.0, 2),
        "avg_db_ms": round(total_time / max(db_calls, 1) * 1000.0, 2),
        "total_db_calls": db_calls,
        "db_errors": int(_CACHE_METRICS.get("db_errors", 0)),
        "db_timeouts": int(_CACHE_METRICS.get("db_timeouts", 0)),
        "top_searches": _SEARCH_HISTORY.most_common(10),
    }

def get_index_stats() -> Dict[str, Any]:
    active_code = "DB1"
    for _, (code, _, media_cls, _) in DB_LABELS.items():
        if media_cls is saveMedia:
            active_code = code
            break
    return {
        "active_db": active_code,
        "active_dbs_count": len(ACTIVE_COLLECTIONS),
        "saved": _INDEX_METRICS["saved"],
        "duplicates": _INDEX_METRICS["duplicates"],
        "skipped": _INDEX_METRICS["skipped"],
        "errors": _INDEX_METRICS["errors"],
        "saved_id_cache_entries": len(_saved_id_cache),
    }

async def ping_databases() -> Dict[str, float]:
    targets = _get_unique_db_slots()

    async def _ping_one(code: str, motor_db: Any) -> Tuple[str, float]:
        t0 = time.perf_counter()
        try:
            await asyncio.wait_for(motor_db.command("ping"), timeout=DB_PING_TIMEOUT)
            return code, round((time.perf_counter() - t0) * 1000.0, 1)
        except Exception as e:
            logger.warning("⚠️ ᴅʙ ᴘɪɴɢ ғᴀɪʟᴇᴅ │ %s │ %s", code, e)
            return code, -1.0

    results = await asyncio.gather(*(_ping_one(code, mdb) for _, code, _, _, mdb in targets), return_exceptions=True)
    out: Dict[str, float] = {}
    for res in results:
        if isinstance(res, tuple):
            out[res[0]] = res[1]
    return out

async def check_db_health() -> Dict[str, Any]:
    pings = await ping_databases()
    healthy = sum(1 for v in pings.values() if v >= 0)
    valid_latencies = [v for v in pings.values() if v >= 0]
    avg_ms = round(sum(valid_latencies) / len(valid_latencies), 1) if valid_latencies else -1.0
    return {
        "healthy": healthy,
        "total": len(pings),
        "all_ok": healthy == len(pings) and len(pings) > 0,
        "avg_ping_ms": avg_ms,
        "pings": pings,
    }

async def get_total_files_count(use_cache: bool = True) -> int:
    cache_key = "total_files_est"
    if use_cache:
        cached = _stats_cache.get(cache_key)
        if cached is not None:
            return int(cached)

    async def _est_one(media_cls: Any) -> int:
        col = get_motor_col(media_cls)
        try:
            return int(await _db_exec(lambda: col.estimated_document_count(), timeout=DB_COUNT_TIMEOUT, retries=2))
        except Exception:
            try:
                return int(await _db_exec(lambda: col.count_documents({}, maxTimeMS=DB_MAX_TIME_MS), timeout=DB_COUNT_TIMEOUT, retries=1))
            except Exception:
                return 0

    counts = await asyncio.gather(*(_est_one(c) for c in ACTIVE_COLLECTIONS), return_exceptions=True)
    total = sum(c for c in counts if isinstance(c, int))
    _stats_cache[cache_key] = total
    return total

async def get_db_stats(force_refresh: bool = False) -> Dict[str, Any]:
    global _inflight_stats
    cache_key = "full_db_stats"
    if not force_refresh:
        cached = _stats_cache.get(cache_key)
        if cached is not None:
            return cached

    if _inflight_stats is not None and not _inflight_stats.done():
        try:
            return await _inflight_stats
        except Exception:
            pass

    loop = asyncio.get_running_loop()
    fut = loop.create_future()
    _inflight_stats = fut

    async def _inspect_slot(slot_no: int, code: str, label: str, media_cls: Any, motor_db: Any) -> Dict[str, Any]:
        col = get_motor_col(media_cls)
        t0 = time.perf_counter()
        ping_ms = -1.0
        files_count = 0
        data_mb = 0.0
        storage_mb = 0.0
        index_mb = 0.0
        ok = False
        try:
            est_task = asyncio.wait_for(col.estimated_document_count(), timeout=DB_STATS_TIMEOUT)
            stats_task = asyncio.wait_for(motor_db.command("dbStats"), timeout=DB_STATS_TIMEOUT)
            est_res, db_stat = await asyncio.gather(est_task, stats_task, return_exceptions=True)
            ping_ms = round((time.perf_counter() - t0) * 1000.0, 1)
            if isinstance(est_res, int):
                files_count = est_res
                ok = True
            if isinstance(db_stat, dict):
                data_mb = round(float(db_stat.get("dataSize", 0)) / (1024 * 1024), 2)
                storage_mb = round(float(db_stat.get("storageSize", 0)) / (1024 * 1024), 2)
                index_mb = round(float(db_stat.get("indexSize", 0)) / (1024 * 1024), 2)
                ok = True
        except Exception as e:
            logger.debug("⚠️ ᴅʙ sᴛᴀᴛs ᴇʀʀᴏʀ │ %s │ %s", code, e)

        return {
            "slot": slot_no,
            "code": code,
            "label": label,
            "ok": ok,
            "ping_ms": ping_ms,
            "files": files_count,
            "data_mb": data_mb,
            "storage_mb": storage_mb,
            "index_mb": index_mb,
            "is_active_index": media_cls is saveMedia,
        }

    try:
        unique_slots = _get_unique_db_slots()
        per_db = await asyncio.gather(*(_inspect_slot(*item) for item in unique_slots), return_exceptions=True)
        clean_list = [r for r in per_db if isinstance(r, dict)]
        total_files = sum(d["files"] for d in clean_list)
        total_storage_mb = round(sum(d["storage_mb"] for d in clean_list), 2)
        total_data_mb = round(sum(d["data_mb"] for d in clean_list), 2)
        result = {
            "total_files": total_files,
            "total_data_mb": total_data_mb,
            "total_storage_mb": total_storage_mb,
            "active_dbs": len(clean_list),
            "dbs": clean_list,
            "cache": get_ia_cache_stats(),
            "index": get_index_stats(),
            "ts": time.time(),
        }
        if any(d.get("ok") for d in clean_list):
            _stats_cache[cache_key] = result
            _stats_cache["total_files_est"] = total_files
        if not fut.done():
            fut.set_result(result)
        return result
    except Exception as exc:
        if not fut.done():
            fut.set_exception(exc)
        raise
    finally:
        if _inflight_stats is fut:
            _inflight_stats = None

async def choose_mediaDB() -> None:
    global saveMedia
    refresh_active_collections()
    uri = tempDict.get("indexDB") if isinstance(tempDict, dict) else None
    norm_uri = (uri or "").strip() if isinstance(uri, str) else ""
    db_mapping = {
        DATABASE_URI: (Media, "ᴘʀɪᴍᴀʀʏ"),
        SECONDDB_URI: (Media2, "sᴇᴄᴏɴᴅᴀʀʏ"),
        THIRDDB_URI: (Media3, "ᴛʜɪʀᴅ"),
        FOURTHDB_URI: (Media4, "ғᴏᴜʀᴛʜ"),
        FIFTHDB_URI: (Media5, "ғɪғᴛʜ"),
    }
    if norm_uri and norm_uri in db_mapping:
        cls, lbl = db_mapping[norm_uri]
        saveMedia = cls
        logger.info("🗄️ ᴀᴄᴛɪᴠᴇ ɪɴᴅᴇx ᴅʙ │ %s ✅", lbl)
    else:
        saveMedia = ACTIVE_COLLECTIONS[0] if ACTIVE_COLLECTIONS else Media
        logger.info("🗄️ ᴀᴄᴛɪᴠᴇ ɪɴᴅᴇx ᴅʙ │ ᴘʀɪᴍᴀʀʏ ✅")

def _failover_save_media() -> bool:
    global saveMedia
    if len(ACTIVE_COLLECTIONS) <= 1:
        return False
    try:
        idx = ACTIVE_COLLECTIONS.index(saveMedia)
    except ValueError:
        idx = 0
    next_idx = (idx + 1) % len(ACTIVE_COLLECTIONS)
    if ACTIVE_COLLECTIONS[next_idx] is saveMedia:
        return False
    saveMedia = ACTIVE_COLLECTIONS[next_idx]
    logger.warning("🔄 ɪɴᴅᴇx ᴅʙ ғᴀɪʟᴏᴠᴇʀ │ sᴡɪᴛᴄʜᴇᴅ ᴛᴏ %s", getattr(saveMedia, "__name__", "next"))
    return True

def encode_file_id(binary_data: bytes) -> str:
    result = bytearray()
    zero_count = 0
    for byte in binary_data + b"\x16\x04":
        if byte == 0:
            zero_count += 1
        else:
            if zero_count:
                result.append(0)
                result.append(zero_count)
                zero_count = 0
            result.append(byte)
    return base64.urlsafe_b64encode(bytes(result)).decode("ascii").rstrip("=")

def encode_file_ref(file_ref: bytes) -> str:
    if not file_ref:
        return ""
    return base64.urlsafe_b64encode(file_ref).decode("ascii").rstrip("=")

def encode_short_code(file_id: str) -> str:
    try:
        return base64.urlsafe_b64encode(file_id.encode("utf-8")).decode("utf-8").rstrip("=")
    except Exception:
        return file_id

def decode_short_code(code: str) -> str:
    try:
        padding = 4 - (len(code) % 4)
        if padding < 4:
            code += "=" * padding
        return base64.urlsafe_b64decode(code.encode("utf-8")).decode("utf-8")
    except Exception:
        return code

def unpack_new_file_id(new_file_id: str) -> Tuple[str, str]:
    decoded = FileId.decode(new_file_id)
    raw_data = pack("<iiqq", int(decoded.file_type), decoded.dc_id, decoded.media_id, decoded.access_hash)
    file_id = encode_file_id(raw_data)
    file_ref = encode_file_ref(getattr(decoded, "file_reference", b"") or b"")
    return file_id, file_ref

def clean_filename(original: str) -> str:
    try:
        name = SEP_CLEAN_PATTERN.sub(" ", original)
        name = SPACE_PATTERN.sub(" ", name).strip()
        return name if name else original
    except Exception:
        return original

def clean_file_name(original: str) -> str:
    try:
        name = SEP_CLEAN_PATTERN.sub(" ", original)
        name = GENERIC_PATTERN.sub(" ", name)
        name = RISK_PATTERN.sub(" ", name)
        name = KEYWORD_PATTERN.sub(" ", name)
        name = SPAM_PATTERN.sub(" ", name)
        name = SPACE_PATTERN.sub(" ", name).strip()
        return name if name else original
    except Exception:
        return original

def _file_dedup_key(file_name: Optional[str], file_size: Optional[int]) -> Optional[Tuple[str, int]]:
    norm = re.sub(r"\s+", " ", str(file_name or "").strip().lower())
    if not norm:
        return None
    return (norm, int(file_size or 0))

async def _prune_duplicate_docs(dup_refs: List[Tuple[Any, str]]) -> int:
    if not dup_refs:
        return 0
    grouped: Dict[Any, List[str]] = {}
    for col, fid in dup_refs:
        if col is not None and fid:
            grouped.setdefault(col, []).append(fid)
    deleted = 0
    for col, fids in grouped.items():
        unique_fids = list(dict.fromkeys(fids))
        for i in range(0, len(unique_fids), 500):
            chunk = unique_fids[i : i + 500]
            try:
                res = await _db_exec(
                    lambda c=col, ch=chunk: c.delete_many({"_id": {"$in": ch}}),
                    timeout=DB_WRITE_TIMEOUT,
                    retries=1,
                )
                deleted += int(getattr(res, "deleted_count", 0) or 0)
            except Exception as exc:
                logger.debug("⚠️ ᴅᴜᴘ ᴘʀᴜɴᴇ sᴋɪᴘᴘᴇᴅ │ %s", exc)
    if deleted:
        _stats_cache.clear()
        logger.info("🧹 ᴍᴇᴅɪᴀ ᴅᴜᴘʟɪᴄᴀᴛᴇs ᴘʀᴜɴᴇᴅ │ ʀᴇᴍᴏᴠᴇᴅ:%d", deleted)
    return deleted

async def is_duplicate(
    file_id: str,
    exclude_col: Any = None,
    file_name: Optional[str] = None,
    file_size: Optional[int] = None,
) -> bool:
    if not file_id:
        return False
    sig = _file_dedup_key(file_name, file_size) if file_name else None
    if file_id in _saved_id_cache or (sig is not None and sig in _saved_sig_cache):
        return True
    cols = [
        get_motor_col(coll)
        for coll in ACTIVE_COLLECTIONS
        if exclude_col is None or get_motor_col(coll) is not exclude_col
    ]
    if not cols:
        return False
    if file_name and file_size is not None:
        query: Dict[str, Any] = {
            "$or": [
                {"_id": file_id},
                {"file_name": file_name, "file_size": int(file_size)},
            ]
        }
    else:
        query = {"_id": file_id}
    try:
        tasks = [
            _db_exec(
                lambda c=col, q=query: c.find_one(q, {"_id": 1}, max_time_ms=DB_MAX_TIME_MS),
                timeout=DB_READ_TIMEOUT,
                retries=1,
            )
            for col in cols
        ]
        results = await asyncio.gather(*tasks, return_exceptions=True)
        for result in results:
            if not isinstance(result, Exception) and result:
                _saved_id_cache[file_id] = True
                if sig is not None:
                    _saved_sig_cache[sig] = True
                return True
        return False
    except Exception as e:
        logger.warning("⚠️ ᴅᴜᴘʟɪᴄᴀᴛᴇ ᴄʜᴇᴄᴋ ᴇʀʀᴏʀ │ %s", e)
        return False

ALLOW_ALL_MEDIA = os.environ.get("ALLOW_ALL_MEDIA", "True").strip().lower() in ("true", "1", "yes", "on")
ALLOWED_VIDEO_EXTENSIONS = {
    ".mkv", ".mp4", ".m4v", ".webm", ".mov", ".avi", ".divx", ".ts", ".m2ts", ".mts", ".flv", ".3gp", ".wmv", ".mpg", ".mpeg",
    ".mp3", ".m4a", ".aac", ".flac", ".ogg", ".oga", ".opus", ".wav", ".wma", ".aiff", ".ac3", ".dts", ".mka",
    ".pdf", ".zip", ".rar", ".7z", ".epub", ".apk", ".doc", ".docx", ".txt", ".srt", ".vtt", ".ass",
}
BLOCKED_EXTENSIONS = {
    ".avi", ".mp4", ".mov", ".wmv", ".flv", ".webm", ".m4v", ".3gp", ".ts", ".mpeg", ".mpg",
    ".mp3", ".m4a", ".aac", ".ogg", ".wav", ".flac", ".opus", ".wma", ".amr", ".m4b", ".aiff", ".alac",
    ".pdf", ".zip", ".rar", ".7z", ".srt", ".ass", ".txt", ".jpg", ".jpeg", ".png", ".webp",
}
BLOCKED_MIME_PREFIXES = () if ALLOW_ALL_MEDIA else ("image/", "text/")
BLOCKED_MIME_TYPES = {"video/mp4", "video/mpeg", "video/x-msvideo", "video/avi", "application/pdf"}
HD_KEYWORDS = {
    "hdrip", "hd", "720p", "1080p", "1440p", "2160p", "4k", "bluray", "blu-ray",
    "bdrip", "brrip", "webrip", "web-dl", "webdl", "hdtv", "hdcam", "dvdrip",
    "hevc", "x265", "x264", "h264", "h265", "10bit",
}

ALLOWED_MKV_MIME_TYPES = {
    "",
    "video/x-matroska",
    "video/mkv",
    "video/matroska",
    "application/octet-stream",
    "application/x-matroska",
}

def _is_allowed_file(file_name: str, mime_type: str) -> Tuple[bool, str]:
    name_lower = (file_name or "").lower().strip()
    mime_lower = (mime_type or "").split(";", 1)[0].lower().strip()
    if not name_lower:
        return False, "empty"
    stem, ext = os.path.splitext(name_lower)
    if not stem.strip():
        return False, "empty-stem"
    if ALLOW_ALL_MEDIA:
        if any(mime_lower.startswith(prefix) for prefix in BLOCKED_MIME_PREFIXES):
            return False, "blocked-mime"
        return True, (ext.lstrip(".") or "media")
    if ext != ".mkv":
        return False, "non-mkv"
    if any(mime_lower.startswith(prefix) for prefix in BLOCKED_MIME_PREFIXES):
        return False, "blocked-mime"
    if mime_lower in BLOCKED_MIME_TYPES:
        return False, "blocked-mime"
    if mime_lower and mime_lower not in ALLOWED_MKV_MIME_TYPES:
        return False, "non-mkv-mime"
    return True, "mkv"

def _extract_caption_html(media: Any) -> Optional[str]:
    caption_obj = getattr(media, "caption", None)
    if hasattr(caption_obj, "html"):
        return caption_obj.html
    if isinstance(caption_obj, str):
        return caption_obj
    return None

def _prepare_media_record(media: Any) -> Tuple[Optional[Dict[str, Any]], str, int]:
    if not media or not getattr(media, "file_name", None):
        return None, "", 2
    original_name = str(media.file_name).strip()
    mime_type = getattr(media, "mime_type", "") or ""
    file_type = str(getattr(media, "file_type", "video") or "video").lower()
    file_size = int(getattr(media, "file_size", 0) or 0)

    allowed_types = ("video", "document", "audio", "voice", "animation", "photo") if ALLOW_ALL_MEDIA else ("video", "document")
    if file_type not in allowed_types or not _is_allowed_file(original_name, mime_type)[0]:
        return None, original_name, 2

    try:
        file_id, file_ref = unpack_new_file_id(media.file_id)
    except Exception as e:
        logger.error("❌ ғɪʟᴇ_ɪᴅ ᴜɴᴘᴀᴄᴋ ᴇʀʀᴏʀ │ %s │ %s", original_name[:48], e)
        return None, original_name, 2

    if file_id in _saved_id_cache:
        return None, original_name, 0

    record = {
        "_id": file_id,
        "file_ref": file_ref,
        "file_name": original_name,
        "file_size": file_size,
        "file_type": file_type,
        "mime_type": mime_type,
        "caption": _extract_caption_html(media),
    }
    raw_chat_id = getattr(media, "chat_id", None)
    raw_msg_id = getattr(media, "msg_id", None) or getattr(media, "message_id", None)
    if raw_chat_id is not None:
        record["chat_id"] = int(raw_chat_id)
    if raw_msg_id is not None:
        record["msg_id"] = int(raw_msg_id)
    return record, original_name, 1

async def save_file(*args, **kwargs) -> Tuple[bool, int]:
    global saveMedia
    if saveMedia is None:
        saveMedia = ACTIVE_COLLECTIONS[0] if ACTIVE_COLLECTIONS else Media

    bot = None
    media = None
    if len(args) == 1:
        media = args[0]
    elif len(args) >= 2:
        if hasattr(args[0], "file_id") and hasattr(args[0], "file_name"):
            media = args[0]
            bot = args[1]
        else:
            bot = args[0]
            media = args[1]
    else:
        bot = kwargs.get("bot")
        media = kwargs.get("media")

    record, original_name, status_code = _prepare_media_record(media)
    if record is None:
        if status_code == 0:
            _INDEX_METRICS["duplicates"] += 1
            logger.debug("♻️ ᴅᴜᴘʟɪᴄᴀᴛᴇ sᴋɪᴘᴘᴇᴅ │ %s", original_name[:48])
        else:
            _INDEX_METRICS["skipped"] += 1
            logger.debug("🚫 ɴᴏɴ-ᴍᴋᴠ/ɪɴᴠᴀʟɪᴅ sᴋɪᴘ │ %s", original_name[:60])
        return False, status_code

    file_id = record["_id"]
    file_sig = _file_dedup_key(record["file_name"], record["file_size"])
    target_col = get_motor_col(saveMedia)

    if await is_duplicate(file_id, file_name=record["file_name"], file_size=record["file_size"]):
        _INDEX_METRICS["duplicates"] += 1
        logger.debug("♻️ ᴅᴜᴘʟɪᴄᴀᴛᴇ ғɪʟᴇ sᴋɪᴘᴘᴇᴅ │ %s", original_name[:48])
        return False, 0

    try:
        await _db_exec(lambda: target_col.insert_one(record), timeout=DB_WRITE_TIMEOUT, retries=2)
        _saved_id_cache[file_id] = True
        if file_sig is not None:
            _saved_sig_cache[file_sig] = True
        _missing_file_cache.pop(file_id, None)
        _file_cache[file_id] = [FastMediaDoc(record, col=target_col)]
        _INDEX_METRICS["saved"] += 1
        _maybe_clear_search_cache_throttled()
        logger.info("💾 ᴍᴋᴠ sᴀᴠᴇᴅ │ %s", original_name[:60])
        if bot is not None and MOVIE_UPDATE_CHANNEL:
            cleaned_name = clean_file_name(original_name)
            _spawn_bg(maybe_notify_multi_part(bot, original_name, cleaned_name, record["caption"]))
        return True, 1
    except DuplicateKeyError:
        _saved_id_cache[file_id] = True
        _INDEX_METRICS["duplicates"] += 1
        logger.debug("♻️ ᴅᴜᴘʟɪᴄᴀᴛᴇ ᴋᴇʏ sᴋɪᴘᴘᴇᴅ │ %s", original_name[:48])
        return False, 0
    except OperationFailure as e:
        err_msg = str(e).lower()
        if ("space" in err_msg or "quota" in err_msg or getattr(e, "code", None) == 8000) and _failover_save_media():
            try:
                fallback_col = get_motor_col(saveMedia)
                await _db_exec(lambda: fallback_col.insert_one(record), timeout=DB_WRITE_TIMEOUT, retries=2)
                _saved_id_cache[file_id] = True
                _missing_file_cache.pop(file_id, None)
                _file_cache[file_id] = [FastMediaDoc(record, col=fallback_col)]
                _INDEX_METRICS["saved"] += 1
                _maybe_clear_search_cache_throttled()
                return True, 1
            except DuplicateKeyError:
                _saved_id_cache[file_id] = True
                _INDEX_METRICS["duplicates"] += 1
                return False, 0
            except Exception as ex:
                _INDEX_METRICS["errors"] += 1
                logger.error("❌ ғᴀɪʟᴏᴠᴇʀ sᴀᴠᴇ ᴇʀʀᴏʀ │ %s │ %s", original_name[:48], ex)
                return False, 2
        _INDEX_METRICS["errors"] += 1
        logger.error("❌ sᴀᴠᴇ ғɪʟᴇ ᴏᴘ ᴇʀʀᴏʀ │ %s │ %s", original_name[:48], e)
        return False, 2
    except ValidationError as e:
        _INDEX_METRICS["errors"] += 1
        logger.error("❌ ᴠᴀʟɪᴅᴀᴛɪᴏɴ ᴇʀʀᴏʀ │ %s │ %s", original_name[:48], e)
        return False, 2
    except Exception as e:
        _INDEX_METRICS["errors"] += 1
        logger.error("❌ sᴀᴠᴇ ғɪʟᴇ ᴇʀʀᴏʀ │ %s │ %s", original_name[:48], e)
        return False, 2

async def save_files_bulk(
    media_list: List[Any],
    bot: Any = None,
    batch_size: int = 250,
) -> Tuple[int, int, int]:
    global saveMedia
    if not media_list:
        return 0, 0, 0
    if saveMedia is None:
        saveMedia = ACTIVE_COLLECTIONS[0] if ACTIVE_COLLECTIONS else Media

    saved = 0
    duplicates = 0
    errors = 0
    prepared: List[Dict[str, Any]] = []
    seen_batch_ids: Set[str] = set()
    seen_batch_sigs: Set[Tuple[str, int]] = set()

    for media in media_list:
        record, _, status_code = _prepare_media_record(media)
        if record is None:
            if status_code == 0:
                duplicates += 1
            else:
                errors += 1
            continue
        fid = record["_id"]
        sig = _file_dedup_key(record["file_name"], record["file_size"])
        if fid in seen_batch_ids or (sig is not None and (sig in seen_batch_sigs or sig in _saved_sig_cache)):
            duplicates += 1
            continue
        seen_batch_ids.add(fid)
        if sig is not None:
            seen_batch_sigs.add(sig)
        prepared.append(record)

    if not prepared:
        _INDEX_METRICS["duplicates"] += duplicates
        _INDEX_METRICS["skipped"] += errors
        return 0, duplicates, errors

    target_col = get_motor_col(saveMedia)
    all_cols = [get_motor_col(c) for c in ACTIVE_COLLECTIONS]
    all_ids = [r["_id"] for r in prepared]
    all_names = list({r["file_name"] for r in prepared if r.get("file_name")})
    existing_ids: Set[str] = set()
    existing_sigs: Set[Tuple[str, int]] = set()
    for i in range(0, len(all_ids), 500):
        id_chunk = all_ids[i : i + 500]
        name_chunk = all_names[i : i + 500]
        q_or: List[Dict[str, Any]] = [{"_id": {"$in": id_chunk}}]
        if name_chunk:
            q_or.append({"file_name": {"$in": name_chunk}})
        tasks = [
            _db_exec(
                lambda c=col, q={"$or": q_or}: c.find(q, {"_id": 1, "file_name": 1, "file_size": 1}).max_time_ms(DB_MAX_TIME_MS).to_list(length=len(id_chunk) * 2),
                timeout=DB_READ_TIMEOUT,
                retries=1,
            )
            for col in all_cols
        ]
        res_lists = await asyncio.gather(*tasks, return_exceptions=True)
        for rl in res_lists:
            if isinstance(rl, list):
                for d in rl:
                    if not d:
                        continue
                    if "_id" in d:
                        existing_ids.add(d["_id"])
                        _saved_id_cache[d["_id"]] = True
                    dsig = _file_dedup_key(d.get("file_name"), d.get("file_size"))
                    if dsig is not None:
                        existing_sigs.add(dsig)
                        _saved_sig_cache[dsig] = True
    if existing_ids or existing_sigs:
        filtered: List[Dict[str, Any]] = []
        for r in prepared:
            rsig = _file_dedup_key(r.get("file_name"), r.get("file_size"))
            if r["_id"] in existing_ids or (rsig is not None and rsig in existing_sigs):
                duplicates += 1
            else:
                filtered.append(r)
        prepared = filtered

    step = max(1, int(batch_size or 250))
    for i in range(0, len(prepared), step):
        batch = prepared[i : i + step]
        if not batch:
            continue
        try:
            res = await _db_exec(
                lambda b=batch: target_col.insert_many(b, ordered=False),
                timeout=DB_WRITE_TIMEOUT * 2,
                retries=2,
            )
            inserted_cnt = len(res.inserted_ids)
            saved += inserted_cnt
            for r in batch:
                _saved_id_cache[r["_id"]] = True
                _missing_file_cache.pop(r["_id"], None)
        except BulkWriteError as bwe:
            details = bwe.details or {}
            inserted_cnt = int(details.get("nInserted", 0))
            saved += inserted_cnt
            write_errors = details.get("writeErrors", [])
            dup_cnt = sum(1 for we in write_errors if we.get("code") == 11000)
            duplicates += dup_cnt
            errors += max(0, len(write_errors) - dup_cnt)
            for r in batch:
                _saved_id_cache[r["_id"]] = True
                _missing_file_cache.pop(r["_id"], None)
        except OperationFailure as e:
            err_msg = str(e).lower()
            if ("space" in err_msg or "quota" in err_msg or getattr(e, "code", None) == 8000) and _failover_save_media():
                target_col = get_motor_col(saveMedia)
                try:
                    res = await _db_exec(
                        lambda b=batch, tc=target_col: tc.insert_many(b, ordered=False),
                        timeout=DB_WRITE_TIMEOUT * 2,
                        retries=2,
                    )
                    saved += len(res.inserted_ids)
                    for r in batch:
                        _saved_id_cache[r["_id"]] = True
                        _missing_file_cache.pop(r["_id"], None)
                    continue
                except BulkWriteError as bwe2:
                    details2 = bwe2.details or {}
                    saved += int(details2.get("nInserted", 0))
                    we2 = details2.get("writeErrors", [])
                    dup2 = sum(1 for we in we2 if we.get("code") == 11000)
                    duplicates += dup2
                    errors += max(0, len(we2) - dup2)
                    continue
                except Exception as ex2:
                    errors += len(batch)
                    logger.error("❌ ʙᴜʟᴋ ғᴀɪʟᴏᴠᴇʀ ᴇʀʀᴏʀ │ %s", ex2)
                    continue
            errors += len(batch)
            logger.error("❌ ʙᴜʟᴋ sᴀᴠᴇ ᴏᴘ ᴇʀʀᴏʀ │ %s", e)
        except Exception as e:
            errors += len(batch)
            logger.error("❌ ʙᴜʟᴋ sᴀᴠᴇ ᴇʀʀᴏʀ │ %s", e)

    _INDEX_METRICS["saved"] += saved
    _INDEX_METRICS["duplicates"] += duplicates
    _INDEX_METRICS["errors"] += errors
    if saved > 0:
        _maybe_clear_search_cache_throttled()
    return saved, duplicates, errors

def build_search_regex(query: str) -> re.Pattern:
    q = (query or "").strip()
    cached = REGEX_CACHE.get(q)
    if cached is not None:
        return cached
    if not q:
        raw_pattern = "."
    elif " " not in q:
        raw_pattern = r"(?:^|\b|[\.\+\-_:]|\s|&)" + re.escape(q) + r"(?:$|\b|[\.\+\-_:]|\s|&)"
    else:
        tokens = [re.escape(part) for part in q.split() if part]
        raw_pattern = r".*[&\s\.\+\-_()\[\]:]".join(tokens) if tokens else "."
    try:
        compiled = re.compile(raw_pattern, re.IGNORECASE)
    except re.error:
        compiled = re.compile(".", re.IGNORECASE)
    REGEX_CACHE[q] = compiled
    return compiled

async def _fetch_from_single_col(
    col: Any,
    filter_query: Dict[str, Any],
    limit_cap: int,
    skip_count: int = 0,
) -> List[FastMediaDoc]:
    if limit_cap <= 0:
        return []

    async def _run():
        cursor = col.find(filter_query, SEARCH_PROJECTION).sort("$natural", -1)
        if skip_count > 0:
            cursor = cursor.skip(skip_count)
        cursor = cursor.limit(limit_cap).batch_size(min(limit_cap, 200)).max_time_ms(DB_MAX_TIME_MS)
        return await cursor.to_list(length=limit_cap)

    raw_docs = await _db_exec(_run, timeout=DB_READ_TIMEOUT, retries=2)
    return [FastMediaDoc(d, col=col) for d in (raw_docs or []) if d]

async def _fetch_combined(
    filter_query: Dict[str, Any],
    fetch_cap: int = FETCH_CAP_PER_DB,
    total_cap: int = TOTAL_FETCH_CAP,
) -> List[FastMediaDoc]:
    start = time.perf_counter()
    per_db_cap = min(int(fetch_cap), int(total_cap))
    tasks = [
        _fetch_from_single_col(get_motor_col(coll), filter_query, per_db_cap)
        for coll in ACTIVE_COLLECTIONS
    ]
    try:
        all_results = await asyncio.gather(*tasks, return_exceptions=True)
    except Exception as e:
        logger.warning("⚠️ ᴄᴏᴍʙɪɴᴇᴅ ғᴇᴛᴄʜ ᴇʀʀᴏʀ │ %s", e)
        return []
    seen: Set[str] = set()
    seen_sigs: Set[Tuple[str, int]] = set()
    dup_refs: List[Tuple[Any, str]] = []
    combined: List[FastMediaDoc] = []
    # Round-robin merge: every active collection contributes before one
    # collection gets a second slot. This is important for five-DB setups.
    safe_lists = [
        value if isinstance(value, list) else []
        for value in all_results
    ]
    max_rows = max((len(items) for items in safe_lists), default=0)
    for row_index in range(max_rows):
        for result_list in safe_lists:
            if row_index >= len(result_list):
                continue
            doc = result_list[row_index]
            fid = doc.file_id
            if not fid:
                continue
            sig = _file_dedup_key(doc.file_name, doc.file_size)
            if fid in seen or (sig is not None and sig in seen_sigs):
                if getattr(doc, "_col", None) is not None:
                    dup_refs.append((doc._col, fid))
                continue
            combined.append(doc)
            seen.add(fid)
            if sig is not None:
                seen_sigs.add(sig)
            if len(combined) >= total_cap:
                break
        if len(combined) >= total_cap:
            break
    if dup_refs:
        _spawn_bg(_prune_duplicate_docs(dup_refs))
    elapsed = time.perf_counter() - start
    elapsed_ms = elapsed * 1000.0
    _CACHE_METRICS["total_search_time"] += elapsed
    _CACHE_METRICS["total_db_calls"] += 1
    if elapsed_ms <= PING_TARGET_MS:
        logger.debug("⚡ ғᴀsᴛ ᴅʙ sᴇᴀʀᴄʜ │ %.1fᴍs │ ʜɪᴛs:%d", elapsed_ms, len(combined))
    else:
        logger.debug("🐢 sʟᴏᴡ ᴅʙ sᴇᴀʀᴄʜ │ %.1fᴍs │ ʜɪᴛs:%d", elapsed_ms, len(combined))
    return combined

async def _count_combined_fast(filter_query: Dict[str, Any], cache_key: str) -> int:
    cached_total = _count_cache.get(cache_key)
    if cached_total is not None:
        return cached_total
    tasks = [
        _db_exec(
            lambda c=get_motor_col(coll): c.count_documents(
                filter_query,
                limit=FETCH_CAP_PER_DB,
                maxTimeMS=3500,
            ),
            timeout=DB_COUNT_TIMEOUT,
            retries=1,
        )
        for coll in ACTIVE_COLLECTIONS
    ]
    try:
        counts = await asyncio.gather(*tasks, return_exceptions=True)
        total = sum(c if isinstance(c, int) else 0 for c in counts)
    except Exception:
        total = 0
    capped_total = min(total, TOTAL_FETCH_CAP)
    _count_cache[cache_key] = capped_total
    return capped_total

async def _populate_full_cache_bg(
    cache_key: str,
    filter_query: Dict[str, Any],
    user_id: Optional[int] = None,
) -> List[FastMediaDoc]:
    try:
        full_results = await _fetch_combined(
            filter_query,
            fetch_cap=FETCH_CAP_PER_DB_BG,
            total_cap=BG_CACHE_CAP,
        )
        _cache_set(cache_key, full_results, user_id=user_id, is_complete=True)
        prev_cnt = _count_cache.get(cache_key, 0)
        if len(full_results) < BG_CACHE_CAP:
            _count_cache[cache_key] = max(len(full_results), prev_cnt) if prev_cnt > BG_CACHE_CAP else len(full_results)
        else:
            _count_cache[cache_key] = max(prev_cnt, len(full_results))
        return full_results
    except Exception as e:
        logger.debug("⚠️ ʙɢ ᴄᴀᴄʜᴇ ғᴇᴛᴄʜ sᴋɪᴘᴘᴇᴅ │ %s", e)
        return _cache_get(cache_key) or []
    finally:
        _inflight_bg_fetches.pop(cache_key, None)

async def get_total_count(query: str, file_type: Optional[str] = None) -> int:
    regex = build_search_regex(query)
    filter_q: Dict[str, Any] = {"file_name": regex}
    if file_type:
        filter_q["file_type"] = file_type
    cache_key = f"cnt|{_make_cache_key(query, file_type, False)}"
    return await _count_combined_fast(filter_q, cache_key)

async def get_search_results(
    query: str,
    file_type: Optional[str] = None,
    max_results: int = MAX_RESULTS_PER_PAGE,
    offset: int = 0,
    filter: bool = False,
    user_id: Optional[int] = None,
) -> Tuple[List[Any], Union[str, int], int]:
    max_results = max(1, int(max_results or MAX_RESULTS_PER_PAGE))
    offset = max(0, int(offset or 0))
    if offset >= TOTAL_FETCH_CAP:
        return [], "", 0

    use_caption = bool(USE_CAPTION_FILTER)
    cache_key = _make_cache_key(query, file_type, use_caption)
    combined = _cache_get(cache_key, user_id=user_id)

    if combined is not None:
        is_partial = cache_key in _partial_cache_keys
        cached_cnt = _count_cache.get(cache_key, len(combined))
        if (offset + max_results <= len(combined)) or (not is_partial):
            total = min(max(len(combined), cached_cnt), TOTAL_FETCH_CAP)
            paginated = combined[offset : offset + max_results]
            next_offset = offset + max_results if (offset + max_results) < total else ""
            return paginated, next_offset, total

    if not (query or "").strip():
        filter_query: Dict[str, Any] = {}
    else:
        regex = build_search_regex(query)
        if use_caption:
            filter_query = {"$or": [{"file_name": regex}, {"caption": regex}]}
        else:
            filter_query = {"file_name": regex}
    if file_type:
        filter_query["file_type"] = file_type

    if offset < FAST_INITIAL_FETCH:
        existing_fut = _inflight_searches.get(cache_key)
        if existing_fut is not None and not existing_fut.done():
            try:
                fast_items, total = await existing_fut
            except Exception:
                return [], "", 0
        else:
            loop = asyncio.get_running_loop()
            fut = loop.create_future()
            _inflight_searches[cache_key] = fut
            try:
                initial_cap = max(offset + max_results * 16, FAST_INITIAL_FETCH)
                fast_items_task = _fetch_combined(filter_query, fetch_cap=initial_cap, total_cap=BG_CACHE_CAP)
                count_task = _count_combined_fast(filter_query, cache_key)
                fast_items, total_count = await asyncio.gather(fast_items_task, count_task)
                hit_cap = len(fast_items) >= initial_cap or (total_count > len(fast_items))
                if not hit_cap:
                    total = min(len(fast_items), TOTAL_FETCH_CAP)
                    _count_cache[cache_key] = total
                    _cache_set(cache_key, fast_items, user_id=user_id, is_complete=True)
                else:
                    total = min(max(total_count, len(fast_items)), TOTAL_FETCH_CAP)
                    _count_cache[cache_key] = total
                    _cache_set(cache_key, fast_items, user_id=user_id, is_complete=False)
                    if cache_key not in _inflight_bg_fetches:
                        _inflight_bg_fetches[cache_key] = _spawn_bg(
                            _populate_full_cache_bg(cache_key, filter_query, user_id=user_id)
                        )
                if not fut.done():
                    fut.set_result((fast_items, total))
            except Exception as exc:
                if not fut.done():
                    fut.set_result(([], 0))
                logger.warning("⚠️ sᴇᴀʀᴄʜ ᴇʀʀᴏʀ │ %s", exc)
                return [], "", 0
            finally:
                _inflight_searches.pop(cache_key, None)
        paginated = fast_items[offset : offset + max_results]
        next_offset = offset + max_results if (offset + max_results) < total else ""
        return paginated, next_offset, total

    inflight = _inflight_bg_fetches.get(cache_key)
    if inflight is not None:
        try:
            combined = await asyncio.wait_for(asyncio.shield(inflight), timeout=DB_READ_TIMEOUT)
        except Exception:
            combined = _cache_get(cache_key) or []
    else:
        combined = await _populate_full_cache_bg(cache_key, filter_query, user_id=user_id)

    if offset >= len(combined) and len(combined) >= BG_CACHE_CAP:
        deep_cap = min(offset + max_results * 4, TOTAL_FETCH_CAP)
        per_db_deep = min(deep_cap, FETCH_CAP_PER_DB)
        combined = await _fetch_combined(filter_query, fetch_cap=per_db_deep, total_cap=deep_cap)
    cached_cnt = _count_cache.get(cache_key, 0)
    total = min(max(len(combined), cached_cnt), TOTAL_FETCH_CAP)
    paginated = combined[offset : offset + max_results]
    next_offset = offset + max_results if (offset + max_results) < total else ""
    return paginated, next_offset, total

async def get_web_search_results(
    query: str,
    max_results: int = 30,
    offset: int = 0,
) -> Tuple[List[Any], Union[str, int], int]:
    """Search every active media collection with bounded fast-first paging.

    The first page uses a small bounded fetch and returns immediately; a
    background fill populates the shared web cache up to TOTAL_FETCH_CAP.
    Later pages reuse that cache instead of repeatedly stopping at 300 docs.
    """
    max_results = max(1, min(int(max_results or 30), 100))
    offset = max(0, int(offset or 0))
    if offset >= TOTAL_FETCH_CAP:
        return [], "", 0

    clean_q = (query or "").strip()
    cache_key = f"web|{_make_cache_key(clean_q, None, False)}"
    combined = _cache_get(cache_key)
    is_partial = cache_key in _partial_cache_keys
    cached_count = _count_cache.get(cache_key, len(combined or []))
    if combined is not None and (
        offset + max_results <= len(combined) or not is_partial
    ):
        total = min(max(len(combined), cached_count), TOTAL_FETCH_CAP)
        page = combined[offset:offset + max_results]
        next_offset = offset + max_results if offset + max_results < total else ""
        return page, next_offset, total

    if clean_q:
        filter_query: Dict[str, Any] = {"file_name": build_search_regex(clean_q)}
    else:
        filter_query = {}

    # Keep the first page fast while letting each configured collection
    # contribute results. The common fetcher deduplicates file IDs and names.
    if offset < FAST_INITIAL_FETCH:
        existing = _inflight_searches.get(cache_key)
        if existing is not None and not existing.done():
            try:
                fast_items, total = await existing
            except Exception:
                return [], "", 0
        else:
            loop = asyncio.get_running_loop()
            future = loop.create_future()
            _inflight_searches[cache_key] = future
            try:
                initial_cap = min(
                    BG_CACHE_CAP,
                    max(FAST_INITIAL_FETCH, offset + max_results * 8),
                )
                fast_task = _fetch_combined(
                    filter_query,
                    fetch_cap=min(initial_cap, FETCH_CAP_PER_DB_BG),
                    total_cap=BG_CACHE_CAP,
                )
                count_task = _count_combined_fast(filter_query, cache_key)
                fast_items, total_count = await asyncio.gather(fast_task, count_task)
                fast_items = fast_items[:BG_CACHE_CAP]
                hit_cap = len(fast_items) >= initial_cap or total_count > len(fast_items)
                if not hit_cap:
                    total = min(len(fast_items), TOTAL_FETCH_CAP)
                    _count_cache[cache_key] = total
                    _cache_set(cache_key, fast_items, is_complete=True)
                else:
                    total = min(max(total_count, len(fast_items)), TOTAL_FETCH_CAP)
                    _count_cache[cache_key] = total
                    _cache_set(cache_key, fast_items, is_complete=False)
                    if cache_key not in _inflight_bg_fetches:
                        _inflight_bg_fetches[cache_key] = _spawn_bg(
                            _populate_full_cache_bg(cache_key, filter_query)
                        )
                if not future.done():
                    future.set_result((fast_items, total))
            except Exception as exc:
                if not future.done():
                    future.set_result(([], 0))
                logger.warning("⚠️ ᴡᴇʙ sᴇᴀʀᴄʜ ᴇʀʀᴏʀ │ %s", exc)
                return [], "", 0
            finally:
                _inflight_searches.pop(cache_key, None)

        page = fast_items[offset:offset + max_results]
        next_offset = offset + max_results if offset + max_results < total else ""
        return page, next_offset, total

    # For deep pages, wait for the background fill; if it was evicted or
    # failed, repopulate it. The public cap is intentionally finite and
    # consistent with the bot's MAX_RESULTS/FETCH limits.
    inflight = _inflight_bg_fetches.get(cache_key)
    if inflight is not None:
        try:
            combined = await asyncio.wait_for(
                asyncio.shield(inflight), timeout=DB_READ_TIMEOUT + 2.0
            )
        except Exception:
            combined = _cache_get(cache_key) or []
    else:
        combined = await _populate_full_cache_bg(cache_key, filter_query)

    total = min(max(len(combined), _count_cache.get(cache_key, 0)), TOTAL_FETCH_CAP)
    page = combined[offset:offset + max_results]
    next_offset = offset + max_results if offset + max_results < total else ""
    return page, next_offset, total

async def search_results(
    query: str,
    file_type: Optional[str] = None,
    max_results: int = MAX_RESULTS_PER_PAGE,
    offset: int = 0,
    filter: bool = False,
    user_id: Optional[int] = None,
) -> Tuple[List[Any], str, int]:
    paginated, next_offset, total = await get_search_results(
        query=query,
        file_type=file_type,
        max_results=max_results,
        offset=offset,
        filter=filter,
        user_id=user_id,
    )
    return paginated, str(next_offset) if next_offset != "" else "", total

async def get_bad_files(
    query: str,
    file_type: Optional[str] = None,
    filter: bool = False,
) -> Tuple[List, List, List, List, List, int]:
    regex = build_search_regex(query)
    filter_q: Dict[str, Any] = {"file_name": regex}
    if file_type:
        filter_q["file_type"] = file_type
    cols = [get_motor_col(c) for c in ALL_COLLECTIONS]
    try:
        counts = await asyncio.gather(
            *[
                _db_exec(
                    lambda c=col: c.count_documents(filter_q, limit=FETCH_CAP_PER_DB, maxTimeMS=DB_MAX_TIME_MS),
                    timeout=DB_COUNT_TIMEOUT,
                    retries=1,
                )
                for col in cols
            ],
            return_exceptions=True,
        )
    except Exception as e:
        logger.warning("⚠️ ʙᴀᴅ ғɪʟᴇs ᴄᴏᴜɴᴛ ᴇʀʀᴏʀ │ %s", e)
        return [], [], [], [], [], 0
    c_list = [min(c, FETCH_CAP_PER_DB) if isinstance(c, int) else 0 for c in counts]
    total = sum(c_list)
    if total == 0:
        return [], [], [], [], [], 0
    try:
        results = await asyncio.gather(
            *[
                _fetch_from_single_col(cols[i], filter_q, c_list[i]) if c_list[i] > 0 else asyncio.sleep(0, result=[])
                for i in range(5)
            ],
            return_exceptions=True,
        )
    except Exception as e:
        logger.warning("⚠️ ʙᴀᴅ ғɪʟᴇs ғᴇᴛᴄʜ ᴇʀʀᴏʀ │ %s", e)
        return [], [], [], [], [], 0
    safe_results = [[] if isinstance(r, Exception) else r for r in results]
    return (safe_results[0], safe_results[1], safe_results[2], safe_results[3], safe_results[4], total)

async def get_file_details(file_id: str) -> List[Any]:
    if not file_id:
        return []
    cached = _file_cache.get(file_id)
    if cached is not None:
        _CACHE_METRICS["file_hits"] += 1
        return cached
    if file_id in _missing_file_cache:
        _CACHE_METRICS["file_hits"] += 1
        return []

    existing_fut = _inflight_file_lookups.get(file_id)
    if existing_fut is not None and not existing_fut.done():
        try:
            return await existing_fut
        except Exception:
            return []

    _CACHE_METRICS["file_misses"] += 1
    loop = asyncio.get_running_loop()
    fut = loop.create_future()
    _inflight_file_lookups[file_id] = fut

    filter_q = {"_id": file_id}
    tasks = [
        _db_exec(
            lambda c=get_motor_col(coll): c.find_one(filter_q, SEARCH_PROJECTION, max_time_ms=DB_MAX_TIME_MS),
            timeout=DB_READ_TIMEOUT,
            retries=2,
        )
        for coll in ACTIVE_COLLECTIONS
    ]
    try:
        docs = await asyncio.gather(*tasks, return_exceptions=True)
        matched: List[Tuple[Any, Dict[str, Any]]] = []
        for idx, doc in enumerate(docs):
            if isinstance(doc, Exception) or not doc:
                continue
            matched.append((get_motor_col(ACTIVE_COLLECTIONS[idx]), doc))
        if matched:
            first_col, first_doc = matched[0]
            if len(matched) > 1:
                extra_refs = [(c, file_id) for c, _ in matched[1:]]
                _spawn_bg(_prune_duplicate_docs(extra_refs))
            result = [FastMediaDoc(first_doc, col=first_col)]
            _file_cache[file_id] = result
            if not fut.done():
                fut.set_result(result)
            return result
        if not any(isinstance(d, Exception) for d in docs):
            _missing_file_cache[file_id] = True
        if not fut.done():
            fut.set_result([])
        return []
    except Exception as e:
        logger.warning("⚠️ ɢᴇᴛ ғɪʟᴇ ᴅᴇᴛᴀɪʟs ᴇʀʀᴏʀ │ f:%s │ %s", get_hash_id(file_id), e)
        if not fut.done():
            fut.set_result([])
        return []
    finally:
        _inflight_file_lookups.pop(file_id, None)

async def get_file_details_batch(file_ids: List[str]) -> Dict[str, FastMediaDoc]:
    if not file_ids:
        return {}
    found: Dict[str, FastMediaDoc] = {}
    missing: List[str] = []
    for fid in dict.fromkeys(file_ids):
        if not fid:
            continue
        cached = _file_cache.get(fid)
        if cached:
            _CACHE_METRICS["file_hits"] += 1
            found[fid] = cached[0]
        elif fid not in _missing_file_cache:
            missing.append(fid)

    if not missing:
        return found

    _CACHE_METRICS["file_misses"] += len(missing)
    tasks = [
        _db_exec(
            lambda c=get_motor_col(coll): c.find(
                {"_id": {"$in": missing}},
                SEARCH_PROJECTION,
                max_time_ms=DB_MAX_TIME_MS,
            ).to_list(length=len(missing)),
            timeout=DB_READ_TIMEOUT,
            retries=2,
        )
        for coll in ACTIVE_COLLECTIONS
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for idx, doc_list in enumerate(results):
        if isinstance(doc_list, Exception) or not doc_list:
            continue
        col = get_motor_col(ACTIVE_COLLECTIONS[idx])
        for raw in doc_list:
            if not raw:
                continue
            doc = FastMediaDoc(raw, col=col)
            if doc.file_id and doc.file_id not in found:
                found[doc.file_id] = doc
                _file_cache[doc.file_id] = [doc]
    for fid in missing:
        if fid not in found:
            _missing_file_cache[fid] = True
    return found

def _safe_remove_physical_file(file_path: Optional[str]) -> Tuple[bool, str]:
    if not file_path:
        return True, "ɴᴏ ғɪʟᴇ"
    try:
        base_dir = os.path.realpath(os.getcwd())
        target_path = os.path.realpath(file_path)
        if not target_path.startswith(base_dir + os.sep):
            return False, "ᴛʀᴀᴠᴇʀsᴀʟ ʙʟᴏᴄᴋ"
        if os.path.isfile(target_path):
            os.remove(target_path)
            return True, "ʀᴇᴍᴏᴠᴇᴅ"
        return True, "ᴅʙ ᴏɴʟʏ"
    except Exception as e:
        return False, str(e)

async def create_data(db_slot: int, record: Dict[str, Any]) -> bool:
    slot_info = DB_LABELS.get(int(db_slot))
    if not slot_info or not isinstance(record, dict):
        return False
    if not _is_allowed_file(str(record.get("file_name", "") or ""), str(record.get("mime_type", "") or ""))[0]:
        logger.debug("🚫 ɴᴏɴ-ᴍᴋᴠ ᴄʀᴇᴀᴛᴇ ʙʟᴏᴄᴋᴇᴅ │ %s", str(record.get("file_name", ""))[:60])
        return False
    _, _, media_cls, _ = slot_info
    try:
        col = get_motor_col(media_cls)
        await _db_exec(lambda: col.insert_one(record), timeout=DB_WRITE_TIMEOUT, retries=2)
        fid = record.get("_id")
        if fid:
            _saved_id_cache[fid] = True
            _missing_file_cache.pop(fid, None)
            _file_cache[fid] = [FastMediaDoc(record, col=col)]
        _maybe_clear_search_cache_throttled()
        logger.debug("➕ ʀᴇᴄᴏʀᴅ ᴄʀᴇᴀᴛᴇᴅ │ ᴅʙ%d │ f:%s", int(db_slot), get_hash_id(fid))
        return True
    except Exception as e:
        logger.warning("⚠️ ᴄʀᴇᴀᴛᴇ ᴅᴀᴛᴀ ᴇʀʀᴏʀ │ ᴅʙ%d │ %s", int(db_slot), e)
        return False

async def get_data(file_id: str) -> Optional[Tuple[int, Dict[str, Any]]]:
    unique_slots = _get_unique_db_slots()
    tasks = [
        _db_exec(
            lambda c=get_motor_col(media_cls): c.find_one({"_id": file_id}, max_time_ms=DB_MAX_TIME_MS),
            timeout=DB_READ_TIMEOUT,
            retries=1,
        )
        for _, _, _, media_cls, _ in unique_slots
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for (slot_no, _, _, _, _), doc in zip(unique_slots, results):
        if not isinstance(doc, Exception) and doc:
            return slot_no, doc
    return None

async def update_data(file_id: str, updates: Dict[str, Any], db_slot: Optional[int] = None) -> int:
    modified = 0
    if db_slot in DB_LABELS:
        target_items = [(db_slot, DB_LABELS[db_slot][2])]
    else:
        target_items = [(slot_no, media_cls) for slot_no, _, _, media_cls, _ in _get_unique_db_slots()]

    tasks = [
        _db_exec(
            lambda c=get_motor_col(media_cls): c.update_one({"_id": file_id}, {"$set": updates}),
            timeout=DB_WRITE_TIMEOUT,
            retries=2,
        )
        for _, media_cls in target_items
    ]
    results = await asyncio.gather(*tasks, return_exceptions=True)
    for res in results:
        if not isinstance(res, Exception) and res:
            modified += getattr(res, "modified_count", 0)
    if modified:
        _file_cache.pop(file_id, None)
        _missing_file_cache.pop(file_id, None)
        clear_search_cache()
        logger.info("✏️ ʀᴇᴄᴏʀᴅ ᴜᴘᴅᴀᴛᴇᴅ │ f:%s │ ᴄᴏᴜɴᴛ:%d", get_hash_id(file_id), modified)
    return modified

async def delete_data(file_id: str, db_slot: Optional[int] = None) -> Tuple[int, List[int], str]:
    deleted_total = 0
    deleted_slots: List[int] = []
    phys_status = "ᴅʙ ʀᴇᴍᴏᴠᴇᴅ"

    if db_slot in DB_LABELS:
        targets = [(db_slot, DB_LABELS[db_slot][2])]
    else:
        targets = [(slot_no, media_cls) for slot_no, _, _, media_cls, _ in _get_unique_db_slots()]

    async def _del_one(slot_no: int, media_cls: Any) -> Tuple[int, int, Optional[str]]:
        try:
            col = get_motor_col(media_cls)
            doc = await _db_exec(
                lambda: col.find_one_and_delete({"_id": file_id}),
                timeout=DB_WRITE_TIMEOUT,
                retries=2,
            )
            if not doc:
                return slot_no, 0, None
            local_path = doc.get("local_path") or doc.get("file_path")
            p_status = None
            if local_path:
                _, p_status = _safe_remove_physical_file(local_path)
            return slot_no, 1, p_status
        except Exception as e:
            logger.warning("⚠️ ᴅᴇʟᴇᴛᴇ ᴅᴀᴛᴀ ᴇʀʀᴏʀ │ ᴅʙ%d │ %s", slot_no, e)
            return slot_no, 0, None

    results = await asyncio.gather(*(_del_one(s, m) for s, m in targets), return_exceptions=True)
    for res in results:
        if isinstance(res, tuple):
            slot_no, cnt, p_status = res
            if cnt > 0:
                deleted_total += cnt
                deleted_slots.append(slot_no)
                if p_status:
                    phys_status = p_status

    if deleted_total > 0:
        _invalidate_file_caches(file_id)
        clear_search_cache()
        logger.info("🗑️ ʀᴇᴄᴏʀᴅ ᴅᴇʟᴇᴛᴇᴅ │ f:%s │ ᴅʙs:%s", get_hash_id(file_id), deleted_slots)
    return deleted_total, deleted_slots, phys_status

async def scan_keyword_across_dbs(keyword: str, limit_per_db: int = 250) -> Dict[str, Any]:
    kw = (keyword or "").strip()
    empty_per_db = {slot: 0 for slot in DB_LABELS}
    if not kw:
        return {"keyword": "", "total": 0, "per_db": empty_per_db, "samples": [], "ids_by_db": {slot: [] for slot in DB_LABELS}}

    words = kw.split()
    pattern_str = r"[\s.\_\-+]+".join(map(re.escape, words))
    regex = re.compile(pattern_str, re.IGNORECASE)
    filter_q = {"file_name": regex}
    per_db: Dict[int, int] = {slot: 0 for slot in DB_LABELS}
    ids_by_db: Dict[int, List[str]] = {slot: [] for slot in DB_LABELS}
    samples: List[Dict[str, Any]] = []

    unique_slots = _get_unique_db_slots()

    async def _scan_slot(slot_no: int, code: str, media_cls: Any):
        col = get_motor_col(media_cls)
        cnt = await _db_exec(
            lambda: col.count_documents(filter_q, maxTimeMS=DB_BULK_MAX_TIME_MS),
            timeout=DB_COUNT_TIMEOUT * 2,
            retries=1,
        )
        docs = []
        if cnt > 0:
            docs = await _db_exec(
                lambda: col.find(
                    filter_q,
                    {"_id": 1, "file_name": 1, "file_size": 1},
                    max_time_ms=DB_BULK_MAX_TIME_MS,
                ).limit(limit_per_db).to_list(length=limit_per_db),
                timeout=DB_READ_TIMEOUT * 2,
                retries=1,
            )
        return slot_no, code, int(cnt or 0), docs or []

    tasks = [_scan_slot(slot_no, code, media_cls) for slot_no, code, _, media_cls, _ in unique_slots]
    results = await asyncio.gather(*tasks, return_exceptions=True)

    for res in results:
        if isinstance(res, Exception) or not isinstance(res, tuple):
            continue
        slot_no, code, cnt, docs = res
        per_db[slot_no] = cnt
        for doc in docs:
            fid = doc.get("_id")
            if fid:
                ids_by_db[slot_no].append(fid)
                if len(samples) < 15:
                    samples.append(
                        {
                            "db_slot": slot_no,
                            "db_code": code,
                            "file_id": fid,
                            "file_name": doc.get("file_name", "ᴜɴᴋ"),
                            "file_size": doc.get("file_size", 0),
                        }
                    )

    total_found = sum(per_db.values())
    logger.info("🔍 ᴋᴇʏᴡᴏʀᴅ sᴄᴀɴ │ ᴛᴏᴛᴀʟ:%d │ ʜᴀsʜ:%s", total_found, get_hash_id(kw))
    return {
        "keyword": kw,
        "regex": regex,
        "total": total_found,
        "per_db": per_db,
        "samples": samples,
        "ids_by_db": ids_by_db,
    }

async def execute_keyword_deletion(keyword: str, target_db_slot: Optional[int] = None) -> Dict[str, Any]:
    kw = (keyword or "").strip()
    if not kw:
        return {"deleted": 0, "per_db": {}}
    words = kw.split()
    pattern_str = r"[\s.\_\-+]+".join(map(re.escape, words))
    regex = re.compile(pattern_str, re.IGNORECASE)
    filter_q = {"file_name": regex}

    if target_db_slot in DB_LABELS:
        targets = [(target_db_slot, DB_LABELS[target_db_slot][2])]
        deleted_per_db: Dict[int, int] = {target_db_slot: 0}
    else:
        targets = [(slot_no, media_cls) for slot_no, _, _, media_cls, _ in _get_unique_db_slots()]
        deleted_per_db = {slot: 0 for slot in DB_LABELS}

    total_deleted = 0

    async def _del_slot(slot_no: int, media_cls: Any):
        col = get_motor_col(media_cls)
        res = await _db_exec(
            lambda: col.delete_many(filter_q),
            timeout=DB_WRITE_TIMEOUT * 3,
            retries=1,
        )
        return slot_no, int(getattr(res, "deleted_count", 0))

    results = await asyncio.gather(*(_del_slot(s, m) for s, m in targets), return_exceptions=True)
    for res in results:
        if isinstance(res, tuple):
            slot_no, cnt = res
            deleted_per_db[slot_no] = cnt
            total_deleted += cnt

    if total_deleted > 0:
        clear_all_caches()
    logger.info("🗑️ ᴋᴇʏᴡᴏʀᴅ ᴅᴇʟᴇᴛᴇ ᴅᴏɴᴇ │ ᴅᴇʟᴇᴛᴇᴅ:%d │ ʜᴀsʜ:%s", total_deleted, get_hash_id(kw))
    return {"deleted": total_deleted, "per_db": deleted_per_db}

def get_readable_time(seconds: int) -> str:
    if seconds < 0:
        return "0s"
    result = ""
    days, remainder = divmod(int(seconds), 86400)
    if days:
        result += f"{days}ᴅ "
    hours, remainder = divmod(remainder, 3600)
    if hours:
        result += f"{hours}ʜ "
    minutes, secs = divmod(remainder, 60)
    if minutes:
        result += f"{minutes}ᴍ "
    result += f"{secs}s"
    return result.strip()

async def get_qualities(text: str, qualities: List[str]) -> Optional[str]:
    if not text or not qualities:
        return None
    text_lower = text.lower()
    found = [q for q in qualities if q.lower() in text_lower]
    if not found:
        return None
    return ", ".join(dict.fromkeys(found))

async def count_files_by_filename(file_name: str, limit: Optional[int] = None) -> int:
    if not file_name:
        return 0
    try:
        kwargs: Dict[str, Any] = {"maxTimeMS": DB_BULK_MAX_TIME_MS if limit is None else DB_MAX_TIME_MS}
        if limit is not None and int(limit) > 0:
            kwargs["limit"] = int(limit)
        counts = await asyncio.gather(
            *[
                _db_exec(
                    lambda c=get_motor_col(coll), kw=dict(kwargs): c.count_documents(
                        {"file_name": file_name},
                        **kw,
                    ),
                    timeout=DB_COUNT_TIMEOUT * (4 if limit is None else 1),
                    retries=1,
                )
                for coll in ACTIVE_COLLECTIONS
            ],
            return_exceptions=True,
        )
        return sum(c for c in counts if isinstance(c, int))
    except Exception:
        return 0

async def has_min_files_with_same_name(file_name: str, min_count: int = 5) -> bool:
    return (await count_files_by_filename(file_name, limit=min_count)) >= min_count

async def maybe_notify_multi_part(bot, file_name: str, display_name: str, caption: Optional[str]) -> bool:
    if not bot or not file_name or not MOVIE_UPDATE_CHANNEL:
        return False
    if file_name in _notified_names:
        return False
    try:
        total = await count_files_by_filename(file_name, limit=5)
        if total < 5:
            return False
        _notified_names[file_name] = True
        await send_update_notification(bot, display_name, caption)
        return True
    except Exception:
        _notified_names.pop(file_name, None)
        return False

async def send_update_notification(bot, filename: str, caption: Optional[str]) -> None:
    try:
        if not bot or not filename or not MOVIE_UPDATE_CHANNEL:
            return
        filename = filename.strip()
        caption = (caption or "").strip()
        clean_pattern = r"\(\@\S+\)|\[\@\S+\]|\b@\S+|\bwww\.\S+"
        filename = re.sub(clean_pattern, "", filename).strip()
        caption = re.sub(clean_pattern, "", caption).strip()
        year_match = re.search(r"\b(19|20)\d{2}\b", caption)
        year = year_match.group() if year_match else None
        season_match = (
            re.search(r"(?i)(?:s|season)\s*0*(\d{1,2})", caption)
            or re.search(r"(?i)(?:s|season)\s*0*(\d{1,2})", filename)
        )
        season = season_match.group(1) if season_match else None
        if year and year in filename:
            filename = filename[: filename.find(year) + 4].strip()
        elif season and f"s{season}" in filename.lower():
            pos = filename.lower().find(f"s{season}")
            filename = filename[: pos + len(f"s{season}") + 2].strip()
        quality_list = [
            "org", "hdcam", "hq", "hdrip", "camrip", "hdtc", "predvd",
            "dvdscr", "dvdrip", "hdts", "1080p", "720p", "480p",
        ]
        quality = await get_qualities(caption.lower(), quality_list) or "ʜᴅʀɪᴘ"
        languages = [lang for lang in CAPTION_LANGUAGES if lang.lower() in caption.lower()]
        lang_str = ", ".join(languages) if languages else "ɴ/ᴀ"
        filename = re.sub(r"[\(\)\[\]\{\}:;'\-!]", "", filename).strip()
        short_code = encode_short_code(filename)
        text = (
            "🎬 <b>ɴᴇᴡ ғɪʟᴇ ᴀᴅᴅᴇᴅ</b> ✨\n\n"
            "<blockquote>📝 <b>ɴᴀᴍᴇ:</b> <code>{}</code>\n"
            "🎯 <b>ǫᴜᴀʟɪᴛʏ:</b> {}\n"
            "🗣️ <b>ᴀᴜᴅɪᴏ:</b> {}</blockquote>\n\n"
            "⚡ <i>ᴛᴀᴘ ʙᴇʟᴏᴡ ᴛᴏ ɢᴇᴛ ɪɴsᴛᴀɴᴛʟʏ!</i>"
        ).format(html.escape(filename), html.escape(str(quality)), html.escape(str(lang_str)))
        bot_username = getattr(temp, "U_NAME", "") or ""
        bot_url = f"https://t.me/{bot_username}?start=getfile-{short_code}"
        buttons = [[InlineKeyboardButton("🌟 ɢᴇᴛ ғɪʟᴇ ɴᴏᴡ ⚡", url=bot_url)]]
        markup = InlineKeyboardMarkup(buttons)
        await flood_safe(
            lambda: bot.send_message(
                chat_id=MOVIE_UPDATE_CHANNEL,
                text=text,
                reply_markup=markup,
                parse_mode=enums.ParseMode.HTML,
                disable_web_page_preview=True,
            )
        )
        logger.info("📢 ᴜᴘᴅᴀᴛᴇ ᴘᴏsᴛᴇᴅ │ %s", filename[:48])
    except Exception as e:
        logger.warning("⚠️ ᴍᴜʟᴛɪ-ᴘᴀʀᴛ ɴᴏᴛɪғʏ ᴇʀʀᴏʀ │ %s", e)

async def check_admin_access(user_id: int) -> bool:
    return bool(is_admin_sync(user_id))

async def pro_dup() -> str:
    try:
        async def _clean_one(media_cls: Any) -> int:
            col = get_motor_col(media_cls)
            pipeline = [
                {"$group": {"_id": "$file_name", "count": {"$sum": 1}, "docs": {"$push": "$_id"}}},
                {"$match": {"count": {"$gt": 1}}},
            ]
            duplicates = await _db_exec(
                lambda: col.aggregate(pipeline, allowDiskUse=True, maxTimeMS=DB_BULK_MAX_TIME_MS).to_list(length=None),
                timeout=DB_WRITE_TIMEOUT * 4,
                retries=1,
            )
            ids_to_remove: List[str] = []
            for dup in duplicates or []:
                ids_to_remove.extend(dup.get("docs", [])[1:])
            removed = 0
            for i in range(0, len(ids_to_remove), 5000):
                batch_ids = ids_to_remove[i : i + 5000]
                res = await _db_exec(
                    lambda b=batch_ids: col.delete_many({"_id": {"$in": b}}),
                    timeout=DB_WRITE_TIMEOUT * 2,
                    retries=1,
                )
                removed += int(getattr(res, "deleted_count", 0))
            return removed

        counts = await asyncio.gather(*(_clean_one(m) for m in ACTIVE_COLLECTIONS), return_exceptions=True)
        total_cleaned = sum(c for c in counts if isinstance(c, int))
        if total_cleaned:
            clear_all_caches()
        logger.info("🧹 ᴅᴜᴘʟɪᴄᴀᴛᴇ ᴄʟᴇᴀɴᴜᴘ ᴅᴏɴᴇ │ ʀᴇᴍᴏᴠᴇᴅ:%d", total_cleaned)
        return f"🧹 ᴄʟᴇᴀɴᴇᴅ <code>{total_cleaned}</code> ᴅᴜᴘs ✨"
    except Exception as e:
        logger.error("❌ ᴅᴜᴘʟɪᴄᴀᴛᴇ ᴄʟᴇᴀɴᴜᴘ ᴇʀʀᴏʀ │ %s", e)
        return f"❌ ᴇʀʀᴏʀ: {e}"

async def ensure_indexes() -> None:
    async def _create_for_col(coll: Any) -> None:
        col = get_motor_col(coll)
        index_coros = [
            col.create_index([("file_name", ASCENDING)]),
            col.create_index([("file_name", ASCENDING), ("file_size", ASCENDING)]),
            col.create_index([("file_type", ASCENDING), ("file_name", ASCENDING)]),
            col.create_index([("file_size", ASCENDING)]),
        ]
        if USE_CAPTION_FILTER:
            index_coros.append(col.create_index([("caption", ASCENDING)], sparse=True))
        results = await asyncio.gather(
            *(asyncio.wait_for(coro, timeout=DB_WRITE_TIMEOUT * 2) for coro in index_coros),
            return_exceptions=True,
        )
        for res in results:
            if isinstance(res, Exception):
                logger.debug("⚠️ ɪɴᴅᴇx ᴄʀᴇᴀᴛᴇ ɴᴏᴛᴇ │ %s", res)

    await asyncio.gather(*(_create_for_col(c) for c in ACTIVE_COLLECTIONS), return_exceptions=True)
    logger.info("✅ ᴍᴇᴅɪᴀ ᴅʙ ɪɴᴅᴇxᴇs ʀᴇᴀᴅʏ │ %d ᴅʙs ⚡", len(ACTIVE_COLLECTIONS))

_FACET_LANG_MAP = [
    ("Malayalam", re.compile(r"(?:^|[^a-z])(?:malayalam|mal)(?:[^a-z]|$)", re.I)),
    ("Tamil", re.compile(r"(?:^|[^a-z])(?:tamil|tam)(?:[^a-z]|$)", re.I)),
    ("Hindi", re.compile(r"(?:^|[^a-z])(?:hindi|hin)(?:[^a-z]|$)", re.I)),
    ("English", re.compile(r"(?:^|[^a-z])(?:english|eng)(?:[^a-z]|$)", re.I)),
    ("Telugu", re.compile(r"(?:^|[^a-z])(?:telugu|tel)(?:[^a-z]|$)", re.I)),
    ("Kannada", re.compile(r"(?:^|[^a-z])(?:kannada|kan)(?:[^a-z]|$)", re.I)),
    ("Bengali", re.compile(r"(?:^|[^a-z])(?:bengali|bangla|ben)(?:[^a-z]|$)", re.I)),
    ("Marathi", re.compile(r"(?:^|[^a-z])(?:marathi|mar)(?:[^a-z]|$)", re.I)),
    ("Punjabi", re.compile(r"(?:^|[^a-z])(?:punjabi|pun)(?:[^a-z]|$)", re.I)),
    ("Korean", re.compile(r"(?:^|[^a-z])(?:korean|kor)(?:[^a-z]|$)", re.I)),
    ("Japanese", re.compile(r"(?:^|[^a-z])(?:japanese|jpn)(?:[^a-z]|$)", re.I)),
    ("Chinese", re.compile(r"(?:^|[^a-z])(?:chinese|chi)(?:[^a-z]|$)", re.I)),
    ("Spanish", re.compile(r"(?:^|[^a-z])(?:spanish|spa)(?:[^a-z]|$)", re.I)),
    ("French", re.compile(r"(?:^|[^a-z])(?:french|fre)(?:[^a-z]|$)", re.I)),
    ("German", re.compile(r"(?:^|[^a-z])(?:german|ger)(?:[^a-z]|$)", re.I)),
    ("Russian", re.compile(r"(?:^|[^a-z])(?:russian|rus)(?:[^a-z]|$)", re.I)),
    ("Arabic", re.compile(r"(?:^|[^a-z])(?:arabic|ara)(?:[^a-z]|$)", re.I)),
    ("Thai", re.compile(r"(?:^|[^a-z])(?:thai|tha)(?:[^a-z]|$)", re.I)),
    ("Urdu", re.compile(r"(?:^|[^a-z])(?:urdu|urd)(?:[^a-z]|$)", re.I)),
    ("Gujarati", re.compile(r"(?:^|[^a-z])(?:gujarati|guj)(?:[^a-z]|$)", re.I)),
]

_FACET_AUDIO_MAP = [
    ("Dual Audio", re.compile(r"(?:dual[\s._-]*audio|dual)", re.I)),
    ("Multi Audio", re.compile(r"(?:multi[\s._-]*audio|multi)", re.I)),
    ("Dolby Atmos", re.compile(r"(?:dolby[\s._-]*atmos|atmos)", re.I)),
    ("DD+ 5.1", re.compile(r"(?:ddp[\s._-]*5[\s._-]*1|dd\+[\s._-]*5[\s._-]*1|dd\+|eac3)", re.I)),
    ("DD 5.1", re.compile(r"(?:dd[\s._-]*5[\s._-]*1|5\.1)", re.I)),
    ("AAC", re.compile(r"(?:^|[^a-z])aac(?:[^a-z]|$)", re.I)),
    ("DTS", re.compile(r"(?:^|[^a-z])dts(?:[^a-z]|$)", re.I)),
    ("Original", re.compile(r"(?:^|[^a-z])(?:original|org)(?:[^a-z]|$)", re.I)),
    ("Dubbed", re.compile(r"(?:^|[^a-z])(?:dubbed|dub)(?:[^a-z]|$)", re.I)),
    ("ESub", re.compile(r"(?:^|[^a-z])(?:esub|esubs|msub|msubs)(?:[^a-z]|$)", re.I)),
]

_FACET_QUALITY_MAP = [
    ("2160p 4K", re.compile(r"(?:2160p|4k|uhd)", re.I)),
    ("1440p", re.compile(r"1440p", re.I)),
    ("1080p", re.compile(r"1080p", re.I)),
    ("720p", re.compile(r"720p", re.I)),
    ("480p", re.compile(r"480p", re.I)),
    ("360p", re.compile(r"360p", re.I)),
    ("HDR", re.compile(r"(?:hdr10\+|hdr10|hdr|dolby[\s._-]*vision)", re.I)),
    ("WEB-DL", re.compile(r"web[\s._-]*dl", re.I)),
    ("WEBRip", re.compile(r"web[\s._-]*rip", re.I)),
    ("BluRay", re.compile(r"(?:blu[\s._-]*ray|bdrip|brrip|remux)", re.I)),
    ("HDRip", re.compile(r"hd[\s._-]*rip", re.I)),
    ("DVDRip", re.compile(r"dvd[\s._-]*rip", re.I)),
    ("HEVC", re.compile(r"(?:hevc|x265|h\.?265)", re.I)),
    ("HDCam", re.compile(r"(?:hd[\s._-]*cam|cam[\s._-]*rip|hdts)", re.I)),
]

_FACET_YEAR_RE = re.compile(r"(?:^|[^0-9])(19[5-9]\d|20[0-2]\d)(?:[^0-9]|$)")
_FACET_SEASON_RE = re.compile(r"(?:^|[^a-z0-9])(?:season[\s._-]*0*|s0*)(\d{1,2})(?:[^0-9]|$)", re.I)
_FACET_EPISODE_RE = re.compile(r"(?:(?:^|[^a-z0-9])(?:episode[\s._-]*|ep[\s._-]*|e)|s\d{1,2}[\s._-]*e)0*(\d{1,2})(?:[^0-9]|$)", re.I)

_FACET_REGEX_LOOKUP = {
    "lang": dict(_FACET_LANG_MAP),
    "audio": dict(_FACET_AUDIO_MAP),
    "quality": dict(_FACET_QUALITY_MAP),
}

def _file_haystack(file_obj: Any) -> str:
    fn = getattr(file_obj, "file_name", "") or ""
    cap = getattr(file_obj, "caption", "") or ""
    return f"{fn} {cap}" if cap else fn

def extract_file_facets(files: List[Any]) -> Dict[str, List[str]]:
    langs: List[str] = []
    audios: List[str] = []
    qualities: List[str] = []
    years_set: Set[str] = set()
    seasons_set: Set[int] = set()
    episodes_set: Set[int] = set()

    lang_seen: Set[str] = set()
    audio_seen: Set[str] = set()
    qual_seen: Set[str] = set()

    for f in files:
        hay = _file_haystack(f)
        if not hay:
            continue
        if len(lang_seen) < len(_FACET_LANG_MAP):
            for label, rx in _FACET_LANG_MAP:
                if label not in lang_seen and rx.search(hay):
                    lang_seen.add(label)
                    langs.append(label)
        if len(audio_seen) < len(_FACET_AUDIO_MAP):
            for label, rx in _FACET_AUDIO_MAP:
                if label not in audio_seen and rx.search(hay):
                    audio_seen.add(label)
                    audios.append(label)
        if len(qual_seen) < len(_FACET_QUALITY_MAP):
            for label, rx in _FACET_QUALITY_MAP:
                if label not in qual_seen and rx.search(hay):
                    qual_seen.add(label)
                    qualities.append(label)
        for ym in _FACET_YEAR_RE.findall(hay):
            years_set.add(ym)
        for sm in _FACET_SEASON_RE.findall(hay):
            s_num = int(sm)
            if 1 <= s_num <= 25:
                seasons_set.add(s_num)
        for em in _FACET_EPISODE_RE.findall(hay):
            e_num = int(em)
            if 1 <= e_num <= 99:
                episodes_set.add(e_num)

    return {
        "lang": langs,
        "audio": audios,
        "quality": qualities,
        "year": sorted(years_set, reverse=True)[:24],
        "season": [f"S{s:02d}" for s in sorted(seasons_set)[:24]],
        "episode": [f"E{e:02d}" for e in sorted(episodes_set)[:36]],
    }

def _match_single_facet(hay: str, kind: str, value: str) -> bool:
    if not value:
        return True
    if kind in _FACET_REGEX_LOOKUP:
        rx = _FACET_REGEX_LOOKUP[kind].get(value)
        return bool(rx.search(hay)) if rx else (value.lower() in hay.lower())
    if kind == "year":
        return value in _FACET_YEAR_RE.findall(hay)
    if kind == "season":
        digits = value.lstrip("Ss")
        if not digits.isdigit():
            return False
        num = int(digits)
        return any(int(m) == num for m in _FACET_SEASON_RE.findall(hay))
    if kind == "episode":
        digits = value.lstrip("Ee")
        if not digits.isdigit():
            return False
        num = int(digits)
        return any(int(m) == num for m in _FACET_EPISODE_RE.findall(hay))
    return value.lower() in hay.lower()

def filter_files_by_facets(files: List[Any], active_filters: Optional[Dict[str, str]] = None) -> List[Any]:
    if not active_filters:
        return files
    checks = [(k, v) for k, v in active_filters.items() if v]
    if not checks:
        return files
    out: List[Any] = []
    for f in files:
        hay = _file_haystack(f)
        if all(_match_single_facet(hay, k, v) for k, v in checks):
            out.append(f)
    return out

def get_cached_query_items(
    query: str,
    file_type: Optional[str] = None,
    user_id: Optional[int] = None,
) -> List[Any]:
    use_caption = bool(USE_CAPTION_FILTER)
    cache_key = _make_cache_key(query, file_type, use_caption)
    return _cache_get(cache_key, user_id=user_id) or []


def get_inflight_bg_task(
    query: str,
    file_type: Optional[str] = None,
) -> Optional[asyncio.Task]:
    use_caption = bool(USE_CAPTION_FILTER)
    cache_key = _make_cache_key(query, file_type, use_caption)
    task = _inflight_bg_fetches.get(cache_key)
    if task is not None and not task.done():
        return task
    return None

async def get_all_cached_or_fetch(
    query: str,
    file_type: Optional[str] = None,
    user_id: Optional[int] = None,
) -> List[Any]:
    use_caption = bool(USE_CAPTION_FILTER)
    cache_key = _make_cache_key(query, file_type, use_caption)
    inflight = _inflight_bg_fetches.get(cache_key)
    if inflight is not None and not inflight.done():
        try:
            return await asyncio.wait_for(asyncio.shield(inflight), timeout=DB_READ_TIMEOUT)
        except Exception:
            pass
    cached = _cache_get(cache_key, user_id=user_id)
    if cached is not None and cache_key not in _partial_cache_keys:
        return cached
    if cached is None:
        await get_search_results(
            query=query,
            file_type=file_type,
            max_results=MAX_RESULTS_PER_PAGE,
            offset=0,
            filter=True,
            user_id=user_id,
        )
    inflight = _inflight_bg_fetches.get(cache_key)
    if inflight is not None and not inflight.done():
        try:
            return await asyncio.wait_for(asyncio.shield(inflight), timeout=DB_READ_TIMEOUT)
        except Exception:
            pass
    if cache_key in _partial_cache_keys:
        regex = build_search_regex(query)
        if use_caption:
            filter_query: Dict[str, Any] = {"$or": [{"file_name": regex}, {"caption": regex}]}
        else:
            filter_query = {"file_name": regex}
        if file_type:
            filter_query["file_type"] = file_type
        return await _populate_full_cache_bg(cache_key, filter_query, user_id=user_id)
    return _cache_get(cache_key, user_id=user_id) or []
