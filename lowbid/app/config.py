import logging
import os
import secrets
import time
from typing import Optional
from dotenv import load_dotenv, dotenv_values

load_dotenv()

_config_logger = logging.getLogger("config")

_ENV_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    ".env",
)

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
BOT_USERNAME = os.getenv("BOT_USERNAME", "")
CHANNEL_ID = int(os.getenv("CHANNEL_ID", "0") or "0")
PRIVATE_URL_CHANNEL_ID = int(os.getenv("PRIVATE_URL_CHANNEL_ID", "0") or "0")
URL_BROADCAST_BOT_TOKEN = os.getenv("URL_BROADCAST_BOT_TOKEN", "") or BOT_TOKEN
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")
WEBAPP_URL = os.getenv("WEBAPP_URL", f"{PUBLIC_BASE_URL}/webapp/index.html")
UPLOAD_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "uploads",
)
os.makedirs(UPLOAD_DIR, exist_ok=True)

_runtime_public_base_url: Optional[str] = None
_runtime_webapp_url: Optional[str] = None
_runtime_updated_at: float = 0.0


def set_runtime_public_urls(
    public_base_url: Optional[str] = None,
    webapp_url: Optional[str] = None,
) -> None:
    """Updates in-memory public/webapp URLs when the tunnel URL rotates."""
    global _runtime_public_base_url, _runtime_webapp_url, _runtime_updated_at
    if public_base_url:
        cleaned = public_base_url.strip().rstrip("/")
        _runtime_public_base_url = cleaned
        if not webapp_url:
            _runtime_webapp_url = f"{cleaned}/webapp/index.html"
    if webapp_url:
        _runtime_webapp_url = webapp_url.strip()
    _runtime_updated_at = time.time()


def _read_env_file_values() -> dict:
    if not os.path.isfile(_ENV_PATH):
        return {}
    try:
        return dotenv_values(_ENV_PATH)
    except Exception:
        return {}


def _env_is_newer_than_runtime() -> bool:
    if not os.path.isfile(_ENV_PATH):
        return False
    try:
        return os.path.getmtime(_ENV_PATH) > _runtime_updated_at
    except OSError:
        return False


def get_public_base_url() -> str:
    """Returns the latest PUBLIC_BASE_URL from runtime updates or .env."""
    if _runtime_public_base_url and not _env_is_newer_than_runtime():
        return _runtime_public_base_url
    env_vals = _read_env_file_values()
    file_url = (env_vals.get("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if file_url:
        return file_url
    return _runtime_public_base_url or PUBLIC_BASE_URL


def get_webapp_url() -> str:
    """Returns the latest WEBAPP_URL from runtime updates or .env."""
    if _runtime_webapp_url and not _env_is_newer_than_runtime():
        return _runtime_webapp_url
    env_vals = _read_env_file_values()
    file_webapp = (env_vals.get("WEBAPP_URL") or "").strip()
    if file_webapp:
        return file_webapp
    file_base = (env_vals.get("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    if file_base:
        return f"{file_base}/webapp/index.html"
    return _runtime_webapp_url or WEBAPP_URL

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@localhost:5432/lub_auction"
)
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

def _required_key(name: str) -> str:
    val = os.getenv(name, "").strip()
    if len(val) < 24 or val.startswith("replace-with") or val == "telebirr-secret-encryption-key-2026!":
        raise RuntimeError(f"{name} must be set to your own random value (24+ characters).")
    return val


TELEBIRR_ENCRYPTION_KEY = _required_key("TELEBIRR_ENCRYPTION_KEY")
URL_SYNC_KEY = _required_key("URL_SYNC_KEY")
if URL_SYNC_KEY == TELEBIRR_ENCRYPTION_KEY:
    raise RuntimeError("URL_SYNC_KEY must differ from TELEBIRR_ENCRYPTION_KEY.")

MERCHANT_ACCOUNT_HOLDER = os.getenv("MERCHANT_ACCOUNT_HOLDER", "LUB Auctions Ethiopia")
MERCHANT_ACCOUNTS = {
    "telebirr": {
        "label": "Telebirr",
        "account": os.getenv("MERCHANT_TELEBIRR_PHONE", "0911223344"),
        "placeholder": "e.g. CC49O55U1N"
    }
}

ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}


def _env_or_ephemeral(name: str, length_bytes: int = 24, log_value: bool = False) -> str:
    val = os.getenv(name, "").strip()
    if val:
        return val
    generated = secrets.token_urlsafe(length_bytes)
    if log_value:
        _config_logger.warning(
            f"{name} is not set in .env; generated ephemeral secret for this session: {generated}"
        )
    else:
        _config_logger.warning(
            f"{name} is not set in .env; generated ephemeral secret for this session."
        )
    return generated


ADMIN_DASHBOARD_PASSWORD = _env_or_ephemeral("ADMIN_DASHBOARD_PASSWORD", 18, log_value=True)
ADMIN_API_TOKEN = _env_or_ephemeral("ADMIN_API_TOKEN", 24, log_value=False)
TELEBIRR_API_KEY = _env_or_ephemeral("TELEBIRR_API_KEY", 24, log_value=True)
ADMIN_SESSION_SECRET = _env_or_ephemeral("ADMIN_SESSION_SECRET", 32, log_value=False)
