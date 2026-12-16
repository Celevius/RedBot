import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .bot import RedBot
from .config import Config, _load_dotenv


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
    _load_dotenv(Path(".env"))  # so LOG_FILE from .env applies before logging starts
    setup_logging()
    config = Config.from_env()
    RedBot(config).run(config.token, log_handler=None)


if __name__ == "__main__":
    main()
