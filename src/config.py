"""Load and validate environment configuration for BotEPU."""

import os
from datetime import time
from pathlib import Path

from dotenv import load_dotenv

# Load .env from project root
load_dotenv(Path(__file__).resolve().parent.parent / ".env")


def _require(key: str) -> str:
    """Get required env var or raise with clear message."""
    val = os.getenv(key)
    if not val:
        raise RuntimeError(f"Missing required env var: {key}")
    return val


# -- Telegram (secrets in .env) --
TELEGRAM_BOT_TOKEN = _require("TELEGRAM_BOT_TOKEN")
ADMIN_USER_ID = int(_require("ADMIN_USER_ID"))  # Telegram user ID of bot admin

# -- EPU Portal --
EPU_PORTAL_URL = os.getenv("EPU_PORTAL_URL", "https://sinhvien.epu.edu.vn")

# -- Schedule config (code, not env) --
TIMEZONE = "Asia/Ho_Chi_Minh"
REMINDER_MINUTES_BEFORE = 30
CHECK_TIMES = [
    time(7, 0),    # Morning
    time(12, 0),   # Noon
    time(17, 0),   # Afternoon
    time(21, 0),   # Evening
]

# -- Database --
DB_PATH = Path(__file__).resolve().parent.parent / "data" / "bot.db"
