import logging
import os
import secrets
from dotenv import load_dotenv

load_dotenv()

_config_logger = logging.getLogger("config")

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
BOT_USERNAME = os.getenv("BOT_USERNAME", "")
CHANNEL_ID = int(os.getenv("CHANNEL_ID", "0") or "0")
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")
WEBAPP_URL = os.getenv("WEBAPP_URL", f"{PUBLIC_BASE_URL}/webapp/index.html")
UPLOAD_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "uploads",
)
os.makedirs(UPLOAD_DIR, exist_ok=True)


def get_public_base_url() -> str:
    return PUBLIC_BASE_URL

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
