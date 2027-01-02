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
            pass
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

KA_INTERVAL = max(4.0, float(os.environ.get("KEEP_ALIVE_INTERVAL", "4")))
KA_TIMEOUT = float(os.environ.get("KEEP_ALIVE_TIMEOUT", "10"))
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
        return

    interval = max(10.0, float(interval if interval is not None else KA_INTERVAL))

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
                    pass
        except Exception as exc:
            pass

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
        raise
    except Exception:
        pass


async def start_bot_and_services(bot: MMWProBot, service_tasks=None):
    service_tasks = service_tasks if service_tasks is not None else []
    for env_issue in Config.validate_env():
        pass

    try:
        await mongo.connect()
        if getattr(mongo, "is_connected", False):
            pass
        else:
            pass
    except Exception as e:
        pass

    try:
        await legacy_db.ensure_indexes()
    except Exception as e:
        pass

    if not Config.BOT_TOKEN:
        return

    try:
        await bot.start()

        if os.path.exists(RESTART_MARKER_FILE):
            try:
                os.remove(RESTART_MARKER_FILE)
            except OSError as exc:
                pass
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
                f"🚀 ʙᴏᴛ ꜱᴛᴀʀᴛᴇᴅ | ꜱᴇʀᴠɪᴄᴇ ᴀᴄᴛɪᴠᴇ | ᴋᴀ=4ꜱ | ʀᴇꜱᴛᴀʀᴛ={Config.RESTART_INTERVAL}ꜱ "
                f"max_tasks={Config.MAX_CONCURRENT_TASKS} "
                f"workers={Config.WORKERS}"
            ),
        )
    except Exception as e:
        pass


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
        setattr(bot, "_stopping", True)
        try:
            await checkpoint_active_tasks_before_shutdown("server_shutdown")
            await task_manager.cancel_all_background_tasks()
        except Exception as exc:
            pass
        startup_task.cancel()
        await asyncio.gather(startup_task, return_exceptions=True)
        for task in service_tasks:
            task.cancel()
        if service_tasks:
            await asyncio.gather(*service_tasks, return_exceptions=True)
        try:
            await bot.stop()
        except Exception as exc:
            pass
        try:
            from plugins.seruptime import close_http_session
            await close_http_session()
        except Exception as exc:
            pass
        try:
            await mongo.close()
        except Exception as exc:
            pass
        try:
            legacy_db.close()
        except Exception as exc:
            pass


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
