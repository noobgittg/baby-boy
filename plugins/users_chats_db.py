import asyncio
import hashlib
import logging
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

import motor.motor_asyncio
from cachetools import TTLCache
from pymongo.errors import DuplicateKeyError, OperationFailure
from info import *
from sample_info import tempDict

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def _h(value) -> str:
    return hashlib.sha256(str(value).encode("utf-8", errors="ignore")).hexdigest()[:8]


_POOL_OPTS = {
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

_DB_TIMEOUT = 5.0


def _acquire_client(uri: str):
    if not uri:
        return None
    try:
        from database.ia_filterdb import _get_motor_client
        return _get_motor_client(uri)
    except Exception:
        return motor.motor_asyncio.AsyncIOMotorClient(uri, **_POOL_OPTS)


def _pick_best_user_doc(docs: List[Dict[str, Any]]) -> Dict[str, Any]:
    for d in docs:
        if d.get("ban_status", {}).get("is_banned"):
            return d
    for d in docs:
        if d.get("name"):
            return d
    return docs[0]


def _pick_best_chat_doc(docs: List[Dict[str, Any]]) -> Dict[str, Any]:
    best = docs[0]
    merged_settings = None
    disabled_status = None
    best_title = best.get("title")
    for d in docs:
        if d.get("chat_status", {}).get("is_disabled"):
            disabled_status = d["chat_status"]
        if d.get("settings") and merged_settings is None:
            merged_settings = d["settings"]
        if d.get("title") and not best_title:
            best_title = d["title"]
    chosen = dict(best)
    if disabled_status is not None:
        chosen["chat_status"] = disabled_status
    if merged_settings is not None:
        chosen["settings"] = merged_settings
    if best_title:
        chosen["title"] = best_title
    return chosen


class Database:

    def __init__(self, database_name: str):
        uri = (SECONDDB_URI or DATABASE_URI or "").strip()
        self._uri = uri
        self._client = _acquire_client(uri)
        self.db = self._client[database_name] if self._client is not None else None
        self.col = self.db.users if self.db is not None else None
        self.grp = self.db.groups if self.db is not None else None
        self.req_one = self.db.reqone if self.db is not None else None
        self.req_two = self.db.reqtwo if self.db is not None else None
        self.req_three = self.db.reqthree if self.db is not None else None
        self.req_four = self.db.reqfour if self.db is not None else None
        self.chat_col = self.db.chatcol if self.db is not None else None
        self.chat_col2 = self.db.chatcol2 if self.db is not None else None
        self.adm = self.db.admins if self.db is not None else None

        self._mem_loadouts: Dict[int, Dict[str, Any]] = {}
        self._mem_reqs: Dict[int, Set[int]] = {1: set(), 2: set(), 3: set(), 4: set()}
        self._count_cache: TTLCache = TTLCache(maxsize=32, ttl=30)

    def _get_req_col(self, slot: int):
        return {
            1: self.req_one,
            2: self.req_two,
            3: self.req_three,
            4: self.req_four,
        }.get(int(slot))

    async def _delete_ids_batched(self, col, obj_ids: List[Any], batch_size: int = 1000) -> int:
        if col is None or not obj_ids:
            return 0
        deleted = 0
        for idx in range(0, len(obj_ids), batch_size):
            chunk = obj_ids[idx : idx + batch_size]
            try:
                res = await asyncio.wait_for(col.delete_many({"_id": {"$in": chunk}}), timeout=_DB_TIMEOUT)
                deleted += int(getattr(res, "deleted_count", 0) or 0)
            except Exception as e:
                logger.warning("⚠️ ᴅᴜᴘ ʙᴀᴛᴄʜ ᴅᴇʟᴇᴛᴇ ᴡᴀʀɴɪɴɢ │ %s", e)
        return deleted

    async def _dedup_single_key(
        self,
        col,
        query: Dict[str, Any],
        picker: Optional[Callable[[List[Dict[str, Any]]], Dict[str, Any]]] = None,
    ) -> Optional[Dict[str, Any]]:
        if col is None:
            return None
        docs = await asyncio.wait_for(col.find(query).to_list(length=50), timeout=_DB_TIMEOUT)
        if not docs:
            return None
        if len(docs) == 1:
            return docs[0]
        keep = picker(docs) if picker else docs[0]
        keep_oid = keep.get("_id")
        extra_oids = [d["_id"] for d in docs if d.get("_id") != keep_oid]
        if extra_oids:
            try:
                if picker is _pick_best_chat_doc:
                    update_fields = {k: v for k, v in keep.items() if k != "_id"}
                    await asyncio.wait_for(col.update_one({"_id": keep_oid}, {"$set": update_fields}), timeout=_DB_TIMEOUT)
                await self._delete_ids_batched(col, extra_oids)
                self._count_cache.clear()
                logger.info("🧹 ᴅᴜᴘʟɪᴄᴀᴛᴇs ʀᴇᴍᴏᴠᴇᴅ │ %s │ ᴅʀᴏᴘᴘᴇᴅ:%d", col.name, len(extra_oids))
            except Exception as e:
                logger.warning("⚠️ ᴅᴇᴅᴜᴘ ᴄʟᴇᴀɴᴜᴘ ᴡᴀʀɴɪɴɢ │ %s │ %s", col.name, e)
        return keep

    async def _deduplicate_collection(
        self,
        col,
        key_field: str,
        alt_field: Optional[str] = None,
        picker: Optional[Callable[[List[Dict[str, Any]]], Dict[str, Any]]] = None,
    ) -> int:
        if col is None:
            return 0
        try:
            key_expr: Any = f"${key_field}"
            if alt_field:
                key_expr = {"$ifNull": [f"${key_field}", f"${alt_field}"]}
            pipeline = [
                {"$project": {"_id": 1, "_k": key_expr}},
                {"$match": {"_k": {"$ne": None}}},
                {"$group": {"_id": "$_k", "oids": {"$push": "$_id"}, "cnt": {"$sum": 1}}},
                {"$match": {"cnt": {"$gt": 1}}},
            ]
            dup_groups = await asyncio.wait_for(
                col.aggregate(pipeline, allowDiskUse=True).to_list(length=None),
                timeout=25.0,
            )
            if not dup_groups:
                return 0
            to_delete: List[Any] = []
            for grp in dup_groups:
                oids = grp.get("oids") or []
                if len(oids) <= 1:
                    continue
                if picker is not None:
                    docs = await asyncio.wait_for(
                        col.find({"_id": {"$in": oids}}).to_list(length=len(oids)),
                        timeout=_DB_TIMEOUT,
                    )
                    if len(docs) > 1:
                        keep = picker(docs)
                        keep_oid = keep.get("_id")
                        if picker is _pick_best_chat_doc:
                            update_fields = {k: v for k, v in keep.items() if k != "_id"}
                            await asyncio.wait_for(col.update_one({"_id": keep_oid}, {"$set": update_fields}), timeout=_DB_TIMEOUT)
                        to_delete.extend(d["_id"] for d in docs if d.get("_id") != keep_oid)
                else:
                    to_delete.extend(oids[1:])
            removed = await self._delete_ids_batched(col, to_delete)
            if removed:
                self._count_cache.clear()
                logger.info("🧹 ᴅᴇᴅᴜᴘʟɪᴄᴀᴛᴇᴅ %s │ ʀᴇᴍᴏᴠᴇᴅ:%d", col.name, removed)
            return removed
        except Exception as e:
            logger.warning("⚠️ ᴅᴇᴅᴜᴘʟɪᴄᴀᴛᴇ ᴡᴀʀɴɪɴɢ │ %s │ %s", getattr(col, "name", "?"), e)
            return 0

    async def deduplicate_all(self) -> Dict[str, int]:
        if self.db is None:
            return {}
        jobs = [
            ("users", self._deduplicate_collection(self.col, "id", picker=_pick_best_user_doc)),
            ("groups", self._deduplicate_collection(self.grp, "id", picker=_pick_best_chat_doc)),
            ("reqone", self._deduplicate_collection(self.req_one, "user_id", alt_field="id")),
            ("reqtwo", self._deduplicate_collection(self.req_two, "user_id", alt_field="id")),
            ("reqthree", self._deduplicate_collection(self.req_three, "user_id", alt_field="id")),
            ("reqfour", self._deduplicate_collection(self.req_four, "user_id", alt_field="id")),
            ("admins", self._deduplicate_collection(self.adm, "id")),
        ]
        results = await asyncio.gather(*(coro for _, coro in jobs), return_exceptions=True)
        summary: Dict[str, int] = {}
        for (name, _), res in zip(jobs, results):
            summary[name] = int(res) if isinstance(res, int) else 0
        return summary

    async def _ensure_unique_index(self, col, field_name: str) -> None:
        if col is None:
            return
        try:
            await asyncio.wait_for(
                col.create_index(field_name, unique=True, sparse=True),
                timeout=_DB_TIMEOUT,
            )
        except OperationFailure:
            try:
                existing = await asyncio.wait_for(col.index_information(), timeout=_DB_TIMEOUT)
                for idx_name, idx_meta in existing.items():
                    if idx_name == "_id_":
                        continue
                    keys = idx_meta.get("key") or []
                    if keys == [(field_name, 1)] and not idx_meta.get("unique"):
                        await asyncio.wait_for(col.drop_index(idx_name), timeout=_DB_TIMEOUT)
                await asyncio.wait_for(
                    col.create_index(field_name, unique=True, sparse=True),
                    timeout=_DB_TIMEOUT,
                )
            except Exception as e:
                logger.warning("⚠️ ᴜɴɪǫᴜᴇ ɪɴᴅᴇx ғᴀʟʟʙᴀᴄᴋ │ %s.%s │ %s", col.name, field_name, e)
        except Exception as e:
            logger.warning("⚠️ ɪɴᴅᴇx ᴡᴀʀɴɪɴɢ │ %s.%s │ %s", col.name, field_name, e)

    async def ensure_indexes(self):
        if self.db is None:
            return
        try:
            await self.deduplicate_all()
            tasks = [
                self._ensure_unique_index(self.col, "id"),
                self._ensure_unique_index(self.grp, "id"),
                self._ensure_unique_index(self.req_one, "user_id"),
                self._ensure_unique_index(self.req_two, "user_id"),
                self._ensure_unique_index(self.req_three, "user_id"),
                self._ensure_unique_index(self.req_four, "user_id"),
                self._ensure_unique_index(self.adm, "id"),
            ]
            await asyncio.gather(*tasks, return_exceptions=True)
            logger.info("✅ ᴜsᴇʀs & ᴄʜᴀᴛs ᴜɴɪǫᴜᴇ ɪɴᴅᴇxᴇs ʀᴇᴀᴅʏ")
        except Exception as e:
            logger.warning("⚠️ ᴜsᴇʀs/ᴄʜᴀᴛs ɪɴᴅᴇx ᴡᴀʀɴɪɴɢ │ %s", e)

    def new_user(self, id, name):
        return dict(
            id=int(id),
            name=name,
            ban_status=dict(
                is_banned=False,
                ban_reason="",
            ),
        )

    def new_group(self, id, title):
        return dict(
            id=int(id),
            title=title,
            chat_status=dict(
                is_disabled=False,
                reason="",
            ),
        )

    async def create_data(self, collection_name: str, data: dict):
        if self.db is None:
            return None
        try:
            col = self.db[collection_name]
            unique_filter = None
            for key in ("_id", "id", "user_id"):
                if key in data and data[key] is not None:
                    unique_filter = {key: data[key]}
                    break
            if unique_filter is not None:
                return await asyncio.wait_for(
                    col.update_one(unique_filter, {"$setOnInsert": data}, upsert=True),
                    timeout=_DB_TIMEOUT,
                )
            return await asyncio.wait_for(col.insert_one(data), timeout=_DB_TIMEOUT)
        except DuplicateKeyError:
            return None
        except Exception as e:
            logger.error("❌ ᴄʀᴇᴀᴛᴇ ᴅᴀᴛᴀ ᴇʀʀᴏʀ │ %s │ %s", collection_name, e)
            return None

    async def get_data(self, collection_name: str, query: dict):
        if self.db is None:
            return None
        try:
            return await self._dedup_single_key(self.db[collection_name], query)
        except Exception as e:
            logger.error("❌ ɢᴇᴛ ᴅᴀᴛᴀ ᴇʀʀᴏʀ │ %s │ %s", collection_name, e)
            return None

    async def update_data(self, collection_name: str, query: dict, updates: dict, upsert: bool = False):
        if self.db is None:
            return None
        try:
            col = self.db[collection_name]
            await self._dedup_single_key(col, query)
            return await asyncio.wait_for(
                col.update_one(query, {"$set": updates}, upsert=upsert),
                timeout=_DB_TIMEOUT,
            )
        except DuplicateKeyError:
            return await asyncio.wait_for(
                self.db[collection_name].update_one(query, {"$set": updates}, upsert=False),
                timeout=_DB_TIMEOUT,
            )
        except Exception as e:
            logger.error("❌ ᴜᴘᴅᴀᴛᴇ ᴅᴀᴛᴀ ᴇʀʀᴏʀ │ %s │ %s", collection_name, e)
            return None

    async def delete_data(self, collection_name: str, query: dict):
        if self.db is None:
            return None
        try:
            return await asyncio.wait_for(self.db[collection_name].delete_many(query), timeout=_DB_TIMEOUT)
        except Exception as e:
            logger.error("❌ ᴅᴇʟᴇᴛᴇ ᴅᴀᴛᴀ ᴇʀʀᴏʀ │ %s │ %s", collection_name, e)
            return None

    async def add_user(self, id, name):
        if self.col is None:
            return
        try:
            uid = int(id)
            user = self.new_user(uid, name)
            res = await asyncio.wait_for(
                self.col.update_one({"id": uid}, {"$setOnInsert": user}, upsert=True),
                timeout=_DB_TIMEOUT,
            )
            if getattr(res, "upserted_id", None) is not None:
                self._count_cache.pop("users", None)
                logger.info("👤 ɴᴇᴡ ᴜsᴇʀ sᴀᴠᴇᴅ │ u:%s", _h(uid))
            else:
                await self._dedup_single_key(self.col, {"id": uid}, picker=_pick_best_user_doc)
        except DuplicateKeyError:
            return
        except Exception as e:
            logger.error("❌ ᴀᴅᴅ ᴜsᴇʀ ᴇʀʀᴏʀ │ u:%s │ %s", _h(id), e)

    async def is_user_exist(self, id):
        if self.col is None:
            return False
        try:
            doc = await self._dedup_single_key(self.col, {"id": int(id)}, picker=_pick_best_user_doc)
            return bool(doc)
        except Exception as e:
            logger.error("❌ ᴜsᴇʀ ᴄʜᴇᴄᴋ ᴇʀʀᴏʀ │ u:%s │ %s", _h(id), e)
            return False

    async def total_users_count(self):
        if self.col is None:
            return 0
        cached = self._count_cache.get("users")
        if cached is not None:
            return int(cached)
        try:
            cnt = int(await asyncio.wait_for(self.col.estimated_document_count(), timeout=_DB_TIMEOUT))
            self._count_cache["users"] = cnt
            return cnt
        except Exception:
            try:
                cnt = int(await asyncio.wait_for(self.col.count_documents({}), timeout=_DB_TIMEOUT))
                self._count_cache["users"] = cnt
                return cnt
            except Exception as e:
                logger.error("❌ ᴜsᴇʀ ᴄᴏᴜɴᴛ ᴇʀʀᴏʀ │ %s", e)
                return 0

    async def remove_ban(self, id):
        if self.col is None:
            return
        try:
            uid = int(id)
            await self._dedup_single_key(self.col, {"id": uid}, picker=_pick_best_user_doc)
            ban_status = dict(
                is_banned=False,
                ban_reason="",
            )
            await asyncio.wait_for(
                self.col.update_many({"id": uid}, {"$set": {"ban_status": ban_status}}),
                timeout=_DB_TIMEOUT,
            )
            logger.info("✅ ᴜsᴇʀ ᴜɴʙᴀɴɴᴇᴅ │ u:%s", _h(uid))
        except Exception as e:
            logger.error("❌ ᴜɴʙᴀɴ ᴇʀʀᴏʀ │ u:%s │ %s", _h(id), e)

    async def ban_user(self, user_id, ban_reason="ɴᴏ ʀᴇᴀsᴏɴ"):
        if self.col is None:
            return
        try:
            uid = int(user_id)
            await self._dedup_single_key(self.col, {"id": uid}, picker=_pick_best_user_doc)
            ban_status = dict(
                is_banned=True,
                ban_reason=ban_reason,
            )
            await asyncio.wait_for(
                self.col.update_many({"id": uid}, {"$set": {"ban_status": ban_status}}),
                timeout=_DB_TIMEOUT,
            )
            logger.warning("🚫 ᴜsᴇʀ ʙᴀɴɴᴇᴅ │ u:%s", _h(uid))
        except Exception as e:
            logger.error("❌ ʙᴀɴ ᴜsᴇʀ ᴇʀʀᴏʀ │ u:%s │ %s", _h(user_id), e)

    async def get_ban_status(self, id):
        default = dict(
            is_banned=False,
            ban_reason="",
        )
        if self.col is None:
            return default
        try:
            user = await self._dedup_single_key(self.col, {"id": int(id)}, picker=_pick_best_user_doc)
            if not user:
                return default
            return user.get("ban_status", default)
        except Exception as e:
            logger.error("❌ ʙᴀɴ sᴛᴀᴛᴜs ᴇʀʀᴏʀ │ u:%s │ %s", _h(id), e)
            return default

    async def get_all_users(self):
        if self.col is None:
            return []
        try:
            raw_docs = await asyncio.wait_for(self.col.find({}).to_list(length=None), timeout=30.0)
            grouped: Dict[int, List[Dict[str, Any]]] = {}
            extra_oids: List[Any] = []
            unique_users: List[Dict[str, Any]] = []
            for doc in raw_docs:
                raw_uid = doc.get("id")
                if raw_uid is None:
                    extra_oids.append(doc.get("_id"))
                    continue
                try:
                    uid = int(raw_uid)
                except (TypeError, ValueError):
                    extra_oids.append(doc.get("_id"))
                    continue
                grouped.setdefault(uid, []).append(doc)
            for uid, docs in grouped.items():
                keep = _pick_best_user_doc(docs) if len(docs) > 1 else docs[0]
                unique_users.append(keep)
                if len(docs) > 1:
                    keep_oid = keep.get("_id")
                    extra_oids.extend(d["_id"] for d in docs if d.get("_id") != keep_oid)
            extra_oids = [oid for oid in extra_oids if oid is not None]
            if extra_oids:
                await self._delete_ids_batched(self.col, extra_oids)
                self._count_cache["users"] = len(unique_users)
                logger.info("🧹 ᴜsᴇʀs ᴅᴇᴅᴜᴘʟɪᴄᴀᴛᴇᴅ │ ᴋᴇᴘᴛ:%d │ ʀᴇᴍᴏᴠᴇᴅ:%d", len(unique_users), len(extra_oids))
            return unique_users
        except Exception as e:
            logger.error("❌ ᴀʟʟ ᴜsᴇʀs ᴇʀʀᴏʀ │ %s", e)
            return []

    async def delete_user(self, user_id):
        if self.col is None:
            return
        try:
            await asyncio.wait_for(self.col.delete_many({"id": int(user_id)}), timeout=_DB_TIMEOUT)
            self._count_cache.pop("users", None)
            logger.info("🗑️ ᴜsᴇʀ ᴅᴇʟᴇᴛᴇᴅ │ u:%s", _h(user_id))
        except Exception as e:
            logger.error("❌ ᴅᴇʟᴇᴛᴇ ᴜsᴇʀ ᴇʀʀᴏʀ │ u:%s │ %s", _h(user_id), e)

    async def get_banned(self) -> Tuple[List[int], List[int]]:
        if self.col is None or self.grp is None:
            return [], []
        try:
            users_coro = self.col.find({"ban_status.is_banned": True}, {"id": 1}).to_list(length=None)
            chats_coro = self.grp.find({"chat_status.is_disabled": True}, {"id": 1}).to_list(length=None)
            u_docs, c_docs = await asyncio.gather(
                asyncio.wait_for(users_coro, timeout=15.0),
                asyncio.wait_for(chats_coro, timeout=15.0),
            )
            b_users = list(dict.fromkeys(int(user["id"]) for user in u_docs if "id" in user and user["id"] is not None))
            b_chats = list(dict.fromkeys(int(chat["id"]) for chat in c_docs if "id" in chat and chat["id"] is not None))
            return b_users, b_chats
        except Exception as e:
            logger.warning("⚠️ ɢᴇᴛ ʙᴀɴɴᴇᴅ ᴡᴀʀɴɪɴɢ │ %s", e)
            return [], []

    async def add_chat(self, chat, title):
        if self.grp is None:
            return
        try:
            cid = int(chat)
            chat_doc = self.new_group(cid, title)
            res = await asyncio.wait_for(
                self.grp.update_one({"id": cid}, {"$setOnInsert": chat_doc}, upsert=True),
                timeout=_DB_TIMEOUT,
            )
            if getattr(res, "upserted_id", None) is not None:
                self._count_cache.pop("chats", None)
                logger.info("💬 ɴᴇᴡ ᴄʜᴀᴛ sᴀᴠᴇᴅ │ g:%s", _h(cid))
            else:
                await self._dedup_single_key(self.grp, {"id": cid}, picker=_pick_best_chat_doc)
        except DuplicateKeyError:
            return
        except Exception as e:
            logger.error("❌ ᴀᴅᴅ ᴄʜᴀᴛ ᴇʀʀᴏʀ │ g:%s │ %s", _h(chat), e)

    async def get_chat(self, chat):
        if self.grp is None:
            return False
        try:
            chat_doc = await self._dedup_single_key(self.grp, {"id": int(chat)}, picker=_pick_best_chat_doc)
            return False if not chat_doc else chat_doc.get("chat_status")
        except Exception as e:
            logger.error("❌ ɢᴇᴛ ᴄʜᴀᴛ ᴇʀʀᴏʀ │ g:%s │ %s", _h(chat), e)
            return False

    async def re_enable_chat(self, id):
        if self.grp is None:
            return
        try:
            cid = int(id)
            await self._dedup_single_key(self.grp, {"id": cid}, picker=_pick_best_chat_doc)
            chat_status = dict(
                is_disabled=False,
                reason="",
            )
            await asyncio.wait_for(
                self.grp.update_many({"id": cid}, {"$set": {"chat_status": chat_status}}),
                timeout=_DB_TIMEOUT,
            )
            logger.info("✅ ᴄʜᴀᴛ ᴇɴᴀʙʟᴇᴅ │ g:%s", _h(cid))
        except Exception as e:
            logger.error("❌ ᴇɴᴀʙʟᴇ ᴄʜᴀᴛ ᴇʀʀᴏʀ │ g:%s │ %s", _h(id), e)

    async def update_settings(self, id, settings):
        if self.grp is None:
            return
        try:
            cid = int(id)
            await self._dedup_single_key(self.grp, {"id": cid}, picker=_pick_best_chat_doc)
            await asyncio.wait_for(
                self.grp.update_one({"id": cid}, {"$set": {"settings": settings}}, upsert=True),
                timeout=_DB_TIMEOUT,
            )
            logger.info("⚙️ sᴇᴛᴛɪɴɢs ᴜᴘᴅᴀᴛᴇᴅ │ g:%s", _h(cid))
        except DuplicateKeyError:
            await asyncio.wait_for(
                self.grp.update_one({"id": int(id)}, {"$set": {"settings": settings}}, upsert=False),
                timeout=_DB_TIMEOUT,
            )
        except Exception as e:
            logger.error("❌ sᴇᴛᴛɪɴɢs ᴜᴘᴅᴀᴛᴇ ᴇʀʀᴏʀ │ g:%s │ %s", _h(id), e)

    async def get_settings(self, id):
        default = {
            "button": SINGLE_BUTTON,
            "botpm": P_TTI_SHOW_OFF,
            "file_secure": PROTECT_CONTENT,
            "imdb": IMDB,
            "spell_check": SPELL_CHECK_REPLY,
            "welcome": MELCOW_NEW_USERS,
            "template": IMDB_TEMPLATE,
        }
        if self.grp is None:
            return dict(default)
        try:
            chat = await self._dedup_single_key(self.grp, {"id": int(id)}, picker=_pick_best_chat_doc)
            if chat:
                return chat.get("settings", dict(default))
        except Exception as e:
            logger.warning("⚠️ ɢᴇᴛ sᴇᴛᴛɪɴɢs ᴡᴀʀɴɪɴɢ │ g:%s │ %s", _h(id), e)
        return dict(default)

    async def disable_chat(self, chat, reason="ɴᴏ ʀᴇᴀsᴏɴ"):
        if self.grp is None:
            return
        try:
            chat_id = int(chat)
            await self._dedup_single_key(self.grp, {"id": chat_id}, picker=_pick_best_chat_doc)
            chat_status = dict(
                is_disabled=True,
                reason=reason,
            )
            await asyncio.wait_for(
                self.grp.update_many({"id": chat_id}, {"$set": {"chat_status": chat_status}}),
                timeout=_DB_TIMEOUT,
            )
            logger.warning("🚫 ᴄʜᴀᴛ ᴅɪsᴀʙʟᴇᴅ │ g:%s", _h(chat_id))
        except Exception as e:
            logger.error("❌ ᴅɪsᴀʙʟᴇ ᴄʜᴀᴛ ᴇʀʀᴏʀ │ g:%s │ %s", _h(chat), e)

    async def total_chat_count(self):
        if self.grp is None:
            return 0
        cached = self._count_cache.get("chats")
        if cached is not None:
            return int(cached)
        try:
            cnt = int(await asyncio.wait_for(self.grp.estimated_document_count(), timeout=_DB_TIMEOUT))
            self._count_cache["chats"] = cnt
            return cnt
        except Exception:
            try:
                cnt = int(await asyncio.wait_for(self.grp.count_documents({}), timeout=_DB_TIMEOUT))
                self._count_cache["chats"] = cnt
                return cnt
            except Exception as e:
                logger.error("❌ ᴄʜᴀᴛ ᴄᴏᴜɴᴛ ᴇʀʀᴏʀ │ %s", e)
                return 0

    async def get_all_chats(self):
        if self.grp is None:
            return []
        try:
            raw_docs = await asyncio.wait_for(self.grp.find({}).to_list(length=None), timeout=30.0)
            grouped: Dict[int, List[Dict[str, Any]]] = {}
            extra_oids: List[Any] = []
            unique_chats: List[Dict[str, Any]] = []
            for doc in raw_docs:
                raw_cid = doc.get("id")
                if raw_cid is None:
                    extra_oids.append(doc.get("_id"))
                    continue
                try:
                    cid = int(raw_cid)
                except (TypeError, ValueError):
                    extra_oids.append(doc.get("_id"))
                    continue
                grouped.setdefault(cid, []).append(doc)
            for cid, docs in grouped.items():
                if len(docs) > 1:
                    keep = _pick_best_chat_doc(docs)
                    keep_oid = keep.get("_id")
                    update_fields = {k: v for k, v in keep.items() if k != "_id"}
                    try:
                        await asyncio.wait_for(self.grp.update_one({"_id": keep_oid}, {"$set": update_fields}), timeout=_DB_TIMEOUT)
                    except Exception:
                        pass
                    extra_oids.extend(d["_id"] for d in docs if d.get("_id") != keep_oid)
                    unique_chats.append(keep)
                else:
                    unique_chats.append(docs[0])
            extra_oids = [oid for oid in extra_oids if oid is not None]
            if extra_oids:
                await self._delete_ids_batched(self.grp, extra_oids)
                self._count_cache["chats"] = len(unique_chats)
                logger.info("🧹 ᴄʜᴀᴛs ᴅᴇᴅᴜᴘʟɪᴄᴀᴛᴇᴅ │ ᴋᴇᴘᴛ:%d │ ʀᴇᴍᴏᴠᴇᴅ:%d", len(unique_chats), len(extra_oids))
            return unique_chats
        except Exception as e:
            logger.error("❌ ᴀʟʟ ᴄʜᴀᴛs ᴇʀʀᴏʀ │ %s", e)
            return []

    async def add_req(self, slot: int, user_id: int, chat_id: Optional[int] = None) -> bool:
        slot = int(slot)
        uid = int(user_id)
        if slot in self._mem_reqs:
            self._mem_reqs[slot].add(uid)
        col = self._get_req_col(slot)
        if col is None:
            return True
        try:
            payload = {"user_id": uid, "id": uid}
            if chat_id is not None:
                payload["chat_id"] = int(chat_id)
            query = {"$or": [{"user_id": uid}, {"id": uid}]} if slot == 2 else {"user_id": uid}
            existing = await self._dedup_single_key(col, query)
            if existing is not None:
                await asyncio.wait_for(
                    col.update_one({"_id": existing["_id"]}, {"$set": payload}),
                    timeout=_DB_TIMEOUT,
                )
            else:
                await asyncio.wait_for(
                    col.update_one({"user_id": uid}, {"$setOnInsert": payload}, upsert=True),
                    timeout=_DB_TIMEOUT,
                )
            return True
        except DuplicateKeyError:
            return True
        except Exception as e:
            logger.warning("⚠️ ᴀᴅᴅ ʀᴇǫ ᴇʀʀᴏʀ │ sʟᴏᴛ:%d │ u:%s │ %s", slot, _h(uid), e)
            return False

    async def get_req(self, slot: int, user_id: int):
        slot = int(slot)
        uid = int(user_id)
        if uid in self._mem_reqs.get(slot, set()):
            return {"user_id": uid, "id": uid}
        col = self._get_req_col(slot)
        if col is None:
            return None
        try:
            query = {"$or": [{"user_id": uid}, {"id": uid}]} if slot == 2 else {"user_id": uid}
            doc = await self._dedup_single_key(col, query)
            if doc:
                self._mem_reqs.setdefault(slot, set()).add(uid)
            return doc
        except Exception as e:
            logger.warning("⚠️ ɢᴇᴛ ʀᴇǫ ᴇʀʀᴏʀ │ sʟᴏᴛ:%d │ u:%s │ %s", slot, _h(uid), e)
            return None

    async def delete_all_req(self, slot: int):
        slot = int(slot)
        if slot in self._mem_reqs:
            self._mem_reqs[slot].clear()
        col = self._get_req_col(slot)
        if col is None:
            return
        try:
            await asyncio.wait_for(col.delete_many({}), timeout=20.0)
            logger.info("🧹 ʀᴇǫ sʟᴏᴛ ᴄʟᴇᴀʀᴇᴅ │ sʟᴏᴛ:%d", slot)
        except Exception as e:
            logger.warning("⚠️ ᴅᴇʟᴇᴛᴇ ʀᴇǫ ᴇʀʀᴏʀ │ sʟᴏᴛ:%d │ %s", slot, e)

    async def get_req_count(self, slot: int) -> int:
        slot = int(slot)
        col = self._get_req_col(slot)
        if col is not None:
            try:
                cnt = await asyncio.wait_for(col.estimated_document_count(), timeout=_DB_TIMEOUT)
                return max(int(cnt), len(self._mem_reqs.get(slot, set())))
            except Exception as e:
                logger.warning("⚠️ ʀᴇǫ ᴄᴏᴜɴᴛ ᴇʀʀᴏʀ │ sʟᴏᴛ:%d │ %s", slot, e)
        return len(self._mem_reqs.get(slot, set()))

    async def get_req_user_ids(self, slot: int) -> Set[int]:
        slot = int(slot)
        ids: Set[int] = set(self._mem_reqs.get(slot, set()))
        col = self._get_req_col(slot)
        if col is not None:
            try:
                docs = await asyncio.wait_for(
                    col.find({}, {"_id": 1, "user_id": 1, "id": 1}).to_list(length=None),
                    timeout=20.0,
                )
                seen_uids: Set[int] = set()
                extra_oids: List[Any] = []
                for doc in docs:
                    uid = doc.get("user_id") if doc.get("user_id") is not None else doc.get("id")
                    if uid is None:
                        extra_oids.append(doc.get("_id"))
                        continue
                    uid_int = int(uid)
                    if uid_int in seen_uids:
                        extra_oids.append(doc.get("_id"))
                    else:
                        seen_uids.add(uid_int)
                        ids.add(uid_int)
                extra_oids = [oid for oid in extra_oids if oid is not None]
                if extra_oids:
                    await self._delete_ids_batched(col, extra_oids)
                    logger.info("🧹 ʀᴇǫ sʟᴏᴛ %d ᴅᴇᴅᴜᴘʟɪᴄᴀᴛᴇᴅ │ ʀᴇᴍᴏᴠᴇᴅ:%d", slot, len(extra_oids))
                self._mem_reqs[slot] = set(ids)
            except Exception as e:
                logger.warning("⚠️ ʀᴇǫ ᴜsᴇʀs ᴇʀʀᴏʀ │ sʟᴏᴛ:%d │ %s", slot, e)
        return ids

    async def add_req_one(self, user_id):
        await self.add_req(1, user_id)

    async def add_req_two(self, user_id):
        await self.add_req(2, user_id)

    async def add_req_three(self, user_id):
        await self.add_req(3, user_id)

    async def add_req_four(self, user_id):
        await self.add_req(4, user_id)

    async def get_req_one(self, user_id):
        return await self.get_req(1, user_id)

    async def get_req_two(self, user_id):
        return await self.get_req(2, user_id)

    async def get_req_three(self, user_id):
        return await self.get_req(3, user_id)

    async def get_req_four(self, user_id):
        return await self.get_req(4, user_id)

    async def delete_all_one(self):
        await self.delete_all_req(1)

    async def delete_all_two(self):
        await self.delete_all_req(2)

    async def delete_all_three(self):
        await self.delete_all_req(3)

    async def delete_all_four(self):
        await self.delete_all_req(4)

    async def get_all_one_count(self):
        return await self.get_req_count(1)

    async def get_all_two_count(self):
        return await self.get_req_count(2)

    async def get_all_three_count(self):
        return await self.get_req_count(3)

    async def get_all_four_count(self):
        return await self.get_req_count(4)

    @staticmethod
    def _default_loadout(bot_id: int) -> Dict[str, Any]:
        return {
            "id": int(bot_id),
            "channel1": None,
            "channel2": None,
            "channel3": None,
            "channel4": None,
            "target1": 0,
            "target2": 0,
            "target3": 0,
            "target4": 0,
            "auth_channel1": None,
            "auth_channel2": None,
        }

    async def get_loadout(self, id: int) -> Dict[str, Any]:
        bot_id = int(id or 0)
        default_data = self._default_loadout(bot_id)
        if self.adm is not None:
            try:
                data = await self._dedup_single_key(self.adm, {"id": bot_id})
                if not data:
                    data = dict(default_data)
                    logger.info("🆕 ɴᴇᴡ ʟᴏᴀᴅᴏᴜᴛ ᴄʀᴇᴀᴛᴇᴅ │ b:%s", _h(bot_id))
                    await asyncio.wait_for(
                        self.adm.update_one({"id": bot_id}, {"$setOnInsert": dict(data)}, upsert=True),
                        timeout=_DB_TIMEOUT,
                    )
                else:
                    merged = dict(default_data)
                    merged.update({k: v for k, v in data.items() if k != "_id"})
                    data = merged
                self._mem_loadouts[bot_id] = dict(data)
                return data
            except DuplicateKeyError:
                data = await self._dedup_single_key(self.adm, {"id": bot_id})
                if data:
                    merged = dict(default_data)
                    merged.update({k: v for k, v in data.items() if k != "_id"})
                    self._mem_loadouts[bot_id] = dict(merged)
                    return merged
            except Exception as e:
                logger.warning("⚠️ ʟᴏᴀᴅᴏᴜᴛ ғᴀʟʟʙᴀᴄᴋ │ b:%s │ %s", _h(bot_id), e)

        if bot_id not in self._mem_loadouts:
            self._mem_loadouts[bot_id] = dict(default_data)
        return dict(self._mem_loadouts[bot_id])

    async def update_loadout(self, key: str, value: Any, id: int):
        bot_id = int(id or 0)
        curr = self._mem_loadouts.setdefault(bot_id, self._default_loadout(bot_id))
        curr[key] = value
        if self.adm is not None:
            try:
                await self._dedup_single_key(self.adm, {"id": bot_id})
                await asyncio.wait_for(
                    self.adm.update_one({"id": bot_id}, {"$set": {key: value}}, upsert=True),
                    timeout=_DB_TIMEOUT,
                )
                logger.info("⚙️ ʟᴏᴀᴅᴏᴜᴛ ᴜᴘᴅᴀᴛᴇᴅ │ %s │ b:%s", key, _h(bot_id))
            except DuplicateKeyError:
                await asyncio.wait_for(
                    self.adm.update_one({"id": bot_id}, {"$set": {key: value}}, upsert=False),
                    timeout=_DB_TIMEOUT,
                )
            except Exception as e:
                logger.warning("⚠️ ʟᴏᴀᴅᴏᴜᴛ ᴜᴘᴅᴀᴛᴇ ᴇʀʀᴏʀ │ %s │ %s", key, e)

    async def update_loadout_bulk(self, updates: Dict[str, Any], id: int):
        bot_id = int(id or 0)
        curr = self._mem_loadouts.setdefault(bot_id, self._default_loadout(bot_id))
        curr.update(updates)
        if self.adm is not None:
            try:
                await self._dedup_single_key(self.adm, {"id": bot_id})
                await asyncio.wait_for(
                    self.adm.update_one({"id": bot_id}, {"$set": updates}, upsert=True),
                    timeout=_DB_TIMEOUT,
                )
                logger.info("⚙️ ʟᴏᴀᴅᴏᴜᴛ ʙᴜʟᴋ ᴜᴘᴅᴀᴛᴇᴅ │ %d ᴋᴇʏs │ b:%s", len(updates), _h(bot_id))
            except DuplicateKeyError:
                await asyncio.wait_for(
                    self.adm.update_one({"id": bot_id}, {"$set": updates}, upsert=False),
                    timeout=_DB_TIMEOUT,
                )
            except Exception as e:
                logger.warning("⚠️ ʟᴏᴀᴅᴏᴜᴛ ʙᴜʟᴋ ᴇʀʀᴏʀ │ %s", e)


db = Database(DATABASE_NAME)
