"""BotEPU entry point — init database, start bot with auto-restart on crash."""

import logging
import sys
import time

from src.bot import create_bot
from src.database import init_db

logging.basicConfig(
    format="%(asctime)s [%(name)s] %(levelname)s: %(message)s",
    level=logging.INFO,
    handlers=[logging.StreamHandler(sys.stdout)],
)
logger = logging.getLogger(__name__)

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
