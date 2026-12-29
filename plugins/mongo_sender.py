import asyncio
import csv
import datetime as _dt
import hashlib
import html
import io
import json
import logging
import os
import re
import secrets
import time as _time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse
import motor.motor_asyncio
from pymongo import ASCENDING, DESCENDING, UpdateOne
from pymongo.errors import BulkWriteError
from pyrogram import Client, enums, filters
from pyrogram.errors import (
    FileIdInvalid,
    FloodWait,
    MediaEmpty,
    MessageNotModified,
    QueryIdInvalid,
)
from pyrogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

try:
    from bson import ObjectId
except ImportError:
    ObjectId = None

try:
    import info as _info
except Exception:
    _info = None

time = _time
datetime = _dt

DATABASE_URI = (
    getattr(_info, "DATABASE_URI", None)
    or getattr(_info, "MONGO_URI", None)
    or os.environ.get("DATABASE_URI")
    or os.environ.get("MONGO_URI")
    or os.environ.get("MONGODB_URI")
    or ""
)

DEFAULT_DB_NAME = (
    getattr(_info, "DATABASE_NAME", None)
    or getattr(_info, "DB_NAME", None)
    or os.environ.get("DATABASE_NAME")
    or os.environ.get("DB_NAME")
    or "Telegram"
)

_raw_owner = getattr(_info, "OWNER_ID", None) or os.environ.get("OWNER_ID") or 0
try:
    OWNER_ID = int(_raw_owner)
except (ValueError, TypeError):
    OWNER_ID = 0

_raw_log = getattr(_info, "LOG_CHANNEL", None) or os.environ.get("LOG_CHANNEL") or 0
try:
    LOG_CHANNEL = int(_raw_log)
except (ValueError, TypeError):
    LOG_CHANNEL = 0

_raw_admins = getattr(_info, "ADMINS", None)
if _raw_admins is None:
    _raw_admins = os.environ.get("ADMINS", "").split()
elif isinstance(_raw_admins, (int, str)):
    _raw_admins = str(_raw_admins).split()

ADMINS: List[int] = []
for _a in _raw_admins:
    try:
        _uid = int(str(_a).strip())
        if _uid not in ADMINS:
            ADMINS.append(_uid)
    except (ValueError, TypeError):
        continue
if OWNER_ID and OWNER_ID not in ADMINS:
    ADMINS.append(OWNER_ID)

_raw_prefixes = getattr(_info, "COMMAND_PREFIXES", None)
if isinstance(_raw_prefixes, (list, tuple)) and _raw_prefixes:
    COMMAND_PREFIXES = list(_raw_prefixes)
else:
    COMMAND_PREFIXES = ["/", "!", "."]

BATCH_SIZE = 5000
PAGE_SIZE = 10
MAX_CONCURRENCY = 20
CACHE_TTL = 300
CALLBACK_PREFIX = "CDB"
SEP = "::"
SYS_DBS = {"admin", "local", "config"}

logger = logging.getLogger("MongoSenderPro")

SMALL_CAPS_MAP = str.maketrans(
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ",
    "ᴀʙᴄᴅᴇғɢʜɪᴊᴋʟᴍɴᴏᴘǫʀsᴛᴜᴠᴡxʏᴢᴀʙᴄᴅᴇғɢʜɪᴊᴋʟᴍɴᴏᴘǫʀsᴛᴜᴠᴡxʏᴢ",
)

def to_small_caps(text: str) -> str:
    return str(text).translate(SMALL_CAPS_MAP)

ADMIN_ONLY_MSG = "🚫 ᴀᴅᴍɪɴs ᴏɴʟʏ — ɪᴛ's ɴᴏᴛ ғᴏʀ ʏᴏᴜ"

class FastCache:
    def __init__(self, ttl: int = CACHE_TTL):
        self.ttl = ttl
        self._store: Dict[str, Tuple[float, Any]] = {}
        self.hits = 0
        self.misses = 0

    def get(self, key: str) -> Optional[Any]:
        now = _time.monotonic()
        if key in self._store:
            exp, value = self._store[key]
            if now < exp:
                self.hits += 1
                return value
            del self._store[key]
        self.misses += 1
        return None

    def set(self, key: str, value: Any, custom_ttl: Optional[int] = None):
        exp = _time.monotonic() + (custom_ttl or self.ttl)
        self._store[key] = (exp, value)

    def invalidate(self, key_prefix: str = ""):
        if not key_prefix:
            self._store.clear()
        else:
            for k in [k for k in self._store if k.startswith(key_prefix)]:
                del self._store[k]

    def stats(self) -> dict:
        total = self.hits + self.misses
        ratio = (self.hits / total * 100) if total > 0 else 0.0
        return {
            "hits": self.hits,
            "misses": self.misses,
            "ratio": f"{ratio:.2f}%",
            "cached_items": len(self._store),
        }

SYSTEM_CACHE = FastCache()

_CLIENT_POOL: Dict[str, motor.motor_asyncio.AsyncIOMotorClient] = {}
_SES: Dict[str, Tuple[str, str, str, bool]] = {}
_CSES: Dict[str, str] = {}

pending_transfer: Dict[int, Tuple[str, str]] = {}
pending_rename: Dict[int, Tuple[str, str]] = {}
pending_import: Dict[int, Tuple[str, str]] = {}
pending_create_index: Dict[int, Tuple[str, str]] = {}
pending_search: Dict[int, Tuple[str, str]] = {}
pending_bulk_delete: Dict[int, Tuple[str, str]] = {}

def get_mongo_client(uri: str) -> motor.motor_asyncio.AsyncIOMotorClient:
    if uri not in _CLIENT_POOL:
        _CLIENT_POOL[uri] = motor.motor_asyncio.AsyncIOMotorClient(
            uri,
            serverSelectionTimeoutMS=8000,
            connectTimeoutMS=8000,
            maxPoolSize=100,
            minPoolSize=5,
            retryReads=True,
            retryWrites=True,
        )
    return _CLIENT_POOL[uri]

def _h6(uri: str) -> str:
    return hashlib.md5(uri.encode()).hexdigest()[:6]

def _ch4(db_name: str, coll_name: str) -> str:
    return hashlib.md5(f"{db_name}{SEP}{coll_name}".encode()).hexdigest()[:4]

def _ses_put(uri: str, db_name: str, display: str, is_raw: bool = False) -> str:
    key = _h6(uri)
    _SES[key] = (uri, db_name, display, is_raw)
    return key

def _ses_get(key: str) -> Tuple[str, str, str, bool]:
    if key not in _SES:
        raise ValueError("❌ " + to_small_caps("Session expired – please run /mongo again."))
    return _SES[key]

def _cses_put(db_name: str, coll_name: str) -> str:
    key = _ch4(db_name, coll_name)
    _CSES[key] = f"{db_name}{SEP}{coll_name}"
    return key

def _cses_get(key: str) -> Tuple[str, str]:
    if key not in _CSES:
        raise ValueError("❌ " + to_small_caps("Collection session expired."))
    return _CSES[key].split(SEP, 1)

DB_REGISTRY: Dict[str, Tuple[str, str, str]] = {}
if DATABASE_URI:
    DB_REGISTRY["DEFAULT"] = (DATABASE_URI, DEFAULT_DB_NAME, "🗄️ " + to_small_caps("Default DB"))

ALIAS_MAP: Dict[str, str] = {
    "DEFAULT": "DEFAULT",
    "DB": "DEFAULT",
    "PRIMARY": "DEFAULT",
    "MAIN": "DEFAULT",
}

for _k, (_u, _dn, _dp) in DB_REGISTRY.items():
    if _u:
        _ses_put(_u, _dn, _dp, is_raw=False)

def _host_label(uri: str) -> str:
    try:
        if "@" in uri:
            return uri.split("@")[-1].split("/")[0][:30]
        return uri.split("//")[-1].split("/")[0][:30]
    except Exception:
        return "mongodb"

async def _register_uri(uri: str) -> str:
    parsed_path = urlparse(uri).path.lstrip("/").split("?")[0].strip()
    db_name = parsed_path if parsed_path else DEFAULT_DB_NAME
    disp = f"🔗 {html.escape(_host_label(uri))}"
    return _ses_put(uri, db_name, disp, is_raw=True)

async def _resolve_label_to_hash(label: str) -> str:
    s = label.strip()
    if s.startswith("mongodb://") or s.startswith("mongodb+srv://"):
        return await _register_uri(s)
    key = ALIAS_MAP.get(s.upper())
    if key and key in DB_REGISTRY:
        uri, db_n, disp = DB_REGISTRY[key]
        if not uri:
            raise ValueError(f"❌ {to_small_caps('URI for')} {html.escape(label)} {to_small_caps('is not configured.')}")
        return _ses_put(uri, db_n, disp, is_raw=False)
    raise ValueError(f"❌ {to_small_caps('Provide a valid MongoDB URI or configure DATABASE_URI')}: {html.escape(label)}")

def is_admin(user_id: Optional[int]) -> bool:
    if not user_id:
        return False
    try:
        uid = int(user_id)
        return uid in ADMINS or (OWNER_ID and uid == OWNER_ID)
    except Exception:
        return False

def is_admin_section(target_label_or_hash: str) -> bool:
    try:
        if target_label_or_hash.upper() in ALIAS_MAP:
            return True
        if target_label_or_hash in _SES:
            uri, _, _, _ = _SES[target_label_or_hash]
            if DATABASE_URI and DATABASE_URI == uri:
                return True
    except Exception:
        pass
    return False

def format_bytes(bytes_num: float) -> str:
    if bytes_num is None or bytes_num < 0:
        return to_small_caps("Unknown")
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if bytes_num < 1024:
            return f"{bytes_num:.2f} {unit}"
        bytes_num /= 1024
    return f"{bytes_num:.2f} PB"

async def safe_edit_message(msg: Message, text: str, reply_markup: Optional[InlineKeyboardMarkup] = None):
    for _ in range(2):
        try:
            await msg.edit(text, parse_mode=enums.ParseMode.HTML, reply_markup=reply_markup)
            return
        except MessageNotModified:
            return
        except FloodWait as fw:
            from plugins.core_utils import pro_floodwait_sleep
            if not await pro_floodwait_sleep(max(1, int(getattr(fw, "value", 1) or 1)), "mongo_sender", attempt=0):
                raise
        except Exception as e:
            return

def create_live_pusher(msg: Message, lock: asyncio.Lock):
    lines: List[str] = []
    last_update = [0.0]

    async def push_line(line: str, force: bool = False):
        lines.append(line)
        now = _time.monotonic()
        if force or (now - last_update[0] >= 1.5):
            last_update[0] = now
            content = "".join(lines)
            if len(content) > 3900:
                content = content[:120] + "\n...\n" + content[-3700:]
            async with lock:
                await safe_edit_message(msg, content)

    return push_line, lines

async def list_working_databases(
    client: motor.motor_asyncio.AsyncIOMotorClient, default_db: str, is_raw: bool
) -> List[str]:
    if not is_raw:
        return [default_db]
    try:
        all_dbs = await client.list_database_names()
        valid_dbs = [d for d in all_dbs if d not in SYS_DBS]
        return valid_dbs if valid_dbs else [default_db]
    except Exception:
        return [default_db]

async def batch_flush_insert(collection, batch: list) -> Tuple[int, int]:
    if not batch:
        return 0, 0
    try:
        res = await collection.insert_many(batch, ordered=False)
        return len(res.inserted_ids), 0
    except BulkWriteError as bwe:
        inserted = bwe.details.get("nInserted", 0)
        dupes = sum(1 for e in bwe.details.get("writeErrors", []) if e.get("code") == 11000)
        return inserted, dupes
    except Exception as e:
        return 0, len(batch)

async def copy_collection_data(src_coll, dst_coll) -> Tuple[int, int, int]:
    total_docs = await src_coll.estimated_document_count()
    if total_docs == 0:
        total_docs = await src_coll.count_documents({})
        if total_docs == 0:
            return 0, 0, 0
    inserted = dupes = 0
    batch = []
    cursor = src_coll.find({}).batch_size(BATCH_SIZE)
    async for doc in cursor:
        batch.append(doc)
        if len(batch) >= BATCH_SIZE:
            ins, dup = await batch_flush_insert(dst_coll, batch)
            inserted += ins
            dupes += dup
            batch = []
    if batch:
        ins, dup = await batch_flush_insert(dst_coll, batch)
        inserted += ins
        dupes += dup
    return total_docs, inserted, dupes

async def clean_collection_data(coll) -> int:
    res = await coll.delete_many({})
    return res.deleted_count

async def export_collection_to_json(coll) -> bytes:
    docs = []
    async for doc in coll.find({}).batch_size(BATCH_SIZE):
        doc["_id"] = str(doc["_id"])
        docs.append(doc)
    return json.dumps(docs, ensure_ascii=False, indent=2, default=str).encode("utf-8")

async def export_collection_to_csv(coll) -> bytes:
    docs = []
    keys = set()
    async for doc in coll.find({}).limit(50000).batch_size(BATCH_SIZE):
        doc["_id"] = str(doc["_id"])
        keys.update(doc.keys())
        docs.append(doc)
    if not docs or not keys:
        return b"empty\n"
    output = io.StringIO()
    fieldnames = sorted(keys)
    writer = csv.DictWriter(output, fieldnames=fieldnames)
    writer.writeheader()
    for d in docs:
        row = {k: json.dumps(v, default=str) if isinstance(v, (dict, list)) else str(v) for k, v in d.items()}
        writer.writerow(row)
    return output.getvalue().encode("utf-8")

async def get_target_collections(uri: str, db_name: str, is_raw: bool, ch: str) -> List[Tuple[str, str]]:
    if ch != "ALL":
        if ch in _CSES:
            return [_cses_get(ch)]
        return [(db_name, ch)]
    client = get_mongo_client(uri)
    dbs = await list_working_databases(client, db_name, is_raw)
    targets = []
    for dbn in dbs:
        try:
            colls = await client[dbn].list_collection_names()
            for c in colls:
                targets.append((dbn, c))
        except Exception:
            continue
    return targets

async def fetch_database_stats(uri: str, db_name: str, is_raw: bool) -> dict:
    cache_key = f"stats::{_h6(uri)}"
    cached = SYSTEM_CACHE.get(cache_key)
    if cached:
        return cached

    client = get_mongo_client(uri)
    used_bytes = 0
    free_bytes = None
    try:
        stats = await client[db_name].command("dbStats")
        used_bytes = stats.get("dataSize", 0) + stats.get("indexSize", 0)
        free_bytes = stats.get("fsFreeSize")
    except Exception:
        pass

    dbs = await list_working_databases(client, db_name, is_raw)
    counts = {}
    for dbn in dbs:
        try:
            colls = await client[dbn].list_collection_names()
            for c in colls:
                cnt = await client[dbn][c].estimated_document_count()
                counts[f"{dbn}{SEP}{c}"] = cnt
        except Exception:
            continue

    res = {"used": used_bytes, "free": free_bytes, "counts": counts}
    SYSTEM_CACHE.set(cache_key, res)
    return res

async def measure_ping(uri: str) -> float:
    client = get_mongo_client(uri)
    t0 = _time.monotonic()
    await client.admin.command("ping")
    return round((_time.monotonic() - t0) * 1000, 2)

def build_back_button(h: str, page: int = 0) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton("◀️ " + to_small_caps("Back to Dashboard"), callback_data=f"{CALLBACK_PREFIX}:OV:{h}:{page}")
    ]])

def build_yes_no_keyboard(yes_cb: str, no_cb: str, yes_label: str = "✅ " + to_small_caps("Yes")) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[
        InlineKeyboardButton(yes_label, callback_data=yes_cb),
        InlineKeyboardButton("❌ " + to_small_caps("Cancel"), callback_data=no_cb),
    ]])

def build_overview_keyboard(h: str, items: List[Tuple[str, str, int]], page: int) -> InlineKeyboardMarkup:
    start = page * PAGE_SIZE
    page_items = items[start:start + PAGE_SIZE]
    rows = []

    for dbn, coll, cnt in page_items:
        ch = _cses_put(dbn, coll)
        lbl = coll[:12] + "…" if len(coll) > 12 else coll
        rows.append([
            InlineKeyboardButton(f"📂 {lbl}", callback_data=f"{CALLBACK_PREFIX}:IN:{h}:{ch}"),
            InlineKeyboardButton("📥 " + to_small_caps("JSON"), callback_data=f"{CALLBACK_PREFIX}:DL:{h}:{ch}"),
            InlineKeyboardButton("📊 " + to_small_caps("CSV"), callback_data=f"{CALLBACK_PREFIX}:CSV:{h}:{ch}"),
            InlineKeyboardButton("🗑️ " + to_small_caps("Del"), callback_data=f"{CALLBACK_PREFIX}:DE:{h}:{ch}"),
            InlineKeyboardButton("🔄 " + to_small_caps("Xfer"), callback_data=f"{CALLBACK_PREFIX}:XF:{h}:{ch}"),
        ])

    rows.append([
        InlineKeyboardButton("📥 " + to_small_caps("Backup All (JSON)"), callback_data=f"{CALLBACK_PREFIX}:DL:{h}:ALL"),
        InlineKeyboardButton("🔄 " + to_small_caps("Transfer All"), callback_data=f"{CALLBACK_PREFIX}:XF:{h}:ALL"),
        InlineKeyboardButton("🗑️ " + to_small_caps("Delete All"), callback_data=f"{CALLBACK_PREFIX}:DE:{h}:ALL"),
    ])

    rows.append([
        InlineKeyboardButton("⚡ " + to_small_caps("Ping Cluster"), callback_data=f"{CALLBACK_PREFIX}:PG:{h}:0"),
        InlineKeyboardButton("ℹ️ " + to_small_caps("Server Info"), callback_data=f"{CALLBACK_PREFIX}:SI:{h}:0"),
        InlineKeyboardButton("🧹 " + to_small_caps("Find Empty"), callback_data=f"{CALLBACK_PREFIX}:FE:{h}:0"),
    ])

    rows.append([
        InlineKeyboardButton("💥 " + to_small_caps("Drop All DBs"), callback_data=f"{CALLBACK_PREFIX}:DD:{h}:ALL"),
        InlineKeyboardButton("🖊️ " + to_small_caps("Clear All Docs"), callback_data=f"{CALLBACK_PREFIX}:CW:{h}:ALL"),
    ])

    nav = []
    total_pages = max(1, (len(items) + PAGE_SIZE - 1) // PAGE_SIZE)
    if page > 0:
        nav.append(InlineKeyboardButton("◀️ " + to_small_caps("Prev"), callback_data=f"{CALLBACK_PREFIX}:OV:{h}:{page - 1}"))
    nav.append(InlineKeyboardButton(f"📄 {to_small_caps('Page')} {page + 1}/{total_pages}", callback_data=f"{CALLBACK_PREFIX}:OV:{h}:{page}"))
    if start + PAGE_SIZE < len(items):
        nav.append(InlineKeyboardButton(to_small_caps("Next") + " ▶️", callback_data=f"{CALLBACK_PREFIX}:OV:{h}:{page + 1}"))
    if nav:
        rows.append(nav)

    rows.append([
        InlineKeyboardButton("🔄 " + to_small_caps("Refresh"), callback_data=f"{CALLBACK_PREFIX}:RF:{h}:{page}"),
        InlineKeyboardButton("❌ " + to_small_caps("Close"), callback_data=f"{CALLBACK_PREFIX}:CL"),
    ])
    return InlineKeyboardMarkup(rows)

def build_collection_detail_keyboard(h: str, ch: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([
        [
            InlineKeyboardButton("🔍 " + to_small_caps("Sample Doc"), callback_data=f"{CALLBACK_PREFIX}:SD:{h}:{ch}"),
            InlineKeyboardButton("📊 " + to_small_caps("Coll Stats"), callback_data=f"{CALLBACK_PREFIX}:CS:{h}:{ch}"),
            InlineKeyboardButton("📑 " + to_small_caps("Indexes"), callback_data=f"{CALLBACK_PREFIX}:IX:{h}:{ch}"),
        ],
        [
            InlineKeyboardButton("📥 " + to_small_caps("Download JSON"), callback_data=f"{CALLBACK_PREFIX}:DL:{h}:{ch}"),
            InlineKeyboardButton("📊 " + to_small_caps("Download CSV"), callback_data=f"{CALLBACK_PREFIX}:CSV:{h}:{ch}"),
            InlineKeyboardButton("✏️ " + to_small_caps("Rename"), callback_data=f"{CALLBACK_PREFIX}:RN:{h}:{ch}"),
        ],
        [
            InlineKeyboardButton("🔎 " + to_small_caps("Search Data"), callback_data=f"{CALLBACK_PREFIX}:SR:{h}:{ch}"),
            InlineKeyboardButton("🧹 " + to_small_caps("Find Dupes"), callback_data=f"{CALLBACK_PREFIX}:FD:{h}:{ch}"),
            InlineKeyboardButton("➕ " + to_small_caps("Add Index"), callback_data=f"{CALLBACK_PREFIX}:CI:{h}:{ch}"),
        ],
        [
            InlineKeyboardButton("🗑️ " + to_small_caps("Clean Data"), callback_data=f"{CALLBACK_PREFIX}:DE:{h}:{ch}"),
            InlineKeyboardButton("◀️ " + to_small_caps("Back to Overview"), callback_data=f"{CALLBACK_PREFIX}:OV:{h}:0"),
        ],
    ])

async def render_overview_panel(h: str, page: int = 0) -> Tuple[str, InlineKeyboardMarkup]:
    uri, db_name, display, is_raw = _ses_get(h)
    stats_data = await fetch_database_stats(uri, db_name, is_raw)

    items = []
    for key, cnt in sorted(stats_data["counts"].items()):
        dbn, coll = key.split(SEP, 1)
        items.append((dbn, coll, cnt))
        _cses_put(dbn, coll)

    total_pages = max(1, (len(items) + PAGE_SIZE - 1) // PAGE_SIZE)
    page = max(0, min(page, total_pages - 1))
    start = page * PAGE_SIZE
    page_items = items[start:start + PAGE_SIZE]

    used_str = format_bytes(stats_data["used"])
    free_str = format_bytes(stats_data["free"]) if stats_data["free"] is not None else to_small_caps("Unknown")

    header = (
        f"🗂️ <b>{to_small_caps('MongoDB Pro Dashboard')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🔗 <b>{to_small_caps('Source')} :</b> {display}\n"
        f"💾 <b>{to_small_caps('Used Space')} :</b> {used_str}\n"
        f"🆓 <b>{to_small_caps('Free Space')} :</b> {free_str}\n"
        f"📚 <b>{to_small_caps('Collections')} :</b> {len(items)}\n"
        f"📄 <b>{to_small_caps('Page')} :</b> {page + 1}/{total_pages}\n\n"
        f"<b>{to_small_caps('Collections Summary')}:</b>\n"
    )

    if page_items:
        for dbn, coll, cnt in page_items:
            header += f"• <code>{html.escape(dbn)}</code> → <code>{html.escape(coll)}</code> <i>({cnt:,} {to_small_caps('docs')})</i>\n"
    else:
        header += f"• <i>{to_small_caps('No collections found')}</i>\n"

    return header, build_overview_keyboard(h, items, page)

@Client.on_message(filters.command("helpdb", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_help(client: Client, message: Message):
    text = (
        f"📖 <b>{to_small_caps('MongoDB Pro Engine - Full Command Suite')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🧭 <b>{to_small_caps('Core Management')}</b>\n"
        f"• <code>/mongo [uri]</code> | <code>/mongo -100id</code> | <code>resume</code> | <code>discard</code>\n"
        f"• <code>/helpdb</code> | <code>/mongostatus</code> | <code>/cachestats</code> | <code>/mongoid</code>\n"
        f"• <code>/scan [uri]</code> | <code>/dbstats [t]</code> | <code>/collstats [t] [c]</code>\n"
        f"• <code>/listdbs [t]</code> | <code>/listcolls [t]</code> | <code>/countdocs [t] [c]</code>\n\n"
        f"🔄 <b>{to_small_caps('Copy & Transfer Suite')}</b>\n"
        f"• <code>/copydb [from] [to]</code> | <code>/copyto [from] [to]</code>\n"
        f"• <code>/copysingle [from] [to] [c]</code> | <code>/movesingle [from] [to] [c]</code>\n"
        f"• <code>/transferdb [from] [to]</code> | <code>/transferdbpro [s] [d] [c]</code>\n"
        f"• <code>/clonestructure [from] [to]</code> | <code>/syncmedia [from] [to]</code>\n\n"
        f"📦 <b>{to_small_caps('Backup & Import / Export')}</b>\n"
        f"• <code>/backuppro [t]</code> | <code>/restorepro [t]</code>\n"
        f"• <code>/export [t] [c]</code> | <code>/download [t] [c]</code> | <code>/exportcsv [t] [c]</code>\n"
        f"• <code>/import [t] [c]</code> | <code>/readdbpro [t] [c]</code> | <code>/readddb [t] [c]</code>\n"
        f"• <code>/importcsv [t] [c]</code> | <code>/exportindexes [t] [c]</code> | <code>/restoreindexes [t] [c]</code>\n\n"
        f"🧹 <b>{to_small_caps('Data Cleaning & Maintenance')}</b>\n"
        f"• <code>/cleandb [t]</code> | <code>/cleandbpro [uri]</code> | <code>/delete [t] [c]</code>\n"
        f"• <code>/bulkdelete [t] [c] [f] [v]</code> | <code>/emptycolls [t]</code> | <code>/dropempty [t]</code>\n"
        f"• <code>/duplicates [t] [c] [f]</code> | <code>/removedupes [t] [c] [f]</code>\n"
        f"• <code>/compactdb [t]</code> | <code>/validatecoll [t] [c]</code>\n\n"
        f"🔍 <b>{to_small_caps('Inspection & Document Operations')}</b>\n"
        f"• <code>/findone [t] [c]</code> | <code>/findbyid [t] [c] [id]</code> | <code>/deletedoc [t] [c] [id]</code>\n"
        f"• <code>/searchdocs [t] [c] [q]</code> | <code>/schema [t] [c]</code> | <code>/docsize [t] [c]</code>\n"
        f"• <code>/largestcolls [t]</code> | <code>/diffcolls [t] [c1] [c2]</code>\n\n"
        f"🏷️ <b>{to_small_caps('Indexing & Field Control')}</b>\n"
        f"• <code>/indexes [t] [c]</code> | <code>/createindex [t] [c] [f]</code> | <code>/dropindex [t] [c] [n]</code>\n"
        f"• <code>/renamepro [t] [old] [new]</code> | <code>/editname [t] [old] [new]</code>\n"
        f"• <code>/renamefield [t] [c] [o] [n]</code> | <code>/removefield [t] [c] [f]</code>\n"
        f"• <code>/setfield [t] [c] [k] [v]</code> | <code>/replacetext [t] [c] [f] [o] [n]</code>\n\n"
        f"⚡ <b>{to_small_caps('Performance, Network & Admin')}</b>\n"
        f"• <code>/pingdb [t]</code> | <code>/pingall</code> | <code>/mediastats</code> | <code>/serverinfo [t]</code>\n"
        f"• <code>/connpool</code> | <code>/closepool</code> | <code>/clearcache</code> | <code>/healthcheck</code>\n"
        f"• <code>/sessioninfo</code> | <code>/resetsessions</code> | <code>/dropall [t]</code> | <code>/clearurl [t]</code>"
    )
    await message.reply(text, parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("mongostatus", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_status(client: Client, message: Message):
    c_stats = SYSTEM_CACHE.stats()
    text = (
        f"⚙️ <b>{to_small_caps('System Status & Performance')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"⚡ <b>{to_small_caps('Engine Status')} :</b> ᴏɴʟɪɴᴇ & ʀᴇᴀᴅʏ\n"
        f"🎯 <b>{to_small_caps('Cache Hits')} :</b> {c_stats['hits']}\n"
        f"❌ <b>{to_small_caps('Cache Misses')} :</b> {c_stats['misses']}\n"
        f"📈 <b>{to_small_caps('Cache Efficiency')} :</b> {c_stats['ratio']}\n"
        f"📦 <b>{to_small_caps('Active Connections')} :</b> {len(_CLIENT_POOL)}\n"
        f"🔑 <b>{to_small_caps('Cached DB Sessions')} :</b> {len(_SES)}\n"
        f"📑 <b>{to_small_caps('Cached Collection Sessions')} :</b> {len(_CSES)}"
    )
    await message.reply(text, parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("mongo", prefixes=COMMAND_PREFIXES) & filters.private & filters.incoming)
async def cmd_mongo(client: Client, message: Message):
    args = message.command[1:]
    if args:
        first = args[0].strip().lower()
        if first in ("resume", "discard") or first.startswith("-100") or first.startswith("--"):
            return await mongo_send_command(client, message)

    target = args[0].strip() if args else "DEFAULT"

    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Connecting to MongoDB cluster...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        text, kb = await render_overview_panel(h)
        await safe_edit_message(wait, text, kb)
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("copydb", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_copydb(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 2:
        await message.reply("❓ Usage: <code>/copydb &lt;from&gt; &lt;to&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    src_lbl, dst_lbl = args[0].strip(), args[1].strip()
    uid = message.from_user.id if message.from_user else None

    if (is_admin_section(src_lbl) or is_admin_section(dst_lbl)) and not is_admin(uid):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Preparing Database Copy...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h_src = await _resolve_label_to_hash(src_lbl)
        h_dst = await _resolve_label_to_hash(dst_lbl)

        src_uri, src_db_n, _, src_is_raw = _ses_get(h_src)
        dst_uri, dst_db_n, _, _ = _ses_get(h_dst)

        src_client = get_mongo_client(src_uri)
        dst_client = get_mongo_client(dst_uri)

        lock = asyncio.Lock()
        push_line, _ = create_live_pusher(wait, lock)

        await push_line(f"📋 <b>{to_small_caps('CopyDB Progress')}</b>\n━━━━━━━━━━━━━━━━━━━━━━━\n", force=True)

        dbs = await list_working_databases(src_client, src_db_n, src_is_raw)
        total_inserted = 0
        total_dupes = 0

        for dbn in dbs:
            colls = await src_client[dbn].list_collection_names()
            target_dbn = dbn if src_is_raw and len(dbs) > 1 else dst_db_n
            await push_line(f"🗄️ <b>{html.escape(dbn)}</b> ({len(colls)} {to_small_caps('collections')})\n")
            for c in colls:
                s_coll = src_client[dbn][c]
                d_coll = dst_client[target_dbn][c]
                _, ins, dup = await copy_collection_data(s_coll, d_coll)
                total_inserted += ins
                total_dupes += dup
                await push_line(f"  • <code>{html.escape(c)}</code>: {ins:,} {to_small_caps('inserted')}, {dup:,} {to_small_caps('dupes')}\n")

        SYSTEM_CACHE.invalidate()
        await push_line(
            f"\n✅ <b>{to_small_caps('CopyDB Completed Successfully!')}</b>\n"
            f"📥 {total_inserted:,} {to_small_caps('Docs Inserted')} | 🔁 {total_dupes:,} {to_small_caps('Dupes')}",
            force=True,
        )
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("copyto", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_copyto(client: Client, message: Message):
    await cmd_copydb(client, message)

@Client.on_message(filters.command("transferdb", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_transferdb(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 2:
        await message.reply("❓ Usage: <code>/transferdb &lt;from&gt; &lt;to&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    src_lbl, dst_lbl = args[0].strip(), args[1].strip()
    uid = message.from_user.id if message.from_user else None

    if (is_admin_section(src_lbl) or is_admin_section(dst_lbl)) and not is_admin(uid):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Preparing Database Transfer...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h_src = await _resolve_label_to_hash(src_lbl)
        h_dst = await _resolve_label_to_hash(dst_lbl)

        src_uri, src_db_n, _, src_is_raw = _ses_get(h_src)
        dst_uri, dst_db_n, _, _ = _ses_get(h_dst)

        if src_uri == dst_uri and src_db_n == dst_db_n:
            await safe_edit_message(wait, f"⚠️ <b>{to_small_caps('Source and destination are identical. Aborted.')}</b>")
            return

        src_client = get_mongo_client(src_uri)
        dst_client = get_mongo_client(dst_uri)

        lock = asyncio.Lock()
        push_line, _ = create_live_pusher(wait, lock)

        await push_line(f"🔄 <b>{to_small_caps('TransferDB Progress')}</b>\n━━━━━━━━━━━━━━━━━━━━━━━\n", force=True)

        dbs = await list_working_databases(src_client, src_db_n, src_is_raw)
        total_inserted = 0

        for dbn in dbs:
            colls = await src_client[dbn].list_collection_names()
            target_dbn = dbn if src_is_raw and len(dbs) > 1 else dst_db_n
            for c in colls:
                if src_uri == dst_uri and dbn == target_dbn:
                    continue
                s_coll = src_client[dbn][c]
                d_coll = dst_client[target_dbn][c]
                _, ins, _ = await copy_collection_data(s_coll, d_coll)
                await s_coll.drop()
                total_inserted += ins
                await push_line(f"  • <code>{html.escape(c)}</code>: {ins:,} {to_small_caps('transferred & dropped')}\n")

        SYSTEM_CACHE.invalidate()
        await push_line(
            f"\n✅ <b>{to_small_caps('Transfer Completed Successfully!')}</b>\n📦 {total_inserted:,} {to_small_caps('Docs Transferred')}",
            force=True,
        )
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("transferdbpro", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_transferdbpro(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 3:
        await message.reply("❓ Usage: <code>/transferdbpro &lt;src_uri&gt; &lt;dst_uri&gt; &lt;coll_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    if not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    src_uri, dst_uri, coll_name = args[0].strip(), args[1].strip(), args[2].strip()
    wait = await message.reply(f"⏳ <b>{to_small_caps('Transferring specific collection...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h_src = await _resolve_label_to_hash(src_uri)
        h_dst = await _resolve_label_to_hash(dst_uri)

        s_uri, s_db, _, _ = _ses_get(h_src)
        d_uri, d_db, _, _ = _ses_get(h_dst)

        if s_uri == d_uri and s_db == d_db:
            await safe_edit_message(wait, f"⚠️ <b>{to_small_caps('Source and destination are identical. Aborted.')}</b>")
            return

        sc = get_mongo_client(s_uri)
        dc = get_mongo_client(d_uri)

        _, ins, _ = await copy_collection_data(sc[s_db][coll_name], dc[d_db][coll_name])
        await sc[s_db][coll_name].drop()

        SYSTEM_CACHE.invalidate()
        await safe_edit_message(wait, f"✅ <b>{to_small_caps('Collection Transferred!')}</b>\n📂 <code>{html.escape(coll_name)}</code>\n📥 {ins:,} {to_small_caps('Inserted')}")
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("copysingle", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_copysingle(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 3:
        await message.reply("❓ Usage: <code>/copysingle &lt;from_target&gt; &lt;to_target&gt; &lt;coll_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    src_lbl, dst_lbl, coll_name = args[0].strip(), args[1].strip(), args[2].strip()
    uid = message.from_user.id if message.from_user else None
    if (is_admin_section(src_lbl) or is_admin_section(dst_lbl)) and not is_admin(uid):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Copying collection')} <code>{html.escape(coll_name)}</code>...</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h_src = await _resolve_label_to_hash(src_lbl)
        h_dst = await _resolve_label_to_hash(dst_lbl)

        s_uri, s_db, _, _ = _ses_get(h_src)
        d_uri, d_db, _, _ = _ses_get(h_dst)

        sc = get_mongo_client(s_uri)
        dc = get_mongo_client(d_uri)

        _, ins, dup = await copy_collection_data(sc[s_db][coll_name], dc[d_db][coll_name])
        SYSTEM_CACHE.invalidate()
        await safe_edit_message(
            wait,
            f"✅ <b>{to_small_caps('Collection Copied!')}</b>\n📂 <code>{html.escape(coll_name)}</code>\n"
            f"📥 {ins:,} {to_small_caps('Inserted')} | 🔁 {dup:,} {to_small_caps('Dupes')}",
        )
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("movesingle", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_movesingle(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 3:
        await message.reply("❓ Usage: <code>/movesingle &lt;from_target&gt; &lt;to_target&gt; &lt;coll_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    src_lbl, dst_lbl, coll_name = args[0].strip(), args[1].strip(), args[2].strip()
    uid = message.from_user.id if message.from_user else None
    if (is_admin_section(src_lbl) or is_admin_section(dst_lbl)) and not is_admin(uid):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Moving collection')} <code>{html.escape(coll_name)}</code>...</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h_src = await _resolve_label_to_hash(src_lbl)
        h_dst = await _resolve_label_to_hash(dst_lbl)

        s_uri, s_db, _, _ = _ses_get(h_src)
        d_uri, d_db, _, _ = _ses_get(h_dst)

        if s_uri == d_uri and s_db == d_db:
            await safe_edit_message(wait, f"⚠️ <b>{to_small_caps('Source and destination are identical. Aborted.')}</b>")
            return

        sc = get_mongo_client(s_uri)
        dc = get_mongo_client(d_uri)

        _, ins, _ = await copy_collection_data(sc[s_db][coll_name], dc[d_db][coll_name])
        await sc[s_db][coll_name].drop()
        SYSTEM_CACHE.invalidate()
        await safe_edit_message(
            wait,
            f"✅ <b>{to_small_caps('Collection Moved & Source Dropped!')}</b>\n📂 <code>{html.escape(coll_name)}</code>\n"
            f"📥 {ins:,} {to_small_caps('Transferred')}",
        )
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("cleandb", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_cleandb(client: Client, message: Message):
    args = message.command[1:]
    if not args:
        await message.reply("❓ Usage: <code>/cleandb &lt;target_uri&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target = args[0].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Cleaning collection data...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, is_raw = _ses_get(h)
        targets = await get_target_collections(uri, db_name, is_raw, "ALL")

        client_m = get_mongo_client(uri)
        deleted = 0
        for dbn, coll in targets:
            deleted += await clean_collection_data(client_m[dbn][coll])

        SYSTEM_CACHE.invalidate()
        await safe_edit_message(wait, f"✅ <b>{to_small_caps('Cleaned')} {deleted:,} {to_small_caps('documents')}</b>")
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("cleandbpro", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_cleandbpro(client: Client, message: Message):
    if not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return
    await cmd_cleandb(client, message)

@Client.on_message(filters.command("renamepro", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_renamepro(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 3:
        await message.reply("❓ Usage: <code>/renamepro &lt;uri/target&gt; &lt;old_name&gt; &lt;new_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, old_name, new_name = args[0].strip(), args[1].strip(), args[2].strip()

    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Renaming Collection...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)

        await client_m[db_name][old_name].rename(new_name, dropTarget=True)
        SYSTEM_CACHE.invalidate()
        await safe_edit_message(wait, f"✅ <b>{to_small_caps('Renamed')} <code>{html.escape(old_name)}</code> → <code>{html.escape(new_name)}</code></b>")
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("editname", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_editname(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 3:
        await message.reply("❓ Usage: <code>/editname &lt;target&gt; &lt;old_coll&gt; &lt;new_coll&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return
    await cmd_renamepro(client, message)

@Client.on_message(filters.command("backuppro", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_backuppro(client: Client, message: Message):
    args = message.command[1:]
    target = args[0].strip() if args else "DEFAULT"

    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Creating Full Backup...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, display, is_raw = _ses_get(h)
        client_m = get_mongo_client(uri)

        dbs = await list_working_databases(client_m, db_name, is_raw)
        backup_data = {}

        for dbn in dbs:
            backup_data[dbn] = {}
            for coll in await client_m[dbn].list_collection_names():
                docs = []
                async for doc in client_m[dbn][coll].find({}).batch_size(BATCH_SIZE):
                    doc["_id"] = str(doc["_id"])
                    docs.append(doc)
                backup_data[dbn][coll] = docs

        bio = io.BytesIO(json.dumps(backup_data, ensure_ascii=False, indent=2, default=str).encode("utf-8"))
        bio.name = f"backup_{db_name}_{int(_time.time())}.json"

        try:
            await client.send_document(
                message.chat.id,
                bio,
                caption=f"📦 <b>{to_small_caps('Backup Completed!')}</b>\n🔗 {display}",
                parse_mode=enums.ParseMode.HTML,
            )
        except FloodWait as fw:
            from plugins.core_utils import pro_floodwait_sleep
            if not await pro_floodwait_sleep(max(1, int(getattr(fw, "value", 1) or 1)), "mongo_sender", attempt=0):
                raise
            bio.seek(0)
            await client.send_document(
                message.chat.id,
                bio,
                caption=f"📦 <b>{to_small_caps('Backup Completed!')}</b>\n🔗 {display}",
                parse_mode=enums.ParseMode.HTML,
            )
        await wait.delete()
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("restorepro", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_restorepro(client: Client, message: Message):
    args = message.command[1:]
    target = args[0].strip() if args else "DEFAULT"

    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    if not message.reply_to_message or not message.reply_to_message.document:
        await message.reply(f"❌ {to_small_caps('Please reply to a valid backup JSON file.')}", parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Restoring Backup...')}</b>", parse_mode=enums.ParseMode.HTML)
    file_path = None
    try:
        h = await _resolve_label_to_hash(target)
        uri, _, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)

        file_path = await message.reply_to_message.download()
        def _rj1():
            with open(file_path, "r", encoding="utf-8") as _f:
                return json.load(_f)
        backup_data = await asyncio.to_thread(_rj1)

        total_docs = 0
        for dbn, collections in backup_data.items():
            for coll_name, docs in collections.items():
                if docs:
                    coll = client_m[dbn][coll_name]
                    await coll.delete_many({})
                    for i in range(0, len(docs), BATCH_SIZE):
                        ins, _ = await batch_flush_insert(coll, docs[i:i + BATCH_SIZE])
                        total_docs += ins

        SYSTEM_CACHE.invalidate()
        await safe_edit_message(wait, f"✅ <b>{to_small_caps('Restore Completed!')}</b>\n📄 {total_docs:,} {to_small_caps('Docs Restored')}")
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")
    finally:
        if file_path and os.path.exists(file_path):
            try:
                os.remove(file_path)
            except Exception:
                pass

@Client.on_message(filters.command("readdbpro", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_readdbpro(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 2:
        await message.reply("❓ Usage: <code>/readdbpro &lt;target&gt; &lt;collection_name&gt;</code>\nReply to a JSON file", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name = args[0].strip(), args[1].strip()

    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    if not message.reply_to_message or not message.reply_to_message.document:
        await message.reply(f"❌ {to_small_caps('Please reply to a JSON document file.')}", parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Importing JSON File...')}</b>", parse_mode=enums.ParseMode.HTML)
    file_path = None
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)

        file_path = await message.reply_to_message.download()
        def _rj2():
            with open(file_path, "r", encoding="utf-8") as _f:
                return json.load(_f)
        docs = await asyncio.to_thread(_rj2)

        if not isinstance(docs, list):
            docs = [docs]

        coll = client_m[db_name][coll_name]
        ins = dup = 0
        for i in range(0, len(docs), BATCH_SIZE):
            b_ins, b_dup = await batch_flush_insert(coll, docs[i:i + BATCH_SIZE])
            ins += b_ins
            dup += b_dup

        SYSTEM_CACHE.invalidate()
        await safe_edit_message(
            wait,
            f"✅ <b>{to_small_caps('Import Completed!')}</b>\n📂 <code>{html.escape(coll_name)}</code>\n"
            f"📥 {ins:,} {to_small_caps('Inserted')} | 🔁 {dup:,} {to_small_caps('Dupes')}",
        )
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")
    finally:
        if file_path and os.path.exists(file_path):
            try:
                os.remove(file_path)
            except Exception:
                pass

@Client.on_message(filters.command("readddb", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_readddb(client: Client, message: Message):
    await cmd_readdbpro(client, message)

@Client.on_message(filters.command("export", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_export(client: Client, message: Message):
    args = message.command[1:]
    target = args[0].strip() if args else "DEFAULT"
    coll_name = args[1].strip() if len(args) > 1 else None

    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Exporting Data to JSON...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, is_raw = _ses_get(h)
        targets = [(db_name, coll_name)] if coll_name else await get_target_collections(uri, db_name, is_raw, "ALL")

        client_m = get_mongo_client(uri)
        for dbn, c in targets:
            data = await export_collection_to_json(client_m[dbn][c])
            bio = io.BytesIO(data)
            bio.name = f"{dbn}_{c}.json"
            try:
                await client.send_document(
                    message.chat.id,
                    bio,
                    caption=f"📥 <b>{to_small_caps('Export Success')}</b>\n📂 <code>{html.escape(dbn)}.{html.escape(c)}</code>",
                    parse_mode=enums.ParseMode.HTML,
                )
            except FloodWait as fw:
                from plugins.core_utils import pro_floodwait_sleep
                if not await pro_floodwait_sleep(max(1, int(getattr(fw, "value", 1) or 1)), "mongo_sender", attempt=0):
                    raise
                bio.seek(0)
                await client.send_document(
                    message.chat.id,
                    bio,
                    caption=f"📥 <b>{to_small_caps('Export Success')}</b>\n📂 <code>{html.escape(dbn)}.{html.escape(c)}</code>",
                    parse_mode=enums.ParseMode.HTML,
                )
        await wait.delete()
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("exportcsv", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_exportcsv(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 2:
        await message.reply("❓ Usage: <code>/exportcsv &lt;target&gt; &lt;collection_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name = args[0].strip(), args[1].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Exporting Collection to CSV...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)
        csv_bytes = await export_collection_to_csv(client_m[db_name][coll_name])

        bio = io.BytesIO(csv_bytes)
        bio.name = f"{db_name}_{coll_name}.csv"
        try:
            await client.send_document(
                message.chat.id,
                bio,
                caption=f"📊 <b>{to_small_caps('CSV Export Ready')}</b>\n📂 <code>{html.escape(db_name)}.{html.escape(coll_name)}</code>",
                parse_mode=enums.ParseMode.HTML,
            )
        except FloodWait as fw:
            from plugins.core_utils import pro_floodwait_sleep
            if not await pro_floodwait_sleep(max(1, int(getattr(fw, "value", 1) or 1)), "mongo_sender", attempt=0):
                raise
            bio.seek(0)
            await client.send_document(
                message.chat.id,
                bio,
                caption=f"📊 <b>{to_small_caps('CSV Export Ready')}</b>\n📂 <code>{html.escape(db_name)}.{html.escape(coll_name)}</code>",
                parse_mode=enums.ParseMode.HTML,
            )
        await wait.delete()
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("importcsv", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_importcsv(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 2:
        await message.reply("❓ Usage: <code>/importcsv &lt;target&gt; &lt;collection_name&gt;</code>\nReply to a CSV file", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name = args[0].strip(), args[1].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    if not message.reply_to_message or not message.reply_to_message.document:
        await message.reply(f"❌ {to_small_caps('Please reply to a CSV file.')}", parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Importing CSV Data...')}</b>", parse_mode=enums.ParseMode.HTML)
    file_path = None
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)

        file_path = await message.reply_to_message.download()
        docs = []
        def _rcsv():
            with open(file_path, "r", encoding="utf-8") as _f:
                return list(csv.DictReader(_f))
        for row in await asyncio.to_thread(_rcsv):
                parsed_row = {}
                for k, v in row.items():
                    try:
                        parsed_row[k] = json.loads(v)
                    except Exception:
                        parsed_row[k] = v
                docs.append(parsed_row)

        coll = client_m[db_name][coll_name]
        ins = 0
        for i in range(0, len(docs), BATCH_SIZE):
            b_ins, _ = await batch_flush_insert(coll, docs[i:i + BATCH_SIZE])
            ins += b_ins

        SYSTEM_CACHE.invalidate()
        await safe_edit_message(wait, f"✅ <b>{to_small_caps('CSV Import Completed!')}</b>\n📂 <code>{html.escape(coll_name)}</code>\n📥 {ins:,} {to_small_caps('Inserted')}")
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")
    finally:
        if file_path and os.path.exists(file_path):
            try:
                os.remove(file_path)
            except Exception:
                pass

@Client.on_message(filters.command("import", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_import(client: Client, message: Message):
    await cmd_readdbpro(client, message)

@Client.on_message(filters.command("download", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_download(client: Client, message: Message):
    await cmd_export(client, message)

@Client.on_message(filters.command("scan", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_scan(client: Client, message: Message):
    args = message.command[1:]
    target = args[0].strip() if args else "DEFAULT"

    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Scanning Database...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        text, kb = await render_overview_panel(h)
        await safe_edit_message(wait, text, kb)
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("delete", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_delete(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 2:
        await message.reply("❓ Usage: <code>/delete &lt;target&gt; &lt;collection_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return
    target, coll_name = args[0].strip(), args[1].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return
    wait = await message.reply(f"⏳ <b>{to_small_caps('Deleting collection documents...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)
        cnt = await clean_collection_data(client_m[db_name][coll_name])
        SYSTEM_CACHE.invalidate()
        await safe_edit_message(wait, f"✅ <b>{to_small_caps('Deleted')} {cnt:,} {to_small_caps('docs from')} <code>{html.escape(coll_name)}</code></b>")
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("dropall", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_dropall(client: Client, message: Message):
    if not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    args = message.command[1:]
    target = args[0].strip() if args else "DEFAULT"
    wait = await message.reply(f"⏳ <b>{to_small_caps('Dropping Databases...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, display, is_raw = _ses_get(h)
        client_m = get_mongo_client(uri)

        dbs = await list_working_databases(client_m, db_name, is_raw)
        for dbn in dbs:
            await client_m.drop_database(dbn)

        SYSTEM_CACHE.invalidate()
        await safe_edit_message(wait, f"💥 <b>{to_small_caps('Dropped all databases on')} {display}</b>")
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("clearurl", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_clearurl(client: Client, message: Message):
    await cmd_dropall(client, message)

@Client.on_message(filters.command("dbstats", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_dbstats(client: Client, message: Message):
    args = message.command[1:]
    target = args[0].strip() if args else "DEFAULT"
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return
    wait = await message.reply(f"⏳ <b>{to_small_caps('Fetching database storage statistics...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, display, _ = _ses_get(h)
        client_m = get_mongo_client(uri)
        stats = await client_m[db_name].command("dbStats")
        text = (
            f"📊 <b>{to_small_caps('Database Storage Stats')}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🔗 <b>{to_small_caps('Target')} :</b> {display}\n"
            f"🗄️ <b>{to_small_caps('Database')} :</b> <code>{html.escape(str(stats.get('db', db_name)))}</code>\n"
            f"📚 <b>{to_small_caps('Collections')} :</b> {stats.get('collections', 0)}\n"
            f"📄 <b>{to_small_caps('Documents')} :</b> {stats.get('objects', 0):,}\n"
            f"💾 <b>{to_small_caps('Data Size')} :</b> {format_bytes(stats.get('dataSize', 0))}\n"
            f"📦 <b>{to_small_caps('Storage Size')} :</b> {format_bytes(stats.get('storageSize', 0))}\n"
            f"📑 <b>{to_small_caps('Indexes Count')} :</b> {stats.get('indexes', 0)}\n"
            f"🔖 <b>{to_small_caps('Index Size')} :</b> {format_bytes(stats.get('indexSize', 0))}\n"
            f"🆓 <b>{to_small_caps('Free File System')} :</b> {format_bytes(stats.get('fsFreeSize'))}"
        )
        await safe_edit_message(wait, text)
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("collstats", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_collstats(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 2:
        await message.reply("❓ Usage: <code>/collstats &lt;target&gt; &lt;collection_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return
    target, coll_name = args[0].strip(), args[1].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Fetching collection stats...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)
        stats = await client_m[db_name].command("collStats", coll_name)
        text = (
            f"📊 <b>{to_small_caps('Collection Stats')}: <code>{html.escape(coll_name)}</code></b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📄 <b>{to_small_caps('Documents')} :</b> {stats.get('count', 0):,}\n"
            f"💾 <b>{to_small_caps('Data Size')} :</b> {format_bytes(stats.get('size', 0))}\n"
            f"📦 <b>{to_small_caps('Storage Size')} :</b> {format_bytes(stats.get('storageSize', 0))}\n"
            f"📐 <b>{to_small_caps('Avg Doc Size')} :</b> {format_bytes(stats.get('avgObjSize', 0))}\n"
            f"📑 <b>{to_small_caps('Indexes')} :</b> {stats.get('nindexes', 0)}\n"
            f"🔖 <b>{to_small_caps('Total Index Size')} :</b> {format_bytes(stats.get('totalIndexSize', 0))}\n"
            f"🔒 <b>{to_small_caps('Capped Collection')} :</b> {stats.get('capped', False)}"
        )
        await safe_edit_message(wait, text)
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("pingdb", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_pingdb(client: Client, message: Message):
    args = message.command[1:]
    target = args[0].strip() if args else "DEFAULT"
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return
    wait = await message.reply(f"⏳ <b>{to_small_caps('Pinging MongoDB cluster...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, _, display, _ = _ses_get(h)
        latency = await measure_ping(uri)
        await safe_edit_message(wait, f"⚡ <b>{to_small_caps('MongoDB Ping')} :</b> <code>{latency} ms</code>\n🔗 {display}")
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Ping failed')}: {html.escape(str(e))}")

@Client.on_message(filters.command("pingall", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_pingall(client: Client, message: Message):
    if not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Pinging all active clusters...')}</b>", parse_mode=enums.ParseMode.HTML)
    lines = [f"⚡ <b>{to_small_caps('Clusters Latency Overview')}</b>\n━━━━━━━━━━━━━━━━━━━━━━━\n"]

    if not _SES:
        lines.append(f"• <code>{to_small_caps('No active clusters configured')}</code>\n")
    else:
        for _, (uri, _, disp, _) in list(_SES.items()):
            try:
                lat = await measure_ping(uri)
                lines.append(f"• {disp}: <code>{lat} ms</code>\n")
            except Exception as e:
                lines.append(f"• {disp}: <code>{to_small_caps('Error')} ({html.escape(str(e))})</code>\n")

    await safe_edit_message(wait, "".join(lines))

@Client.on_message(filters.command("mediastats", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_mediastats(client: Client, message: Message):
    if not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Gathering active cluster stats...')}</b>", parse_mode=enums.ParseMode.HTML)
    lines = [f"📊 <b>{to_small_caps('Clusters Storage Overview')}</b>\n━━━━━━━━━━━━━━━━━━━━━━━\n"]

    if not _SES:
        lines.append(f"• <code>{to_small_caps('No active clusters configured')}</code>\n")
    else:
        for _, (uri, db_n, disp, _) in list(_SES.items()):
            try:
                client_m = get_mongo_client(uri)
                st = await client_m[db_n].command("dbStats")
                used = format_bytes(st.get("dataSize", 0) + st.get("indexSize", 0))
                docs = st.get("objects", 0)
                colls = st.get("collections", 0)
                lines.append(f"{disp}\n• {to_small_caps('Used')}: <code>{used}</code> | {to_small_caps('Docs')}: <code>{docs:,}</code> | {to_small_caps('Colls')}: <code>{colls}</code>\n\n")
            except Exception as e:
                lines.append(f"{disp} : <code>{to_small_caps('Error')}: {html.escape(str(e))}</code>\n\n")

    await safe_edit_message(wait, "".join(lines))

@Client.on_message(filters.command("findone", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_findone(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 2:
        await message.reply("❓ Usage: <code>/findone &lt;target&gt; &lt;collection_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name = args[0].strip(), args[1].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Fetching sample document...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)
        doc = await client_m[db_name][coll_name].find_one({}, sort=[("_id", DESCENDING)])

        if not doc:
            await safe_edit_message(wait, f"ℹ️ {to_small_caps('Collection is empty.')}")
            return

        doc["_id"] = str(doc["_id"])
        formatted = html.escape(json.dumps(doc, indent=2, ensure_ascii=False, default=str)[:3500])
        text = f"🔍 <b>{to_small_caps('Latest Document Sample')} (<code>{html.escape(coll_name)}</code>):</b>\n<pre><code class=\"language-json\">{formatted}</code></pre>"
        await safe_edit_message(wait, text)
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("countdocs", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_countdocs(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 2:
        await message.reply("❓ Usage: <code>/countdocs &lt;target&gt; &lt;collection_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name = args[0].strip(), args[1].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)
        count = await client_m[db_name][coll_name].count_documents({})
        est = await client_m[db_name][coll_name].estimated_document_count()
        await message.reply(
            f"📄 <b>{to_small_caps('Collection Counts')} (<code>{html.escape(coll_name)}</code>)</b>\n"
            f"• {to_small_caps('Exact Count')} : <code>{count:,}</code>\n"
            f"• {to_small_caps('Estimated Count')} : <code>{est:,}</code>",
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception as e:
        await message.reply(f"❌ {to_small_caps('Error')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("listcolls", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_listcolls(client: Client, message: Message):
    args = message.command[1:]
    target = args[0].strip() if args else "DEFAULT"
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Listing collections...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, display, is_raw = _ses_get(h)
        client_m = get_mongo_client(uri)
        dbs = await list_working_databases(client_m, db_name, is_raw)

        lines = [f"📚 <b>{to_small_caps('Collections in')} {display}:</b>\n━━━━━━━━━━━━━━━━━━━━━━━\n"]
        for dbn in dbs:
            colls = await client_m[dbn].list_collection_names()
            lines.append(f"🗄️ <b>{html.escape(dbn)}</b> ({len(colls)}):\n")
            for c in colls:
                cnt = await client_m[dbn][c].estimated_document_count()
                lines.append(f"  • <code>{html.escape(c)}</code>: <i>{cnt:,} docs</i>\n")

        await safe_edit_message(wait, "".join(lines)[:4000])
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("listdbs", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_listdbs(client: Client, message: Message):
    args = message.command[1:]
    target = args[0].strip() if args else "DEFAULT"
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    try:
        h = await _resolve_label_to_hash(target)
        uri, _, display, _ = _ses_get(h)
        client_m = get_mongo_client(uri)
        cursor = await client_m.list_databases()

        lines = [f"🗄️ <b>{to_small_caps('Databases on')} {display}</b>\n━━━━━━━━━━━━━━━━━━━━━━━\n"]
        if hasattr(cursor, "__aiter__"):
            async for db in cursor:
                lines.append(f"• <b>{html.escape(str(db['name']))}</b> : {format_bytes(db.get('sizeOnDisk', 0))}\n")
        else:
            for db in cursor:
                lines.append(f"• <b>{html.escape(str(db['name']))}</b> : {format_bytes(db.get('sizeOnDisk', 0))}\n")

        await message.reply("".join(lines)[:4000], parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await message.reply(f"❌ {to_small_caps('Error')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("indexes", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_indexes(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 2:
        await message.reply("❓ Usage: <code>/indexes &lt;target&gt; &lt;collection_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name = args[0].strip(), args[1].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)
        indexes = await client_m[db_name][coll_name].index_information()

        lines = [f"📑 <b>{to_small_caps('Indexes on')} <code>{html.escape(coll_name)}</code></b>\n━━━━━━━━━━━━━━━━━━━━━━━\n"]
        for name, info in indexes.items():
            keys = ", ".join([f"{k}:{v}" for k, v in info.get("key", [])])
            uniq = " (Unique)" if info.get("unique") else ""
            lines.append(f"• <b>{html.escape(name)}</b>{uniq}: <code>[{html.escape(keys)}]</code>\n")

        await message.reply("".join(lines)[:4000], parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await message.reply(f"❌ {to_small_caps('Error')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("createindex", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_createindex(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 3:
        await message.reply("❓ Usage: <code>/createindex &lt;target&gt; &lt;collection_name&gt; &lt;field_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name, field_name = args[0].strip(), args[1].strip(), args[2].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)
        idx_name = await client_m[db_name][coll_name].create_index([(field_name, ASCENDING)])
        await message.reply(
            f"✅ <b>{to_small_caps('Index created successfully!')}</b>\n🔖 <code>{html.escape(idx_name)}</code> on <code>{html.escape(field_name)}</code>",
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception as e:
        await message.reply(f"❌ {to_small_caps('Error')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("dropindex", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_dropindex(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 3:
        await message.reply("❓ Usage: <code>/dropindex &lt;target&gt; &lt;collection_name&gt; &lt;index_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name, index_name = args[0].strip(), args[1].strip(), args[2].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)
        await client_m[db_name][coll_name].drop_index(index_name)
        await message.reply(f"✅ <b>{to_small_caps('Index dropped')} :</b> <code>{html.escape(index_name)}</code>", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await message.reply(f"❌ {to_small_caps('Error')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("duplicates", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_duplicates(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 3:
        await message.reply("❓ Usage: <code>/duplicates &lt;target&gt; &lt;collection_name&gt; &lt;field_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name, field_name = args[0].strip(), args[1].strip(), args[2].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Scanning for duplicates on field')} <code>{html.escape(field_name)}</code>...</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)

        pipeline = [
            {"$group": {"_id": f"${field_name}", "count": {"$sum": 1}}},
            {"$match": {"count": {"$gt": 1}}},
            {"$sort": {"count": -1}},
            {"$limit": 25},
        ]
        dupes = await client_m[db_name][coll_name].aggregate(pipeline).to_list(25)

        if not dupes:
            await safe_edit_message(wait, f"✅ <b>{to_small_caps('No duplicate documents found for field')} <code>{html.escape(field_name)}</code></b>")
            return

        lines = [f"⚠️ <b>{to_small_caps('Found duplicates on')} <code>{html.escape(field_name)}</code>:</b>\n\n"]
        for d in dupes:
            lines.append(f"• <code>{html.escape(str(d['_id']))}</code> → <b>{d['count']} times</b>\n")

        await safe_edit_message(wait, "".join(lines)[:4000])
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("removedupes", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_removedupes(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 3:
        await message.reply("❓ Usage: <code>/removedupes &lt;target&gt; &lt;collection_name&gt; &lt;field_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name, field_name = args[0].strip(), args[1].strip(), args[2].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Deduplicating collection documents...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)
        coll = client_m[db_name][coll_name]

        pipeline = [
            {"$group": {"_id": f"${field_name}", "ids": {"$push": "$_id"}, "count": {"$sum": 1}}},
            {"$match": {"count": {"$gt": 1}}},
        ]
        cursor = coll.aggregate(pipeline)
        deleted_count = 0

        async for grp in cursor:
            ids_to_del = grp["ids"][1:]
            res = await coll.delete_many({"_id": {"$in": ids_to_del}})
            deleted_count += res.deleted_count

        SYSTEM_CACHE.invalidate()
        await safe_edit_message(wait, f"✅ <b>{to_small_caps('Deduplication Complete!')}</b>\n🗑️ {deleted_count:,} {to_small_caps('duplicate documents removed.')}")
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("schema", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_schema(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 2:
        await message.reply("❓ Usage: <code>/schema &lt;target&gt; &lt;collection_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name = args[0].strip(), args[1].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Analyzing collection schema...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)

        field_types: Dict[str, set] = {}
        async for doc in client_m[db_name][coll_name].find({}).limit(500):
            for k, v in doc.items():
                field_types.setdefault(k, set()).add(type(v).__name__)

        lines = [f"📊 <b>{to_small_caps('Inferred Schema for')} <code>{html.escape(coll_name)}</code> (500 docs sample):</b>\n\n"]
        for k, types in sorted(field_types.items()):
            lines.append(f"• <code>{html.escape(k)}</code>: <i>{html.escape(', '.join(sorted(types)))}</i>\n")

        await safe_edit_message(wait, "".join(lines)[:4000])
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("searchdocs", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_searchdocs(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 3:
        await message.reply("❓ Usage: <code>/searchdocs &lt;target&gt; &lt;collection_name&gt; &lt;keyword&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name, query_text = args[0].strip(), args[1].strip(), " ".join(args[2:]).strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Searching collection...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)

        cursor = client_m[db_name][coll_name].find({
            "$or": [
                {"file_name": {"$regex": query_text, "$options": "i"}},
                {"caption": {"$regex": query_text, "$options": "i"}},
                {"title": {"$regex": query_text, "$options": "i"}},
                {"name": {"$regex": query_text, "$options": "i"}},
            ]
        }).limit(10)

        results = await cursor.to_list(10)
        if not results:
            await safe_edit_message(wait, f"ℹ️ <b>{to_small_caps('No documents matched your query.')}</b>")
            return

        lines = [f"🔍 <b>{to_small_caps('Search Results')} ({len(results)} {to_small_caps('matches')}):</b>\n\n"]
        for d in results:
            d["_id"] = str(d["_id"])
            title = d.get("file_name") or d.get("caption") or d.get("title") or d.get("name") or d["_id"]
            lines.append(f"• <code>{html.escape(str(title)[:35])}</code> (<code>{html.escape(d['_id'])}</code>)\n")

        await safe_edit_message(wait, "".join(lines)[:4000])
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("findbyid", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_findbyid(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 3:
        await message.reply("❓ Usage: <code>/findbyid &lt;target&gt; &lt;collection_name&gt; &lt;id&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name, doc_id = args[0].strip(), args[1].strip(), args[2].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)

        coll = client_m[db_name][coll_name]
        doc = await coll.find_one({"_id": doc_id})
        if not doc and doc_id.lstrip("-").isdigit():
            doc = await coll.find_one({"_id": int(doc_id)})
        if not doc and ObjectId is not None:
            try:
                doc = await coll.find_one({"_id": ObjectId(doc_id)})
            except Exception:
                pass

        if not doc:
            await message.reply(f"❌ {to_small_caps('Document not found with ID')}: <code>{html.escape(doc_id)}</code>", parse_mode=enums.ParseMode.HTML)
            return

        doc["_id"] = str(doc["_id"])
        formatted = html.escape(json.dumps(doc, indent=2, ensure_ascii=False, default=str)[:3500])
        await message.reply(f"<pre><code class=\"language-json\">{formatted}</code></pre>", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await message.reply(f"❌ {to_small_caps('Error')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("deletedoc", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_deletedoc(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 3:
        await message.reply("❓ Usage: <code>/deletedoc &lt;target&gt; &lt;collection_name&gt; &lt;id&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name, doc_id = args[0].strip(), args[1].strip(), args[2].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)
        coll = client_m[db_name][coll_name]

        res = await coll.delete_one({"_id": doc_id})
        if res.deleted_count == 0 and doc_id.lstrip("-").isdigit():
            res = await coll.delete_one({"_id": int(doc_id)})
        if res.deleted_count == 0 and ObjectId is not None:
            try:
                res = await coll.delete_one({"_id": ObjectId(doc_id)})
            except Exception:
                pass

        if res.deleted_count > 0:
            SYSTEM_CACHE.invalidate()
            await message.reply(f"✅ <b>{to_small_caps('Document deleted successfully!')}</b> (<code>{html.escape(doc_id)}</code>)", parse_mode=enums.ParseMode.HTML)
        else:
            await message.reply(f"⚠️ {to_small_caps('Document not found.')}", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await message.reply(f"❌ {to_small_caps('Error')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("emptycolls", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_emptycolls(client: Client, message: Message):
    args = message.command[1:]
    target = args[0].strip() if args else "DEFAULT"
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Searching for empty collections...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, display, is_raw = _ses_get(h)
        client_m = get_mongo_client(uri)
        dbs = await list_working_databases(client_m, db_name, is_raw)

        empty_list = []
        for dbn in dbs:
            for c in await client_m[dbn].list_collection_names():
                cnt = await client_m[dbn][c].estimated_document_count()
                if cnt == 0:
                    empty_list.append((dbn, c))

        if not empty_list:
            await safe_edit_message(wait, f"✅ <b>{to_small_caps('No empty collections found on')} {display}</b>")
            return

        lines = [f"🧹 <b>{to_small_caps('Empty Collections')} ({len(empty_list)}):</b>\n\n"]
        for dbn, c in empty_list:
            lines.append(f"• <code>{html.escape(dbn)}</code> → <code>{html.escape(c)}</code>\n")

        await safe_edit_message(wait, "".join(lines)[:4000])
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("dropempty", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_dropempty(client: Client, message: Message):
    args = message.command[1:]
    target = args[0].strip() if args else "DEFAULT"
    if not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Dropping empty collections...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, is_raw = _ses_get(h)
        client_m = get_mongo_client(uri)
        dbs = await list_working_databases(client_m, db_name, is_raw)

        dropped = 0
        for dbn in dbs:
            for c in await client_m[dbn].list_collection_names():
                cnt = await client_m[dbn][c].estimated_document_count()
                if cnt == 0:
                    await client_m[dbn][c].drop()
                    dropped += 1

        SYSTEM_CACHE.invalidate()
        await safe_edit_message(wait, f"✅ <b>{to_small_caps('Dropped')} {dropped} {to_small_caps('empty collections.')}</b>")
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("largestcolls", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_largestcolls(client: Client, message: Message):
    args = message.command[1:]
    target = args[0].strip() if args else "DEFAULT"
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Scanning for largest collections...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, display, is_raw = _ses_get(h)
        client_m = get_mongo_client(uri)
        dbs = await list_working_databases(client_m, db_name, is_raw)

        all_stats = []
        for dbn in dbs:
            for c in await client_m[dbn].list_collection_names():
                try:
                    st = await client_m[dbn].command("collStats", c)
                    all_stats.append((c, st.get("size", 0), st.get("count", 0)))
                except Exception:
                    pass

        all_stats.sort(key=lambda item: item[1], reverse=True)
        top10 = all_stats[:10]

        lines = [f"🏆 <b>{to_small_caps('Top 10 Largest Collections')} ({display}):</b>\n━━━━━━━━━━━━━━━━━━━━━━━\n"]
        for c, size, cnt in top10:
            lines.append(f"• <code>{html.escape(c)}</code>: <b>{format_bytes(size)}</b> <i>({cnt:,} docs)</i>\n")

        await safe_edit_message(wait, "".join(lines))
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("docsize", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_docsize(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 2:
        await message.reply("❓ Usage: <code>/docsize &lt;target&gt; &lt;collection_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name = args[0].strip(), args[1].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)
        st = await client_m[db_name].command("collStats", coll_name)
        avg_size = st.get("avgObjSize", 0)
        tot_size = st.get("size", 0)
        cnt = st.get("count", 0)

        await message.reply(
            f"📐 <b>{to_small_caps('Document Size Metrics')} (<code>{html.escape(coll_name)}</code>)</b>\n"
            f"• {to_small_caps('Average Doc Size')} : <code>{format_bytes(avg_size)}</code>\n"
            f"• {to_small_caps('Total Data Size')} : <code>{format_bytes(tot_size)}</code>\n"
            f"• {to_small_caps('Total Count')} : <code>{cnt:,} docs</code>",
            parse_mode=enums.ParseMode.HTML,
        )
    except Exception as e:
        await message.reply(f"❌ {to_small_caps('Error')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("renamefield", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_renamefield(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 4:
        await message.reply("❓ Usage: <code>/renamefield &lt;target&gt; &lt;coll&gt; &lt;old_field&gt; &lt;new_field&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name, old_f, new_f = args[0].strip(), args[1].strip(), args[2].strip(), args[3].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Renaming field')} <code>{html.escape(old_f)}</code> → <code>{html.escape(new_f)}</code>...</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)

        res = await client_m[db_name][coll_name].update_many({}, {"$rename": {old_f: new_f}})
        await safe_edit_message(wait, f"✅ <b>{to_small_caps('Field Renamed!')}</b>\n• {to_small_caps('Modified Docs')}: <code>{res.modified_count:,}</code>")
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("removefield", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_removefield(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 3:
        await message.reply("❓ Usage: <code>/removefield &lt;target&gt; &lt;coll&gt; &lt;field_to_remove&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name, field_name = args[0].strip(), args[1].strip(), args[2].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Removing field')} <code>{html.escape(field_name)}</code>...</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)

        res = await client_m[db_name][coll_name].update_many({}, {"$unset": {field_name: ""}})
        await safe_edit_message(wait, f"✅ <b>{to_small_caps('Field Removed!')}</b>\n• {to_small_caps('Modified Docs')}: <code>{res.modified_count:,}</code>")
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("setfield", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_setfield(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 4:
        await message.reply("❓ Usage: <code>/setfield &lt;target&gt; &lt;coll&gt; &lt;field&gt; &lt;value&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name, field_name, val = args[0].strip(), args[1].strip(), args[2].strip(), " ".join(args[3:]).strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Setting field value...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)

        try:
            parsed_val = json.loads(val)
        except Exception:
            parsed_val = val

        res = await client_m[db_name][coll_name].update_many({}, {"$set": {field_name: parsed_val}})
        await safe_edit_message(wait, f"✅ <b>{to_small_caps('Field Updated!')}</b>\n• {to_small_caps('Modified Docs')}: <code>{res.modified_count:,}</code>")
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("replacetext", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_replacetext(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 5:
        await message.reply("❓ Usage: <code>/replacetext &lt;target&gt; &lt;coll&gt; &lt;field&gt; &lt;old_text&gt; &lt;new_text&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name, field_name, old_t, new_t = args[0].strip(), args[1].strip(), args[2].strip(), args[3].strip(), args[4].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    wait = await message.reply(f"⏳ <b>{to_small_caps('Performing bulk string replacement...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)
        coll = client_m[db_name][coll_name]

        mod_count = 0
        ops = []
        async for doc in coll.find({field_name: {"$regex": re.escape(old_t)}}, {field_name: 1}).batch_size(BATCH_SIZE):
            old_val = doc.get(field_name, "")
            if isinstance(old_val, str) and old_t in old_val:
                new_val = old_val.replace(old_t, new_t)
                ops.append(UpdateOne({"_id": doc["_id"]}, {"$set": {field_name: new_val}}))
                if len(ops) >= 1000:
                    res = await coll.bulk_write(ops, ordered=False)
                    mod_count += res.modified_count
                    ops = []
        if ops:
            res = await coll.bulk_write(ops, ordered=False)
            mod_count += res.modified_count

        await safe_edit_message(wait, f"✅ <b>{to_small_caps('Text Replacement Completed!')}</b>\n• {to_small_caps('Updated Documents')}: <code>{mod_count:,}</code>")
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("compactdb", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_compactdb(client: Client, message: Message):
    args = message.command[1:]
    if not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    target = args[0].strip() if args else "DEFAULT"
    wait = await message.reply(f"⏳ <b>{to_small_caps('Running collection compaction & repair...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, display, _ = _ses_get(h)
        client_m = get_mongo_client(uri)

        colls = await client_m[db_name].list_collection_names()
        for c in colls:
            try:
                await client_m[db_name].command("compact", c)
            except Exception:
                pass

        SYSTEM_CACHE.invalidate()
        await safe_edit_message(wait, f"✅ <b>{to_small_caps('Compaction completed on')} {display}</b>")
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("serverinfo", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_serverinfo(client: Client, message: Message):
    args = message.command[1:]
    target = args[0].strip() if args else "DEFAULT"
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    try:
        h = await _resolve_label_to_hash(target)
        uri, _, display, _ = _ses_get(h)
        client_m = get_mongo_client(uri)
        info = await client_m.server_info()
        engines = ", ".join(info.get("storageEngines", ["WiredTiger"]))
        text = (
            f"ℹ️ <b>{to_small_caps('MongoDB Server Information')}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"🔗 <b>{to_small_caps('Endpoint')} :</b> {display}\n"
            f"⚙️ <b>{to_small_caps('Version')} :</b> <code>{html.escape(str(info.get('version', 'Unknown')))}</code>\n"
            f"🖥️ <b>{to_small_caps('OS Engine')} :</b> <code>{html.escape(str(info.get('os', {}).get('type', 'Linux')))} ({info.get('bits', 64)} Bit)</code>\n"
            f"📦 <b>{to_small_caps('Storage Engine')} :</b> <code>{html.escape(engines)}</code>\n"
            f"⏳ <b>{to_small_caps('Max BSON Size')} :</b> <code>{format_bytes(info.get('maxBsonObjectSize', 16777216))}</code>"
        )
        await message.reply(text, parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await message.reply(f"❌ {to_small_caps('Error')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("connpool", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_connpool(client: Client, message: Message):
    if not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    lines = [f"🏊 <b>{to_small_caps('Active MongoDB Client Connections Pool')}</b>\n━━━━━━━━━━━━━━━━━━━━━━━\n"]
    for uri in _CLIENT_POOL:
        lines.append(f"• <code>{html.escape(_host_label(uri))}</code> : <b>Connected</b> (Pool size: 5-100)\n")

    lines.append(f"\n📦 {to_small_caps('Total Active Client Instances')} : <b>{len(_CLIENT_POOL)}</b>")
    await message.reply("".join(lines), parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("closepool", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_closepool(client: Client, message: Message):
    if not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    count = len(_CLIENT_POOL)
    for cl in _CLIENT_POOL.values():
        try:
            cl.close()
        except Exception:
            pass
    _CLIENT_POOL.clear()
    SYSTEM_CACHE.invalidate()
    await message.reply(f"🧹 <b>{to_small_caps('Connection pool closed')} ({count} {to_small_caps('clients flushed')}).</b>", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("validatecoll", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_validatecoll(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 2:
        await message.reply("❓ Usage: <code>/validatecoll &lt;target&gt; &lt;collection_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name = args[0].strip(), args[1].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)
        res = await client_m[db_name].command("validate", coll_name)
        valid = res.get("valid", True)
        errors = res.get("errors", [])
        status_text = "✅ Valid & Healthy" if valid else f"❌ Invalid (Errors: {len(errors)})"
        await message.reply(f"🩺 <b>{to_small_caps('Validation Result for')} <code>{html.escape(coll_name)}</code>:</b>\n{status_text}", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await message.reply(f"❌ {to_small_caps('Error')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("syncmedia", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_syncmedia(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 2:
        await message.reply("❓ Usage: <code>/syncmedia &lt;source_uri&gt; &lt;target_uri&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    if not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    await cmd_copydb(client, message)

@Client.on_message(filters.command("clonestructure", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_clonestructure(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 2:
        await message.reply("❓ Usage: <code>/clonestructure &lt;from&gt; &lt;to&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    if not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    src_lbl, dst_lbl = args[0].strip(), args[1].strip()
    wait = await message.reply(f"⏳ <b>{to_small_caps('Cloning collections structure and indexes...')}</b>", parse_mode=enums.ParseMode.HTML)
    try:
        h_src = await _resolve_label_to_hash(src_lbl)
        h_dst = await _resolve_label_to_hash(dst_lbl)

        s_uri, s_db, _, _ = _ses_get(h_src)
        d_uri, d_db, _, _ = _ses_get(h_dst)

        sc = get_mongo_client(s_uri)
        dc = get_mongo_client(d_uri)

        colls = await sc[s_db].list_collection_names()
        cloned = 0
        for c in colls:
            indexes = await sc[s_db][c].index_information()
            try:
                await dc[d_db].create_collection(c)
            except Exception:
                pass
            for idx_name, idx_info in indexes.items():
                if idx_name != "_id_":
                    try:
                        keys = [(k, v) for k, v in idx_info["key"]]
                        await dc[d_db][c].create_index(keys, unique=idx_info.get("unique", False))
                    except Exception:
                        pass
            cloned += 1

        SYSTEM_CACHE.invalidate()
        await safe_edit_message(wait, f"✅ <b>{to_small_caps('Cloned structure and indexes for')} {cloned} {to_small_caps('collections!')}</b>")
    except Exception as e:
        await safe_edit_message(wait, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}")

@Client.on_message(filters.command("diffcolls", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_diffcolls(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 3:
        await message.reply("❓ Usage: <code>/diffcolls &lt;target&gt; &lt;coll1&gt; &lt;coll2&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, c1, c2 = args[0].strip(), args[1].strip(), args[2].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)

        cnt1 = await client_m[db_name][c1].count_documents({})
        cnt2 = await client_m[db_name][c2].count_documents({})

        st1 = await client_m[db_name].command("collStats", c1)
        st2 = await client_m[db_name].command("collStats", c2)

        text = (
            f"⚖️ <b>{to_small_caps('Collection Difference Comparison')}</b>\n"
            f"━━━━━━━━━━━━━━━━━━━━━━━\n"
            f"📂 <b>{html.escape(c1)}</b> : <code>{cnt1:,} docs</code> | <code>{format_bytes(st1.get('size', 0))}</code>\n"
            f"📂 <b>{html.escape(c2)}</b> : <code>{cnt2:,} docs</code> | <code>{format_bytes(st2.get('size', 0))}</code>\n"
            f"📊 <b>{to_small_caps('Doc Difference')}</b> : <code>{abs(cnt1 - cnt2):,} docs</code>"
        )
        await message.reply(text, parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await message.reply(f"❌ {to_small_caps('Error')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("exportindexes", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_exportindexes(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 2:
        await message.reply("❓ Usage: <code>/exportindexes &lt;target&gt; &lt;collection_name&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name = args[0].strip(), args[1].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)
        indexes = await client_m[db_name][coll_name].index_information()

        bio = io.BytesIO(json.dumps(indexes, indent=2, default=str).encode("utf-8"))
        bio.name = f"indexes_{coll_name}.json"
        try:
            await client.send_document(
                message.chat.id,
                bio,
                caption=f"📑 <b>{to_small_caps('Index Definitions for')} <code>{html.escape(coll_name)}</code></b>",
                parse_mode=enums.ParseMode.HTML,
            )
        except FloodWait as fw:
            from plugins.core_utils import pro_floodwait_sleep
            if not await pro_floodwait_sleep(max(1, int(getattr(fw, "value", 1) or 1)), "mongo_sender", attempt=0):
                raise
            bio.seek(0)
            await client.send_document(
                message.chat.id,
                bio,
                caption=f"📑 <b>{to_small_caps('Index Definitions for')} <code>{html.escape(coll_name)}</code></b>",
                parse_mode=enums.ParseMode.HTML,
            )
    except Exception as e:
        await message.reply(f"❌ {to_small_caps('Error')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("restoreindexes", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_restoreindexes(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 2:
        await message.reply("❓ Usage: <code>/restoreindexes &lt;target&gt; &lt;collection_name&gt;</code>\nReply to index JSON file", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name = args[0].strip(), args[1].strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    if not message.reply_to_message or not message.reply_to_message.document:
        await message.reply("❌ Reply to a valid index JSON file.")
        return

    file_path = None
    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)

        file_path = await message.reply_to_message.download()
        def _rj3():
            with open(file_path, "r", encoding="utf-8") as _f:
                return json.load(_f)
        indexes = await asyncio.to_thread(_rj3)

        created = 0
        for name, info in indexes.items():
            if name != "_id_":
                keys = [(k, v) for k, v in info["key"]]
                await client_m[db_name][coll_name].create_index(keys, unique=info.get("unique", False))
                created += 1

        await message.reply(f"✅ <b>{to_small_caps('Restored')} {created} {to_small_caps('indexes on')} <code>{html.escape(coll_name)}</code></b>", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await message.reply(f"❌ {to_small_caps('Error')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)
    finally:
        if file_path and os.path.exists(file_path):
            try:
                os.remove(file_path)
            except Exception:
                pass

@Client.on_message(filters.command("bulkdelete", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_bulkdelete(client: Client, message: Message):
    args = message.command[1:]
    if len(args) < 4:
        await message.reply("❓ Usage: <code>/bulkdelete &lt;target&gt; &lt;coll&gt; &lt;field&gt; &lt;value&gt;</code>", parse_mode=enums.ParseMode.HTML)
        return

    target, coll_name, field_name, val = args[0].strip(), args[1].strip(), args[2].strip(), " ".join(args[3:]).strip()
    if is_admin_section(target) and not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    try:
        h = await _resolve_label_to_hash(target)
        uri, db_name, _, _ = _ses_get(h)
        client_m = get_mongo_client(uri)

        try:
            parsed_val = json.loads(val)
        except Exception:
            parsed_val = val

        res = await client_m[db_name][coll_name].delete_many({field_name: parsed_val})
        SYSTEM_CACHE.invalidate()
        await message.reply(f"🗑️ <b>{to_small_caps('Bulk Delete')} :</b> <code>{res.deleted_count:,} {to_small_caps('docs deleted')}</code>", parse_mode=enums.ParseMode.HTML)
    except Exception as e:
        await message.reply(f"❌ {to_small_caps('Error')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("healthcheck", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_healthcheck(client: Client, message: Message):
    wait = await message.reply(f"🩺 <b>{to_small_caps('Running system diagnostic audit...')}</b>", parse_mode=enums.ParseMode.HTML)
    c_stats = SYSTEM_CACHE.stats()

    mongo_status = "🟡 Not Configured"
    if DATABASE_URI:
        try:
            lat = await measure_ping(DATABASE_URI)
            mongo_status = f"🟢 Connected ({lat} ms)"
        except Exception as e:
            mongo_status = f"🔴 Failing ({html.escape(str(e))})"

    text = (
        f"🩺 <b>{to_small_caps('System Health & Diagnostics Report')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🟢 <b>{to_small_caps('Engine')} :</b> ᴏɴʟɪɴᴇ & ᴏᴘᴇʀᴀᴛɪᴏɴᴀʟ\n"
        f"🗄️ <b>{to_small_caps('Primary MongoDB')} :</b> {mongo_status}\n"
        f"📦 <b>{to_small_caps('Active Client Connections')} :</b> {len(_CLIENT_POOL)}\n"
        f"⚡ <b>{to_small_caps('Cache Hit Rate')} :</b> {c_stats['ratio']} ({c_stats['hits']} hits)\n"
        f"💾 <b>{to_small_caps('Memory Objects Cached')} :</b> {c_stats['cached_items']}\n"
        f"⏰ <b>{to_small_caps('System Local Time')} :</b> <code>{_dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}</code>"
    )
    await safe_edit_message(wait, text)

@Client.on_message(filters.command("sessioninfo", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_sessioninfo(client: Client, message: Message):
    if not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    text = (
        f"🔑 <b>{to_small_caps('Active Session Diagnostics')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"• {to_small_caps('Database Sessions')} : <code>{len(_SES)}</code>\n"
        f"• {to_small_caps('Collection Sessions')} : <code>{len(_CSES)}</code>\n"
        f"• {to_small_caps('Pending Transfers')} : <code>{len(pending_transfer)}</code>\n"
        f"• {to_small_caps('Pending Renames')} : <code>{len(pending_rename)}</code>\n"
        f"• {to_small_caps('Pending Imports')} : <code>{len(pending_import)}</code>\n"
        f"• {to_small_caps('Pending Indexes')} : <code>{len(pending_create_index)}</code>\n"
        f"• {to_small_caps('Pending Searches')} : <code>{len(pending_search)}</code>"
    )
    await message.reply(text, parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("resetsessions", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_resetsessions(client: Client, message: Message):
    if not is_admin(message.from_user.id if message.from_user else None):
        await message.reply(ADMIN_ONLY_MSG, parse_mode=enums.ParseMode.HTML)
        return

    _SES.clear()
    _CSES.clear()
    pending_transfer.clear()
    pending_rename.clear()
    pending_import.clear()
    pending_create_index.clear()
    pending_search.clear()
    pending_bulk_delete.clear()
    SYSTEM_CACHE.invalidate()

    for _k, (_u, _dn, _dp) in DB_REGISTRY.items():
        if _u:
            _ses_put(_u, _dn, _dp, is_raw=False)

    await message.reply(f"🧹 <b>{to_small_caps('All user sessions and states have been reset!')}</b>", parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("mongoid", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_myid(client: Client, message: Message):
    if not message.from_user:
        return
    user_id = message.from_user.id
    status = to_small_caps("Admin User") if is_admin(user_id) else to_small_caps("Normal User")
    text = (
        f"👤 <b>{to_small_caps('Your Information')}</b>\n"
        f"━━━━━━━━━━━━━━━━━━━━━━━\n"
        f"🆔 <b>{to_small_caps('User ID')} :</b> <code>{user_id}</code>\n"
        f"🔰 <b>{to_small_caps('Role Status')} :</b> {status}"
    )
    await message.reply(text, parse_mode=enums.ParseMode.HTML)

@Client.on_message(filters.command("cachestats", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_cachestats(client: Client, message: Message):
    await cmd_status(client, message)

@Client.on_message(filters.command("clearcache", prefixes=COMMAND_PREFIXES) & filters.private)
async def cmd_clearcache(client: Client, message: Message):
    SYSTEM_CACHE.invalidate()
    await message.reply(f"🧹 <b>{to_small_caps('System cache flushed successfully!')}</b>", parse_mode=enums.ParseMode.HTML)

@Client.on_message(
    filters.private
    & ~filters.command([
        "mongo", "copydb", "copyto", "transferdb", "transferdbpro", "cleandb",
        "cleandbpro", "renamepro", "editname", "backuppro", "restorepro", "readdbpro",
        "readddb", "export", "import", "download", "scan", "delete", "dropall",
        "clearurl", "dbstats", "collstats", "mongoid", "cachestats", "clearcache",
        "helpdb", "pingdb", "pingall", "mediastats", "findone", "countdocs",
        "listcolls", "listdbs", "indexes", "createindex", "dropindex", "duplicates",
        "removedupes", "schema", "searchdocs", "findbyid", "deletedoc", "emptycolls",
        "dropempty", "largestcolls", "docsize", "renamefield", "removefield",
        "setfield", "replacetext", "compactdb", "serverinfo", "connpool", "closepool",
        "validatecoll", "syncmedia", "clonestructure", "diffcolls", "exportindexes",
        "restoreindexes", "bulkdelete", "healthcheck", "sessioninfo", "resetsessions",
        "exportcsv", "importcsv", "copysingle", "movesingle",
    ], prefixes=COMMAND_PREFIXES),
    group=2,
)
async def handle_user_replies(client: Client, message: Message):
    if not message.from_user:
        return
    user_id = message.from_user.id
    text = (message.text or "").strip()
    if not text:
        return

    if user_id in pending_transfer:
        h_src, ch = pending_transfer.pop(user_id)
        try:
            h_dst = await _resolve_label_to_hash(text)
            src_uri, src_db, _, src_is_raw = _ses_get(h_src)
            dst_uri, dst_db, _, _ = _ses_get(h_dst)

            if src_uri == dst_uri and src_db == dst_db:
                await message.reply(f"⚠️ <b>{to_small_caps('Source and destination are identical. Aborted.')}</b>", parse_mode=enums.ParseMode.HTML)
                return

            sc = get_mongo_client(src_uri)
            dc = get_mongo_client(dst_uri)

            targets = await get_target_collections(src_uri, src_db, src_is_raw, ch)
            tot_ins = 0
            for dbn, c in targets:
                if src_uri == dst_uri and dbn == dst_db:
                    continue
                _, ins, _ = await copy_collection_data(sc[dbn][c], dc[dst_db][c])
                await sc[dbn][c].drop()
                tot_ins += ins

            SYSTEM_CACHE.invalidate()
            await message.reply(f"✅ <b>{to_small_caps('Transfer Complete!')}</b>\n📦 {tot_ins:,} {to_small_caps('documents transferred.')}", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            await message.reply(f"❌ {to_small_caps('Transfer failed')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)
        return

    if user_id in pending_rename:
        h, ch = pending_rename.pop(user_id)
        try:
            db_name, old_c = _cses_get(ch)
            new_c = text
            uri, _, _, _ = _ses_get(h)
            client_m = get_mongo_client(uri)
            await client_m[db_name][old_c].rename(new_c, dropTarget=True)
            SYSTEM_CACHE.invalidate()
            await message.reply(f"✅ <b>{to_small_caps('Renamed')} <code>{html.escape(old_c)}</code> → <code>{html.escape(new_c)}</code></b>", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            await message.reply(f"❌ {to_small_caps('Rename failed')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)
        return

    if user_id in pending_create_index:
        h, ch = pending_create_index.pop(user_id)
        try:
            db_name, coll = _cses_get(ch)
            field_name = text
            uri, _, _, _ = _ses_get(h)
            client_m = get_mongo_client(uri)
            idx_name = await client_m[db_name][coll].create_index([(field_name, ASCENDING)])
            await message.reply(f"✅ <b>{to_small_caps('Index Created')} :</b> <code>{html.escape(idx_name)}</code>", parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            await message.reply(f"❌ {to_small_caps('Create Index failed')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)
        return

    if user_id in pending_search:
        h, ch = pending_search.pop(user_id)
        try:
            db_name, coll = _cses_get(ch)
            query_text = text
            uri, _, _, _ = _ses_get(h)
            client_m = get_mongo_client(uri)
            cursor = client_m[db_name][coll].find({
                "$or": [
                    {"file_name": {"$regex": query_text, "$options": "i"}},
                    {"caption": {"$regex": query_text, "$options": "i"}},
                    {"title": {"$regex": query_text, "$options": "i"}},
                    {"name": {"$regex": query_text, "$options": "i"}},
                ]
            }).limit(10)
            res = await cursor.to_list(10)
            if not res:
                await message.reply(f"ℹ️ {to_small_caps('No matching documents found.')}", parse_mode=enums.ParseMode.HTML)
                return
            lines = [f"🔍 <b>{to_small_caps('Search Results for')} <code>{html.escape(query_text)}</code>:</b>\n\n"]
            for d in res:
                d["_id"] = str(d["_id"])
                t = d.get("file_name") or d.get("caption") or d.get("title") or d.get("name") or d["_id"]
                lines.append(f"• <code>{html.escape(str(t)[:35])}</code> (<code>{html.escape(d['_id'])}</code>)\n")
            await message.reply("".join(lines)[:4000], parse_mode=enums.ParseMode.HTML)
        except Exception as e:
            await message.reply(f"❌ {to_small_caps('Search failed')}: {html.escape(str(e))}", parse_mode=enums.ParseMode.HTML)
        return

@Client.on_callback_query(filters.regex(rf"^{CALLBACK_PREFIX}:"))
async def handle_callback_query(client: Client, cb: CallbackQuery):
    if not cb.from_user or not cb.message:
        return
    user_id = cb.from_user.id
    parts = (cb.data or "").split(":")
    action = parts[1] if len(parts) > 1 else ""

    if action == "CL":
        try:
            await cb.answer(to_small_caps("Closed"))
        except QueryIdInvalid:
            pass
        try:
            await cb.message.delete()
        except Exception:
            pass
        return

    if len(parts) < 3:
        try:
            await cb.answer(to_small_caps("Invalid callback"), show_alert=True)
        except QueryIdInvalid:
            pass
        return

    h = parts[2]
    ch = parts[3] if len(parts) > 3 else "ALL"

    if is_admin_section(h) and not is_admin(user_id):
        try:
            await cb.answer(ADMIN_ONLY_MSG, show_alert=True)
        except QueryIdInvalid:
            pass
        return

    try:
        uri, db_name, display, is_raw = _ses_get(h)
    except Exception as e:
        try:
            await cb.answer(str(e), show_alert=True)
        except QueryIdInvalid:
            pass
        return

    try:
        if action in ("OV", "RF"):
            page = int(parts[3]) if len(parts) > 3 and parts[3].isdigit() else 0
            if action == "RF":
                SYSTEM_CACHE.invalidate(f"stats::{h}")
            text, kb = await render_overview_panel(h, page)
            await safe_edit_message(cb.message, text, kb)
            try:
                await cb.answer(to_small_caps("Refreshed") if action == "RF" else "")
            except QueryIdInvalid:
                pass

        elif action == "IN":
            dbn, coll = _cses_get(ch)
            text = (
                f"📂 <b>{to_small_caps('Collection Inspector')}:</b> <code>{html.escape(dbn)}.{html.escape(coll)}</code>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"🔗 <b>{to_small_caps('Source')} :</b> {display}\n\n"
                f"{to_small_caps('Choose an action below to manage this collection:')}"
            )
            await safe_edit_message(cb.message, text, build_collection_detail_keyboard(h, ch))
            try:
                await cb.answer()
            except QueryIdInvalid:
                pass

        elif action == "DL":
            try:
                await cb.answer(to_small_caps("Preparing JSON export..."))
            except QueryIdInvalid:
                pass
            client_m = get_mongo_client(uri)
            targets = await get_target_collections(uri, db_name, is_raw, ch)
            for dbn, coll in targets:
                data = await export_collection_to_json(client_m[dbn][coll])
                bio = io.BytesIO(data)
                bio.name = f"{dbn}_{coll}.json"
                try:
                    await client.send_document(
                        cb.message.chat.id,
                        bio,
                        caption=f"📥 <b>{to_small_caps('Export Success')}</b>\n📂 <code>{html.escape(dbn)}.{html.escape(coll)}</code>",
                        parse_mode=enums.ParseMode.HTML,
                    )
                except FloodWait as fw:
                    from plugins.core_utils import pro_floodwait_sleep
                    if not await pro_floodwait_sleep(max(1, int(getattr(fw, "value", 1) or 1)), "mongo_sender", attempt=0):
                        raise
                    bio.seek(0)
                    await client.send_document(
                        cb.message.chat.id,
                        bio,
                        caption=f"📥 <b>{to_small_caps('Export Success')}</b>\n📂 <code>{html.escape(dbn)}.{html.escape(coll)}</code>",
                        parse_mode=enums.ParseMode.HTML,
                    )

        elif action == "CSV":
            try:
                await cb.answer(to_small_caps("Preparing CSV export..."))
            except QueryIdInvalid:
                pass
            client_m = get_mongo_client(uri)
            targets = await get_target_collections(uri, db_name, is_raw, ch)
            for dbn, coll in targets:
                data = await export_collection_to_csv(client_m[dbn][coll])
                bio = io.BytesIO(data)
                bio.name = f"{dbn}_{coll}.csv"
                try:
                    await client.send_document(
                        cb.message.chat.id,
                        bio,
                        caption=f"📊 <b>{to_small_caps('CSV Export Success')}</b>\n📂 <code>{html.escape(dbn)}.{html.escape(coll)}</code>",
                        parse_mode=enums.ParseMode.HTML,
                    )
                except FloodWait as fw:
                    from plugins.core_utils import pro_floodwait_sleep
                    if not await pro_floodwait_sleep(max(1, int(getattr(fw, "value", 1) or 1)), "mongo_sender", attempt=0):
                        raise
                    bio.seek(0)
                    await client.send_document(
                        cb.message.chat.id,
                        bio,
                        caption=f"📊 <b>{to_small_caps('CSV Export Success')}</b>\n📂 <code>{html.escape(dbn)}.{html.escape(coll)}</code>",
                        parse_mode=enums.ParseMode.HTML,
                    )

        elif action == "SD":
            try:
                await cb.answer()
            except QueryIdInvalid:
                pass
            dbn, coll = _cses_get(ch)
            client_m = get_mongo_client(uri)
            doc = await client_m[dbn][coll].find_one({}, sort=[("_id", DESCENDING)])
            if not doc:
                await safe_edit_message(cb.message, f"ℹ️ {to_small_caps('Collection is empty.')}", build_collection_detail_keyboard(h, ch))
                return
            doc["_id"] = str(doc["_id"])
            formatted = html.escape(json.dumps(doc, indent=2, ensure_ascii=False, default=str)[:3500])
            text = f"🔍 <b>{to_small_caps('Sample Document')} (<code>{html.escape(coll)}</code>):</b>\n<pre><code class=\"language-json\">{formatted}</code></pre>"
            await safe_edit_message(cb.message, text, build_collection_detail_keyboard(h, ch))

        elif action == "CS":
            try:
                await cb.answer()
            except QueryIdInvalid:
                pass
            dbn, coll = _cses_get(ch)
            client_m = get_mongo_client(uri)
            st = await client_m[dbn].command("collStats", coll)
            text = (
                f"📊 <b>{to_small_caps('Collection Stats')}: <code>{html.escape(coll)}</code></b>\n"
                f"━━━━━━━━━━━━━━━━━━━━━━━\n"
                f"📄 <b>{to_small_caps('Documents')} :</b> {st.get('count', 0):,}\n"
                f"💾 <b>{to_small_caps('Data Size')} :</b> {format_bytes(st.get('size', 0))}\n"
                f"📦 <b>{to_small_caps('Storage Size')} :</b> {format_bytes(st.get('storageSize', 0))}\n"
                f"📐 <b>{to_small_caps('Avg Doc Size')} :</b> {format_bytes(st.get('avgObjSize', 0))}\n"
                f"📑 <b>{to_small_caps('Indexes Count')} :</b> {st.get('nindexes', 0)}"
            )
            await safe_edit_message(cb.message, text, build_collection_detail_keyboard(h, ch))

        elif action == "IX":
            try:
                await cb.answer()
            except QueryIdInvalid:
                pass
            dbn, coll = _cses_get(ch)
            client_m = get_mongo_client(uri)
            indexes = await client_m[dbn][coll].index_information()
            lines = [f"📑 <b>{to_small_caps('Indexes on')} <code>{html.escape(coll)}</code>:</b>\n\n"]
            for name, info in indexes.items():
                keys = ", ".join([f"{k}:{v}" for k, v in info.get("key", [])])
                uniq = " (Unique)" if info.get("unique") else ""
                lines.append(f"• <b>{html.escape(name)}</b>{uniq}: <code>[{html.escape(keys)}]</code>\n")
            await safe_edit_message(cb.message, "".join(lines)[:4000], build_collection_detail_keyboard(h, ch))

        elif action == "CI":
            try:
                await cb.answer(to_small_caps("Enter Field Name for Index"))
            except QueryIdInvalid:
                pass
            pending_create_index[user_id] = (h, ch)
            await safe_edit_message(cb.message, f"➕ <b>{to_small_caps('Send Field Name to Index in next message')}</b>", build_collection_detail_keyboard(h, ch))

        elif action == "SR":
            try:
                await cb.answer(to_small_caps("Send search text in chat"))
            except QueryIdInvalid:
                pass
            pending_search[user_id] = (h, ch)
            await safe_edit_message(cb.message, f"🔎 <b>{to_small_caps('Send search keyword in next message')}</b>", build_collection_detail_keyboard(h, ch))

        elif action == "FD":
            try:
                await cb.answer(to_small_caps("Scanning duplicates..."))
            except QueryIdInvalid:
                pass
            dbn, coll = _cses_get(ch)
            client_m = get_mongo_client(uri)
            pipeline = [
                {"$group": {"_id": "$file_name", "count": {"$sum": 1}}},
                {"$match": {"count": {"$gt": 1}}},
                {"$limit": 15},
            ]
            dupes = await client_m[dbn][coll].aggregate(pipeline).to_list(15)
            if not dupes:
                await safe_edit_message(cb.message, f"✅ <b>{to_small_caps('No duplicates on file_name in')} <code>{html.escape(coll)}</code></b>", build_collection_detail_keyboard(h, ch))
                return
            lines = [f"⚠️ <b>{to_small_caps('Duplicates on file_name')}:</b>\n\n"]
            for d in dupes:
                lines.append(f"• <code>{html.escape(str(d['_id']))}</code>: {d['count']} times\n")
            await safe_edit_message(cb.message, "".join(lines)[:4000], build_collection_detail_keyboard(h, ch))

        elif action == "PG":
            latency = await measure_ping(uri)
            try:
                await cb.answer(f"⚡ Ping: {latency} ms", show_alert=True)
            except QueryIdInvalid:
                pass

        elif action == "SI":
            try:
                await cb.answer()
            except QueryIdInvalid:
                pass
            client_m = get_mongo_client(uri)
            info = await client_m.server_info()
            text = (
                f"ℹ️ <b>{to_small_caps('Server Diagnostics')}</b>\n"
                f"• {to_small_caps('Version')}: <code>{html.escape(str(info.get('version', 'Unknown')))}</code>\n"
                f"• {to_small_caps('Max BSON')}: <code>{format_bytes(info.get('maxBsonObjectSize', 16777216))}</code>"
            )
            await safe_edit_message(cb.message, text, build_back_button(h))

        elif action == "FE":
            client_m = get_mongo_client(uri)
            dbs = await list_working_databases(client_m, db_name, is_raw)
            empty = []
            for dbn in dbs:
                for c in await client_m[dbn].list_collection_names():
                    cnt = await client_m[dbn][c].estimated_document_count()
                    if cnt == 0:
                        empty.append(c)
            if not empty:
                try:
                    await cb.answer(to_small_caps("No empty collections found!"), show_alert=True)
                except QueryIdInvalid:
                    pass
                return
            try:
                await cb.answer()
            except QueryIdInvalid:
                pass
            msg_text = f"🧹 <b>{to_small_caps('Empty Collections')} ({len(empty)}):</b>\n" + "\n".join([f"• <code>{html.escape(c)}</code>" for c in empty[:30]])
            await safe_edit_message(cb.message, msg_text, build_back_button(h))

        elif action == "DE":
            try:
                await cb.answer(to_small_caps("Confirm Deletion"), show_alert=True)
            except QueryIdInvalid:
                pass
            if ch == "ALL":
                target_label = "ALL"
            else:
                try:
                    _, coll_label = _cses_get(ch)
                    target_label = coll_label
                except Exception:
                    target_label = ch
            text = f"⚠️ <b>{to_small_caps('Confirm Deletion')}</b>\n\n{to_small_caps('Are you sure you want to delete documents in')} <code>{html.escape(target_label)}</code>?"
            kb = build_yes_no_keyboard(f"{CALLBACK_PREFIX}:DC:{h}:{ch}", f"{CALLBACK_PREFIX}:OV:{h}:0", "🗑️ " + to_small_caps("Delete"))
            await safe_edit_message(cb.message, text, kb)

        elif action == "DC":
            try:
                await cb.answer(to_small_caps("Deleting..."))
            except QueryIdInvalid:
                pass
            client_m = get_mongo_client(uri)
            targets = await get_target_collections(uri, db_name, is_raw, ch)
            deleted = 0
            for dbn, coll in targets:
                deleted += await clean_collection_data(client_m[dbn][coll])
            SYSTEM_CACHE.invalidate()
            text = f"✅ <b>{to_small_caps('Deleted')} {deleted:,} {to_small_caps('documents')}</b>"
            await safe_edit_message(cb.message, text, build_back_button(h))

        elif action == "XF":
            try:
                await cb.answer(to_small_caps("Enter Destination URI"))
            except QueryIdInvalid:
                pass
            pending_transfer[user_id] = (h, ch)
            await safe_edit_message(cb.message, f"🔄 <b>{to_small_caps('Send Destination MongoDB URI in next message')}</b>", build_back_button(h))

        elif action == "RN":
            try:
                await cb.answer(to_small_caps("Enter New Collection Name"))
            except QueryIdInvalid:
                pass
            pending_rename[user_id] = (h, ch)
            await safe_edit_message(cb.message, f"✏️ <b>{to_small_caps('Send New Collection Name in next message')}</b>", build_back_button(h))

        elif action == "DD":
            if not is_admin(user_id):
                try:
                    await cb.answer(ADMIN_ONLY_MSG, show_alert=True)
                except QueryIdInvalid:
                    pass
                return
            try:
                await cb.answer(to_small_caps("Confirm Drop All"), show_alert=True)
            except QueryIdInvalid:
                pass
            text = f"💥 <b>{to_small_caps('Confirm Dropping All Databases on')} {display}</b>"
            kb = build_yes_no_keyboard(f"{CALLBACK_PREFIX}:DX:{h}:{ch}", f"{CALLBACK_PREFIX}:OV:{h}:0", "💥 " + to_small_caps("Drop All"))
            await safe_edit_message(cb.message, text, kb)

        elif action == "DX":
            if not is_admin(user_id):
                try:
                    await cb.answer(ADMIN_ONLY_MSG, show_alert=True)
                except QueryIdInvalid:
                    pass
                return
            try:
                await cb.answer(to_small_caps("Dropping databases..."))
            except QueryIdInvalid:
                pass
            client_m = get_mongo_client(uri)
            dbs = await list_working_databases(client_m, db_name, is_raw)
            for dbn in dbs:
                await client_m.drop_database(dbn)
            SYSTEM_CACHE.invalidate()
            await safe_edit_message(cb.message, f"💥 <b>{to_small_caps('All databases dropped successfully!')}</b>", build_back_button(h))

        elif action == "CW":
            if not is_admin(user_id):
                try:
                    await cb.answer(ADMIN_ONLY_MSG, show_alert=True)
                except QueryIdInvalid:
                    pass
                return
            try:
                await cb.answer(to_small_caps("Confirm Clear Whole URL"), show_alert=True)
            except QueryIdInvalid:
                pass
            text = f"🖊️ <b>{to_small_caps('Confirm clearing all collections on')} {display}</b>"
            kb = build_yes_no_keyboard(f"{CALLBACK_PREFIX}:CX:{h}:{ch}", f"{CALLBACK_PREFIX}:OV:{h}:0", "🖊️ " + to_small_caps("Clear"))
            await safe_edit_message(cb.message, text, kb)

        elif action == "CX":
            if not is_admin(user_id):
                try:
                    await cb.answer(ADMIN_ONLY_MSG, show_alert=True)
                except QueryIdInvalid:
                    pass
                return
            try:
                await cb.answer(to_small_caps("Clearing collections..."))
            except QueryIdInvalid:
                pass
            client_m = get_mongo_client(uri)
            targets = await get_target_collections(uri, db_name, is_raw, "ALL")
            deleted = 0
            for dbn, coll in targets:
                deleted += await clean_collection_data(client_m[dbn][coll])
            SYSTEM_CACHE.invalidate()
            await safe_edit_message(cb.message, f"🖊️ <b>{to_small_caps('Cleared')} {deleted:,} {to_small_caps('documents!')}</b>", build_back_button(h))

        else:
            try:
                await cb.answer(to_small_caps("Unknown action"), show_alert=True)
            except QueryIdInvalid:
                pass
    except Exception as e:
        try:
            await cb.answer(f"❌ {str(e)[:150]}", show_alert=True)
        except Exception:
            await safe_edit_message(cb.message, f"❌ {to_small_caps('Error')}: {html.escape(str(e))}", build_back_button(h))

_job: Optional["SendJob"] = None
_task: Optional[asyncio.Task] = None
_SEND_INTERVAL = 0.5

def _is_mongo_admin(user_id: Optional[int]) -> bool:
    return is_admin(user_id)

@dataclass
class SendJob:
    owner: int
    token: str
    targets: Tuple[Tuple[int, Optional[int]], ...]
    limit: Optional[int]
    source_col: str = "files"
    created: float = field(default_factory=_time.monotonic)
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
    return to_small_caps(str(text))

async def _emit_log(
    client: Client,
    event: str,
    job: Optional[SendJob] = None,
    user_id: int = 0,
    detail: str = "",
    to_channel: bool = False,
) -> None:
    uid = int(user_id or (job.owner if job else 0) or 0)
    clean_detail = str(detail or "").strip()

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
            pass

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

    elapsed = int(_time.monotonic() - job.created)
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
    )
    return text

def _get_active_db():
    if not DATABASE_URI:
        return None
    try:
        return get_mongo_client(DATABASE_URI)[DEFAULT_DB_NAME]
    except Exception:
        return None

def _checkpoint_col():
    db = _get_active_db()
    if db is None:
        raise RuntimeError("mongodb is not connected.")
    return db["mongo_send_jobs"]

async def _detect_catalog_collection(preferred: Optional[str] = None) -> Tuple[str, int]:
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
            c = await db[candidate].estimated_document_count()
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
        "updated_at": float(_time.time()),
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
    db = _get_active_db()
    if db is None:
        return
    col = db[col_name]

    query: Dict[str, Any] = {"is_revoked": {"$ne": True}}
    if after_oid:
        if ObjectId is not None:
            try:
                query["_id"] = {"$gt": ObjectId(after_oid)}
            except Exception:
                query["_id"] = {"$gt": after_oid}
        else:
            query["_id"] = {"$gt": after_oid}

    seen_media_keys = set()
    cursor = col.find(query).sort("_id", 1).batch_size(500)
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
    size_str = f"\n📦 <b>{_sc('size')}:</b> <code>{format_bytes(file_size)}</code>" if file_size > 0 else ""
    safe_name = html.escape(file_name)
    return f"🎬 <b>{safe_name}</b>{size_str}"[:1024]

async def _dispatch_single_doc(client: Client, chat_id: int, doc: Dict[str, Any]) -> bool:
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
            pass
        except FloodWait:
            raise
        except Exception as e:
            if not (doc.get("chat_id") and doc.get("message_id")):
                raise e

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
        last_ui_update = _time.monotonic()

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

            if _time.monotonic() - last_ui_update >= 6.0 and not job.stop.is_set():
                last_ui_update = _time.monotonic()
                await safe_edit_message(status_msg, _stats(job), reply_markup=_controls(job, stop=True))

            await _wait_or_stop(job, _SEND_INTERVAL)

        job.phase = "stopped" if job.stop.is_set() else "complete"
        await _save_checkpoint(job)
        await _emit_log(client, job.phase, job=job, user_id=job.owner, detail=job.errors or "finished", to_channel=True)

    except Exception as fatal:
        job.phase = "failed"
        job.errors = f"{type(fatal).__name__}: {fatal}"
        await _emit_log(client, "worker_failed", job=job, user_id=job.owner, detail=job.errors, to_channel=True)

    await safe_edit_message(status_msg, _stats(job), reply_markup=_controls(job))

async def mongo_send_command(client: Client, message: Message):
    global _job

    if not message.from_user or not _is_mongo_admin(message.from_user.id):
        return await message.reply(f"⛔ <b>{_sc('admins only!')}</b>", parse_mode=enums.ParseMode.HTML)

    if _job and (
        _job.phase in ("running", "stopping")
        or (_job.phase == "awaiting confirmation" and _time.monotonic() - _job.created < 600)
    ):
        return await message.reply(
            f"⚠️ <b>{_sc('a /mongo job or preview is already active.')}</b>",
            reply_markup=_controls(_job, stop=_job.phase == "running"),
            parse_mode=enums.ParseMode.HTML,
        )

    if _get_active_db() is None:
        await _emit_log(client, "db_disconnected", user_id=message.from_user.id, detail="DATABASE_URI not configured")
        return await message.reply(
            f"❌ <b>{_sc('mongodb is not connected.')}</b> {_sc('set a valid')} <code>DATABASE_URI</code> {_sc('or')} <code>MONGO_URI</code>.",
            parse_mode=enums.ParseMode.HTML,
        )

    try:
        checkpoint = await _checkpoint_col().find_one({"_id": "active"})
    except Exception as exc:
        await _emit_log(client, "checkpoint_error", user_id=message.from_user.id, detail=str(exc))
        return await message.reply(
            f"❌ <b>{_sc('could not read the /mongo checkpoint from mongodb.')}</b>",
            parse_mode=enums.ParseMode.HTML,
        )

    sub_args = [a.lower() for a in message.command[1:]]

    if checkpoint and checkpoint.get("phase") != "complete":
        if int(checkpoint.get("owner", 0)) != message.from_user.id:
            return await message.reply(
                f"⛔ <b>{_sc('another admin owns an unfinished /mongo job.')}</b> {_sc('ask them to resume or discard it.')}",
                parse_mode=enums.ParseMode.HTML,
            )
        if sub_args == ["discard"]:
            await _checkpoint_col().delete_one({"_id": "active"})
            await _emit_log(client, "discarded", user_id=message.from_user.id, detail="checkpoint removed", to_channel=True)
            return await message.reply(
                f"🗑️ <b>{_sc('saved /mongo checkpoint discarded.')}</b> {_sc('already-sent channel posts were kept.')}",
                parse_mode=enums.ParseMode.HTML,
            )
        if sub_args != ["resume"]:
            return await message.reply(
                f"⏸️ <b>{_sc('an unfinished /mongo job exists in mongodb.')}</b>\n"
                f"▶️ {_sc('use')} <code>/mongo resume</code> {_sc('to continue or')} <code>/mongo discard</code> {_sc('to clear it.')}",
                parse_mode=enums.ParseMode.HTML,
            )
        _job = _restore_job(checkpoint)
        _, total_avail = await _detect_catalog_collection(_job.source_col)
        _job.total_available = total_avail
        await _emit_log(client, "resume_preview", job=_job, user_id=message.from_user.id)
        intro = f"🔄 <b>{_sc('resume preview')}:</b> {_sc('continuing from last saved mongodb checkpoint.')}\n"
    else:
        if sub_args in (["resume"], ["discard"]):
            return await message.reply(
                f"ℹ️ <b>{_sc('no unfinished /mongo checkpoint found.')}</b>",
                parse_mode=enums.ParseMode.HTML,
            )
        try:
            targets, limit, requested_col = _parse_args(message.command)
            col_name, total_avail = await _detect_catalog_collection(requested_col)
        except ValueError as err:
            return await message.reply(
                f"⚠️ <b>{_sc(html.escape(str(err)))}</b>\n\n"
                f"📌 <b>{_sc('usage examples')}:</b>\n"
                f"• 📢 {_sc('single channel (all files)')}:\n<code>/mongo -1001234567890</code>\n"
                f"• 🎯 {_sc('multi-channel quotas & limit')}:\n"
                f"<code>/mongo -1001234567890:100 -1009876543210:50 --limit 150</code>\n"
                f"• 🗄️ {_sc('custom collection name')}:\n"
                f"<code>/mongo -1001234567890 --col files</code>",
                parse_mode=enums.ParseMode.HTML,
            )

        if total_avail == 0:
            return await message.reply(
                f"📭 <b>{_sc('no sendable files found in mongodb collection')}</b> <code>{html.escape(col_name)}</code>.",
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

    return await message.reply(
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
        try:
            return await query.answer(f"⛔ {_sc('this /mongo session is invalid or belongs to another admin.')}", show_alert=True)
        except QueryIdInvalid:
            return

    action = parts[1]

    if action == "status":
        try:
            await query.answer(f"📊 {_sc('fetching live status...')}")
        except QueryIdInvalid:
            pass
        return await safe_edit_message(
            query.message,
            _stats(job),
            reply_markup=_controls(job, stop=job.phase == "running"),
        )

    if action == "stop":
        if job.phase == "running":
            job.phase = "stopping"
            job.stop.set()
            await _emit_log(client, "stop_requested", job=job, user_id=query.from_user.id)
        try:
            return await query.answer(f"🛑 {_sc('stopping job after current file...')}", show_alert=True)
        except QueryIdInvalid:
            return

    if job.phase != "awaiting confirmation" or _time.monotonic() - job.created >= 600:
        try:
            return await query.answer(f"⏳ {_sc('preview expired or already started. run /mongo again.')}", show_alert=True)
        except QueryIdInvalid:
            return

    if action == "cancel":
        job.phase = "canceled"
        await _emit_log(client, "canceled", job=job, user_id=query.from_user.id, to_channel=True)
        try:
            await query.answer(f"❌ {_sc('canceled!')}")
        except QueryIdInvalid:
            pass
        return await safe_edit_message(
            query.message,
            f"❌ <b>{_sc('/mongo job canceled. no files were sent.')}</b>",
        )

    job.phase = "running"
    try:
        try:
            await query.answer(f"🚀 {_sc('sending started!')}")
        except QueryIdInvalid:
            pass
        await safe_edit_message(
            query.message,
            _stats(job),
            reply_markup=_controls(job, stop=True),
        )
    finally:
        _task = asyncio.create_task(_run_send_worker(client, query.message, job), name="mongo-sender-worker")
