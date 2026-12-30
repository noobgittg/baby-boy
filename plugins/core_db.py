import os
import re
import json
import time
import asyncio
from typing import Optional, Dict, Any, List
from config import Config
from plugins.core_utils import cache, logger

try:
    from motor.motor_asyncio import AsyncIOMotorClient
except ImportError:
    AsyncIOMotorClient = None

try:
    import certifi
except ImportError:
    certifi = None


def _is_low_ram_host() -> bool:
    for cg_path in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            if os.path.exists(cg_path):
                with open(cg_path, "r", encoding="utf-8") as fh:
                    raw = fh.read().strip()
                if raw.isdigit():
                    val = int(raw)
                    if 64 * 1024 * 1024 <= val < 1024 * 1024 * 1024 * 1024:
                        return (val // (1024 * 1024)) <= 768
        except Exception:
            pass
    try:
        import psutil as _ps
        return int(_ps.virtual_memory().total // (1024 * 1024)) <= 768
    except Exception:
        return True

def new_user_dict(user_id: int, first_name: str, username: Optional[str] = None) -> Dict[str, Any]:
    now_ts = float(time.time())
    uid = int(user_id)
    fname = first_name or "User"
    return {
        "user_id": uid,
        "id": uid,
        "first_name": fname,
        "name": fname,
        "username": username,
        "is_banned": False,
        "ban_status": {"is_banned": False, "ban_reason": ""},
        "thumb_id": None,
        "tham_url": None,
        "custom_caption": None,
        "captions_list": [],
        "prefix": "",
        "suffix": "",
        "rename_format": None,
        "auto_rename": False,
        "auto_compress": False,
        "auto_stream": False,
        "auto_caption": True,
        "upload_mode": "video",
        "auto_delete_time": int(Config.DEFAULT_AUTO_DELETE),
        "compression_preset": "superfast",
        "resolution": "720p",
        "joined_at": now_ts,
        "created_at": now_ts,
        "updated_at": now_ts
    }

def new_chat_dict(chat_id: int, title: str, chat_type: str) -> Dict[str, Any]:
    now_ts = float(time.time())
    cid = int(chat_id)
    return {
        "chat_id": cid,
        "id": cid,
        "title": title or "Chat",
        "chat_type": chat_type or "channel",
        "chat_status": {"is_disabled": False, "reason": ""},
        "auto_thumbnail": True,
        "tham_url": None,
        "auto_caption": True,
        "custom_caption": None,
        "auto_delete_time": 0,
        "clean_service_messages": True,
        "auto_approve_joins": True,
        "added_at": now_ts,
        "created_at": now_ts,
        "updated_at": now_ts
    }

def new_file_dict(
    file_id: str,
    chat_id: int,
    message_id: int,
    file_name: str,
    file_size: int,
    mime_type: str,
    user_id: int = 0,
    metadata: Optional[Dict[str, Any]] = None,
    thumb_id: Optional[str] = None,
    file_path: Optional[str] = None,
    tg_file_id: Optional[str] = None
) -> Dict[str, Any]:
    now_ts = float(time.time())
    return {
        "file_id": str(file_id),
        "chat_id": int(chat_id),
        "message_id": int(message_id),
        "file_name": file_name or "stream_media.mp4",
        "file_size": int(file_size or 0),
        "mime_type": mime_type or "video/mp4",
        "user_id": int(user_id or 0),
        "metadata": metadata or {},
        "thumb_id": thumb_id,
        "file_path": file_path,
        "tg_file_id": tg_file_id,
        "is_revoked": False,
        "created_at": now_ts,
        "updated_at": now_ts
    }

def new_task_dict(
    task_id: str,
    task_type: str,
    user_id: int,
    chat_id: int,
    original_message_id: int,
    status_chat_id: int = 0,
    status_message_id: int = 0,
    storage_chat_id: int = 0,
    storage_message_id: int = 0,
    file_name: str = "",
    file_size: int = 0,
    mime_type: str = "",
    tg_file_id: Optional[str] = None,
    work_dir: str = "",
    input_path: str = "",
    output_path: str = "",
    params: Optional[Dict[str, Any]] = None,
    idempotency_key: str = "",
    max_retries: int = 4,
) -> Dict[str, Any]:
    now_ts = float(time.time())
    return {
        "task_id": str(task_id),
        "task_type": str(task_type),
        "user_id": int(user_id or 0),
        "chat_id": int(chat_id or 0),
        "original_message_id": int(original_message_id or 0),
        "status_chat_id": int(status_chat_id or chat_id or 0),
        "status_message_id": int(status_message_id or 0),
        "storage_chat_id": int(storage_chat_id or 0),
        "storage_message_id": int(storage_message_id or 0),
        "file_name": str(file_name or "media.mp4"),
        "file_size": int(file_size or 0),
        "mime_type": str(mime_type or "video/mp4"),
        "tg_file_id": tg_file_id,
        "work_dir": str(work_dir or ""),
        "input_path": str(input_path or ""),
        "output_path": str(output_path or ""),
        "params": dict(params or {}),
        "idempotency_key": str(idempotency_key or f"{task_type}:{chat_id}:{original_message_id}"),
        "status": "queued",
        "stage": "initialized",
        "progress_pct": 0.0,
        "retry_count": 0,
        "max_retries": int(max_retries or Config.TASK_MAX_RETRIES),
        "recovered": False,
        "recovery_count": 0,
        "output_message_id": 0,
        "output_file_id": "",
        "last_error": "",
        "error_history": [],
        "created_at": now_ts,
        "updated_at": now_ts,
        "completed_at": 0.0,
    }

class InMemoryCollection:
    """Async in-memory Mongo-compatible collection so the bot never crashes if MongoDB is unreachable."""
    __slots__ = ("key_field", "_docs")

    def __init__(self, key_field: str = "_id"):
        self.key_field = key_field
        self._docs: List[Dict[str, Any]] = []

    @staticmethod
    def _get_nested(doc: Dict[str, Any], key: str) -> Any:
        if key in doc:
            return doc.get(key)
        if "." in key:
            cur: Any = doc
            for part in key.split("."):
                if isinstance(cur, dict):
                    cur = cur.get(part)
                    if cur is None:
                        return None
                else:
                    return None
            return cur
        return None

    def _matches(self, doc: Dict[str, Any], query: Dict[str, Any]) -> bool:
        for k, v in query.items():
            if k == "$or" and isinstance(v, list):
                if not any(self._matches(doc, sub_q) for sub_q in v):
                    return False
                continue
            val = self._get_nested(doc, k)
            if isinstance(v, dict):
                if "$ne" in v and val == v["$ne"]:
                    return False
                if "$in" in v and val not in v["$in"]:
                    return False
                if "$nin" in v and val in v["$nin"]:
                    return False
                if "$lte" in v and (val is None or float(val) > float(v["$lte"])):
                    return False
                if "$lt" in v and (val is None or float(val) >= float(v["$lt"])):
                    return False
                if "$gte" in v and (val is None or float(val) < float(v["$gte"])):
                    return False
                if "$gt" in v and (val is None or float(val) <= float(v["$gt"])):
                    return False
                if "$regex" in v:
                    pattern = v["$regex"]
                    flags = re.IGNORECASE if "i" in v.get("$options", "") else 0
                    if not re.search(pattern, str(val or ""), flags):
                        return False
            else:
                if val != v:
                    return False
        return True

    async def create_index(self, *args, **kwargs):
        return True

    async def find_one(self, query: Dict[str, Any], projection: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
        for d in self._docs:
            if self._matches(d, query):
                res = dict(d)
                res.pop("_id", None)
                return res
        return None

    async def insert_one(self, doc: Dict[str, Any]):
        clean = dict(doc)
        if self.key_field and self.key_field != "_id" and self.key_field in clean:
            kval = clean[self.key_field]
            for existing in self._docs:
                if existing.get(self.key_field) == kval:
                    for k, v in clean.items():
                        existing.setdefault(k, v)
                    class Res:
                        acknowledged = True
                    return Res()
        self._docs.append(clean)
        class Res:
            acknowledged = True
        return Res()

    async def update_one(self, query: Dict[str, Any], update: Dict[str, Any], upsert: bool = False):
        found = None
        for d in self._docs:
            if self._matches(d, query):
                found = d
                break
        if found is None:
            if upsert:
                new_doc = dict(query)
                if "$setOnInsert" in update:
                    new_doc.update(update["$setOnInsert"])
                if "$set" in update:
                    new_doc.update(update["$set"])
                if "$inc" in update:
                    for k, v in update["$inc"].items():
                        new_doc[k] = new_doc.get(k, 0) + v
                if "$addToSet" in update:
                    for k, v in update["$addToSet"].items():
                        lst = new_doc.setdefault(k, [])
                        if v not in lst:
                            lst.append(v)
                if "$push" in update:
                    for k, v in update["$push"].items():
                        lst = new_doc.setdefault(k, [])
                        lst.append(v)
                self._docs.append(new_doc)
        else:
            if "$set" in update:
                found.update(update["$set"])
            if "$inc" in update:
                for k, v in update["$inc"].items():
                    found[k] = found.get(k, 0) + v
            if "$addToSet" in update:
                for k, v in update["$addToSet"].items():
                    lst = found.setdefault(k, [])
                    if v not in lst:
                        lst.append(v)
            if "$push" in update:
                for k, v in update["$push"].items():
                    lst = found.setdefault(k, [])
                    lst.append(v)
            if "$pull" in update:
                for k, v in update["$pull"].items():
                    lst = found.get(k, [])
                    if v in lst:
                        lst.remove(v)
            if "$unset" in update:
                for k in update["$unset"].keys():
                    found.pop(k, None)
        class Res:
            acknowledged = True
        return Res()

    async def delete_one(self, query: Dict[str, Any]):
        deleted = 0
        for i, d in enumerate(self._docs):
            if self._matches(d, query):
                self._docs.pop(i)
                deleted = 1
                break
        class Res:
            deleted_count = deleted
        return Res()

    async def delete_many(self, query: Dict[str, Any]):
        before = len(self._docs)
        self._docs = [d for d in self._docs if not self._matches(d, query)]
        class Res:
            deleted_count = before - len(self._docs)
        return Res()

    async def count_documents(self, query: Dict[str, Any]) -> int:
        return sum(1 for d in self._docs if self._matches(d, query))

    def find(self, query: Dict[str, Any], projection: Optional[Dict[str, Any]] = None):
        matched = [dict(d) for d in self._docs if self._matches(d, query)]
        for m in matched:
            m.pop("_id", None)

        class Cursor:
            __slots__ = ("items", "_iter_idx")

            def __init__(self, items):
                self.items = items
                self._iter_idx = 0

            def sort(self, key: str, direction: int = -1):
                self.items.sort(key=lambda x: x.get(key, 0), reverse=(direction == -1))
                return self

            def skip(self, n: int):
                self.items = self.items[n:]
                return self

            def limit(self, n: int):
                self.items = self.items[:n]
                return self

            async def to_list(self, length: int = 100):
                return self.items[:length]

            def __aiter__(self):
                self._iter_idx = 0
                return self

            async def __anext__(self):
                if self._iter_idx >= len(self.items):
                    raise StopAsyncIteration
                item = self.items[self._iter_idx]
                self._iter_idx += 1
                return item

        return Cursor(matched)

class InMemoryDB:
    __slots__ = ("users", "chats", "files", "auto_delete", "tasks")

    def __init__(self):
        self.users = InMemoryCollection("user_id")
        self.chats = InMemoryCollection("chat_id")
        self.files = InMemoryCollection("file_id")
        self.auto_delete = InMemoryCollection()
        self.tasks = InMemoryCollection("task_id")

class MongoManager:
    """
    Single unified database manager (MongoDB Motor with automatic in-memory fallback).
    Guarantees zero crashes and fast cache-backed queries across all plugins.
    """
    __slots__ = (
        "client",
        "db",
        "_fallback_db",
        "_connected",
        "_last_connect_attempt",
        "_connect_lock",
        "_journal_loaded",
        "_last_error",
    )

    def __init__(self):
        self.client = None
        self.db = None
        self._fallback_db = InMemoryDB()
        self._connected = False
        self._last_connect_attempt = 0.0
        self._connect_lock = None
        self._journal_loaded = False
        self._last_error = None

    @property
    def active_db(self):
        return self.db if (self._connected and self.db is not None) else self._fallback_db

    async def connect(self, load_journal: bool = True):
        if self._connected and self.client is not None and self.db is not None:
            return
        if AsyncIOMotorClient is None or not getattr(Config, "MONGO_URI", None):
            if load_journal and not self._journal_loaded:
                self._journal_loaded = True
                await task_repo.load_journal_into_db()
            return
        if self._connect_lock is None:
            self._connect_lock = asyncio.Lock()
        async with self._connect_lock:
            if self._connected and self.client is not None and self.db is not None:
                return
            self._last_connect_attempt = time.monotonic()
            candidate_client = None
            try:
                t0 = time.monotonic()
                uri = str(Config.MONGO_URI)
                low_ram = _is_low_ram_host()
                max_pool = 10 if low_ram else 25
                min_pool = 1 if low_ram else 2
                client_kwargs: Dict[str, Any] = {
                    "maxPoolSize": max_pool,
                    "minPoolSize": min_pool,
                    "maxIdleTimeMS": 45000,
                    "socketTimeoutMS": 15000,
                    "serverSelectionTimeoutMS": 10000,
                    "connectTimeoutMS": 10000,
                    "retryReads": True,
                    "retryWrites": True,
                }
                uri_lower = uri.lower()
                if certifi is not None and ("mongodb+srv://" in uri_lower or "tls=true" in uri_lower or "ssl=true" in uri_lower):
                    client_kwargs["tlsCAFile"] = certifi.where()
                candidate_client = AsyncIOMotorClient(uri, **client_kwargs)
                await candidate_client.admin.command("ping")
                self.client = candidate_client
                self.db = self.client[Config.DATABASE_NAME]
                self._connected = True
                self._last_error = None
                await self._init_indexes()
                logger.info(
                    "🗄️ ᴍᴏɴɢᴏ ᴘᴏᴏʟ ʀᴇᴀᴅʏ │ ⏱️ %.1fᴍs │ ᴘᴏᴏʟ=%d..%d",
                    (time.monotonic() - t0) * 1000.0,
                    min_pool,
                    max_pool,
                )
            except Exception as exc:
                if candidate_client is not None:
                    try:
                        candidate_client.close()
                    except Exception:
                        pass
                self._last_error = f"{type(exc).__name__}: {exc}"
                logger.warning("⚠️ ᴍᴏɴɢᴏ ꜰᴀʟʟʙᴀᴄᴋ ᴛᴏ ɪɴ-ᴍᴇᴍᴏʀʏ │ %s: %s", type(exc).__name__, exc)
                self._connected = False
                self.client = None
                self.db = None
        if load_journal and not self._journal_loaded:
            self._journal_loaded = True
            await task_repo.load_journal_into_db()

    async def ensure_connected(self, force: bool = False) -> bool:
        if self.is_connected:
            return True
        if AsyncIOMotorClient is None or not getattr(Config, "MONGO_URI", None):
            return False
        if not force and (time.monotonic() - self._last_connect_attempt) < 15.0:
            return False
        await self.connect(load_journal=False)
        return self.is_connected

    async def _init_indexes(self):
        if not self._connected or self.db is None:
            return
        index_specs = [
            (self.db.users, "user_id", {"unique": True}),
            (self.db.users, [("created_at", -1)], {}),
            (self.db.users, "is_banned", {}),
            (self.db.chats, "chat_id", {"unique": True}),
            (self.db.chats, [("created_at", -1)], {}),
            (self.db.files, "file_id", {"unique": True}),
            (self.db.files, [("created_at", -1)], {}),
            (self.db.files, "file_name", {}),
            (self.db.auto_delete, "delete_at", {}),
            (self.db.tasks, "task_id", {"unique": True}),
            (self.db.tasks, "idempotency_key", {}),
            (self.db.tasks, [("status", 1), ("updated_at", 1)], {}),
            (self.db.tasks, "user_id", {}),
        ]
        for col, keys, kwargs in index_specs:
            try:
                await col.create_index(keys, **kwargs)
            except Exception as exc:
                logger.warning("⚠️ ᴍᴏɴɢᴏ ɪɴᴅᴇx ɪɴɪᴛ ᴡᴀʀɴ │ %s: %s", type(exc).__name__, exc)

    @property
    def is_connected(self) -> bool:
        return self._connected and self.client is not None and self.db is not None

    def health_status(self) -> Dict[str, Any]:
        return {
            "connected": self.is_connected,
            "backend": "mongodb" if self.is_connected else "in_memory",
            "last_error": self._last_error,
        }

    async def close(self):
        if self.client:
            self.client.close()
            self.client = None
            self.db = None
            self._connected = False

mongo = MongoManager()

class UserRepository:
    __slots__ = ()

    @property
    def col(self):
        return mongo.active_db.users

    def _normalize_user_doc(self, doc: Dict[str, Any], user_id: int, first_name: str = "User", username: Optional[str] = None) -> Dict[str, Any]:
        uid = int(user_id)
        base = new_user_dict(uid, first_name or doc.get("first_name") or doc.get("name") or "User", username or doc.get("username"))
        for k, v in doc.items():
            if k != "_id" and v is not None:
                base[k] = v
        base["user_id"] = uid
        base["id"] = uid
        if "ban_status" in doc and isinstance(doc["ban_status"], dict) and "is_banned" not in doc:
            base["is_banned"] = bool(doc["ban_status"].get("is_banned", False))
        base["ban_status"] = {
            "is_banned": bool(base.get("is_banned", False)),
            "ban_reason": (doc.get("ban_status") or {}).get("ban_reason", "") if isinstance(doc.get("ban_status"), dict) else "",
        }
        return base

    async def create_user(self, user_id: int, first_name: str, username: Optional[str] = None) -> Dict[str, Any]:
        return await self.get_or_create(user_id, first_name, username)

    async def create_data(self, *args, **kwargs) -> Dict[str, Any]:
        return await self.create_user(*args, **kwargs)

    async def get_or_create(self, user_id: int, first_name: str, username: Optional[str] = None) -> Dict[str, Any]:
        uid = int(user_id)
        cache_key = f"user_{uid}"
        cached = await cache.get(cache_key)
        if cached:
            return cached
        user = await self.col.find_one({"$or": [{"user_id": uid}, {"id": uid}]})
        if not user:
            user = new_user_dict(uid, first_name, username)
            await self.col.update_one({"user_id": uid}, {"$setOnInsert": user}, upsert=True)
            await cache.delete("stats_total_users")
        else:
            needs_migration = ("user_id" not in user) or ("id" not in user) or ("first_name" not in user)
            user = self._normalize_user_doc(user, uid, first_name, username)
            if needs_migration:
                await self.col.update_one({"$or": [{"user_id": uid}, {"id": uid}]}, {"$set": user})
        await cache.set(cache_key, user, ttl=900)
        return user

    async def get_user(self, user_id: int) -> Optional[Dict[str, Any]]:
        uid = int(user_id)
        cache_key = f"user_{uid}"
        cached = await cache.get(cache_key)
        if cached:
            return cached
        user = await self.col.find_one({"$or": [{"user_id": uid}, {"id": uid}]})
        if user:
            user = self._normalize_user_doc(user, uid)
            await cache.set(cache_key, user, ttl=900)
        return user

    async def get_data(self, user_id: int) -> Optional[Dict[str, Any]]:
        return await self.get_user(user_id)

    async def get_all_users(self) -> List[Dict[str, Any]]:
        cursor = self.col.find({}, {"user_id": 1, "_id": 0})
        return await cursor.to_list(length=100000)

    async def get_users_paginated(self, skip: int = 0, limit: int = 10) -> List[Dict[str, Any]]:
        cursor = self.col.find({}, {"_id": 0}).sort("created_at", -1).skip(skip).limit(limit)
        return await cursor.to_list(length=limit)

    async def search_users(self, query: str, limit: int = 15) -> List[Dict[str, Any]]:
        q = str(query or "").strip()
        if not q:
            return []
        q_clean = q.lstrip("@").strip()
        if q_clean.isdigit():
            uid = int(q_clean)
            exact = await self.get_user(uid)
            if exact:
                return [exact]
        q_low = q_clean.lower()
        try:
            rx = {"$regex": re.escape(q_clean), "$options": "i"}
            cursor = self.col.find(
                {"$or": [{"first_name": rx}, {"name": rx}, {"username": rx}]},
                {"_id": 0},
            ).limit(limit)
            docs = await cursor.to_list(length=limit)
            if docs:
                out = []
                for d in docs:
                    uid = int(d.get("user_id") or d.get("id") or 0)
                    if uid:
                        out.append(self._normalize_user_doc(d, uid))
                return out
        except Exception:
            pass
        cursor = self.col.find({}, {"_id": 0}).limit(2000)
        all_docs = await cursor.to_list(length=2000)
        matched = []
        for d in all_docs:
            uid = int(d.get("user_id") or d.get("id") or 0)
            if not uid:
                continue
            fn = str(d.get("first_name") or d.get("name") or "").lower()
            un = str(d.get("username") or "").lower()
            if q_low in str(uid) or q_low in fn or q_low in un:
                matched.append(self._normalize_user_doc(d, uid))
                if len(matched) >= limit:
                    break
        return matched

    async def get_total_users(self) -> int:
        cached = await cache.get("stats_total_users")
        if cached is not None:
            return cached
        count = await self.col.count_documents({})
        await cache.set("stats_total_users", count, ttl=300)
        return count

    async def get_banned_users_count(self) -> int:
        cached = await cache.get("stats_banned_users")
        if cached is not None:
            return cached
        count = await self.col.count_documents({"is_banned": True})
        await cache.set("stats_banned_users", count, ttl=300)
        return count

    async def is_banned(self, user_id: int) -> bool:
        user = await self.get_user(user_id)
        return bool(user.get("is_banned", False)) if user else False

    async def update_user(self, user_id: int, data: Dict[str, Any]) -> bool:
        data["updated_at"] = float(time.time())
        existing = await self.get_user(user_id)
        if not existing:
            base = new_user_dict(user_id, "User")
            base.update(data)
            await self.col.update_one({"user_id": user_id}, {"$set": base}, upsert=True)
            await cache.set(f"user_{user_id}", base, ttl=900)
            return True
        res = await self.col.update_one({"user_id": user_id}, {"$set": data}, upsert=True)
        existing.update(data)
        await cache.set(f"user_{user_id}", existing, ttl=900)
        return res.acknowledged

    async def update_data(self, user_id: int, data: Dict[str, Any]) -> bool:
        return await self.update_user(user_id, data)

    async def ban_user(self, user_id: int, ban_reason: str = "ɴᴏ ʀᴇᴀꜱᴏɴ"):
        await self.update_user(
            user_id,
            {"is_banned": True, "ban_status": {"is_banned": True, "ban_reason": str(ban_reason or "ɴᴏ ʀᴇᴀꜱᴏɴ")}},
        )
        await cache.delete("stats_banned_users")

    async def unban_user(self, user_id: int):
        await self.update_user(
            user_id,
            {"is_banned": False, "ban_status": {"is_banned": False, "ban_reason": ""}},
        )
        await cache.delete("stats_banned_users")

    async def add_caption(self, user_id: int, caption_text: str):
        now_ts = float(time.time())
        await self.col.update_one(
            {"user_id": user_id},
            {"$addToSet": {"captions_list": caption_text}, "$set": {"updated_at": now_ts}},
            upsert=True
        )
        await cache.delete(f"user_{user_id}")

    async def remove_caption(self, user_id: int, caption_text: str):
        now_ts = float(time.time())
        await self.col.update_one(
            {"user_id": user_id},
            {"$pull": {"captions_list": caption_text}, "$set": {"updated_at": now_ts}}
        )
        await cache.delete(f"user_{user_id}")

    async def delete_caption(self, user_id: int, caption_text: str):
        await self.remove_caption(user_id, caption_text)

    async def delete_user(self, user_id: int) -> bool:
        res = await self.col.delete_one({"user_id": user_id})
        await cache.delete(f"user_{user_id}")
        await cache.delete("stats_total_users")
        await cache.delete("stats_banned_users")
        return res.deleted_count > 0

    async def delete_data(self, user_id: int) -> bool:
        return await self.delete_user(user_id)

class ChatRepository:
    __slots__ = ()

    @property
    def col(self):
        return mongo.active_db.chats

    @property
    def auto_del_col(self):
        return mongo.active_db.auto_delete

    async def create_chat(self, chat_id: int, title: str, chat_type: str) -> Dict[str, Any]:
        return await self.get_or_create_chat(chat_id, title, chat_type)

    async def create_data(self, *args, **kwargs) -> Dict[str, Any]:
        return await self.create_chat(*args, **kwargs)

    async def get_or_create_chat(self, chat_id: int, title: str, chat_type: str) -> Dict[str, Any]:
        cid = int(chat_id)
        cache_key = f"chat_{cid}"
        cached = await cache.get(cache_key)
        if cached:
            return cached
        chat = await self.col.find_one({"$or": [{"chat_id": cid}, {"id": cid}]})
        if not chat:
            chat = new_chat_dict(cid, title, chat_type)
            await self.col.update_one({"chat_id": cid}, {"$setOnInsert": chat}, upsert=True)
            await cache.delete("stats_total_chats")
        else:
            chat.pop("_id", None)
            chat.setdefault("chat_id", cid)
            chat.setdefault("id", cid)
        await cache.set(cache_key, chat, ttl=900)
        return chat

    async def get_chat(self, chat_id: int) -> Optional[Dict[str, Any]]:
        cache_key = f"chat_{chat_id}"
        cached = await cache.get(cache_key)
        if cached:
            return cached
        chat = await self.col.find_one({"chat_id": chat_id})
        if chat:
            chat.pop("_id", None)
            await cache.set(cache_key, chat, ttl=900)
        return chat

    async def get_data(self, chat_id: int) -> Optional[Dict[str, Any]]:
        return await self.get_chat(chat_id)

    async def get_all_chats(self) -> List[Dict[str, Any]]:
        cursor = self.col.find({}, {"chat_id": 1, "_id": 0})
        return await cursor.to_list(length=100000)

    async def get_total_chats(self) -> int:
        cached = await cache.get("stats_total_chats")
        if cached is not None:
            return cached
        count = await self.col.count_documents({})
        await cache.set("stats_total_chats", count, ttl=300)
        return count

    async def update_chat(self, chat_id: int, data: Dict[str, Any]) -> bool:
        data["updated_at"] = float(time.time())
        res = await self.col.update_one({"chat_id": chat_id}, {"$set": data}, upsert=True)
        await cache.delete(f"chat_{chat_id}")
        return res.acknowledged

    async def update_data(self, chat_id: int, data: Dict[str, Any]) -> bool:
        return await self.update_chat(chat_id, data)

    async def delete_chat(self, chat_id: int) -> bool:
        res = await self.col.delete_one({"chat_id": chat_id})
        await cache.delete(f"chat_{chat_id}")
        await cache.delete("stats_total_chats")
        return res.deleted_count > 0

    async def delete_data(self, chat_id: int) -> bool:
        return await self.delete_chat(chat_id)

    async def create_auto_delete_task(self, chat_id: int, message_id: int, delete_at: float):
        cid, mid = int(chat_id), int(message_id)
        await self.auto_del_col.update_one(
            {"chat_id": cid, "message_id": mid},
            {"$set": {"chat_id": cid, "message_id": mid, "delete_at": float(delete_at)}},
            upsert=True,
        )

    async def add_auto_delete_task(self, chat_id: int, message_id: int, delete_at: float):
        await self.create_auto_delete_task(chat_id, message_id, delete_at)

    async def get_expired_auto_delete(self, current_time: float) -> List[Dict[str, Any]]:
        cursor = self.auto_del_col.find({"delete_at": {"$lte": float(current_time)}})
        return await cursor.to_list(length=100)

    async def delete_auto_delete_task(self, chat_id: int, message_id: int) -> bool:
        res = await self.auto_del_col.delete_one({"chat_id": chat_id, "message_id": message_id})
        return res.deleted_count > 0

    async def remove_auto_delete_task(self, chat_id: int, message_id: int) -> bool:
        return await self.delete_auto_delete_task(chat_id, message_id)

class FileRepository:
    __slots__ = ()

    @property
    def col(self):
        return mongo.active_db.files

    async def create_file(
        self,
        file_id: str,
        chat_id: int,
        message_id: int,
        file_name: str,
        file_size: int,
        mime_type: str,
        user_id: int = 0,
        metadata: Optional[Dict[str, Any]] = None,
        thumb_id: Optional[str] = None,
        file_path: Optional[str] = None,
        tg_file_id: Optional[str] = None
    ) -> Dict[str, Any]:
        data = new_file_dict(
            file_id=file_id,
            chat_id=chat_id,
            message_id=message_id,
            file_name=file_name,
            file_size=file_size,
            mime_type=mime_type,
            user_id=user_id,
            metadata=metadata,
            thumb_id=thumb_id,
            file_path=file_path,
            tg_file_id=tg_file_id
        )
        await self.col.update_one({"file_id": file_id}, {"$set": data}, upsert=True)
        await cache.set(f"file_{file_id}", data, ttl=3600)
        await cache.delete("stats_total_files")
        return data

    async def save_file(self, *args, **kwargs) -> Dict[str, Any]:
        return await self.create_file(*args, **kwargs)

    async def create_data(self, *args, **kwargs) -> Dict[str, Any]:
        return await self.create_file(*args, **kwargs)

    async def get_file(self, file_id: str, include_revoked: bool = False) -> Optional[Dict[str, Any]]:
        cache_key = f"file_{file_id}"
        cached = await cache.get(cache_key)
        if cached:
            if not include_revoked and cached.get("is_revoked"):
                return None
            return cached
        file_doc = await self.col.find_one({"file_id": file_id}, {"_id": 0})
        if file_doc:
            file_doc.pop("_id", None)
            await cache.set(cache_key, file_doc, ttl=3600)
            if not include_revoked and file_doc.get("is_revoked"):
                return None
        return file_doc

    @classmethod
    async def get_file_by_id(cls, file_id: str, include_revoked: bool = False) -> Optional[Dict[str, Any]]:
        return await file_repo.get_file(file_id, include_revoked=include_revoked)

    async def get_data(self, file_id: str, include_revoked: bool = False) -> Optional[Dict[str, Any]]:
        return await self.get_file(file_id, include_revoked=include_revoked)

    async def find_existing_file(
        self,
        chat_id: int,
        message_id: int,
        tg_file_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        query_or: List[Dict[str, Any]] = [{"chat_id": int(chat_id), "message_id": int(message_id)}]
        if tg_file_id:
            query_or.append({"tg_file_id": str(tg_file_id)})
        doc = await self.col.find_one({"$or": query_or}, {"_id": 0})
        if doc and not doc.get("is_revoked"):
            doc.pop("_id", None)
            return doc
        return None

    async def get_total_files(self) -> int:
        cached = await cache.get("stats_total_files")
        if cached is not None:
            return cached
        count = await self.col.count_documents({"is_revoked": {"$ne": True}})
        await cache.set("stats_total_files", count, ttl=300)
        return count

    async def get_recent_files(self, limit: int = 15) -> List[Dict[str, Any]]:
        cursor = self.col.find({"is_revoked": {"$ne": True}}, {"_id": 0}).sort("created_at", -1).limit(limit)
        return await cursor.to_list(length=limit)

    async def get_user_files(self, user_id: int, skip: int = 0, limit: int = 8) -> List[Dict[str, Any]]:
        cursor = (
            self.col.find({"user_id": int(user_id), "is_revoked": {"$ne": True}}, {"_id": 0})
            .sort("created_at", -1)
            .skip(max(0, int(skip)))
            .limit(max(1, int(limit)))
        )
        return await cursor.to_list(length=limit)

    async def get_user_files_count(self, user_id: int) -> int:
        return await self.col.count_documents({"user_id": int(user_id), "is_revoked": {"$ne": True}})

    async def clear_user_files(self, user_id: int) -> int:
        files = await self.get_user_files(user_id, skip=0, limit=500)
        count = 0
        for f in files:
            fid = f.get("file_id")
            if fid:
                await self.revoke_file(fid)
                count += 1
        return count

    async def search_files(self, query: str, limit: int = 15) -> List[Dict[str, Any]]:
        if not query or not query.strip():
            return []
        safe_q = re.escape(query.strip())
        cursor = self.col.find(
            {"file_name": {"$regex": safe_q, "$options": "i"}, "is_revoked": {"$ne": True}},
            {"_id": 0}
        ).sort("created_at", -1).limit(limit)
        return await cursor.to_list(length=limit)

    async def update_file(self, file_id: str, data: Dict[str, Any]) -> bool:
        data["updated_at"] = float(time.time())
        res = await self.col.update_one({"file_id": file_id}, {"$set": data})
        await cache.delete(f"file_{file_id}")
        return res.acknowledged

    async def revoke_file(self, file_id: str) -> bool:
        now_ts = float(time.time())
        res = await self.col.update_one(
            {"file_id": file_id},
            {"$set": {"is_revoked": True, "updated_at": now_ts}}
        )
        await cache.delete(f"file_{file_id}")
        await cache.delete("stats_total_files")
        return res.acknowledged

    async def unrevoke_file(self, file_id: str) -> bool:
        now_ts = float(time.time())
        res = await self.col.update_one(
            {"file_id": file_id},
            {"$set": {"is_revoked": False, "updated_at": now_ts}}
        )
        await cache.delete(f"file_{file_id}")
        await cache.delete("stats_total_files")
        return res.acknowledged

    async def update_data(self, file_id: str, data: Dict[str, Any]) -> bool:
        return await self.update_file(file_id, data)

    async def delete_file(self, file_id: str) -> bool:
        res = await self.col.delete_one({"file_id": file_id})
        await cache.delete(f"file_{file_id}")
        await cache.delete("stats_total_files")
        return res.deleted_count > 0

    async def delete_data(self, file_id: str) -> bool:
        return await self.delete_file(file_id)

class TaskRepository:
    """
    Dual-layer persistent task repository:
    1. Primary: MongoDB (`mongo.active_db.tasks`) for survival across server rebuilds and container redeployments.
    2. Secondary: Atomic local JSON journal (`Config.TASK_JOURNAL_PATH`) + per-task workspace `state.json`
       so tasks also survive process restarts (`os.execl`), container restarts, and offline-MongoDB environments.

    The journal is cached in memory after first load so task updates do not re-read the entire
    journal from disk, making repeated task progress writes O(1) in CPU and I/O.
    """
    __slots__ = ("_journal_lock", "_journal_cache")

    def __init__(self):
        self._journal_lock = asyncio.Lock()
        self._journal_cache: Optional[Dict[str, Dict[str, Any]]] = None

    @property
    def col(self):
        return mongo.active_db.tasks

    def _journal_path(self) -> str:
        return getattr(Config, "TASK_JOURNAL_PATH", os.path.join(Config.DOWNLOAD_DIR, ".persistent_tasks_journal.json"))

    def _read_journal_sync(self) -> Dict[str, Dict[str, Any]]:
        jpath = self._journal_path()
        if not os.path.exists(jpath):
            return {}
        try:
            with open(jpath, "r", encoding="utf-8") as f:
                raw = json.load(f)
                if isinstance(raw, dict):
                    return raw
        except Exception:
            pass
        return {}

    def _get_journal_cache(self) -> Dict[str, Dict[str, Any]]:
        if self._journal_cache is None:
            self._journal_cache = self._read_journal_sync()
        return self._journal_cache

    def _write_journal_sync(self, data: Dict[str, Dict[str, Any]], work_dir_state: Optional[Dict[str, Any]] = None) -> None:
        jpath = self._journal_path()
        try:
            os.makedirs(os.path.dirname(jpath), exist_ok=True)
            tmp_path = f"{jpath}.tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, default=str)
            os.replace(tmp_path, jpath)
        except Exception:
            pass

        if work_dir_state and work_dir_state.get("work_dir"):
            wdir = work_dir_state["work_dir"]
            if os.path.isdir(wdir):
                try:
                    st_path = os.path.join(wdir, "task_state.json")
                    st_tmp = f"{st_path}.tmp"
                    with open(st_tmp, "w", encoding="utf-8") as f:
                        json.dump(work_dir_state, f, indent=2, default=str)
                    os.replace(st_tmp, st_path)
                except Exception:
                    pass

    async def _sync_task_to_journal(self, task_doc: Dict[str, Any]) -> None:
        async with self._journal_lock:
            jdata = self._get_journal_cache()
            clean = {k: v for k, v in task_doc.items() if k != "_id"}
            jdata[str(clean["task_id"])] = clean
            if len(jdata) > 1000:
                sorted_keys = sorted(jdata.keys(), key=lambda k: float(jdata[k].get("updated_at", 0.0)))
                for old_k in sorted_keys[:-1000]:
                    if jdata[old_k].get("status") in ("completed", "cancelled", "skipped"):
                        jdata.pop(old_k, None)
            await asyncio.to_thread(self._write_journal_sync, jdata, clean)

    async def load_journal_into_db(self) -> int:
        """Load tasks from local disk journal and workspace `task_state.json` files into active DB on startup."""
        async with self._journal_lock:
            jdata = await asyncio.to_thread(self._read_journal_sync)

            def _scan_workspaces():
                found = {}
                if os.path.isdir(Config.DOWNLOAD_DIR):
                    for root, _, files in os.walk(Config.DOWNLOAD_DIR):
                        if "task_state.json" in files:
                            fpath = os.path.join(root, "task_state.json")
                            try:
                                with open(fpath, "r", encoding="utf-8") as f:
                                    doc = json.load(f)
                                    if isinstance(doc, dict) and doc.get("task_id"):
                                        found[str(doc["task_id"])] = doc
                            except Exception:
                                pass
                return found

            ws_tasks = await asyncio.to_thread(_scan_workspaces)
            for tid, wdoc in ws_tasks.items():
                if tid not in jdata or float(wdoc.get("updated_at", 0)) > float(jdata[tid].get("updated_at", 0)):
                    jdata[tid] = wdoc

            self._journal_cache = jdata

        restored = 0
        for tid, doc in jdata.items():
            clean = {k: v for k, v in doc.items() if k != "_id"}
            existing = await self.col.find_one({"task_id": tid})
            if not existing:
                await self.col.update_one({"task_id": tid}, {"$set": clean}, upsert=True)
                restored += 1
            elif float(clean.get("updated_at", 0)) > float(existing.get("updated_at", 0)):
                await self.col.update_one({"task_id": tid}, {"$set": clean}, upsert=True)
                restored += 1
        return restored

    async def create_task(
        self,
        task_id: Any = None,
        user_id: Optional[int] = None,
        task_type: Optional[str] = None,
        params: Optional[Dict[str, Any]] = None,
        **kwargs
    ) -> Dict[str, Any]:
        if isinstance(task_id, dict):
            doc = dict(task_id)
            doc.pop("_id", None)
            for k, v in kwargs.items():
                doc.setdefault(k, v)
            if user_id is not None:
                doc.setdefault("user_id", int(user_id))
            if task_type is not None:
                doc.setdefault("task_type", str(task_type))
            if params is not None:
                doc.setdefault("params", dict(params))
            if not doc.get("task_id"):
                doc["task_id"] = f"task_{int(doc.get('user_id') or 0)}_{int(time.time())}"
            doc.setdefault("chat_id", int(doc.get("user_id") or 0))
            doc.setdefault("status", "queued")
            doc.setdefault("stage", "initialized")
            doc.setdefault("created_at", float(time.time()))
            doc["updated_at"] = float(time.time())
        else:
            if task_id is not None:
                kwargs.setdefault("task_id", task_id)
            if user_id is not None:
                kwargs.setdefault("user_id", user_id)
            if task_type is not None:
                kwargs.setdefault("task_type", task_type)
            if params is not None:
                kwargs.setdefault("params", params)
            kwargs.setdefault("chat_id", kwargs.get("user_id") or 0)
            kwargs.setdefault("original_message_id", (kwargs.get("params") or {}).get("msg_id", 0))
            doc = new_task_dict(**kwargs)
        await self.col.update_one({"task_id": doc["task_id"]}, {"$set": doc}, upsert=True)
        await cache.set(f"task_{doc['task_id']}", doc, ttl=1800)
        await self._sync_task_to_journal(doc)
        return doc

    async def get_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        cached = await cache.get(f"task_{task_id}")
        if cached:
            return dict(cached)
        doc = await self.col.find_one({"task_id": str(task_id)}, {"_id": 0})
        if doc:
            doc.pop("_id", None)
            await cache.set(f"task_{task_id}", doc, ttl=1800)
        return doc

    async def find_by_idempotency_key(self, idempotency_key: str) -> Optional[Dict[str, Any]]:
        if not idempotency_key:
            return None
        doc = await self.col.find_one({"idempotency_key": str(idempotency_key)}, {"_id": 0})
        if doc:
            doc.pop("_id", None)
        return doc

    async def update_task(self, task_id: str, updates: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        now_ts = float(time.time())
        updates["updated_at"] = now_ts
        existing = await self.get_task(task_id) or {"task_id": str(task_id)}
        existing.update(updates)
        existing.pop("_id", None)
        await self.col.update_one({"task_id": str(task_id)}, {"$set": existing}, upsert=True)
        await cache.set(f"task_{task_id}", existing, ttl=1800)
        await self._sync_task_to_journal(existing)
        return existing

    async def record_task_error(self, task_id: str, error_msg: str, stage: str = "") -> Optional[Dict[str, Any]]:
        existing = await self.get_task(task_id) or {"task_id": str(task_id), "error_history": []}
        hist = list(existing.get("error_history") or [])
        hist.append({
            "timestamp": float(time.time()),
            "stage": stage or existing.get("stage", "unknown"),
            "error": str(error_msg)[:500],
        })
        if len(hist) > 20:
            hist = hist[-20:]
        return await self.update_task(task_id, {
            "last_error": str(error_msg)[:500],
            "error_history": hist,
        })

    async def get_recoverable_tasks(
        self,
        sync_journal: bool = True,
        user_id: Optional[int] = None,
        task_types: Optional[List[str]] = None,
    ) -> List[Dict[str, Any]]:
        if sync_journal:
            await self.load_journal_into_db()
        query: Dict[str, Any] = {
            "status": {
                "$in": [
                    "queued",
                    "running",
                    "downloading",
                    "downloaded",
                    "encoding",
                    "encoded",
                    "uploading",
                    "forwarding",
                    "scanning",
                    "interrupted",
                    "retrying",
                    "failed",
                ]
            }
        }
        if user_id is not None:
            query["user_id"] = int(user_id)
        if task_types:
            query["task_type"] = {"$in": [str(t).lower() for t in task_types]}
        cursor = self.col.find(query, {"_id": 0}).sort("created_at", 1)
        docs = await cursor.to_list(length=500)
        recoverable = []
        for d in docs:
            d.pop("_id", None)
            st = d.get("status", "queued")
            retries = int(d.get("retry_count", 0))
            max_r = int(d.get("max_retries", Config.TASK_MAX_RETRIES))
            if st == "failed" and retries >= max_r:
                continue
            recoverable.append(d)
        return recoverable

    async def get_task_users_summary(self, limit: int = 200) -> List[Dict[str, Any]]:
        docs = await self.get_all_tasks(limit=1000)
        active_statuses = {
            "queued", "running", "downloading", "downloaded", "encoding",
            "encoded", "uploading", "forwarding", "scanning", "interrupted", "retrying",
        }
        by_user: Dict[int, Dict[str, Any]] = {}
        for d in docs:
            uid = int(d.get("user_id") or 0)
            if uid <= 0:
                continue
            entry = by_user.get(uid)
            if entry is None:
                entry = {
                    "user_id": uid,
                    "total": 0,
                    "pending": 0,
                    "completed": 0,
                    "failed": 0,
                    "types": set(),
                    "last_updated": 0.0,
                }
                by_user[uid] = entry
            entry["total"] += 1
            st = str(d.get("status") or "").lower()
            retries = int(d.get("retry_count", 0) or 0)
            max_r = int(d.get("max_retries", Config.TASK_MAX_RETRIES) or Config.TASK_MAX_RETRIES)
            if st in active_statuses or (st == "failed" and retries < max_r):
                entry["pending"] += 1
            elif st == "completed":
                entry["completed"] += 1
            elif st == "failed":
                entry["failed"] += 1
            tt = str(d.get("task_type") or "compress").lower()
            entry["types"].add(tt)
            entry["last_updated"] = max(entry["last_updated"], float(d.get("updated_at") or 0.0))
        summary = []
        for entry in by_user.values():
            entry["types"] = sorted(entry["types"])
            summary.append(entry)
        summary.sort(key=lambda x: (-int(x["pending"]), -float(x["last_updated"])))
        return summary[:limit]

    async def get_all_tasks(self, limit: int = 200) -> List[Dict[str, Any]]:
        cursor = self.col.find({}, {"_id": 0}).sort("updated_at", -1).limit(limit)
        docs = await cursor.to_list(length=limit)
        for d in docs:
            d.pop("_id", None)
        return docs

    async def get_user_tasks(self, user_id: int, limit: int = 50) -> List[Dict[str, Any]]:
        cursor = self.col.find({"user_id": int(user_id)}, {"_id": 0}).sort("updated_at", -1).limit(limit)
        docs = await cursor.to_list(length=limit)
        for d in docs:
            d.pop("_id", None)
        return docs

    async def _remove_from_journal(self, task_ids: List[str]) -> None:
        if not task_ids:
            return
        targets = {str(t) for t in task_ids}
        async with self._journal_lock:
            jdata = self._get_journal_cache()
            changed = False
            for tid in targets:
                if tid in jdata:
                    jdata.pop(tid, None)
                    changed = True
            if changed:
                await asyncio.to_thread(self._write_journal_sync, jdata)

    async def delete_task(self, task_id: str) -> Optional[Dict[str, Any]]:
        tid = str(task_id)
        doc = await self.get_task(tid)
        await self.col.delete_one({"task_id": tid})
        await cache.delete(f"task_{tid}")
        await self._remove_from_journal([tid])
        return doc

    async def clear_tasks(
        self,
        user_id: Optional[int] = None,
        statuses: Optional[List[str]] = None,
        mark_cancelled: bool = False,
    ) -> List[Dict[str, Any]]:
        query: Dict[str, Any] = {}
        if user_id is not None:
            query["user_id"] = int(user_id)
        if statuses:
            query["status"] = {"$in": list(statuses)}
        cursor = self.col.find(query, {"_id": 0}).sort("updated_at", -1).limit(500)
        docs = await cursor.to_list(length=500)
        tids = [str(d["task_id"]) for d in docs if d.get("task_id")]
        if mark_cancelled:
            now_ts = float(time.time())
            for d in docs:
                tid = str(d.get("task_id") or "")
                if not tid:
                    continue
                d["status"] = "cancelled"
                d["stage"] = "cancelled"
                d["last_error"] = "Cancelled by user"
                d["updated_at"] = now_ts
                d.pop("_id", None)
                await self.col.update_one({"task_id": tid}, {"$set": d}, upsert=True)
                await cache.set(f"task_{tid}", d, ttl=1800)
                await self._sync_task_to_journal(d)
            return docs
        for tid in tids:
            await self.col.delete_one({"task_id": tid})
            await cache.delete(f"task_{tid}")
        await self._remove_from_journal(tids)
        return docs

user_repo = UserRepository()
chat_repo = ChatRepository()
file_repo = FileRepository()
task_repo = TaskRepository()
