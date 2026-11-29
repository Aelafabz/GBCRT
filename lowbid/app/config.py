import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
BOT_USERNAME = os.getenv("BOT_USERNAME", "")
CHANNEL_ID = int(os.getenv("CHANNEL_ID", "0"))
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")
WEBAPP_URL = os.getenv("WEBAPP_URL", f"{PUBLIC_BASE_URL}/webapp/index.html")

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql+asyncpg://postgres:postgres@localhost:5432/lub_auction"
)
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")

TELEBIRR_ENCRYPTION_KEY = os.getenv(
    "TELEBIRR_ENCRYPTION_KEY",
    "telebirr-secret-encryption-key-2026!"
)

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
