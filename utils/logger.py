"""
utils/logger.py
---------------
Centralized logging setup for Visha Auto.

Features:
  - Colored console output (via colorlog)
  - Rotating file handler (10 MB max, 5 backups)
  - Single call to get_logger() from any module
  - Log level driven by LOG_LEVEL env variable or config.json
"""

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

import colorlog
from dotenv import load_dotenv

# Load .env so LOG_LEVEL is available before config.json is parsed
load_dotenv()

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
DEFAULT_LOG_LEVEL = "INFO"
DEFAULT_LOG_FILE  = "logs/app.log"
MAX_BYTES         = 10 * 1024 * 1024   # 10 MB
BACKUP_COUNT      = 5

# Colour mapping per level for console output
LOG_COLORS = {
    "DEBUG":    "cyan",
    "INFO":     "green",
    "WARNING":  "yellow",
    "ERROR":    "red",
    "CRITICAL": "bold_red",
}

# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _ensure_log_dir(log_file: str) -> None:
    """Create the log directory if it does not already exist."""
    log_dir = Path(log_file).parent
    log_dir.mkdir(parents=True, exist_ok=True)


def _build_console_handler(level: int) -> logging.Handler:
    """Return a coloured StreamHandler writing to stdout."""
    console_formatter = colorlog.ColoredFormatter(
        fmt=(
            "%(log_color)s%(asctime)s [%(levelname)-8s]%(reset)s "
            "%(bold_white)s%(name)s%(reset)s — %(message)s"
        ),
        datefmt="%Y-%m-%d %H:%M:%S",
        log_colors=LOG_COLORS,
        reset=True,
    )
    handler = logging.StreamHandler()
    handler.setLevel(level)
    handler.setFormatter(console_formatter)
    return handler


def _build_file_handler(
    log_file: str,
    level: int,
    max_bytes: int = MAX_BYTES,
    backup_count: int = BACKUP_COUNT,
) -> logging.Handler:
    """Return a RotatingFileHandler writing plain-text logs."""
    _ensure_log_dir(log_file)
    file_formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)-8s] %(name)s — %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    handler = RotatingFileHandler(
        filename=log_file,
        maxBytes=max_bytes,
        backupCount=backup_count,
        encoding="utf-8",
    )
    handler.setLevel(level)
    handler.setFormatter(file_formatter)
    return handler


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

# Track configured loggers so we only add handlers once per name
_configured_loggers: set[str] = set()


def setup_root_logger(
    log_level: str | None = None,
    log_file: str | None = None,
    max_bytes: int = MAX_BYTES,
    backup_count: int = BACKUP_COUNT,
) -> None:
    """
    Configure the root logger once for the entire application.

    Call this **once** from `main.py` before any other imports that log.

    Args:
        log_level:    Logging level string (e.g. "DEBUG", "INFO").
                      Falls back to the LOG_LEVEL env variable, then "INFO".
        log_file:     Path to the rotating log file.
                      Falls back to DEFAULT_LOG_FILE.
        max_bytes:    Maximum log file size before rotation.
        backup_count: Number of rotated backup files to keep.
    """
    resolved_level_str = (
        log_level
        or os.getenv("LOG_LEVEL", DEFAULT_LOG_LEVEL)
    ).upper()

    resolved_level = getattr(logging, resolved_level_str, logging.INFO)
    resolved_file  = log_file or os.getenv("LOG_FILE", DEFAULT_LOG_FILE)

    root = logging.getLogger()

    # Avoid adding duplicate handlers if called more than once
    if root.handlers:
        return

    root.setLevel(resolved_level)
    root.addHandler(_build_console_handler(resolved_level))
    root.addHandler(
        _build_file_handler(
            resolved_file, resolved_level, max_bytes, backup_count
        )
    )

    # Silence noisy third-party loggers
    for noisy in ("httpx", "httpcore", "asyncio", "telegram"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    logging.getLogger(__name__).info(
        "Logger initialised | level=%s | file=%s",
        resolved_level_str,
        resolved_file,
    )


def get_logger(name: str) -> logging.Logger:
    """
    Return a named logger.

    Every module should call this at module level:

        from utils.logger import get_logger
        logger = get_logger(__name__)

    Args:
        name: Usually ``__name__`` of the calling module.

    Returns:
        A configured :class:`logging.Logger` instance.
    """
    return logging.getLogger(name)
