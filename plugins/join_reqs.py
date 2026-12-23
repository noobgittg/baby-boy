import asyncio
import hashlib
import logging
from typing import Any, Dict, List, Optional, Set
from database.users_chats_db import db
from utils import temp, USER_CACHE, save_local_fsub_cache

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)


def _h(value) -> str:
    return hashlib.sha256(str(value).encode("utf-8", errors="ignore")).hexdigest()[:8]


class JoinReqs:

    def __init__(self):
        self._db = db

    def isActive(self) -> bool:
        return any(
            getattr(temp, f"REQ_CHANNEL{i}", None) is not None
            for i in (1, 2, 3, 4)
        )

    @staticmethod
    def resolve_slot(chat_id: Optional[int] = None, slot: Optional[int] = None) -> Optional[int]:
        if slot in (1, 2, 3, 4):
            return int(slot)
        if chat_id is not None:
            cid = int(chat_id)
            for idx in (1, 2, 3, 4):
                if getattr(temp, f"REQ_CHANNEL{idx}", None) == cid:
                    return idx
        for idx in (1, 2, 3, 4):
            if getattr(temp, f"REQ_CHANNEL{idx}", None):
                return idx
        return 1

    async def add_user(
        self,
        user_id: int,
        first_name: str = "",
        username: str = "",
        date: Any = None,
        chat_id: Optional[int] = None,
        slot: Optional[int] = None,
    ) -> int:
        target_slot = self.resolve_slot(chat_id=chat_id, slot=slot)
        if not target_slot:
            return 0
        uid = int(user_id)
        ch_id = chat_id or getattr(temp, f"REQ_CHANNEL{target_slot}", None)

        req_users = getattr(temp, "REQ_USERS", {}).setdefault(target_slot, set())
        already_in = uid in req_users
        if not already_in:
            existing = await self._db.get_req(target_slot, uid)
            already_in = bool(existing)

        req_users.add(uid)
        if ch_id:
            USER_CACHE.set(uid, f"req{target_slot}:{int(ch_id)}", True, ttl=3600)
        await self._db.add_req(target_slot, uid, chat_id=ch_id)

        if not already_in:
            curr_cnt = int(getattr(temp, f"REQ_COUNT{target_slot}", 0) or 0) + 1
            setattr(temp, f"REQ_COUNT{target_slot}", max(curr_cnt, len(req_users)))
            logger.info("📩 ᴊᴏɪɴ ʀᴇǫ sᴀᴠᴇᴅ │ sʟᴏᴛ:%d │ u:%s │ ᴛᴏᴛᴀʟ:%d", target_slot, _h(uid), int(getattr(temp, f"REQ_COUNT{target_slot}", 0)))
        else:
            curr_cnt = max(int(getattr(temp, f"REQ_COUNT{target_slot}", 0) or 0), len(req_users))
            setattr(temp, f"REQ_COUNT{target_slot}", curr_cnt)

        save_local_fsub_cache()
        return int(getattr(temp, f"REQ_COUNT{target_slot}", 0))

    async def get_user(
        self,
        user_id: int,
        chat_id: Optional[int] = None,
        slot: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        target_slot = self.resolve_slot(chat_id=chat_id, slot=slot)
        if not target_slot:
            return None
        uid = int(user_id)
        ch_id = chat_id or getattr(temp, f"REQ_CHANNEL{target_slot}", None)
        if ch_id and USER_CACHE.get(uid, f"req{target_slot}:{int(ch_id)}") is True:
            return {"user_id": uid, "slot": target_slot, "chat_id": int(ch_id)}
        if uid in getattr(temp, "REQ_USERS", {}).get(target_slot, set()):
            if ch_id:
                USER_CACHE.set(uid, f"req{target_slot}:{int(ch_id)}", True, ttl=3600)
            return {"user_id": uid, "slot": target_slot, "chat_id": ch_id}
        doc = await self._db.get_req(target_slot, uid)
        if doc:
            getattr(temp, "REQ_USERS", {}).setdefault(target_slot, set()).add(uid)
            if ch_id:
                USER_CACHE.set(uid, f"req{target_slot}:{int(ch_id)}", True, ttl=3600)
        return doc

    async def get_all_users(self, slot: Optional[int] = None) -> List[Dict[str, int]]:
        if slot in (1, 2, 3, 4):
            ids = await self._db.get_req_user_ids(int(slot))
            return [{"user_id": uid, "slot": int(slot)} for uid in sorted(set(ids))]
        all_items: List[Dict[str, int]] = []
        seen_pairs: Set[tuple] = set()
        for idx in (1, 2, 3, 4):
            ids = await self._db.get_req_user_ids(idx)
            for uid in sorted(set(ids)):
                pair = (idx, uid)
                if pair not in seen_pairs:
                    seen_pairs.add(pair)
                    all_items.append({"user_id": uid, "slot": idx})
        return all_items

    async def delete_user(self, user_id: int, slot: Optional[int] = None) -> None:
        uid = int(user_id)
        slots = [int(slot)] if slot in (1, 2, 3, 4) else [1, 2, 3, 4]
        for s in slots:
            getattr(temp, "REQ_USERS", {}).get(s, set()).discard(uid)
            col = self._db._get_req_col(s)
            if col is not None:
                try:
                    await col.delete_many({"$or": [{"user_id": uid}, {"id": uid}]})
                except Exception as e:
                    logger.warning("⚠️ ᴊᴏɪɴ ʀᴇǫ ᴅᴇʟᴇᴛᴇ ᴇʀʀᴏʀ │ sʟᴏᴛ:%d │ u:%s │ %s", s, _h(uid), e)
        USER_CACHE.invalidate_user(uid)
        save_local_fsub_cache()
        logger.info("🗑️ ᴊᴏɪɴ ʀᴇǫ ʀᴇᴍᴏᴠᴇᴅ │ u:%s", _h(uid))

    async def delete_all_users(self, slot: Optional[int] = None) -> None:
        slots = [int(slot)] if slot in (1, 2, 3, 4) else [1, 2, 3, 4]
        for s in slots:
            getattr(temp, "REQ_USERS", {}).setdefault(s, set()).clear()
            setattr(temp, f"REQ_COUNT{s}", 0)
            await self._db.delete_all_req(s)
        USER_CACHE.clear()
        save_local_fsub_cache()
        logger.info("🧹 ᴊᴏɪɴ ʀᴇǫs ᴄʟᴇᴀʀᴇᴅ │ sʟᴏᴛs:%s", slots)

    async def total_users_count(self, slot: Optional[int] = None) -> int:
        if slot in (1, 2, 3, 4):
            ids = await self._db.get_req_user_ids(int(slot))
            final_cnt = len(ids)
            setattr(temp, f"REQ_COUNT{int(slot)}", final_cnt)
            return final_cnt
        totals = []
        for idx in (1, 2, 3, 4):
            c = await self.total_users_count(slot=idx)
            totals.append(c)
        return sum(totals)


join_db = JoinReqs()
