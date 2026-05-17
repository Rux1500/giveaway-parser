"""Configuration loaded from .env"""

import os
from pathlib import Path
from dotenv import load_dotenv

_ENV_PATH = Path(__file__).parent / ".env"

load_dotenv(_ENV_PATH)


def _int(key, default=0):
    return int(os.getenv(key, default))


def _float(key, default=0.0):
    return float(os.getenv(key, default))


def _str(key, default=""):
    return os.getenv(key, default)


def _list(key, default=""):
    val = os.getenv(key, default)
    return [x.strip() for x in val.split(",") if x.strip()]


API_ID = _int("API_ID")
API_HASH = _str("API_HASH")
WEBAPP_URL = _str("WEBAPP_URL")
BOT_TOKEN = _str("BOT_TOKEN")
ADMIN_ID = _int("ADMIN_ID")
PHONE = _str("PHONE")

SEARCH_KEYWORDS = _list("SEARCH_KEYWORDS", "розыгрыш,giveaway,раздача,raffle,airdrop")
MAX_CHANNELS_PER_SCAN = _int("MAX_CHANNELS_PER_SCAN", 20)
BANNED_BOTS = [b.lstrip("@").lower() for b in _list("BANNED_BOTS", "Random1zeBot,RandomGodBot,randomized")]

MIN_PRIZE_RUB = _float("MIN_PRIZE_RUB", 1000)
MIN_CHANNEL_SUBS = _int("MIN_CHANNEL_SUBS", 500)
SCORE_THRESHOLD = _float("SCORE_THRESHOLD", 25.0)

SCAN_INTERVAL_MIN = _int("SCAN_INTERVAL_MIN", 30)
MESSAGES_PER_CHANNEL = _int("MESSAGES_PER_CHANNEL", 50)
FRESH_HOURS = _int("FRESH_HOURS", 24)
SCAN_CONCURRENCY = _int("SCAN_CONCURRENCY", 5)

NOTIFICATIONS_PER_MIN = _int("NOTIFICATIONS_PER_MIN", 10)
NOTIFICATION_DELAY_SEC = _float("NOTIFICATION_DELAY_SEC", 1.0)
DIGEST_THRESHOLD = _int("DIGEST_THRESHOLD", 5)

GLOBAL_SEARCH_INTERVAL_MIN = _int("GLOBAL_SEARCH_INTERVAL_MIN", 15)
GLOBAL_SEARCH_LIMIT = _int("GLOBAL_SEARCH_LIMIT", 20)
GLOBAL_SEARCH_MAX_PAGES = _int("GLOBAL_SEARCH_MAX_PAGES", 5)
GLOBAL_SEARCH_MAX_AGE_HOURS = _int("GLOBAL_SEARCH_MAX_AGE_HOURS", 24)

RATES_REFRESH_INTERVAL_MIN = _int("RATES_REFRESH_INTERVAL_MIN", 30)

REMINDER_HOURS_BEFORE = _float("REMINDER_HOURS_BEFORE", 1.0)
REMINDER_MIN_PRIZE_RUB = _float("REMINDER_MIN_PRIZE_RUB", 5000)
DAILY_DIGEST_HOUR = _int("DAILY_DIGEST_HOUR", 22)
DEAD_CHANNEL_DAYS = _int("DEAD_CHANNEL_DAYS", 30)
PRIZE_TIER_DIGEST = _float("PRIZE_TIER_DIGEST", 10000)

AUTO_MUTE_SPAM_THRESHOLD = _int("AUTO_MUTE_SPAM_THRESHOLD", 5)
AUTO_MUTE_REPUTATION_BELOW = _float("AUTO_MUTE_REPUTATION_BELOW", 20.0)

REQUIRE_BUTTON = _int("REQUIRE_BUTTON", 1)
ALLOWED_TYPES = _list("ALLOWED_TYPES", "native,webapp,bot,link,text")
SPAM_CHANNEL_PER_HOUR = _int("SPAM_CHANNEL_PER_HOUR", 5)
AUTO_JOIN_CHANNELS = _int("AUTO_JOIN_CHANNELS", 1)
AUTO_PARTICIPATE = _int("AUTO_PARTICIPATE", 1)
AUTO_PARTICIPATE_MIN_SCORE = _float("AUTO_PARTICIPATE_MIN_SCORE", 30)
AUTO_CLEANUP_DAYS = _int("AUTO_CLEANUP_DAYS", 30)
AUTO_CLEANUP_MAX_ERRORS = _int("AUTO_CLEANUP_MAX_ERRORS", 10)
MAX_GIVEAWAY_AGE_DAYS = _int("MAX_GIVEAWAY_AGE_DAYS", 30)
LOG_LEVEL = _str("LOG_LEVEL", "INFO")

GEMINI_API_KEY = _str("GEMINI_API_KEY")
GROQ_API_KEY = _str("GROQ_API_KEY")
GROQ_MODEL = _str("GROQ_MODEL", "llama-3.1-8b-instant")
AI_PROVIDER = _str("AI_PROVIDER", "")  # "groq" | "gemini" | "" (auto)
AI_ENABLED = _int("AI_ENABLED", 1)
AI_MIN_SCORE = _float("AI_MIN_SCORE", 0)  # Analyze all giveaways above this score

PROXY_TYPE = _str("PROXY_TYPE", "socks5")
PROXY_HOST = _str("PROXY_HOST")
PROXY_PORT = _int("PROXY_PORT")
PROXY_USER = _str("PROXY_USER")
PROXY_PASS = _str("PROXY_PASS")


def get_telethon_proxy():
    if not PROXY_HOST or not PROXY_PORT:
        return None
    try:
        import socks
    except ImportError:
        return None
    ptype = socks.SOCKS5 if PROXY_TYPE == "socks5" else socks.HTTP
    return (ptype, PROXY_HOST, PROXY_PORT, True, PROXY_USER, PROXY_PASS)


# Runtime-persistable settings (can be changed via /settings and saved to .env)
_PERSISTABLE_KEYS = {
    "MIN_PRIZE_RUB", "SCORE_THRESHOLD", "MIN_CHANNEL_SUBS",
    "NOTIFICATIONS_PER_MIN", "SCAN_INTERVAL_MIN", "FRESH_HOURS",
    "REMINDER_HOURS_BEFORE", "REMINDER_MIN_PRIZE_RUB",
    "DAILY_DIGEST_HOUR", "DEAD_CHANNEL_DAYS", "PRIZE_TIER_DIGEST",
    "REQUIRE_BUTTON",
    "ALLOWED_TYPES",
}


def save_to_env(updates: dict):
    """Save runtime config changes back to .env file."""
    if not _ENV_PATH.exists():
        return

    lines = _ENV_PATH.read_text(encoding="utf-8").splitlines()
    existing_keys = {}

    for i, line in enumerate(lines):
        if "=" in line and not line.strip().startswith("#"):
            key = line.split("=", 1)[0].strip()
            existing_keys[key] = i

    for key, value in updates.items():
        if key not in _PERSISTABLE_KEYS:
            continue
        env_line = f"{key}={value}"
        if key in existing_keys:
            lines[existing_keys[key]] = env_line
        else:
            lines.append(env_line)

    _ENV_PATH.write_text("\n".join(lines) + "\n", encoding="utf-8")
