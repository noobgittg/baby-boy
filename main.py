import logging
import sys
import os
import asyncio

def _install_fast_event_loop():
    if sys.platform != "win32" and sys.version_info < (3, 14):
        try:
            import uvloop
            uvloop.install()
        except Exception as exc:
            logging.getLogger("MMW_PRO").debug("⚡ ᴜᴠʟᴏᴏᴘ ᴜɴᴀᴠᴀɪʟᴀʙʟᴇ: %s", exc)
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        pass

_install_fast_event_loop()

import aiohttp
from config import Config
from utils import auto_clean_expired_cache_job
from database.users_chats_db import db as legacy_db
from plugins.core_utils import (
    logger, to_smallcaps, task_manager, log_action,
    install_global_exception_hooks,
)
from plugins.core_db import mongo
from plugins.core_bot import MMWProBot
from plugins.core_web import WebSupport
from plugins.core_services import (
    run_autodelete_sweeper,
    run_keepalive_worker,
    keep_live,
    schedule_weekly_restart,
    send_restart_notification,
    run_bug_digest_worker,
    RESTART_MARKER_FILE,
)
from plugins.compressor import (
    run_task_recovery_watchdog,
    checkpoint_active_tasks_before_shutdown,
)

_DEFAULT_KA_URLS = [
    "https://moderate-paulie-mmwgoku-46260985.koyeb.app",
    "https://estimated-bellanca-mmwbotz-524cb510.koyeb.app",
]
_env_ka = [u.strip() for u in os.environ.get("KEEP_ALIVE_URLS", "").split(",") if u.strip()]
_base_ka = (
    os.environ.get("BASE_URL")
    or os.environ.get("PUBLIC_URL")
    or os.environ.get("KOYEB_PUBLIC_DOMAIN")
    or ""
).strip().rstrip("/")
if _base_ka:
    _env_ka.append(_base_ka)
RAW_KA_URLS = _env_ka or _DEFAULT_KA_URLS

KA_INTERVAL = float(os.environ.get("KEEP_ALIVE_INTERVAL", "45"))
KA_TIMEOUT = float(os.environ.get("KEEP_ALIVE_TIMEOUT", "12"))
KA_LOCAL_HEALTH = f"http://127.0.0.1:{int(os.environ.get('PORT', '8080'))}/health"


def _expand_ka_urls(urls):
    out = []
    for raw in urls:
        u = (raw or "").strip()
        if not u:
            continue
        if not u.startswith(("http://", "https://")):
            u = "https://" + u
        u = u.rstrip("/")
        if u.endswith("/health"):
            out.append(u)
        else:
            out.append(u + "/")
            out.append(u + "/health")
    return list(dict.fromkeys(out))


async def keep_alive_urls(urls=None, interval=None):
    base = _expand_ka_urls(urls if urls is not None else RAW_KA_URLS)
    clean = list(dict.fromkeys(base + [KA_LOCAL_HEALTH]))
    if not clean:
        logger.warning("⚠️ ɴᴏ ᴋᴇᴇᴘ-ᴀʟɪᴠᴇ ᴜʀʟs ᴄᴏɴꜰɪɢᴜʀᴇᴅ")
        return

    interval = max(10.0, float(interval if interval is not None else KA_INTERVAL))
    logger.info("🌐 ᴋᴇᴇᴘ-ᴀʟɪᴠᴇ ᴀᴄᴛɪᴠᴇ │ ᴜʀʟs=%d │ ⏱️ %.1fs", len(clean), interval)

    timeout = aiohttp.ClientTimeout(total=KA_TIMEOUT, connect=3.0, sock_read=5.0)
    connector = aiohttp.TCPConnector(
        limit=16,
        ttl_dns_cache=600,
        keepalive_timeout=45,
        enable_cleanup_closed=True,
    )
    inflight = {}

    async def _ping(session, url):
        try:
            async with session.get(url, allow_redirects=True) as r:
                await r.read()
                if r.status >= 500:
                    logger.warning("⚠️ ᴋᴇᴇᴘ-ᴀʟɪᴠᴇ ʜᴛᴛᴘ %d │ %s", r.status, url)
        except Exception as exc:
            logger.debug("🌐 ᴋᴇᴇᴘ-ᴀʟɪᴠᴇ ᴘɪɴɢ sᴋɪᴘ │ %s │ %s", url, type(exc).__name__)

    try:
        async with aiohttp.ClientSession(
            timeout=timeout,
            connector=connector,
            headers={"User-Agent": "MMW-KeepAlive/4.1"},
        ) as session:
            _ka_stop = asyncio.Event()
            while not _ka_stop.is_set():
                for url in clean:
                    t = inflight.get(url)
                    if t and not t.done():
                        continue
                    inflight[url] = asyncio.create_task(_ping(session, url))
                try:
                    await asyncio.wait_for(_ka_stop.wait(), timeout=interval)
                    break
                except asyncio.TimeoutError:
                    pass
                inflight = {k: v for k, v in inflight.items() if not v.done()}
    except asyncio.CancelledError:
        for t in inflight.values():
            if not t.done():
                t.cancel()
        logger.info("🛑 ᴋᴇᴇᴘ-ᴀʟɪᴠᴇ sᴛᴏᴘᴘᴇᴅ")
        raise
    except Exception:
        logger.exception("❌ ᴋᴇᴇᴘ-ᴀʟɪᴠᴇ ᴄʀᴀsʜ")


async def start_bot_and_services(bot: MMWProBot, service_tasks=None):
    service_tasks = service_tasks if service_tasks is not None else []
    logger.info("🚀 ᴍᴍᴡ ʙᴏᴛᴢ™ ʙᴏᴏᴛ │ %s", Config.summary())
    for env_issue in Config.validate_env():
        logger.warning("%s", env_issue)

    try:
        await mongo.connect()
        if getattr(mongo, "is_connected", False):
            logger.info("🗄️ ᴍᴏɴɢᴏ ᴄᴏɴɴᴇᴄᴛᴇᴅ ✅")
        else:
            logger.warning("🗄️ ᴅʙ ᴍᴏᴅᴇ: ɪɴ-ᴍᴇᴍᴏʀʏ ꜰᴀʟʟʙᴀᴄᴋ ⚠️")
    except Exception as e:
        logger.exception("❌ ᴍᴏɴɢᴏ ᴄᴏɴɴ ꜰᴀɪʟ: %s", e)

    try:
        await legacy_db.ensure_indexes()
    except Exception as e:
        logger.warning("⚠️ ʟᴇɢᴀᴄʏ ᴅʙ ɪɴᴅᴇx sᴋɪᴘ: %s", e)

    if not Config.BOT_TOKEN:
        logger.error("❌ ʙᴏᴛ_ᴛᴏᴋᴇɴ ᴍɪssɪɴɢ │ sᴋɪᴘ ᴛᴇʟᴇɢʀᴀᴍ sᴛᴀʀᴛ (ᴡᴇʙ ʜᴇᴀʟᴛʜ ᴏɴʟʏ)")
        return

    try:
        await bot.start()
        logger.info("✅ ᴛᴇʟᴇɢʀᴀᴍ ʙᴏᴛ sᴛᴀʀᴛᴇᴅ │ ᴍᴍᴡ ʙᴏᴛᴢ™ ᴏɴʟɪɴᴇ")

        if os.path.exists(RESTART_MARKER_FILE):
            try:
                os.remove(RESTART_MARKER_FILE)
            except OSError as exc:
                logger.warning("⚠️ ʀᴇsᴛᴀʀᴛ ᴍᴀʀᴋᴇʀ ᴄʟᴇᴀɴᴜᴘ ꜰᴀɪʟ: %s", exc)
            await send_restart_notification(bot)

        service_tasks.extend([
            asyncio.create_task(run_autodelete_sweeper(bot), name="mmw-autodelete"),
            asyncio.create_task(keep_alive_urls(), name="mmw-ka-urls"),
            asyncio.create_task(
                run_keepalive_worker(bot, interval=Config.KEEPALIVE_INTERVAL),
                name="mmw-keepalive",
            ),
            asyncio.create_task(
                schedule_weekly_restart(bot, interval=Config.RESTART_INTERVAL),
                name="mmw-weekly-restart",
            ),
            asyncio.create_task(auto_clean_expired_cache_job(), name="mmw-cache-cleanup"),
            asyncio.create_task(
                run_task_recovery_watchdog(bot, interval=Config.TASK_WATCHDOG_INTERVAL),
                name="mmw-task-recovery",
            ),
            asyncio.create_task(run_bug_digest_worker(bot, interval=120), name="mmw-bug-digest"),
        ])
        log_action(
            "bot_startup",
            status="ok",
            detail=(
                f"keepalive={Config.KEEPALIVE_INTERVAL}s "
                f"weekly_restart={Config.RESTART_INTERVAL}s "
                f"max_tasks={Config.MAX_CONCURRENT_TASKS} "
                f"workers={Config.WORKERS}"
            ),
        )
    except Exception as e:
        logger.exception("❌ ʙᴏᴛ sᴛᴀʀᴛ ꜰᴀɪʟ: %s", e)


async def main():
    install_global_exception_hooks(asyncio.get_running_loop())
    bot = MMWProBot()
    web_support = WebSupport(bot)
    server = web_support.get_server()

    service_tasks = []
    startup_task = asyncio.create_task(
        start_bot_and_services(bot, service_tasks),
        name="mmw-startup",
    )

    try:
        await server.serve()
    finally:
        logger.info("🛑 ᴍᴍᴡ ʙᴏᴛᴢ™ sʜᴜᴛᴅᴏᴡɴ sᴛᴀʀᴛᴇᴅ")
        setattr(bot, "_stopping", True)
        try:
            await checkpoint_active_tasks_before_shutdown("server_shutdown")
            await task_manager.cancel_all_background_tasks()
        except Exception as exc:
            logger.warning("⚠️ sʜᴜᴛᴅᴏᴡɴ ᴄʜᴇᴄᴋᴘᴏɪɴᴛ ᴇʀʀ: %s", exc)
        startup_task.cancel()
        await asyncio.gather(startup_task, return_exceptions=True)
        for task in service_tasks:
            task.cancel()
        if service_tasks:
            await asyncio.gather(*service_tasks, return_exceptions=True)
        try:
            await bot.stop()
        except Exception as exc:
            logger.debug("🛑 ʙᴏᴛ sᴛᴏᴘ ɴᴏᴛᴇ: %s", exc)
        try:
            from plugins.seruptime import close_http_session
            await close_http_session()
        except Exception as exc:
            logger.debug("🌐 ʜᴛᴛᴘ sᴇssɪᴏɴ ᴄʟᴏsᴇ ɴᴏᴛᴇ: %s", exc)
        try:
            await mongo.close()
        except Exception as exc:
            logger.debug("🗄️ ᴍᴏɴɢᴏ ᴄʟᴏsᴇ ɴᴏᴛᴇ: %s", exc)
        try:
            legacy_db.close()
        except Exception as exc:
            logger.debug("🗄️ ʟᴇɢᴀᴄʏ ᴅʙ ᴄʟᴏsᴇ ɴᴏᴛᴇ: %s", exc)
        logger.info("✅ ᴍᴍᴡ ʙᴏᴛᴢ™ sʜᴜᴛᴅᴏᴡɴ ᴄᴏᴍᴘʟᴇᴛᴇ")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
