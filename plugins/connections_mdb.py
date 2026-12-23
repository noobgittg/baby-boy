import hashlib
import logging
from typing import Any, Dict, List, Optional, Tuple
from motor.motor_asyncio import AsyncIOMotorClient
from sample_info import tempDict
from info import THIRDDB_URI, DATABASE_NAME, SECONDDB_URI, DATABASE_URI

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def _h(value) -> str:
    return hashlib.sha256(str(value).encode("utf-8", errors="ignore")).hexdigest()[:8]


_URI1 = THIRDDB_URI or DATABASE_URI or "mongodb://localhost:27017"
_URI2 = SECONDDB_URI or DATABASE_URI or "mongodb://localhost:27017"
_SAME_CONN_DB = (_URI1.strip() == _URI2.strip())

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


def _acquire_client(uri: str):
    try:
        from database.ia_filterdb import _get_motor_client
        return _get_motor_client(uri)
    except Exception:
        return AsyncIOMotorClient(uri, **_POOL_OPTS)


myclient = _acquire_client(_URI1)
mydb = myclient[DATABASE_NAME]
mycol = mydb["CONNECTION"]

myclient2 = _acquire_client(_URI2)
mydb2 = myclient2[DATABASE_NAME]
mycol2 = mydb2["CONNECTION"]


def _unique_group_ids(details: List[Dict[str, Any]]) -> List[str]:
    seen = set()
    ordered: List[str] = []
    for item in details or []:
        gid = str(item.get("group_id")) if isinstance(item, dict) and item.get("group_id") is not None else ""
        if gid and gid not in seen:
            seen.add(gid)
            ordered.append(gid)
    return ordered


async def _load_and_dedup_user_connection(user_id: str) -> Tuple[Optional[Any], Optional[Dict[str, Any]]]:
    doc1 = await mycol.find_one({"_id": user_id})
    doc2 = None if _SAME_CONN_DB else await mycol2.find_one({"_id": user_id})

    if doc1 is None and doc2 is None:
        return None, None

    if doc1 is not None and doc2 is not None:
        merged_gids = _unique_group_ids((doc1.get("group_details") or []) + (doc2.get("group_details") or []))
        active_group = doc1.get("active_group") or doc2.get("active_group")
        if active_group is not None and str(active_group) not in merged_gids:
            active_group = merged_gids[-1] if merged_gids else None
        cleaned_details = [{"group_id": gid} for gid in merged_gids]
        await mycol.update_one(
            {"_id": user_id},
            {"$set": {"group_details": cleaned_details, "active_group": active_group}},
            upsert=True,
        )
        await mycol2.delete_one({"_id": user_id})
        logger.info("🧹 ᴄᴏɴɴᴇᴄᴛɪᴏɴ ᴍᴇʀɢᴇᴅ & ᴅᴇᴅᴜᴘʟɪᴄᴀᴛᴇᴅ │ u:%s", _h(user_id))
        return mycol, {"_id": user_id, "group_details": cleaned_details, "active_group": active_group}

    target = mycol if doc1 is not None else mycol2
    doc = doc1 if doc1 is not None else doc2
    raw_details = doc.get("group_details") or []
    unique_gids = _unique_group_ids(raw_details)
    if len(unique_gids) != len(raw_details):
        cleaned_details = [{"group_id": gid} for gid in unique_gids]
        active_group = doc.get("active_group")
        if active_group is not None and str(active_group) not in unique_gids:
            active_group = unique_gids[-1] if unique_gids else None
        await target.update_one(
            {"_id": user_id},
            {"$set": {"group_details": cleaned_details, "active_group": active_group}},
        )
        doc = {"_id": user_id, "group_details": cleaned_details, "active_group": active_group}
        logger.info("🧹 ᴄᴏɴɴᴇᴄᴛɪᴏɴ ɢʀᴏᴜᴘs ᴅᴇᴅᴜᴘʟɪᴄᴀᴛᴇᴅ │ u:%s", _h(user_id))
    return target, doc


async def add_connection(group_id, user_id):
    user_id = str(user_id)
    group_id = str(group_id)
    try:
        target, doc = await _load_and_dedup_user_connection(user_id)
        if doc is not None:
            group_ids = _unique_group_ids(doc.get("group_details") or [])
            if group_id in group_ids:
                logger.info("ℹ️ ᴄᴏɴɴᴇᴄᴛɪᴏɴ ᴀʟʀᴇᴀᴅʏ ᴇxɪsᴛs │ u:%s │ g:%s", _h(user_id), _h(group_id))
                return False
            await target.update_one(
                {"_id": user_id},
                {
                    "$addToSet": {"group_details": {"group_id": group_id}},
                    "$set": {"active_group": group_id},
                },
                upsert=True,
            )
            logger.info("🔗 ᴄᴏɴɴᴇᴄᴛɪᴏɴ ᴜᴘᴅᴀᴛᴇᴅ │ u:%s │ g:%s", _h(user_id), _h(group_id))
            return True

        dest = mycol if tempDict.get("indexDB") == THIRDDB_URI else mycol2
        await dest.update_one(
            {"_id": user_id},
            {
                "$addToSet": {"group_details": {"group_id": group_id}},
                "$set": {"active_group": group_id},
            },
            upsert=True,
        )
        logger.info("🔗 ᴄᴏɴɴᴇᴄᴛɪᴏɴ ᴀᴅᴅᴇᴅ │ u:%s │ g:%s", _h(user_id), _h(group_id))
        return True
    except Exception as e:
        logger.error("❌ ᴄᴏɴɴᴇᴄᴛɪᴏɴ ᴀᴅᴅ ᴇʀʀᴏʀ │ u:%s │ %s", _h(user_id), e)
        return False


async def active_connection(user_id):
    user_id = str(user_id)
    try:
        _, doc = await _load_and_dedup_user_connection(user_id)
        if doc:
            group_id = doc.get("active_group")
            return int(group_id) if group_id is not None else None
    except Exception as e:
        logger.error("❌ ᴀᴄᴛɪᴠᴇ ᴄᴏɴɴᴇᴄᴛɪᴏɴ ᴇʀʀᴏʀ │ u:%s │ %s", _h(user_id), e)
    return None


async def all_connections(user_id):
    user_id = str(user_id)
    try:
        _, doc = await _load_and_dedup_user_connection(user_id)
        if doc is not None:
            return _unique_group_ids(doc.get("group_details") or [])
    except Exception as e:
        logger.error("❌ ᴀʟʟ ᴄᴏɴɴᴇᴄᴛɪᴏɴs ᴇʀʀᴏʀ │ u:%s │ %s", _h(user_id), e)
    return None


async def if_active(user_id, group_id):
    user_id = str(user_id)
    group_id = str(group_id)
    try:
        _, doc = await _load_and_dedup_user_connection(user_id)
        return doc is not None and str(doc.get("active_group")) == group_id
    except Exception as e:
        logger.error("❌ ᴄᴏɴɴᴇᴄᴛɪᴏɴ sᴛᴀᴛᴜs ᴇʀʀᴏʀ │ u:%s │ %s", _h(user_id), e)
        return False


async def make_active(user_id, group_id):
    user_id = str(user_id)
    group_id = str(group_id)
    try:
        target, doc = await _load_and_dedup_user_connection(user_id)
        if target is None or doc is None:
            return False
        update = await target.update_one({"_id": user_id}, {"$set": {"active_group": group_id}})
        ok = update.matched_count != 0
        if ok:
            logger.info("✅ ᴄᴏɴɴᴇᴄᴛɪᴏɴ ᴀᴄᴛɪᴠᴀᴛᴇᴅ │ u:%s │ g:%s", _h(user_id), _h(group_id))
        return ok
    except Exception as e:
        logger.error("❌ ᴍᴀᴋᴇ ᴀᴄᴛɪᴠᴇ ᴇʀʀᴏʀ │ u:%s │ %s", _h(user_id), e)
        return False


async def make_inactive(user_id):
    user_id = str(user_id)
    try:
        target, doc = await _load_and_dedup_user_connection(user_id)
        if target is None or doc is None:
            return False
        update = await target.update_one({"_id": user_id}, {"$set": {"active_group": None}})
        ok = update.matched_count != 0
        if ok:
            logger.info("⏸️ ᴄᴏɴɴᴇᴄᴛɪᴏɴ ᴅᴇᴀᴄᴛɪᴠᴀᴛᴇᴅ │ u:%s", _h(user_id))
        return ok
    except Exception as e:
        logger.error("❌ ᴍᴀᴋᴇ ɪɴᴀᴄᴛɪᴠᴇ ᴇʀʀᴏʀ │ u:%s │ %s", _h(user_id), e)
        return False


async def delete_connection(user_id, group_id):
    user_id = str(user_id)
    group_id = str(group_id)
    try:
        target, doc = await _load_and_dedup_user_connection(user_id)
        if target is None or doc is None:
            return False

        update = await target.update_one(
            {"_id": user_id},
            {"$pull": {"group_details": {"group_id": group_id}}},
        )
        if update.modified_count == 0:
            return False

        refreshed = await target.find_one({"_id": user_id}, {"_id": 0})
        remaining = _unique_group_ids((refreshed or {}).get("group_details") or [])
        if remaining:
            if str((refreshed or {}).get("active_group")) == group_id:
                await target.update_one({"_id": user_id}, {"$set": {"active_group": remaining[-1]}})
        else:
            await target.update_one({"_id": user_id}, {"$set": {"active_group": None}})
        logger.info("🗑️ ᴄᴏɴɴᴇᴄᴛɪᴏɴ ʀᴇᴍᴏᴠᴇᴅ │ u:%s │ g:%s", _h(user_id), _h(group_id))
        return True
    except Exception as e:
        logger.error("❌ ᴄᴏɴɴᴇᴄᴛɪᴏɴ ᴅᴇʟᴇᴛᴇ ᴇʀʀᴏʀ │ u:%s │ %s", _h(user_id), e)
        return False
