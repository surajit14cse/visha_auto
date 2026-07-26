"""
utils/config_loader.py
-----------------------
Loads, validates, and exposes the application configuration.

Sources (in priority order):
  1. .env          — secrets (credentials, API keys, proxy URLs)
  2. config.json   — structural settings (portal, applicant, scanner, etc.)

Usage:
    from utils.config_loader import cfg, env

    print(cfg.portal.base_url)
    print(env.portal_password)
"""

import json
import os
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional

from dotenv import load_dotenv

# Load .env from the project root (one level above this file)
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(_PROJECT_ROOT / ".env")


# ===========================================================================
#  .env  —  typed wrapper for all environment variables
# ===========================================================================

@dataclass(frozen=True)
class EnvConfig:
    """All secrets pulled from the .env file."""

    # Portal auth
    portal_username: str
    portal_password: str

    # Proxies  (comma-separated list of proxy URLs)
    proxy_list: list[str]

    # Captcha API keys
    twocaptcha_api_key: str
    capsolver_api_key: str

    # Email / OTP
    email_address: str
    email_app_password: str
    imap_server: str
    imap_port: int

    # Telegram
    telegram_bot_token: str
    telegram_chat_id: str

    # Logging
    log_level: str

    @classmethod
    def from_environment(cls) -> "EnvConfig":
        """Build an EnvConfig from the current process environment."""

        def _require(key: str) -> str:
            value = os.getenv(key, "").strip()
            if not value:
                raise EnvironmentError(
                    f"Required environment variable '{key}' is missing or empty. "
                    f"Please fill it in your .env file."
                )
            return value

        def _optional(key: str, default: str = "") -> str:
            return os.getenv(key, default).strip()

        raw_proxies = _optional("PROXY_LIST", "")
        proxy_list = [p.strip() for p in raw_proxies.split(",") if p.strip()]

        return cls(
            portal_username=_require("PORTAL_USERNAME"),
            portal_password=_require("PORTAL_PASSWORD"),
            proxy_list=proxy_list,
            twocaptcha_api_key=_optional("TWOCAPTCHA_API_KEY"),
            capsolver_api_key=_optional("CAPSOLVER_API_KEY"),
            email_address=_require("EMAIL_ADDRESS"),
            email_app_password=_require("EMAIL_APP_PASSWORD"),
            imap_server=_optional("IMAP_SERVER", "imap.gmail.com"),
            imap_port=int(_optional("IMAP_PORT", "993")),
            telegram_bot_token=_optional("TELEGRAM_BOT_TOKEN"),
            telegram_chat_id=_optional("TELEGRAM_CHAT_ID"),
            log_level=_optional("LOG_LEVEL", "INFO").upper(),
        )


# ===========================================================================
#  config.json  —  nested dataclasses mirroring JSON structure
# ===========================================================================

@dataclass
class PortalConfig:
    name: str
    base_url: str
    login_url: str
    appointment_url: str
    confirmation_url: str
    visa_form_url: str = ""
    country_of_application: str = ""
    visa_category: str = ""
    visa_sub_category: str = ""
    visa_center: str = ""
    appointment_type: str = ""
    port_of_arrival_india: str = ""
    login_selectors: dict = field(default_factory=dict)




@dataclass
class PassportConfig:
    number: str
    issue_date: str
    expiry_date: str
    issue_country: str
    issue_place: str


@dataclass
class AddressConfig:
    street: str
    city: str
    state: str
    postal_code: str
    country: str


@dataclass
class ApplicantConfig:
    title: str
    first_name: str
    last_name: str
    date_of_birth: str
    nationality: str
    gender: str
    phone: str
    email: str
    passport: PassportConfig
    address: AddressConfig


@dataclass
class PreferredDatesConfig:
    earliest: str
    latest: str


@dataclass
class ScannerConfig:
    poll_interval_min_seconds: int
    poll_interval_max_seconds: int
    max_retries: int
    backoff_base_seconds: int
    preferred_dates: PreferredDatesConfig
    preferred_times: list[str]
    num_applicants: int


@dataclass
class ViewportConfig:
    width: int
    height: int


@dataclass
class BrowserConfig:
    headless: bool
    slow_mo_ms: int
    default_timeout_ms: int
    viewport: ViewportConfig
    locale: str
    timezone: str


@dataclass
class CaptchaConfig:
    provider: str       # "2captcha" | "capsolver"
    max_wait_seconds: int
    retry_attempts: int


@dataclass
class SessionConfig:
    cookie_file: str
    keepalive_interval_seconds: int
    session_timeout_seconds: int


@dataclass
class NotificationsConfig:
    telegram_enabled: bool
    send_screenshots: bool
    screenshot_dir: str


@dataclass
class LoggingConfig:
    log_file: str
    max_bytes: int
    backup_count: int


@dataclass
class AppConfig:
    """Root config object representing the full config.json structure."""
    portal: PortalConfig
    applicant: ApplicantConfig
    scanner: ScannerConfig
    browser: BrowserConfig
    captcha: CaptchaConfig
    session: SessionConfig
    notifications: NotificationsConfig
    logging: LoggingConfig

    @classmethod
    def from_dict(cls, data: dict) -> "AppConfig":
        """Deserialise a raw dictionary (from JSON) into AppConfig."""
        p = data["portal"]
        a = data["applicant"]
        s = data["scanner"]
        b = data["browser"]
        cap = data["captcha"]
        ses = data["session"]
        n = data["notifications"]
        lg = data["logging"]

        return cls(
            portal=PortalConfig(**{k: v for k, v in p.items() if not k.startswith("_")}),
            applicant=ApplicantConfig(
                title=a["title"],
                first_name=a["first_name"],
                last_name=a["last_name"],
                date_of_birth=a["date_of_birth"],
                nationality=a["nationality"],
                gender=a["gender"],
                phone=a["phone"],
                email=a["email"],
                passport=PassportConfig(**a["passport"]),
                address=AddressConfig(**a["address"]),
            ),
            scanner=ScannerConfig(
                poll_interval_min_seconds=s["poll_interval_min_seconds"],
                poll_interval_max_seconds=s["poll_interval_max_seconds"],
                max_retries=s["max_retries"],
                backoff_base_seconds=s["backoff_base_seconds"],
                preferred_dates=PreferredDatesConfig(**s["preferred_dates"]),
                preferred_times=s["preferred_times"],
                num_applicants=s["num_applicants"],
            ),
            browser=BrowserConfig(
                headless=b["headless"],
                slow_mo_ms=b["slow_mo_ms"],
                default_timeout_ms=b["default_timeout_ms"],
                viewport=ViewportConfig(**b["viewport"]),
                locale=b["locale"],
                timezone=b["timezone"],
            ),
            captcha=CaptchaConfig(**cap),
            session=SessionConfig(**ses),
            notifications=NotificationsConfig(**n),
            logging=LoggingConfig(**lg),
        )


# ===========================================================================
#  Module-level singletons — import these directly
# ===========================================================================

def _load_config(path: Path) -> AppConfig:
    """Read config.json and return a validated AppConfig."""
    if not path.exists():
        raise FileNotFoundError(
            f"config.json not found at: {path}\n"
            "Make sure you are running from the project root."
        )
    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    return AppConfig.from_dict(raw)


# Lazy-load on first import; crashes early if anything is missing
try:
    cfg: AppConfig = _load_config(_PROJECT_ROOT / "config.json")
    env: EnvConfig = EnvConfig.from_environment()
except (FileNotFoundError, EnvironmentError, KeyError) as _exc:
    import sys
    print(f"[FATAL] Configuration error: {_exc}")
    sys.exit(1)
