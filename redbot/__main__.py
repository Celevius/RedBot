import logging
import os
import sys
import time
from logging.handlers import RotatingFileHandler

from .bot import RedBot
from .config import Config, MissingTokenError, _load_dotenv


CONFIG_ERROR_WAIT = 300  # seconds


def setup_logging() -> None:
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    log_file = os.environ.get("LOG_FILE")
    if log_file:
        os.makedirs(os.path.dirname(os.path.abspath(log_file)), exist_ok=True)
        # Keeps the log at most ~40 MB: the current file plus three old ones of 10 MB.
        handlers.append(RotatingFileHandler(log_file, maxBytes=10 * 1024 * 1024, backupCount=3, encoding="utf-8"))
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=handlers)


def main() -> None:
    _load_dotenv()  # so LOG_FILE from .env applies before logging starts
    setup_logging()
    try:
        config = Config.from_env()
    except MissingTokenError as exc:
        logging.getLogger("redbot").error("%s", exc.code)
        # Docker/the Windows task restart the bot right away; wait so the log isn't flooded.
        if not sys.stdin or not sys.stdin.isatty():
            time.sleep(CONFIG_ERROR_WAIT)
        raise SystemExit(2) from None
    RedBot(config).run(config.token, log_handler=None)


if __name__ == "__main__":
    main()
