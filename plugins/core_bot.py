import time
import asyncio
import functools
import importlib
import traceback
from pathlib import Path
from typing import Union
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
                return await callback(client, update, *args, **kwargs)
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
                logger.exception("Handler %s failed: %s", h_name, handler_exc)
                if update is not None and hasattr(update, "answer") and hasattr(update, "data"):
                    try:
                        await update.answer(f"⚠️ {to_smallcaps('an error occurred. please try again.')}", show_alert=False)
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
            workers=Config.WORKERS,
            sleep_threshold=300,
            max_concurrent_transmissions=Config.TG_TRANSMISSION_WORKERS,
            plugins=dict(root="plugins")
        )
        self._dc_auth_lock = asyncio.Lock()
        self._active_media_ops = {}
        self._active_transfers = 0
        self._active_media_tasks = set()
        self._deferred_dc_resets = set()
        self._last_dc_reset_ts = {}
        self._retired_sessions = []
        self._stopping = False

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
            return await super().download_media(*args, **kwargs)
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

    async def save_file(self, *args, **kwargs):
        if self._stopping or not getattr(self, "is_connected", True):
            raise ConnectionError("Client session is stopping or disconnected")
        cur_task = asyncio.current_task()
        if cur_task is not None:
            self._active_media_tasks.add(cur_task)
        self._active_transfers += 1
        try:
            return await super().save_file(*args, **kwargs)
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
                        async with self._dc_auth_lock:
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
                        logger.warning(
                            "⚠️ [ᴍᴇᴅɪᴀ ꜱᴇꜱꜱɪᴏɴ ʀᴇᴄᴏᴠᴇʀʏ] %s on DC=%s (attempt %s/2)",
                            type(exc).__name__,
                            target_dc,
                            attempt + 1,
                        )
                        if is_auth_err:
                            await self.reset_media_sessions(dc_id=target_dc)
                        await asyncio.sleep(0.5 * (attempt + 1))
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
                logger.error("Failed loading plugin %s: %s", module_path, exc, exc_info=True)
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
        logger.info("🔌 %s: %s ᴍᴏᴅᴜʟᴇꜱ • %s ʜᴀɴᴅʟᴇʀꜱ", to_smallcaps("plugins loaded"), loaded_modules, loaded_handlers)

    def add_handler(self, handler, group: int = 0):
        if hasattr(handler, "callback") and callable(handler.callback):
            handler.callback = _wrap_handler_with_auto_cache(handler.callback)
        return super().add_handler(handler, group=group)

    async def invoke(self, query, *args, retries: int = 4, timeout: float = 20, sleep_threshold: float = None, **kwargs):
        if self._stopping:
            raise ConnectionError("Client session is stopping")
        rpc_name = type(query).__name__
        target_chat_id = _extract_peer_chat_id(query)

        if rpc_name in _PACED_RPC_NAMES:
            await rate_limit_manager.wait_for_write_slot(
                rpc_name=rpc_name,
                chat_id=target_chat_id,
                is_edit=(rpc_name == "EditMessage"),
                is_optional_progress=False,
            )

        eff_threshold = sleep_threshold if sleep_threshold is not None else 300
        invoke_kwargs = dict(kwargs)
        if not args:
            invoke_kwargs["retries"] = retries
            invoke_kwargs["timeout"] = timeout
            invoke_kwargs["sleep_threshold"] = 0
        for attempt in range(4):
            if self._stopping:
                raise ConnectionError("Client session is stopping")
            try:
                res = await super().invoke(query, *args, **invoke_kwargs)
                rate_limit_manager.record_rpc_success()
                return res
            except MessageNotModified:
                rate_limit_manager.record_rpc_success()
                raise
            except FloodWait as fw:
                wait_s = _flood_wait_seconds(fw)
                await rate_limit_manager.notify_floodwait(rpc_name, wait_s, chat_id=target_chat_id)
                if rpc_name == "EditMessage" and wait_s > 60:
                    raise
                if attempt >= 3:
                    logger.error(
                        "❌ [ᴘʀᴏ ꜰʟᴏᴏᴅᴡᴀɪᴛ ꜱᴏʟᴠᴇʀ] %s exhausted retries after %ss wait (chat=%s)",
                        rpc_name,
                        wait_s,
                        target_chat_id,
                    )
                    raise
                max_sleep = min(int(eff_threshold), int(getattr(Config, "FLOODWAIT_MAX_SLEEP_SEC", 180)))
                if wait_s > max_sleep and max_sleep > 0:
                    raise
                await pro_floodwait_sleep(min(wait_s, max(1, max_sleep)), f"MMWProBot.invoke({rpc_name})", chat_id=target_chat_id, attempt=attempt)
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
                    logger.error("❌ [ʀᴘᴄ ɴᴇᴛᴡᴏʀᴋ] %s failed after retries: %s", rpc_name, net_err)
                    raise
                await asyncio.sleep(min(1.5, 0.35 * (attempt + 1)))
                continue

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
        logger.info(f"🚀 {to_smallcaps('initializing multi task bot – mmw botz ™ client engine...')}")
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
        logger.info(f"✅ {to_smallcaps('bot connected as')} @{me.username} (ɪᴅ={me.id}) ɪɴ {boot_ms:.0f}ᴍs")
        logger.info(f"🎬 {to_smallcaps('adaptive range stream & watermark engine')}: {Config.WATERMARK}")
        logger.info(f"📋 {to_smallcaps('boot configuration summary')}:\n{LOG_STR}")

        try:
            from plugins.seruptime import resume_uptime_monitors
            resumed_cnt = await resume_uptime_monitors(self)
            logger.info(f" {to_smallcaps('24/7 uptime monitor engine ready')} › ᴀᴄᴛɪᴠᴇ={resumed_cnt}")
        except Exception as e:
            logger.warning(f" {to_smallcaps('uptime monitor resume notice')} › {e}")

        if LOG_CHANNEL:
            try:
                await self.send_message(
                    int(LOG_CHANNEL),
                    f"🚀 <b>{to_smallcaps('multi task bot – mmw botz ™ online & ready!')}</b>\n"
                    f"•  <b>{to_smallcaps('bot')}:</b> @{me.username} (<code>{me.id}</code>)\n"
                    f"•  <b>{to_smallcaps('branch')}:</b> <code>MALLU</code>\n"
                    f"• ⏱ <b>{to_smallcaps('boot latency')}:</b> <code>{boot_ms:.0f} ms</code>\n"
                    f"•  <b>{to_smallcaps('modules')}:</b> <code>/admin</code> │ <code>/helpdesk</code> │ <code>/channelhelp</code> │ <code>/autoset</code> │ <code>/codepro</code>",
                )
            except Exception as e:
                logger.debug(f" {to_smallcaps('log channel startup notify skipped')}: {e}")

    async def stop(self, *args):
        self._stopping = True
        logger.info(f"🛑 {to_smallcaps('shutting down multi task bot – mmw botz ™ client...')}")
        try:
            from plugins.compressor import checkpoint_active_tasks_before_shutdown
            await checkpoint_active_tasks_before_shutdown("bot_stop")
        except Exception as e:
            logger.debug(f"Shutdown task checkpoint notice: {e}")
        drain_deadline = time.monotonic() + 10.0
        while (sum(self._active_media_ops.values()) + self._active_transfers) > 0 and time.monotonic() < drain_deadline:
            await asyncio.sleep(0.15)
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
        logger.info(f"✅ {to_smallcaps('bot disconnected gracefully.')}")

    async def iter_messages(self, chat_id: Union[int, str], limit: int, offset: int = 0):
        current = offset
        consecutive_floods = 0
        while current < limit:
            batch_size = min(200, limit - current)
            ids = list(range(current, current + batch_size))
            if not ids:
                break
            try:
                messages = await self.get_messages(chat_id, ids)
                rate_limit_manager.record_rpc_success()
                consecutive_floods = 0
            except FloodWait as e:
                wait = _flood_wait_seconds(e) + 1
                wait = min(max(wait, 1), 120)
                consecutive_floods += 1
                await pro_floodwait_sleep(wait, f"iter_messages(x{consecutive_floods})")
                if consecutive_floods >= 8:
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
            await asyncio.sleep(0.05)
