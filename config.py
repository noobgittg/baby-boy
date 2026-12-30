import warnings
warnings.filterwarnings('ignore', message='.*There is no current event loop.*', category=DeprecationWarning)
import os
import re
from typing import List
from dotenv import load_dotenv

load_dotenv()

def _clean_env(key: str, default: str = "") -> str:
    raw = os.environ.get(key, default)
    if raw is None:
        return default
    return str(raw).strip().strip("\"'").strip()

def _parse_int(key: str, default: int, minimum: int = None, maximum: int = None) -> int:
    raw = _clean_env(key, str(default))
    m = re.search(r"-?\d+", raw)
    try:
        val = int(m.group(0)) if m else int(default)
    except (ValueError, TypeError):
        val = int(default)
    if minimum is not None:
        val = max(minimum, val)
    if maximum is not None:
        val = min(maximum, val)
    return val

def _parse_float(key: str, default: float, minimum: float = None, maximum: float = None) -> float:
    raw = _clean_env(key, str(default))
    m = re.search(r"-?\d+(?:\.\d+)?", raw)
    try:
        val = float(m.group(0)) if m else float(default)
    except (ValueError, TypeError):
        val = float(default)
    if minimum is not None:
        val = max(minimum, val)
    if maximum is not None:
        val = min(maximum, val)
    return val

class Config:
    API_ID: int = _parse_int("API_ID", 2040, minimum=1)
    API_HASH: str = _clean_env("API_HASH", "")
    BOT_TOKEN: str = _clean_env("BOT_TOKEN", "")
    OWNER_ID: int = _parse_int("OWNER_ID", 1892771262, minimum=0)

    raw_admins = f"{_clean_env('ADMINS', '')} {_clean_env('AUTH_USERS', '')} {OWNER_ID}"
    ADMINS: List[int] = list(dict.fromkeys([int(x) for x in re.findall(r"\d+", raw_admins) if int(x) > 0]))
    if OWNER_ID and OWNER_ID not in ADMINS:
        ADMINS.append(OWNER_ID)

    MONGO_URI: str = (
        _clean_env("MONGO_URI", "")
        or _clean_env("DATABASE_URI", "")
        or _clean_env("DATABASE_URL", "")
        or _clean_env("gen", "")
        or _clean_env("main", "")
        or _clean_env("SECONDDB_URI", "")
        or "mongodb://localhost:27017"
    )
    DATABASE_NAME: str = (
        _clean_env("DATABASE_NAME", "")
        or _clean_env("DB_NAME", "")
        or "MMW_ProBot"
    )

    LOG_CHANNEL: int = _parse_int("LOG_CHANNEL", 0)
    BIN_CHANNEL: int = _parse_int(
        "BIN_CHANNEL",
        _parse_int("STORAGE_CHANNEL", LOG_CHANNEL),
    )

    PORT: int = _parse_int("PORT", 8080, minimum=1, maximum=65535)
    BIND_ADDRESS: str = _clean_env("BIND_ADDRESS", "0.0.0.0") or "0.0.0.0"

    LOG_LEVEL: str = (_clean_env("LOG_LEVEL", "INFO") or "INFO").upper()
    KOYEB_PUBLIC_DOMAIN: str = _clean_env("KOYEB_PUBLIC_DOMAIN", "")
    koyeb_app = _clean_env("KOYEB_APP_NAME", "")
    render_url = _clean_env("RENDER_EXTERNAL_URL", "")
    default_base = (
        render_url.rstrip("/")
        if render_url
        else (
            (f"https://{KOYEB_PUBLIC_DOMAIN}" if not KOYEB_PUBLIC_DOMAIN.startswith(("http://", "https://")) else KOYEB_PUBLIC_DOMAIN).rstrip("/")
            if KOYEB_PUBLIC_DOMAIN
            else (f"https://{koyeb_app}.koyeb.app" if koyeb_app else f"http://127.0.0.1:{PORT}")
        )
    )
    BASE_URL: str = _clean_env("BASE_URL", _clean_env("URL", default_base)).rstrip("/")

    THAM_URL: str = _clean_env("THAM_URL", "https://envs.sh/thumb.jpg")

    BOT_NAME: str = _clean_env("BOT_NAME", "MULTI TASK BOT – MMW BOTZ ™")
    WATERMARK: str = _clean_env("WATERMARK", "MULTI TASK BOT – MMW BOTZ ™")
    SUPPORT_GROUP_URL: str = _clean_env("SUPPORT_GROUP_URL", "https://t.me/MMW_BOTZ")
    WATERMARK_URL: str = _clean_env("WATERMARK_URL", "https://t.me/mallumovieworldmain2")

    SUPPORT_CHAT: str = _clean_env("SUPPORT_CHAT", "MRXSUPPORTS")
    GRP_LNK: str = _clean_env("GRP_LNK", "https://t.me/mallumovieworldmain3")
    CHNL_LNK: str = _clean_env("CHNL_LNK", "https://t.me/mallumovieworldmain1")
    MAIN_CHANNEL: str = _clean_env("MAIN_CHANNEL", "https://t.me/mallumovieworldmain1")

    CACHE_TTL: int = _parse_int("CACHE_TTL", 1800, minimum=10)
    CACHE_MAX_ENTRIES: int = _parse_int("CACHE_MAX_ENTRIES", 4000, minimum=100)
    CACHE_CLEANUP_INTERVAL: int = _parse_int("CACHE_CLEANUP_INTERVAL", 300, minimum=30)
    LARGE_FILE_THRESHOLD_BYTES: int = _parse_int("LARGE_FILE_THRESHOLD_BYTES", 2 * 1024 * 1024 * 1024, minimum=1024 * 1024)
    STREAM_CHUNK_SIZE: int = _parse_int("STREAM_CHUNK_SIZE", 1024 * 1024, minimum=512 * 1024)
    STREAM_SPEED_LIMIT_MBPS: int = _parse_int("STREAM_SPEED_LIMIT_MBPS", 0, minimum=0)
    STREAM_BUFFER_CHUNKS: int = _parse_int("STREAM_BUFFER_CHUNKS", 16, minimum=4)

    DEFAULT_AUTO_DELETE: int = _parse_int("AUTO_DELETE_TIME", 0, minimum=0)
    FORCE_SUB_CHANNEL: str = _clean_env("FORCE_SUB_CHANNEL", _clean_env("FORCE_SUB", ""))
    WORKERS: int = _parse_int("WORKERS", 24, minimum=4, maximum=128)
    TG_TRANSMISSION_WORKERS: int = _parse_int("TG_TRANSMISSION_WORKERS", 16, minimum=4, maximum=64)
    MAX_CONCURRENT_TRANSMISSIONS: int = TG_TRANSMISSION_WORKERS
    IO_BUFFER_BYTES: int = _parse_int("IO_BUFFER_BYTES", 2 * 1024 * 1024, minimum=512 * 1024)
    STREAM_PREFETCH_CHUNKS: int = _parse_int("STREAM_PREFETCH_CHUNKS", 4, minimum=2, maximum=32)
    TRANSFER_TARGET_MBPS: float = _parse_float("TRANSFER_TARGET_MBPS", 12.0, minimum=1.0)
    MAX_CONCURRENT_TASKS: int = _parse_int("MAX_CONCURRENT_TASKS", 0, minimum=0)
    _default_ffmpeg_jobs = max(2, min(8, (os.cpu_count() or 2) * 2))
    FFMPEG_PARALLEL_JOBS: int = _parse_int("FFMPEG_PARALLEL_JOBS", _default_ffmpeg_jobs, minimum=1, maximum=32)
    KEEPALIVE_INTERVAL: int = _parse_int("KEEPALIVE_INTERVAL", 120, minimum=30)
    RESTART_INTERVAL: int = _parse_int("RESTART_INTERVAL", 604800, minimum=3600)
    STREAM_CACHE_MAX_ITEMS: int = _parse_int("STREAM_CACHE_MAX_ITEMS", 32, minimum=8, maximum=256)
    STREAM_CACHE_MAX_BYTES: int = _parse_int("STREAM_CACHE_MAX_BYTES", 24 * 1024 * 1024, minimum=8 * 1024 * 1024)

    GLOBAL_RPC_RATE_PER_SEC: float = _parse_float("GLOBAL_RPC_RATE_PER_SEC", 25.0, minimum=1.0)
    PER_CHAT_RPC_RATE_PER_SEC: float = _parse_float("PER_CHAT_RPC_RATE_PER_SEC", 3.0, minimum=0.5)
    PER_CHAT_EDIT_INTERVAL_SEC: float = _parse_float("PER_CHAT_EDIT_INTERVAL_SEC", 3.5, minimum=3.0)
    PROGRESS_EDIT_MIN_INTERVAL_SEC: float = _parse_float("PROGRESS_EDIT_MIN_INTERVAL_SEC", 4.0, minimum=3.0)
    FLOODWAIT_MAX_SLEEP_SEC: int = _parse_int("FLOODWAIT_MAX_SLEEP_SEC", 20, minimum=5, maximum=300)
    ADAPTIVE_SLEEP_ENABLED: bool = _clean_env("ADAPTIVE_SLEEP_ENABLED", "false").lower() in ("true", "1", "yes", "on")

    TASK_RECOVERY_ENABLED: bool = _clean_env("TASK_RECOVERY_ENABLED", "true").lower() in ("true", "1", "yes", "on")
    TASK_MAX_RETRIES: int = _parse_int("TASK_MAX_RETRIES", 4, minimum=1, maximum=10)
    TASK_WATCHDOG_INTERVAL: int = _parse_int("TASK_WATCHDOG_INTERVAL", 15, minimum=5)

    DOWNLOAD_DIR: str = os.path.join(os.getcwd(), "downloads")
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    TASK_JOURNAL_PATH: str = _clean_env(
        "TASK_JOURNAL_PATH",
        os.path.join(DOWNLOAD_DIR, ".persistent_tasks_journal.json")
    )

    BTN_COLOR_AUTO_ENABLED: bool = _clean_env("BTN_COLOR_AUTO_ENABLED", "true").lower() in ("true", "1", "yes", "on")
    BTN_ICON_AUTO_ENABLED: bool = _clean_env("BTN_ICON_AUTO_ENABLED", "true").lower() in ("true", "1", "yes", "on")

    @staticmethod
    def _load_btn_icon_map() -> dict:
        import json as _json
        mapping = {
            "primary": 5440389890787281213,
            "success": 5355142851615283756,
            "danger": 5354968347094046619,
        }
        raw_json = os.environ.get("BTN_ICON_MAP", "").strip()
        if raw_json:
            try:
                parsed = _json.loads(raw_json)
                if isinstance(parsed, dict):
                    for k, v in parsed.items():
                        sv = str(v).strip()
                        if sv.isdigit():
                            mapping[str(k).strip().lower()] = int(sv)
            except Exception:
                pass
        env_keys = (
            "primary", "success", "danger", "forward", "settings", "close",
            "cancel", "help", "about", "status", "stream", "download", "watch",
            "admin", "back", "refresh", "channel", "bot", "delete", "start",
            "updates", "support", "proghost", "unequify",
        )
        for key in env_keys:
            val = os.environ.get(f"BTN_ICON_{key.upper()}", "").strip()
            if val.isdigit():
                mapping[key] = int(val)
        return mapping

    BTN_ICON_MAP: dict = _load_btn_icon_map.__func__()

    TEXT_EMOJI_AUTO_ENABLED: bool = _clean_env("TEXT_EMOJI_AUTO_ENABLED", "true").lower() in ("true", "1", "yes", "on")
    CUSTOM_EMOJI_AUTO_DISABLE_ON_RESTRICT: bool = _clean_env("CUSTOM_EMOJI_AUTO_DISABLE_ON_RESTRICT", "true").lower() in ("true", "1", "yes", "on")
    DEFAULT_FILE_MODE: str = _clean_env("DEFAULT_FILE_MODE", "manual").lower()
    CODE_RUNNER_PUBLIC: bool = _clean_env("CODE_RUNNER_PUBLIC", "true").lower() in ("true", "1", "yes", "on")
    FAST_STREAM_ENABLED: bool = _clean_env("FAST_STREAM_ENABLED", "true").lower() in ("true", "1", "yes", "on")
    MAINTENANCE_MODE: bool = _clean_env("MAINTENANCE_MODE", "false").lower() in ("true", "1", "yes", "on")

    @staticmethod
    def _load_text_emoji_map() -> dict:
        import json as _json
        mapping = {
            "✅": "5310129635848103696",
            "❌": "5354968347094046619",
            "⚡": "5312016608254762256",
            "⚡️": "5312016608254762256",
            "⚠️": "5379748062124056162",
            "⚠": "5379748062124056162",
            "❗": "5379748062124056162",
            "💡": "5312536423851630001",
            "📝": "5357193964787081133",
            "📁": "5357315181649076022",
            "📂": "5357315181649076022",
            "🔍": "5309965701241379366",
            "🔎": "5309965701241379366",
            "🔥": "5404674261681232568",
            "👍": "5368324170671202286",
            "🚀": "5389102131527556772",
            "📢": "5368697802761185083",
            "📋": "5434144690511290129",
            "📄": "5434144690511290129",
            "📰": "5434144690511290129",
            "⏱": "5433614043006903194",
            "⏳": "5433614043006903194",
            "📆": "5433614043006903194",
            "📌": "5440389890787281213",
            "✨": "5440389890787281213",
            "🔹": "5440389890787281213",
            "🟢": "5355142851615283756",
            "🔴": "5354968347094046619",
            "🚫": "5354968347094046619",
            "🎵": "5377544228505134960",
            "🎙": "5377544228505134960",
            "📤": "5418085807791545980",
            "🔝": "5418085807791545980",
            "😎": "5472409228461217725",
            "⏱️": "5433614043006903194",
            "🏠": "5440389890787281213",
            "🔙": "5418085807791545980",
            "🔄": "5312016608254762256",
            "🔁": "5312016608254762256",
            "🗑": "5354968347094046619",
            "🗑️": "5354968347094046619",
            "🧹": "5354968347094046619",
            "🎬": "5404674261681232568",
            "⚙": "5312536423851630001",
            "⚙️": "5312536423851630001",
            "📊": "5434144690511290129",
            "📦": "5357315181649076022",
            "📥": "5357315181649076022",
            "🔗": "5309965701241379366",
            "⏸": "5433614043006903194",
            "🔒": "5379748062124056162",
            "✏": "5357193964787081133",
            "✏️": "5357193964787081133",
            "💾": "5357315181649076022",
            "🛡": "5355142851615283756",
            "🛡️": "5355142851615283756",
            "🗜": "5312016608254762256",
            "➕": "5355142851615283756",
            "❓": "5312536423851630001",
            "🐞": "5379748062124056162",
        }
        raw_json = os.environ.get("TEXT_EMOJI_MAP", "").strip()
        if raw_json:
            try:
                parsed = _json.loads(raw_json)
                if isinstance(parsed, dict):
                    for k, v in parsed.items():
                        sv = str(v).strip()
                        if k and sv.isdigit():
                            mapping[str(k)] = sv
            except Exception:
                pass
        return mapping

    TEXT_EMOJI_MAP: dict = _load_text_emoji_map.__func__()

    @classmethod
    def validate_env(cls) -> List[str]:
        issues: List[str] = []
        if not cls.BOT_TOKEN:
            issues.append("❌ ʙᴏᴛ_ᴛᴏᴋᴇɴ ᴍɪssɪɴɢ │ ᴛᴇʟᴇɢʀᴀᴍ ʙᴏᴛ sᴛᴀʀᴛ ᴡɪʟʟ ʙᴇ sᴋɪᴘᴘᴇᴅ")
        if not cls.API_HASH:
            issues.append("⚠️ ᴀᴘɪ_ʜᴀsʜ ᴍɪssɪɴɢ │ ᴛɢ ᴍᴛᴘʀᴏᴛᴏ sᴇssɪᴏɴs ᴍᴀʏ ꜰᴀɪʟ")
        has_remote_mongo = any(
            bool(_clean_env(k, ""))
            for k in ("MONGO_URI", "DATABASE_URI", "DATABASE_URL", "gen", "main", "SECONDDB_URI")
        )
        if not has_remote_mongo:
            issues.append("⚠️ ᴍᴏɴɢᴏ_ᴜʀɪ ᴍɪssɪɴɢ │ ᴜsɪɴɢ ʟᴏᴄᴀʟʜᴏsᴛ/ɪɴ-ᴍᴇᴍᴏʀʏ ꜰᴀʟʟʙᴀᴄᴋ")
        return issues

    @classmethod
    def summary(cls) -> str:
        db_tag = "ꜰᴀʟʟʙᴀᴄᴋ" if cls.MONGO_URI == "mongodb://localhost:27017" else "ʀᴇᴍᴏᴛᴇ"
        tok_tag = "sᴇᴛ" if cls.BOT_TOKEN else "ᴍɪssɪɴɢ"
        return (
            f"ᴘᴏʀᴛ={cls.PORT} │ ᴛᴏᴋᴇɴ={tok_tag} │ ᴅʙ={db_tag} │ ᴡᴏʀᴋᴇʀs={cls.WORKERS} │ "
            f"ᴛx={cls.TG_TRANSMISSION_WORKERS} │ ᴄᴀᴄʜᴇ={cls.CACHE_MAX_ENTRIES} │ ꜰᴡ={cls.FLOODWAIT_MAX_SLEEP_SEC}s"
        )
