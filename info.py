import re
import time
from config import Config, _clean_env
from Script import script

id_pattern = re.compile(r'^-?\d+$')


def is_enabled(value, default: bool = True) -> bool:
    cleaned = str(value).strip().strip("\"'").lower()
    if cleaned in ["true", "yes", "1", "enable", "y", "on"]:
        return True
    elif cleaned in ["false", "no", "0", "disable", "n", "off"]:
        return False
    return bool(default)


def _parse_int_env(key: str, default: int = 0) -> int:
    raw = _clean_env(key, str(default))
    if raw and id_pattern.search(raw):
        return int(raw)
    return int(default)


def _parse_prefixes(raw_val: str) -> list:
    cleaned = str(raw_val or "").strip().strip("\"'").strip()
    if not cleaned:
        return ["/", "!", "."]
    parts = [p.strip() for p in re.split(r"[\s,]+", cleaned) if p.strip()]
    for std in ("/", "!", "."):
        if std not in parts:
            parts.append(std)
    return parts


SESSION = _clean_env("SESSION", "MMW_Pro_Manager")
API_ID = Config.API_ID
API_HASH = Config.API_HASH
BOT_TOKEN = Config.BOT_TOKEN
OWNER_ID = Config.OWNER_ID
COMMAND_PREFIXES = _parse_prefixes(_clean_env("COMMAND_PREFIXES", "/"))

BOT_START_TIME = time.time()
CACHE_TIME = _parse_int_env("CACHE_TIME", 300)
CACHE_TTL = Config.CACHE_TTL
CACHE_MAX_ENTRIES = Config.CACHE_MAX_ENTRIES
RATE_LIMIT = _parse_int_env("RATE_LIMIT", 0)
RATE_WINDOW = _parse_int_env("RATE_WINDOW", 60)
CORS_ORIGINS = _clean_env("CORS_ORIGINS", "*")

PICS = _clean_env("PICS", "https://envs.sh/E6C.mp4").split()

KEEP_ALIVE_URL = _clean_env("KEEP_ALIVE_URL", Config.BASE_URL)
FAST_CACHE_ENABLED = is_enabled(_clean_env("FAST_CACHE_ENABLED", "True"), True)
WORK_DIR = Config.DOWNLOAD_DIR

ADMINS = list(Config.ADMINS)
CHANNELS = [
    int(ch) if id_pattern.search(ch) else ch
    for ch in _clean_env("CHANNELS", "0").split()
]
auth_users = [
    int(user) if id_pattern.search(user) else user
    for user in _clean_env("AUTH_USERS", str(OWNER_ID)).split()
]
AUTH_USERS = list(dict.fromkeys((auth_users + ADMINS) if auth_users else list(ADMINS)))

DATABASE_URI = Config.MONGO_URI
SECONDDB_URI = _clean_env("SECONDDB_URI", DATABASE_URI)
DATABASE_NAME = Config.DATABASE_NAME
DB_NAME = DATABASE_NAME
COLLECTION_NAME = _clean_env("COLLECTION_NAME", "mmw_pro_data") or "mmw_pro_data"

LOG_CHANNEL = Config.LOG_CHANNEL
STORAGE_CHANNEL = Config.BIN_CHANNEL or LOG_CHANNEL
BIN_CHANNEL = Config.BIN_CHANNEL
SUPPORT_CHAT = Config.SUPPORT_CHAT
GRP_LNK = Config.GRP_LNK
CHNL_LNK = Config.CHNL_LNK
MAIN_CHANNEL = Config.MAIN_CHANNEL
MOVIE_UPDATE_CHANNEL = _parse_int_env("MOVIE_UPDATE_CHANNEL")

_raw_update_ch = _parse_int_env("UPDATE_CHANNEL", MOVIE_UPDATE_CHANNEL)
if str(_raw_update_ch).startswith("-100") and len(str(_raw_update_ch)) < 14 and len(str(MOVIE_UPDATE_CHANNEL)) == 14:
    UPDATE_CHANNEL = MOVIE_UPDATE_CHANNEL
else:
    UPDATE_CHANNEL = _raw_update_ch

MELCOW_NEW_USERS = is_enabled(_clean_env("MELCOW_NEW_USERS", "True"), True)
PROTECT_CONTENT = is_enabled(_clean_env("PROTECT_CONTENT", "False"), False)
CUSTOM_FILE_CAPTION = _clean_env("CUSTOM_FILE_CAPTION", f"{script.CUSTOM_FILE_CAPTION}")
BATCH_FILE_CAPTION = _clean_env("BATCH_FILE_CAPTION", CUSTOM_FILE_CAPTION)

LOG_STR = " 𝐦𝐦𝐰 𝐚𝐥𝐥-𝐢𝐧-𝐨𝐧𝐞 𝐩𝐫𝐨 𝐠𝐫𝐨𝐮𝐩 & 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐦𝐚𝐧𝐚𝐠𝐞𝐫 + s𝐭𝐫𝐞𝐚𝐦 + 𝐫𝐞𝐜𝐨𝐯𝐞𝐫𝐲 𝐜𝐨𝐧ꜰ𝐢𝐠:\n"
LOG_STR += " 𝐚𝐮𝐭𝐨 𝐜𝐚𝐩𝐭𝐢𝐨𝐧, 𝐚𝐮𝐭𝐨 𝐫𝐞𝐧𝐚𝐦𝐞, 𝐚𝐮𝐭𝐨 ꜰ𝐨𝐫𝐰𝐚𝐫𝐝, 𝐚𝐮𝐭𝐨 s𝐭𝐫𝐞𝐚𝐦 & 𝐚𝐮𝐭𝐨 s𝐞𝐭: 𝐚𝐜𝐭𝐢𝐯𝐞 \n"
LOG_STR += " 𝐩𝐫𝐨 𝐠𝐫𝐨𝐮𝐩 𝐦𝐠𝐦𝐭 & 𝐡𝐞𝐥𝐩𝐝𝐞s𝐤 s𝐲s𝐭𝐞𝐦 (/helpdesk): 𝐚𝐜𝐭𝐢𝐯𝐞 \n"
LOG_STR += " 𝐩𝐫𝐨 𝐜𝐡𝐚𝐧𝐧𝐞𝐥 𝐦𝐚𝐧𝐚𝐠𝐞𝐫 & 𝐡𝐞𝐥𝐩𝐞𝐫 (/channelhelp): 𝐚𝐜𝐭𝐢𝐯𝐞 \n"
LOG_STR += " 𝐧𝐨𝐭𝐞s, 𝐚𝐮𝐭𝐨-ꜰ𝐢𝐥𝐭𝐞𝐫s, 𝐛𝐥𝐚𝐜𝐤𝐥𝐢s𝐭, 𝐚ꜰ𝐤 & 𝐭𝐚𝐠𝐚𝐥𝐥: 𝐚𝐜𝐭𝐢𝐯𝐞 \n"
LOG_STR += " 24/7 𝐮𝐩𝐭𝐢𝐦𝐞 𝐦𝐨𝐧𝐢𝐭𝐨𝐫 & 𝐭𝐚s𝐤 𝐫𝐞𝐜𝐨𝐯𝐞𝐫𝐲: 𝐚𝐜𝐭𝐢𝐯𝐞 \n"
LOG_STR += " 𝐝𝐮𝐚𝐥-𝐥𝐚𝐲𝐞𝐫 ꜰ𝐚s𝐭 𝐜𝐚𝐜𝐡𝐞 (𝐫𝐚𝐦 + 𝐦𝐨𝐧𝐠𝐨𝐝𝐛): 𝐚𝐜𝐭𝐢𝐯𝐞 \n"
