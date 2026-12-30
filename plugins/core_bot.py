import time
import asyncio
import functools
import importlib
import traceback
from pathlib import Path
from typing import Any, Union
try:
    import pyromod
except ImportError:
    pyromod = None
from pyrogram import Client, ContinuePropagation, StopPropagation, utils as pyroutils
from pyrogram.handlers.handler import Handler
from pyrogram.errors import FloodWait, MessageNotModified
from config import Config
from info import LOG_STR, LOG_CHANNEL
from database.users_chats_db import db
from utils import temp, USER_CACHE
from plugins.core_utils import (
    cache,
    logger,
    to_smallcaps,
    _flood_wait_seconds,
    pro_floodwait_sleep,
    rate_limit_manager,
    record_bug_event,
)

pyroutils.MIN_CHAT_ID = -999999999999
pyroutils.MIN_CHANNEL_ID = -100999999999999

_PACED_RPC_NAMES = {
    "SendMessage",
    "SendMedia",
    "SendMultiMedia",
    "ForwardMessages",
    "EditMessage",
    "DeleteMessages",
}

def _extract_peer_chat_id(query) -> int:
    for attr in ("peer", "to_peer", "channel", "from_peer"):
        p = getattr(query, attr, None)
        if p is not None:
            for id_attr in ("channel_id", "chat_id", "user_id"):
                val = getattr(p, id_attr, None)
                if isinstance(val, int) and val:
                    return val
    return 0

def _wrap_handler_with_auto_cache(callback):
    if getattr(callback, "_mmw_auto_cache_wrapped", False):
        return callback

    @functools.wraps(callback)
    async def _wrapped(client, update, *args, **kwargs):
        propagated = False
        if update is not None and not isinstance(update, str):
            if getattr(update, "text", None) is None and getattr(update, "caption", None) is not None and getattr(update, "command", None):
                try:
                    setattr(update, "text", update.caption)
                except Exception:
                    pass
        async with cache.response_scope(getattr(callback, "__name__", "handler")) as scope_ctx:
            try:
                _res = await callback(client, update, *args, **kwargs)
                try:
                    _uid = getattr(getattr(update, "from_user", None), "id", 0) or 0
                    _cid = getattr(getattr(update, "chat", None), "id", 0) or getattr(getattr(getattr(update, "message", None), "chat", None), "id", 0) or 0
                    from plugins.core_utils import log_action as _log_act
                    _log_act(f"handler:{getattr(callback, '__name__', 'cb')}", user_id=_uid, chat_id=_cid, status="ok")
                except Exception:
                    pass
                return _res
            except ContinuePropagation:
                propagated = True
                scope_ctx["__skip_sweep__"] = True
                raise
            except StopPropagation:
                raise
            except Exception as handler_exc:
                h_name = getattr(callback, "__name__", "handler")
                record_bug_event(
                    f"handler:{h_name}",
                    handler_exc,
                    context=f"chat={getattr(getattr(update, 'chat', None), 'id', 0) or getattr(getattr(getattr(update, 'message', None), 'chat', None), 'id', 0)}",
                    level="ERROR",
                    tb_text=traceback.format_exc(),
                )
                if update is not None and hasattr(update, "answer") and hasattr(update, "data"):
                    try:
                        await update.answer(f"⚠️ {to_smallcaps('an error occurred. please try again.')}", show_alert=True)
                    except Exception:
                        pass
                raise
            finally:
                if not propagated:
                    try:
                        USER_CACHE._purge_expired()
                    except Exception:
                        pass

    setattr(_wrapped, "_mmw_auto_cache_wrapped", True)
    return _wrapped

class MMWProBot(Client):
    def __init__(self):
        super().__init__(
            name="MMW_PRO_BOT",
            api_id=Config.API_ID,
            api_hash=Config.API_HASH,
            bot_token=Config.BOT_TOKEN,
            in_memory=True,
            workers=max(8, int(getattr(Config, "WORKERS", 24) or 24)),
            sleep_threshold=0,
            max_concurrent_transmissions=max(4, int(getattr(Config, "TG_TRANSMISSION_WORKERS", 16) or 16)),
            plugins=dict(root="plugins")
        )
        self._dc_auth_lock = asyncio.Lock()
        self._active_media_ops = {}
        self._active_transfers = 0
        self._active_media_tasks = set()
        self._deferred_dc_resets = set()
        self._last_dc_reset_ts = {}
        self._retired_sessions = []
        self._media_session_pool = {}
        self._dc_auth_keys = {}
        self._dc_auth_locks = {}
        self._dc_warmup_tasks = {}
        self._dc_getfile_cooldown = {}
        self._dc_getfile_pace = {}
        self._dc_getfile_last_launch = {}
        self._dc_getfile_locks = {}
        self._pool_lock = asyncio.Lock()
        self._pyrospeed_enabled = False
        self._stopping = False
        try:
            import pyrospeed
            if hasattr(pyrospeed, "install"):
                pyrospeed.install(self)
                self._pyrospeed_enabled = True
            elif hasattr(pyrospeed, "patch"):
                pyrospeed.patch(self)
                self._pyrospeed_enabled = True
        except Exception:
            self._pyrospeed_enabled = False

    async def _stop_session_safely(self, sess):
        if sess is None:
            return
        try:
            stop_fn = getattr(sess, "stop", None)
            if callable(stop_fn):
                res = stop_fn()
                if asyncio.iscoroutine(res):
                    await asyncio.wait_for(res, timeout=5.0)
        except Exception:
            pass

    async def _drain_retired_sessions(self, dc_id=None, force: bool = False):
        if not self._retired_sessions:
            return
        remaining = []
        for r_dc, r_sess in list(self._retired_sessions):
            active_cnt = self._active_media_ops.get(r_dc, 0) + self._active_transfers
            if force or (active_cnt <= 0 and (dc_id is None or r_dc == dc_id)):
                await self._stop_session_safely(r_sess)
            else:
                remaining.append((r_dc, r_sess))
        self._retired_sessions = remaining

    async def reset_media_sessions(self, dc_id=None, force: bool = False):
        if self._stopping and not force:
            return
        async with self._dc_auth_lock:
            media_sessions = getattr(self, "media_sessions", None)
            if not isinstance(media_sessions, dict) or not media_sessions:
                await self._drain_retired_sessions(dc_id=dc_id, force=force)
                return
            now_m = time.monotonic()
            keys = [dc_id] if (dc_id is not None and dc_id in media_sessions) else list(media_sessions.keys())
            for k in keys:
                if not force and (now_m - self._last_dc_reset_ts.get(k, 0.0)) < 8.0:
                    continue
                active_cnt = self._active_media_ops.get(k, 0) + self._active_transfers
                if active_cnt > 0 and not force:
                    self._deferred_dc_resets.add(k)
                    continue
                sess = media_sessions.pop(k, None)
                self._deferred_dc_resets.discard(k)
                if sess is not None:
                    self._last_dc_reset_ts[k] = now_m
                    await self._stop_session_safely(sess)
            await self._drain_retired_sessions(dc_id=dc_id, force=force)

    async def download_media(self, *args, **kwargs):
        if self._stopping or not getattr(self, "is_connected", True):
            raise ConnectionError("Client session is stopping or disconnected")
        cur_task = asyncio.current_task()
        if cur_task is not None:
            self._active_media_tasks.add(cur_task)
        self._active_transfers += 1
        try:
            rate_limit_manager.assert_circuit_closed(endpoint="download_media")
            for _fw_try in range(2):
                try:
                    return await super().download_media(*args, **kwargs)
                except FloodWait as e:
                    if not await pro_floodwait_sleep(
                        int(getattr(e, "value", 1) or 1),
                        "download_media",
                        attempt=_fw_try,
                        endpoint="download_media",
                    ):
                        raise
            raise RuntimeError("download_media exhausted retries")
        finally:
            self._active_transfers = max(0, self._active_transfers - 1)
            if cur_task is not None:
                self._active_media_tasks.discard(cur_task)
            if self._active_transfers == 0 and not self._stopping:
                if self._deferred_dc_resets:
                    for pending_dc in list(self._deferred_dc_resets):
                        await self.reset_media_sessions(dc_id=pending_dc, force=False)
                if self._retired_sessions:
                    await self._drain_retired_sessions(force=False)

    async def _parallel_save_big_file(self, path, file_id=None, progress=None, progress_args=()):
        import os as _os
        import math as _math
        import secrets as _secrets
        from pyrogram.raw.functions.upload import SaveBigFilePart
        from pyrogram.raw.types import InputFileBig

        if not isinstance(path, (str, _os.PathLike)) or not _os.path.exists(path):
            return None
        file_size = _os.path.getsize(path)
        if file_size < 10 * 1024 * 1024:
            return None
        dc_id = await self.storage.dc_id()
        rate_limit_manager.assert_circuit_closed(endpoint=f"dc:{dc_id}")
        pool = await self._get_parallel_media_sessions(dc_id, pool_size=4)
        if not pool:
            return None

        part_size = 512 * 1024
        total_parts = int(_math.ceil(file_size / part_size))
        fid = int(file_id) if file_id else int.from_bytes(_secrets.token_bytes(8), "big", signed=True)
        file_name = _os.path.basename(str(path))
        uploaded_bytes = 0
        workers = min(8, len(pool) * 2)
        sem = asyncio.Semaphore(workers)

        async def _upload_part(part_idx: int, chunk: bytes):
            nonlocal uploaded_bytes
            slot_idx = part_idx % len(pool)
            async with sem:
                for _attempt in range(3):
                    rate_limit_manager.assert_circuit_closed(endpoint=f"dc:{dc_id}")
                    cur_pool = self._media_session_pool.get(dc_id) or pool
                    entry = cur_pool[slot_idx % len(cur_pool)]
                    sess, sess_sem = entry if isinstance(entry, tuple) else (entry, sem)
                    try:
                        async with sess_sem:
                            await sess.invoke(
                                SaveBigFilePart(
                                    file_id=fid,
                                    file_part=part_idx,
                                    file_total_parts=total_parts,
                                    bytes=chunk,
                                ),
                                retries=2,
                                timeout=25,
                                sleep_threshold=-1,
                            )
                        uploaded_bytes += len(chunk)
                        if callable(progress):
                            try:
                                r = progress(min(uploaded_bytes, file_size), file_size, *(progress_args or ()))
                                if asyncio.iscoroutine(r):
                                    await r
                            except Exception:
                                pass
                        return
                    except FloodWait as e:
                        _fw_s = max(1, int(getattr(e, "value", 1) or 1))
                        if not await pro_floodwait_sleep(
                            _fw_s,
                            f"parallel_save_big_file(dc={dc_id})",
                            attempt=_attempt,
                            endpoint=f"dc:{dc_id}",
                        ):
                            raise
                    except Exception as exc:
                        err_s = f"{type(exc).__name__} {exc}".lower()
                        if any(k in err_s for k in ("auth_key", "authkey", "404", "session stopped", "connection", "reset", "timeout", "broken", "closed")):
                            await self._replace_dead_pool_session(dc_id, slot_idx % len(cur_pool), sess)
                        if _attempt >= 2:
                            raise

        in_flight = set()
        def _open_rb():
            return open(path, "rb", buffering=4 * 1024 * 1024)
        fp = await asyncio.to_thread(_open_rb)
        try:
            for part_idx in range(total_parts):
                if self._stopping:
                    raise ConnectionError("Client session is stopping")
                chunk = await asyncio.to_thread(fp.read, part_size)
                if not chunk:
                    break
                task = asyncio.create_task(_upload_part(part_idx, chunk))
                in_flight.add(task)
                if len(in_flight) >= workers * 2:
                    done, in_flight = await asyncio.wait(in_flight, return_when=asyncio.FIRST_COMPLETED)
                    for d in done:
                        d.result()
        finally:
            await asyncio.to_thread(fp.close)
        if in_flight:
            results = await asyncio.gather(*in_flight, return_exceptions=True)
            for r in results:
                if isinstance(r, BaseException):
                    raise r
        return InputFileBig(id=fid, parts=total_parts, name=file_name)

    async def save_file(self, *args, **kwargs):
        if self._stopping or not getattr(self, "is_connected", True):
            raise ConnectionError("Client session is stopping or disconnected")
        cur_task = asyncio.current_task()
        if cur_task is not None:
            self._active_media_tasks.add(cur_task)
        self._active_transfers += 1
        try:
            path_arg = args[0] if args else kwargs.get("path")
            if not self._pyrospeed_enabled and path_arg and kwargs.get("file_part", 0) == 0:
                try:
                    fast_res = await self._parallel_save_big_file(
                        path_arg,
                        file_id=kwargs.get("file_id"),
                        progress=kwargs.get("progress"),
                        progress_args=kwargs.get("progress_args", ()),
                    )
                    if fast_res is not None:
                        return fast_res
                except asyncio.CancelledError:
                    raise
                except Exception:
                    pass
            rate_limit_manager.assert_circuit_closed(endpoint="save_file")
            for _fw_try in range(2):
                try:
                    return await super().save_file(*args, **kwargs)
                except FloodWait as e:
                    if not await pro_floodwait_sleep(
                        int(getattr(e, "value", 1) or 1),
                        "save_file",
                        attempt=_fw_try,
                        endpoint="save_file",
                    ):
                        raise
            raise RuntimeError("save_file exhausted retries")
        finally:
            self._active_transfers = max(0, self._active_transfers - 1)
            if cur_task is not None:
                self._active_media_tasks.discard(cur_task)
            if self._active_transfers == 0 and not self._stopping:
                if self._deferred_dc_resets:
                    for pending_dc in list(self._deferred_dc_resets):
                        await self.reset_media_sessions(dc_id=pending_dc, force=False)
                if self._retired_sessions:
                    await self._drain_retired_sessions(force=False)

    def _resolve_target_dc(self, file_id):
        dc = getattr(file_id, "dc_id", None)
        if dc is not None:
            return dc
        if isinstance(file_id, str) and file_id:
            try:
                from pyrogram.file_id import FileId
                decoded = FileId.decode(file_id)
                return getattr(decoded, "dc_id", None)
            except Exception:
                return None
        return None

    async def get_file(self, *args, **kwargs):
        if self._stopping or not getattr(self, "is_connected", True):
            raise ConnectionError("Client session is stopping or disconnected")
        file_id = args[0] if args else kwargs.get("file_id")
        target_dc = self._resolve_target_dc(file_id)
        dc_key = target_dc if target_dc is not None else 0
        rate_limit_manager.assert_circuit_closed(endpoint=f"dc:{dc_key}")
        cur_task = asyncio.current_task()
        if cur_task is not None:
            self._active_media_tasks.add(cur_task)
        self._active_media_ops[dc_key] = self._active_media_ops.get(dc_key, 0) + 1
        try:
            for attempt in range(2):
                if self._stopping or not getattr(self, "is_connected", True):
                    raise ConnectionError("Client session is stopping or disconnected")
                yielded_any = False
                gen = None
                first_chunk = None
                try:
                    media_sessions = getattr(self, "media_sessions", None)
                    needs_init = isinstance(media_sessions, dict) and (target_dc is None or target_dc not in media_sessions)
                    if needs_init:
                        dc_init_lock = self._dc_auth_locks.setdefault(dc_key, asyncio.Lock())
                        async with dc_init_lock:
                            media_sessions = getattr(self, "media_sessions", None)
                            still_missing = isinstance(media_sessions, dict) and (target_dc is None or target_dc not in media_sessions)
                            gen = super().get_file(*args, **kwargs)
                            if still_missing:
                                try:
                                    first_chunk = await gen.__anext__()
                                except StopAsyncIteration:
                                    return
                    else:
                        gen = super().get_file(*args, **kwargs)

                    if first_chunk is not None:
                        yielded_any = True
                        yield first_chunk
                    async for chunk in gen:
                        if self._stopping:
                            return
                        yielded_any = True
                        yield chunk
                    return
                except asyncio.CancelledError:
                    raise
                except FloodWait as e:
                    if not await pro_floodwait_sleep(
                        int(getattr(e, "value", 1) or 1),
                        "get_file",
                        attempt=attempt,
                        endpoint=f"dc:{dc_key}",
                    ):
                        raise
                    if not yielded_any and attempt < 1:
                        continue
                    raise
                except Exception as exc:
                    if self._stopping:
                        raise
                    err_txt = f"{type(exc).__name__} {exc}".upper()
                    is_auth_err = (
                        "AUTH_BYTES_INVALID" in err_txt
                        or "AUTHBYTESINVALID" in err_txt
                        or "AUTH_KEY_UNREGISTERED" in err_txt
                    )
                    is_session_stopped = (
                        "SESSION STOPPED" in err_txt
                        or "CLIENT HAS NOT BEEN STARTED" in err_txt
                        or "CONNECTION" in err_txt
                    )
                    if (is_auth_err or is_session_stopped) and not yielded_any and attempt < 1:
                        if is_auth_err:
                            await self.reset_media_sessions(dc_id=target_dc)
                        continue
                    raise
                finally:
                    if gen is not None:
                        aclose = getattr(gen, "aclose", None)
                        if callable(aclose):
                            try:
                                await aclose()
                            except Exception:
                                pass
        finally:
            if cur_task is not None:
                self._active_media_tasks.discard(cur_task)
            cur = self._active_media_ops.get(dc_key, 1) - 1
            if cur <= 0:
                self._active_media_ops.pop(dc_key, None)
                if not self._stopping:
                    if dc_key in self._deferred_dc_resets:
                        await self.reset_media_sessions(dc_id=dc_key, force=False)
                    if self._retired_sessions:
                        await self._drain_retired_sessions(dc_id=dc_key, force=False)
            else:
                self._active_media_ops[dc_key] = cur

    async def _ensure_dc_auth_key(self, dc_id: int):
        own_dc = await self.storage.dc_id()
        is_test = await self.storage.test_mode()
        if dc_id == own_dc:
            return await self.storage.auth_key(), is_test, False
        cached_key = self._dc_auth_keys.get(dc_id)
        if cached_key:
            return cached_key, is_test, False
        dc_lock = self._dc_auth_locks.setdefault(dc_id, asyncio.Lock())
        async with dc_lock:
            cached_key = self._dc_auth_keys.get(dc_id)
            if cached_key:
                return cached_key, is_test, False
            from pyrogram.session import Auth
            auth_key = await Auth(self, dc_id, is_test).create()
            self._dc_auth_keys[dc_id] = auth_key
            return auth_key, is_test, True

    async def _create_single_media_session(self, dc_id: int, force_new_key: bool = False):
        from pyrogram.session import Session
        from pyrogram.raw.functions.auth import ExportAuthorization, ImportAuthorization
        if force_new_key:
            self._dc_auth_keys.pop(dc_id, None)
        auth_key, is_test, need_import = await self._ensure_dc_auth_key(dc_id)
        s = Session(self, dc_id, auth_key, is_test, is_media=True)
        await s.start()
        if need_import:
            exported = await self.invoke(ExportAuthorization(dc_id=dc_id))
            await s.invoke(ImportAuthorization(id=exported.id, bytes=exported.bytes))
        return s

    async def _replace_dead_pool_session(self, dc_id: int, slot_idx: int, dead_sess):
        async with self._pool_lock:
            pool = self._media_session_pool.get(dc_id)
            if not pool or slot_idx >= len(pool):
                return None
            if pool[slot_idx][0] is not dead_sess:
                return pool[slot_idx]
            await self._stop_session_safely(dead_sess)
            try:
                fresh = await self._create_single_media_session(dc_id, force_new_key=True)
                entry = (fresh, asyncio.Semaphore(4))
                pool[slot_idx] = entry
                return entry
            except Exception:
                return None

    async def _expand_media_pool_bg(self, dc_id: int, target_size: int):
        try:
            async with self._pool_lock:
                sessions = list(self._media_session_pool.get(dc_id) or [])
                needed = target_size - len(sessions)
                if needed <= 0:
                    return
                created = await asyncio.gather(
                    *(self._create_single_media_session(dc_id) for _ in range(needed)),
                    return_exceptions=True,
                )
                for item in created:
                    if not isinstance(item, BaseException) and item is not None:
                        sessions.append((item, asyncio.Semaphore(4)))
                if sessions:
                    self._media_session_pool[dc_id] = sessions
        except Exception:
            pass
        finally:
            self._dc_warmup_tasks.pop(dc_id, None)

    async def _get_parallel_media_sessions(self, dc_id: int, pool_size: int = 6):
        pool_size = max(1, min(8, int(pool_size or 6)))
        existing = self._media_session_pool.get(dc_id)
        if existing and len(existing) >= pool_size:
            return existing
        if existing and len(existing) >= 1:
            if dc_id not in self._dc_warmup_tasks:
                self._dc_warmup_tasks[dc_id] = asyncio.create_task(self._expand_media_pool_bg(dc_id, pool_size))
            return existing
        async with self._pool_lock:
            existing = self._media_session_pool.get(dc_id)
            if existing and len(existing) >= 1:
                return existing
            sessions = []
            first = await self._create_single_media_session(dc_id)
            if first is not None:
                sessions.append((first, asyncio.Semaphore(4)))
                self._media_session_pool[dc_id] = sessions
                if pool_size > 1 and dc_id not in self._dc_warmup_tasks:
                    self._dc_warmup_tasks[dc_id] = asyncio.create_task(self._expand_media_pool_bg(dc_id, pool_size))
            return sessions

    async def _close_media_session_pool(self):
        async with self._pool_lock:
            for sess_list in list(self._media_session_pool.values()):
                for item in sess_list:
                    s = item[0] if isinstance(item, tuple) else item
                    await self._stop_session_safely(s)
            self._media_session_pool.clear()

    async def get_chat_fast(self, chat_id, ttl: float = 120.0):
        from plugins.core_utils import fast_cached_get_chat
        return await fast_cached_get_chat(self, chat_id, ttl=ttl)

    async def get_chat_member_fast(self, chat_id, user_id, ttl: float = 60.0):
        from plugins.core_utils import fast_cached_get_chat_member
        return await fast_cached_get_chat_member(self, chat_id, user_id, ttl=ttl)

    async def _wait_dc_getfile_slot(self, dc_id: int, slot_idx: int = 0) -> None:
        rate_limit_manager.assert_circuit_closed(endpoint=f"dc:{dc_id}")
        dc_lock = self._dc_getfile_locks.setdefault(dc_id, asyncio.Lock())
        async with dc_lock:
            now = time.monotonic()
            cd_until = self._dc_getfile_cooldown.get(dc_id, 0.0)
            if cd_until > now:
                wait_cd = (cd_until - now) + (slot_idx % 4) * 0.06
                if wait_cd > 20.0:
                    rate_limit_manager.open_circuit(endpoint=f"dc:{dc_id}", wait_s=wait_cd, reason="dc_getfile_cooldown")
                    raise FloodWait(value=max(1, int(wait_cd) + 1))
                await asyncio.sleep(wait_cd)
                now = time.monotonic()
            pace = self._dc_getfile_pace.get(dc_id, 0.008)
            last_ts = self._dc_getfile_last_launch.get(dc_id, 0.0)
            gap = (last_ts + pace) - now
            if gap > 0:
                await asyncio.sleep(min(gap, 0.5))
                now = time.monotonic()
            self._dc_getfile_last_launch[dc_id] = now

    def _record_dc_getfile_floodwait(self, dc_id: int, wait_s: float) -> None:
        now = time.monotonic()
        eff_wait = max(1.0, float(wait_s))
        self._dc_getfile_cooldown[dc_id] = max(
            self._dc_getfile_cooldown.get(dc_id, 0.0),
            now + eff_wait + 0.15,
        )
        if eff_wait > 20.0:
            rate_limit_manager.open_circuit(endpoint=f"dc:{dc_id}", wait_s=eff_wait, reason="dc_getfile_long_floodwait")
        cur_pace = self._dc_getfile_pace.get(dc_id, 0.025)
        self._dc_getfile_pace[dc_id] = min(0.35, max(0.10, cur_pace * 1.6))

    def _record_dc_getfile_success(self, dc_id: int) -> None:
        cur_pace = self._dc_getfile_pace.get(dc_id, 0.025)
        if cur_pace > 0.025:
            self._dc_getfile_pace[dc_id] = max(0.025, cur_pace * 0.92)

    async def parallel_get_file(self, file_id, offset_chunk: int = 0, chunk_count: int = 1, chunk_size: int = 1024 * 1024, concurrency: int = 8):
        if self._stopping or not getattr(self, "is_connected", True):
            raise ConnectionError("Client session is stopping or disconnected")
        chunk_count = max(1, int(chunk_count or 1))
        try:
            from pyrogram.file_id import FileId, FileType
            from pyrogram.raw.functions.upload import GetFile
            from pyrogram.raw.types import InputDocumentFileLocation, InputPhotoFileLocation
            decoded = file_id if isinstance(file_id, FileId) else FileId.decode(file_id)
            dc_id = getattr(decoded, "dc_id", None)
            if dc_id is None:
                raise ValueError("Missing dc_id")
            if decoded.file_type in (FileType.PHOTO, FileType.THUMBNAIL, FileType.CHAT_PHOTO):
                location = InputPhotoFileLocation(
                    id=decoded.media_id,
                    access_hash=decoded.access_hash,
                    file_reference=decoded.file_reference,
                    thumb_size=decoded.thumbnail_size or "",
                )
            else:
                location = InputDocumentFileLocation(
                    id=decoded.media_id,
                    access_hash=decoded.access_hash,
                    file_reference=decoded.file_reference,
                    thumb_size=decoded.thumbnail_size or "",
                )
            target_pool = max(1, min(int(concurrency or 10), 10))
            pool = await self._get_parallel_media_sessions(dc_id, pool_size=target_pool)
            if not pool:
                raise RuntimeError("No media pool sessions")
        except Exception:
            async for chunk in self.get_file(file_id, limit=chunk_count, offset=offset_chunk):
                yield chunk
            return

        workers = max(1, min(int(concurrency or 8), len(pool) * 2, 10, chunk_count))
        sem = asyncio.Semaphore(workers)

        async def _fetch_one(idx: int) -> bytes:
            byte_offset = (offset_chunk + idx) * chunk_size
            slot_idx = idx % len(pool)
            async with sem:
                for _attempt in range(4):
                    cur_pool = self._media_session_pool.get(dc_id) or pool
                    entry = cur_pool[slot_idx % len(cur_pool)]
                    sess, sess_sem = entry if isinstance(entry, tuple) else (entry, sem)
                    try:
                        await self._wait_dc_getfile_slot(dc_id, slot_idx)
                        async with sess_sem:
                            res = await sess.invoke(
                                GetFile(location=location, offset=byte_offset, limit=chunk_size),
                                retries=2,
                                timeout=20,
                                sleep_threshold=-1,
                            )
                        self._record_dc_getfile_success(dc_id)
                        return getattr(res, "bytes", b"") or b""
                    except FloodWait as e:
                        _fw_s = max(1, int(getattr(e, "value", 1) or 1))
                        self._record_dc_getfile_floodwait(dc_id, _fw_s)
                        if not await pro_floodwait_sleep(
                            _fw_s,
                            f"parallel_get_file(dc={dc_id})",
                            attempt=_attempt,
                            endpoint=f"dc:{dc_id}",
                        ):
                            raise
                    except Exception as exc:
                        err_s = f"{type(exc).__name__} {exc}".lower()
                        if "file_reference" in err_s:
                            raise
                        if any(k in err_s for k in ("auth_key", "authkey", "auth_bytes", "404", "session stopped", "broken", "closed")):
                            await self._replace_dead_pool_session(dc_id, slot_idx % len(cur_pool), sess)
                        if _attempt >= 3:
                            raise
            return b""

        window = min(14, max(workers + 4, 8))
        idx = 0
        pending = {}
        next_to_schedule = 0
        while idx < chunk_count:
            while next_to_schedule < chunk_count and len(pending) < window:
                pending[next_to_schedule] = asyncio.create_task(_fetch_one(next_to_schedule))
                next_to_schedule += 1
            task = pending.pop(idx)
            try:
                data = await task
            except Exception as task_exc:
                for p in pending.values():
                    p.cancel()
                if pending:
                    await asyncio.gather(*pending.values(), return_exceptions=True)
                if "file_reference" in f"{type(task_exc).__name__} {task_exc}".lower():
                    raise
                async for fallback_chunk in self.get_file(file_id, limit=chunk_count - idx, offset=offset_chunk + idx):
                    yield fallback_chunk
                return
            if not data:
                for p in pending.values():
                    p.cancel()
                if pending:
                    await asyncio.gather(*pending.values(), return_exceptions=True)
                return
            yield data
            if len(data) < chunk_size:
                for p in pending.values():
                    p.cancel()
                if pending:
                    await asyncio.gather(*pending.values(), return_exceptions=True)
                return
            idx += 1

    def load_plugins(self):
        if not self.plugins or not self.plugins.get("enabled", True):
            return
        root = self.plugins.get("root", "")
        if not root:
            return
        include = set(self.plugins.get("include", []) or [])
        exclude = set(self.plugins.get("exclude", []) or [])
        root_path = Path(root.replace(".", "/"))
        if not root_path.exists():
            return
        registered = set()
        loaded_modules = 0
        loaded_handlers = 0
        for path in sorted(root_path.rglob("*.py")):
            if path.name.startswith("_"):
                continue
            rel_mod = ".".join(path.relative_to(root_path).with_suffix("").parts)
            if include and rel_mod not in include:
                continue
            if exclude and rel_mod in exclude:
                continue
            module_path = f"{root}.{rel_mod}"
            try:
                module = importlib.import_module(module_path)
            except Exception as exc:
                continue
            loaded_modules += 1
            for obj in list(vars(module).values()):
                if not callable(obj):
                    continue
                target_handlers = getattr(obj, "handlers", None)
                if not isinstance(target_handlers, (list, tuple)):
                    continue
                for item in target_handlers:
                    if not isinstance(item, tuple) or len(item) != 2:
                        continue
                    handler, group = item
                    if not isinstance(handler, Handler) or not isinstance(group, int):
                        continue
                    dedup_key = (id(handler), group)
                    if dedup_key in registered:
                        continue
                    registered.add(dedup_key)
                    self.add_handler(handler, group)
                    loaded_handlers += 1

    def add_handler(self, handler, group: int = 0):
        if hasattr(handler, "callback") and callable(handler.callback):
            handler.callback = _wrap_handler_with_auto_cache(handler.callback)
        return super().add_handler(handler, group=group)

    async def invoke(self, query, *args, retries: int = 4, timeout: float = 20, sleep_threshold: float = None, **kwargs):
        if self._stopping:
            raise ConnectionError("Client session is stopping")
        rpc_name = type(query).__name__
        target_chat_id = _extract_peer_chat_id(query)
        rate_limit_manager.assert_circuit_closed(chat_id=target_chat_id, endpoint=rpc_name)

        if rpc_name in _PACED_RPC_NAMES:
            await rate_limit_manager.wait_for_write_slot(
                rpc_name=rpc_name,
                chat_id=target_chat_id,
                is_edit=(rpc_name == "EditMessage"),
                is_optional_progress=False,
            )

        invoke_kwargs = dict(kwargs)
        if not args:
            invoke_kwargs["retries"] = retries
            invoke_kwargs["timeout"] = timeout
            invoke_kwargs["sleep_threshold"] = -1
        fw_attempt = 0
        for attempt in range(4):
            if self._stopping:
                raise ConnectionError("Client session is stopping")
            rate_limit_manager.assert_circuit_closed(chat_id=target_chat_id, endpoint=rpc_name)
            try:
                res = await super().invoke(query, *args, **invoke_kwargs)
                rate_limit_manager.record_rpc_success()
                return res
            except MessageNotModified:
                rate_limit_manager.record_rpc_success()
                raise
            except FloodWait as fw:
                wait_s = _flood_wait_seconds(fw)
                can_retry = await pro_floodwait_sleep(
                    wait_s,
                    f"MMWProBot.invoke({rpc_name})",
                    chat_id=target_chat_id,
                    attempt=fw_attempt,
                    endpoint=rpc_name,
                )
                fw_attempt += 1
                if not can_retry or attempt >= 3:
                    raise
                continue
            except (TimeoutError, asyncio.TimeoutError, ConnectionError, OSError, TypeError) as net_err:
                if self._stopping:
                    raise
                err_s = f"{type(net_err).__name__} {net_err}".lower()
                if isinstance(net_err, TypeError) and not any(k in err_s for k in ("nontype", "iterable", "none", "tcptransport", "closed", "savebigfilepart")):
                    raise
                if "session stopped" in err_s and attempt >= 2:
                    raise
                if any(k in err_s for k in ("auth_bytes_invalid", "authbytesinvalid", "auth_key_unregistered")):
                    try:
                        await self.reset_media_sessions()
                    except Exception:
                        pass
                if attempt >= 3:
                    raise
                continue

    def _prepare_animated_text_kwargs(self, value, kwargs: dict, entities_key: str = "entities"):
        try:
            from plugins.custom_emoji_system import prepare_message_custom_emojis
            return prepare_message_custom_emojis(value, kwargs, entities_key=entities_key)
        except Exception:
            return value, False, {"orig_text": value, "entities_key": entities_key}

    @staticmethod
    def _should_retry_custom_emoji_fallback(exc: BaseException, changed: bool, kwargs: dict) -> bool:
        try:
            from plugins.custom_emoji_system import is_custom_emoji_error, note_custom_emoji_rejection
            if is_custom_emoji_error(exc):
                note_custom_emoji_rejection(exc)
                return changed or (kwargs.get("reply_markup") is not None)
        except Exception:
            pass
        return False

    async def _rpc_with_floodwait_sleep(self, fn, label: str, chat_id: Any = 0, max_retries: int = 2):
        from pyrogram.errors import FloodWait as _FW
        from plugins.core_utils import pro_floodwait_sleep as _fw_sleep, rate_limit_manager as _rlm
        cid = int(chat_id) if isinstance(chat_id, int) else 0
        if _rlm.is_circuit_open(chat_id=cid, endpoint=label):
            raise _FW(value=max(1, int(_rlm.circuit_remaining(chat_id=cid, endpoint=label)) + 1))
        if _rlm.is_in_cooldown(cid, endpoint=label):
            raise _FW(value=max(1, int(_rlm.active_cooldown_seconds(cid, endpoint=label)) + 1))
        for attempt in range(max_retries):
            try:
                return await fn()
            except _FW as fw:
                wait_s = max(1, int(getattr(fw, "value", getattr(fw, "x", 5)) or 5))
                if attempt == 0 and await _fw_sleep(wait_s, label, chat_id=cid, attempt=attempt, endpoint=label):
                    continue
                raise

    async def send_message(self, chat_id, text, *args, **kwargs):
        text, changed, rollback = self._prepare_animated_text_kwargs(text, kwargs, "entities")
        try:
            return await self._rpc_with_floodwait_sleep(
                lambda: super(MMWProBot, self).send_message(chat_id, text, *args, **kwargs),
                "send_message",
                chat_id=chat_id,
            )
        except Exception as exc:
            if self._should_retry_custom_emoji_fallback(exc, changed, kwargs):
                from plugins.custom_emoji_system import restore_message_fallback
                orig_text = restore_message_fallback(kwargs, rollback)
                return await self._rpc_with_floodwait_sleep(
                    lambda: super(MMWProBot, self).send_message(chat_id, orig_text, *args, **kwargs),
                    "send_message",
                    chat_id=chat_id,
                )
            raise

    async def edit_message_text(self, chat_id, message_id, text, *args, **kwargs):
        text, changed, rollback = self._prepare_animated_text_kwargs(text, kwargs, "entities")
        try:
            return await self._rpc_with_floodwait_sleep(
                lambda: super(MMWProBot, self).edit_message_text(chat_id, message_id, text, *args, **kwargs),
                "edit_message_text",
                chat_id=chat_id,
            )
        except Exception as exc:
            if self._should_retry_custom_emoji_fallback(exc, changed, kwargs):
                from plugins.custom_emoji_system import restore_message_fallback
                orig_text = restore_message_fallback(kwargs, rollback)
                return await self._rpc_with_floodwait_sleep(
                    lambda: super(MMWProBot, self).edit_message_text(chat_id, message_id, orig_text, *args, **kwargs),
                    "edit_message_text",
                    chat_id=chat_id,
                )
            raise

    async def edit_message_caption(self, chat_id, message_id, caption="", *args, **kwargs):
        caption, changed, rollback = self._prepare_animated_text_kwargs(caption, kwargs, "caption_entities")
        try:
            return await self._rpc_with_floodwait_sleep(
                lambda: super(MMWProBot, self).edit_message_caption(chat_id, message_id, caption, *args, **kwargs),
                "edit_message_caption",
                chat_id=chat_id,
            )
        except Exception as exc:
            if self._should_retry_custom_emoji_fallback(exc, changed, kwargs):
                from plugins.custom_emoji_system import restore_message_fallback
                orig_cap = restore_message_fallback(kwargs, rollback)
                return await self._rpc_with_floodwait_sleep(
                    lambda: super(MMWProBot, self).edit_message_caption(chat_id, message_id, orig_cap, *args, **kwargs),
                    "edit_message_caption",
                    chat_id=chat_id,
                )
            raise

    async def send_photo(self, chat_id, photo, caption="", *args, **kwargs):
        caption, changed, rollback = self._prepare_animated_text_kwargs(caption, kwargs, "caption_entities")
        try:
            return await self._rpc_with_floodwait_sleep(
                lambda: super(MMWProBot, self).send_photo(chat_id, photo, caption, *args, **kwargs),
                "send_photo",
                chat_id=chat_id,
            )
        except Exception as exc:
            if self._should_retry_custom_emoji_fallback(exc, changed, kwargs):
                from plugins.custom_emoji_system import restore_message_fallback
                orig_cap = restore_message_fallback(kwargs, rollback)
                return await self._rpc_with_floodwait_sleep(
                    lambda: super(MMWProBot, self).send_photo(chat_id, photo, orig_cap, *args, **kwargs),
                    "send_photo",
                    chat_id=chat_id,
                )
            raise

    async def send_video(self, chat_id, video, caption="", *args, **kwargs):
        caption, changed, rollback = self._prepare_animated_text_kwargs(caption, kwargs, "caption_entities")
        try:
            return await self._rpc_with_floodwait_sleep(
                lambda: super(MMWProBot, self).send_video(chat_id, video, caption, *args, **kwargs),
                "send_video",
                chat_id=chat_id,
            )
        except Exception as exc:
            if self._should_retry_custom_emoji_fallback(exc, changed, kwargs):
                from plugins.custom_emoji_system import restore_message_fallback
                orig_cap = restore_message_fallback(kwargs, rollback)
                return await self._rpc_with_floodwait_sleep(
                    lambda: super(MMWProBot, self).send_video(chat_id, video, orig_cap, *args, **kwargs),
                    "send_video",
                    chat_id=chat_id,
                )
            raise

    async def send_document(self, chat_id, document, *args, **kwargs):
        orig_cap = kwargs.get("caption", "")
        changed = False
        rollback = {"orig_text": orig_cap, "entities_key": "caption_entities"}
        if isinstance(orig_cap, str) and orig_cap:
            new_cap, changed, rollback = self._prepare_animated_text_kwargs(orig_cap, kwargs, "caption_entities")
            if changed:
                kwargs["caption"] = new_cap
        try:
            return await self._rpc_with_floodwait_sleep(
                lambda: super(MMWProBot, self).send_document(chat_id, document, *args, **kwargs),
                "send_document",
                chat_id=chat_id,
            )
        except Exception as exc:
            if self._should_retry_custom_emoji_fallback(exc, changed, kwargs):
                from plugins.custom_emoji_system import restore_message_fallback
                kwargs["caption"] = restore_message_fallback(kwargs, rollback)
                return await self._rpc_with_floodwait_sleep(
                    lambda: super(MMWProBot, self).send_document(chat_id, document, *args, **kwargs),
                    "send_document",
                    chat_id=chat_id,
                )
            raise

    async def send_audio(self, chat_id, audio, caption="", *args, **kwargs):
        caption, changed, rollback = self._prepare_animated_text_kwargs(caption, kwargs, "caption_entities")
        try:
            return await self._rpc_with_floodwait_sleep(
                lambda: super(MMWProBot, self).send_audio(chat_id, audio, caption, *args, **kwargs),
                "send_audio",
                chat_id=chat_id,
            )
        except Exception as exc:
            if self._should_retry_custom_emoji_fallback(exc, changed, kwargs):
                from plugins.custom_emoji_system import restore_message_fallback
                orig_cap = restore_message_fallback(kwargs, rollback)
                return await self._rpc_with_floodwait_sleep(
                    lambda: super(MMWProBot, self).send_audio(chat_id, audio, orig_cap, *args, **kwargs),
                    "send_audio",
                    chat_id=chat_id,
                )
            raise

    async def send_animation(self, chat_id, animation, caption="", *args, **kwargs):
        caption, changed, rollback = self._prepare_animated_text_kwargs(caption, kwargs, "caption_entities")
        try:
            return await self._rpc_with_floodwait_sleep(
                lambda: super(MMWProBot, self).send_animation(chat_id, animation, caption, *args, **kwargs),
                "send_animation",
                chat_id=chat_id,
            )
        except Exception as exc:
            if self._should_retry_custom_emoji_fallback(exc, changed, kwargs):
                from plugins.custom_emoji_system import restore_message_fallback
                orig_cap = restore_message_fallback(kwargs, rollback)
                return await self._rpc_with_floodwait_sleep(
                    lambda: super(MMWProBot, self).send_animation(chat_id, animation, orig_cap, *args, **kwargs),
                    "send_animation",
                    chat_id=chat_id,
                )
            raise

    async def copy_message(self, chat_id, from_chat_id, message_id, *args, **kwargs):
        return await self._rpc_with_floodwait_sleep(
            lambda: super(MMWProBot, self).copy_message(chat_id, from_chat_id, message_id, *args, **kwargs),
            "copy_message",
            chat_id=chat_id,
        )

    async def delete_messages(self, chat_id, message_ids, *args, **kwargs):
        return await self._rpc_with_floodwait_sleep(
            lambda: super(MMWProBot, self).delete_messages(chat_id, message_ids, *args, **kwargs),
            "delete_messages",
            chat_id=chat_id,
        )

    async def ban_chat_member(self, chat_id, user_id, *args, **kwargs):
        return await self._rpc_with_floodwait_sleep(
            lambda: super(MMWProBot, self).ban_chat_member(chat_id, user_id, *args, **kwargs),
            "ban_chat_member",
            chat_id=chat_id,
        )

    async def unban_chat_member(self, chat_id, user_id, *args, **kwargs):
        return await self._rpc_with_floodwait_sleep(
            lambda: super(MMWProBot, self).unban_chat_member(chat_id, user_id, *args, **kwargs),
            "unban_chat_member",
            chat_id=chat_id,
        )

    async def send_poll(self, chat_id: Union[int, str], question: str, options: list, *args, **kwargs):
        norm_opts = []
        try:
            from pyrogram.types import InputPollOption
            has_ipo = True
        except ImportError:
            InputPollOption = None
            has_ipo = False

        class _CompatPollOption(str):
            def __new__(cls, val: str):
                obj = super().__new__(cls, str(val))
                obj.text = str(val)
                obj.entities = []
                obj.parse_mode = None
                return obj

        for opt in (options or []):
            if isinstance(opt, str):
                norm_opts.append(InputPollOption(text=opt) if has_ipo else _CompatPollOption(opt))
            else:
                norm_opts.append(opt)
        try:
            return await super().send_poll(chat_id, question, norm_opts, *args, **kwargs)
        except (AttributeError, TypeError):
            fallback_opts = [_CompatPollOption(getattr(o, "text", str(o))) for o in (options or [])]
            return await super().send_poll(chat_id, question, fallback_opts, *args, **kwargs)

    async def start(self):
        t0 = time.perf_counter()
        await db.ensure_indexes()
        b_users, b_chats = await db.get_banned()
        temp.BANNED_USERS = b_users
        temp.BANNED_CHATS = b_chats
        bot_cfg = await db.get_bot_config()
        temp.BOT_CONFIG.update(bot_cfg)
        temp.MAINTENANCE_MODE = bool(bot_cfg.get("maintenance_mode", False))

        self._stopping = False
        await super().start()
        rate_limit_manager.record_rpc_success()
        me = await self.get_me()
        temp.ME, temp.U_NAME, temp.B_NAME = me.id, me.username, me.first_name
        boot_ms = (time.perf_counter() - t0) * 1000.0
        logger.info("⚡ ʙᴏᴛ ʙᴏᴏᴛ ᴄᴏᴍᴘʟᴇᴛᴇ │ %.0fᴍs", boot_ms)

        try:
            from plugins.seruptime import resume_uptime_monitors
            resumed_cnt = await resume_uptime_monitors(self)
            logger.info("📡 ᴜᴘᴛɪᴍᴇ ᴍᴏɴɪᴛᴏʀs ʀᴇsᴜᴍᴇᴅ: %s", resumed_cnt)
        except Exception as e:
            logger.warning("⚠️ ᴜᴘᴛɪᴍᴇ ᴍᴏɴɪᴛᴏʀ ʀᴇsᴜᴍᴇ ғᴀɪʟ: %s", e)

        if LOG_CHANNEL:
            try:
                await self.send_message(
                    int(LOG_CHANNEL),
                    f"🚀 <b>{to_smallcaps('multi task bot – mmw botz ™ online & ready!')}</b>\n"
                    f"• 🤖 <b>{to_smallcaps('bot')}:</b> @{me.username} (<code>{me.id}</code>)\n"
                    f"• 🌿 <b>{to_smallcaps('branch')}:</b> <code>ᴀɴᴛɪ</code>\n"
                    f"• ⏱️ <b>{to_smallcaps('boot latency')}:</b> <code>{boot_ms:.0f} ᴍs</code>\n"
                    f"• 🧩 <b>{to_smallcaps('modules')}:</b> <code>/admin</code> │ <code>/helpdesk</code> │ <code>/channelhelp</code> │ <code>/autoset</code> │ <code>/codepro</code>",
                )
            except Exception as e:
                logger.warning("⚠️ ʟᴏɢ ᴄʜᴀɴɴᴇʟ ʙᴏᴏᴛ ɴᴏᴛɪғʏ sᴋɪᴘ: %s", e)

    async def stop(self, *args):
        self._stopping = True
        try:
            from plugins.compressor import checkpoint_active_tasks_before_shutdown
            await checkpoint_active_tasks_before_shutdown("bot_stop")
        except Exception as e:
            logger.warning("⚠️ sʜᴜᴛᴅᴏᴡɴ ᴄʜᴇᴄᴋᴘᴏɪɴᴛ ᴡᴀʀɴ: %s", e)
        await self._close_media_session_pool()
        pending_media = [t for t in list(self._active_media_tasks) if not t.done() and t is not asyncio.current_task()]
        for t in pending_media:
            t.cancel()
        if pending_media:
            await asyncio.gather(*pending_media, return_exceptions=True)
        self._active_media_tasks.clear()
        try:
            await self.reset_media_sessions(force=True)
        except Exception:
            pass
        await super().stop(*args)

    async def iter_messages(self, chat_id: Union[int, str], limit: int, offset: int = 0):
        current = offset
        consecutive_floods = 0
        while current < limit:
            if rate_limit_manager.is_circuit_open(endpoint="iter_messages"):
                break
            batch_size = min(200, limit - current)
            ids = list(range(current, current + batch_size))
            if not ids:
                break
            try:
                messages = await self.get_messages(chat_id, ids)
                rate_limit_manager.record_rpc_success()
                consecutive_floods = 0
            except FloodWait as e:
                wait = _flood_wait_seconds(e)
                consecutive_floods += 1
                if not await pro_floodwait_sleep(
                    wait,
                    f"iter_messages(x{consecutive_floods})",
                    attempt=consecutive_floods - 1,
                    endpoint="iter_messages",
                ):
                    break
                continue
            except Exception:
                break
            if not isinstance(messages, list):
                messages = [messages]
            for msg in messages:
                if msg:
                    yield msg
            current += len(ids)
