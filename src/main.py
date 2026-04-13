"""BotEPU entry point — init database, start bot with auto-restart on crash."""

import logging
import os
import signal
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

from src.bot import create_bot
from src.database import init_db

LOG_DIR = Path(os.environ.get("BOT_LOG_DIR", "/app/data/logs"))
try:
    LOG_DIR.mkdir(parents=True, exist_ok=True)
except PermissionError:
    LOG_DIR = Path("./logs")
    LOG_DIR.mkdir(parents=True, exist_ok=True)

_LOG_FORMAT = "%(asctime)s [%(name)s] %(levelname)s: %(message)s"
_file_handler = RotatingFileHandler(
    LOG_DIR / "bot.log",
    maxBytes=5 * 1024 * 1024,
    backupCount=5,
    encoding="utf-8",
)
_file_handler.setFormatter(logging.Formatter(_LOG_FORMAT))

logging.basicConfig(
    format=_LOG_FORMAT,
    level=logging.INFO,
    handlers=[logging.StreamHandler(sys.stdout), _file_handler],
)

# Reduce noise — apscheduler cleanup spam evicts crash evidence from rotation
logging.getLogger("apscheduler.executors.default").setLevel(logging.WARNING)
logging.getLogger("apscheduler.scheduler").setLevel(logging.WARNING)
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("telegram.ext").setLevel(logging.WARNING)

logger = logging.getLogger(__name__)


def _signal_handler(signum: int, _frame: object) -> None:
    # Graceful shutdown trace — distinguishes SIGTERM/SIGINT from SIGKILL/OOM
    logger.warning("Received signal %s — shutting down", signal.Signals(signum).name)
    sys.exit(0)


signal.signal(signal.SIGTERM, _signal_handler)
signal.signal(signal.SIGINT, _signal_handler)

# Retry config for connection failures
MAX_RETRIES = 0       # 0 = unlimited retries
RETRY_DELAY = 30      # seconds between retries
MAX_RETRY_DELAY = 300  # max backoff 5 minutes


def main() -> None:
    """Start BotEPU with automatic restart on crashes."""
    logger.info("Initializing BotEPU...")
    init_db()
    logger.info("Database initialized")

    attempt = 0
    while True:
        try:
            attempt += 1
            logger.info("Starting bot (attempt %d)...", attempt)
            app = create_bot()
            app.run_polling(drop_pending_updates=True)
            # If run_polling returns normally, exit
            break

        except KeyboardInterrupt:
            logger.info("Bot stopped by user")
            break

        except Exception as e:
            delay = min(RETRY_DELAY * (2 ** min(attempt - 1, 5)), MAX_RETRY_DELAY)
            logger.error("Bot crashed: %s. Restarting in %ds...", e, delay)
            time.sleep(delay)

            if MAX_RETRIES and attempt >= MAX_RETRIES:
                logger.error("Max retries (%d) reached. Exiting.", MAX_RETRIES)
                sys.exit(1)


if __name__ == "__main__":
    main()
