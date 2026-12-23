import asyncio
import hashlib
import html
import logging
from typing import Any, Dict, List, Optional
from motor.motor_asyncio import AsyncIOMotorClient
from pymongo.errors import DuplicateKeyError
from pyrogram import enums
from pyrogram.errors import FloodWait
from info import DATABASE_URI, DATABASE_NAME

logger = logging.getLogger(__name__)
_INDEXED_COLS = set()
logger.setLevel(logging.INFO)


def _h(value) -> str:
    return hashlib.sha256(str(value).encode("utf-8", errors="ignore")).hexdigest()[:8]


async def _safe_reply(message, text: str, **kwargs):
    for _ in range(3):
        try:
            return await message.reply_text(text, **kwargs)
        except FloodWait as fw:
            wait_s = int(getattr(fw, "value", 5)) + 1
            logger.warning("⏳ ғʟᴏᴏᴅᴡᴀɪᴛ ɪɴ ғɪʟᴛᴇʀ ʀᴇᴘʟʏ │ ᴡᴀɪᴛ:%ss", wait_s)
            await asyncio.sleep(wait_s)
        except Exception as e:
            logger.error("❌ ғɪʟᴛᴇʀ ʀᴇᴘʟʏ ᴇʀʀᴏʀ │ %s", e)
            return None
    return None


async def _safe_edit(message, text: str, **kwargs):
    for _ in range(3):
        try:
            return await message.edit_text(text, **kwargs)
        except FloodWait as fw:
            wait_s = int(getattr(fw, "value", 5)) + 1
            logger.warning("⏳ ғʟᴏᴏᴅᴡᴀɪᴛ ɪɴ ғɪʟᴛᴇʀ ᴇᴅɪᴛ │ ᴡᴀɪᴛ:%ss", wait_s)
            await asyncio.sleep(wait_s)
        except Exception as e:
            logger.error("❌ ғɪʟᴛᴇʀ ᴇᴅɪᴛ ᴇʀʀᴏʀ │ %s", e)
            return None
    return None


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


myclient = _acquire_client(DATABASE_URI or "mongodb://localhost:27017")
mydb = myclient[DATABASE_NAME]


async def _dedup_filter_key(mycol, key: str) -> Optional[Dict[str, Any]]:
    docs = await mycol.find({"text": key}).to_list(length=50)
    if not docs:
        return None
    if len(docs) > 1:
        keep = docs[-1]
        extra_oids = [d["_id"] for d in docs[:-1] if "_id" in d]
        if extra_oids:
            await mycol.delete_many({"_id": {"$in": extra_oids}})
            logger.info("🧹 ғɪʟᴛᴇʀ ᴅᴜᴘs ʀᴇᴍᴏᴠᴇᴅ │ k:%s │ ᴅʀᴏᴘᴘᴇᴅ:%d", key[:32], len(extra_oids))
        return keep
    return docs[0]


async def add_filter(grp_id, text, reply_text, btn, file, alert):
    mycol = mydb[str(grp_id)]
    key = str(text)
    data = {
        "text": key,
        "reply": str(reply_text),
        "btn": str(btn),
        "file": str(file),
        "alert": str(alert),
    }
    try:
        existing = await _dedup_filter_key(mycol, key)
        if existing is not None:
            await mycol.update_one({"_id": existing["_id"]}, {"$set": data})
        else:
            await mycol.update_one({"text": key}, {"$set": data}, upsert=True)
        try:
            await mycol.create_index("text", unique=True, sparse=True)
        except Exception:
            pass
        logger.info("📌 ғɪʟᴛᴇʀ sᴀᴠᴇᴅ │ g:%s │ k:%s", _h(grp_id), key[:32])
    except DuplicateKeyError:
        await mycol.update_one({"text": key}, {"$set": data}, upsert=False)
    except Exception as e:
        logger.error("❌ ғɪʟᴛᴇʀ sᴀᴠᴇ ᴇʀʀᴏʀ │ g:%s │ %s", _h(grp_id), e)


async def find_filter(group_id, name):
    mycol = mydb[str(group_id)]
    try:
        file = await mycol.find_one({"text": str(name)})
        if not file:
            return None, None, None, None
        return (
            file.get("reply"),
            file.get("btn"),
            file.get("alert"),
            file.get("file"),
        )
    except Exception as e:
        logger.error("❌ ғɪʟᴛᴇʀ ғɪɴᴅ ᴇʀʀᴏʀ │ g:%s │ %s", _h(group_id), e)
        return None, None, None, None


async def get_filters(group_id):
    mycol = mydb[str(group_id)]
    texts: List[str] = []
    seen = set()
    extra_oids: List[Any] = []
    try:
        async for file in mycol.find({}, {"_id": 1, "text": 1}):
            text = file.get("text")
            if not text:
                if "_id" in file:
                    extra_oids.append(file["_id"])
                continue
            key = str(text)
            if key in seen:
                if "_id" in file:
                    extra_oids.append(file["_id"])
            else:
                seen.add(key)
                texts.append(key)
        if extra_oids:
            await mycol.delete_many({"_id": {"$in": extra_oids}})
            logger.info("🧹 ғɪʟᴛᴇʀs ᴅᴇᴅᴜᴘʟɪᴄᴀᴛᴇᴅ │ g:%s │ ʀᴇᴍᴏᴠᴇᴅ:%d", _h(group_id), len(extra_oids))
    except Exception as e:
        logger.error("❌ ғɪʟᴛᴇʀ ʟɪsᴛ ᴇʀʀᴏʀ │ g:%s │ %s", _h(group_id), e)
    return texts


async def delete_filter(message, text, group_id):
    mycol = mydb[str(group_id)]
    myquery = {"text": str(text)}
    try:
        res = await mycol.delete_many(myquery)
        if getattr(res, "deleted_count", 0) >= 1:
            logger.info("🗑️ ғɪʟᴛᴇʀ ᴅᴇʟᴇᴛᴇᴅ │ g:%s │ k:%s", _h(group_id), str(text)[:32])
            await _safe_reply(
                message,
                f"🗑️ '<code>{html.escape(str(text))}</code>' ᴅᴇʟᴇᴛᴇᴅ. ɪ'ʟʟ ɴᴏᴛ ʀᴇsᴘᴏɴᴅ ᴛᴏ ᴛʜᴀᴛ ғɪʟᴛᴇʀ ᴀɴʏᴍᴏʀᴇ ✅",
                quote=True,
                parse_mode=enums.ParseMode.HTML,
            )
        else:
            await _safe_reply(message, "⚠️ ᴄᴏᴜʟᴅɴ'ᴛ ғɪɴᴅ ᴛʜᴀᴛ ғɪʟᴛᴇʀ!", quote=True)
    except Exception as e:
        logger.error("❌ ғɪʟᴛᴇʀ ᴅᴇʟᴇᴛᴇ ᴇʀʀᴏʀ │ g:%s │ %s", _h(group_id), e)
        await _safe_reply(message, "⚠️ ᴇʀʀᴏʀ ᴅᴇʟᴇᴛɪɴɢ ғɪʟᴛᴇʀ!", quote=True)


async def del_all(message, group_id, title):
    try:
        collections = await mydb.list_collection_names()
    except Exception as e:
        logger.error("❌ ғɪʟᴛᴇʀ ᴄᴏʟʟᴇᴄᴛɪᴏɴs ᴇʀʀᴏʀ │ g:%s │ %s", _h(group_id), e)
        await _safe_edit(message, "❌ ᴄᴏᴜʟᴅɴ'ᴛ ʀᴇᴍᴏᴠᴇ ᴀʟʟ ғɪʟᴛᴇʀs ғʀᴏᴍ ɢʀᴏᴜᴘ!")
        return

    if str(group_id) not in collections:
        await _safe_edit(message, f"ℹ️ ɴᴏᴛʜɪɴɢ ᴛᴏ ʀᴇᴍᴏᴠᴇ ɪɴ {html.escape(str(title))}!")
        return

    mycol = mydb[str(group_id)]
    try:
        await mycol.drop()
        logger.info("🧹 ᴀʟʟ ғɪʟᴛᴇʀs ᴄʟᴇᴀʀᴇᴅ │ g:%s", _h(group_id))
        await _safe_edit(message, f"🗑️ ᴀʟʟ ғɪʟᴛᴇʀs ғʀᴏᴍ {html.escape(str(title))} ʜᴀᴠᴇ ʙᴇᴇɴ ʀᴇᴍᴏᴠᴇᴅ ✅")
    except Exception as e:
        logger.error("❌ ғɪʟᴛᴇʀ ᴅʀᴏᴘ ᴇʀʀᴏʀ │ g:%s │ %s", _h(group_id), e)
        await _safe_edit(message, "❌ ᴄᴏᴜʟᴅɴ'ᴛ ʀᴇᴍᴏᴠᴇ ᴀʟʟ ғɪʟᴛᴇʀs ғʀᴏᴍ ɢʀᴏᴜᴘ!")


async def count_filters(group_id):
    mycol = mydb[str(group_id)]
    try:
        unique_texts = await get_filters(group_id)
        count = len(unique_texts)
        return False if count == 0 else count
    except Exception as e:
        logger.error("❌ ғɪʟᴛᴇʀ ᴄᴏᴜɴᴛ ᴇʀʀᴏʀ │ g:%s │ %s", _h(group_id), e)
        return False


async def filter_stats():
    try:
        collections = await mydb.list_collection_names()
    except Exception as e:
        logger.error("❌ ғɪʟᴛᴇʀ sᴛᴀᴛs ᴇʀʀᴏʀ │ %s", e)
        return 0, 0

    if "CONNECTION" in collections:
        collections.remove("CONNECTION")

    totalcount = 0
    for collection in collections:
        mycol = mydb[collection]
        try:
            count = await mycol.count_documents({})
            totalcount += count
        except Exception as e:
            logger.warning("⚠️ ғɪʟᴛᴇʀ sᴛᴀᴛ sᴋɪᴘ │ %s", e)

    return len(collections), totalcount
