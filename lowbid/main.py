import asyncio
import logging
from contextlib import asynccontextmanager
from fastapi import FastAPI, Depends
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import engine, get_db
from app.auth import require_mobile_or_webhook_auth
from app.config import UPLOAD_DIR, get_public_base_url, PRIVATE_URL_CHANNEL_ID
from app.activity_service import record_server_startup, record_server_shutdown
from app.telebirr_service import broadcast_url_to_private_channel
from app.api import router as auction_router
from app.telebirr_routes import (
    router as telebirr_router,
    TelebirrWebhookPayload,
    receive_telebirr_sms_webhook
)
from app.bot import bot, dp
from app.worker import start_worker, scheduler

logger = logging.getLogger("main")

POSTGRES_DDL_STATEMENTS = [
    'CREATE EXTENSION IF NOT EXISTS "pgcrypto"',
    """
    DO $$ BEGIN
        CREATE TYPE auction_status AS ENUM ('active', 'closed', 'cancelled');
    EXCEPTION
        WHEN duplicate_object THEN null;
    END $$;
    """,
    """
    DO $$ BEGIN
        CREATE TYPE ticket_status AS ENUM ('unused', 'used');
    EXCEPTION
        WHEN duplicate_object THEN null;
    END $$;
    """,
    """
    CREATE TABLE IF NOT EXISTS users (
        user_id BIGINT PRIMARY KEY,
        username VARCHAR(255),
        telebirr_phone VARCHAR(50),
        telebirr_name VARCHAR(255),
        is_banned BOOLEAN DEFAULT FALSE,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
    )
    """,
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS telebirr_phone VARCHAR(50)",
    "ALTER TABLE users ADD COLUMN IF NOT EXISTS telebirr_name VARCHAR(255)",
    """
    CREATE TABLE IF NOT EXISTS items (
        item_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        title VARCHAR(255) NOT NULL,
        description TEXT,
        channel_post_id BIGINT,
        status auction_status DEFAULT 'active',
        deadline TIMESTAMP WITH TIME ZONE NOT NULL,
        ticket_price_etb NUMERIC(10, 2) NOT NULL DEFAULT 50.00,
        winner_user_id BIGINT REFERENCES users(user_id),
        winning_bid NUMERIC(10, 2),
        created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
    )
    """,
    "ALTER TABLE items ADD COLUMN IF NOT EXISTS ticket_price_etb NUMERIC(10, 2) NOT NULL DEFAULT 50.00",
    "ALTER TABLE items ADD COLUMN IF NOT EXISTS image_url TEXT",
    """
    CREATE TABLE IF NOT EXISTS tickets (
        ticket_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        provider VARCHAR(50) NOT NULL DEFAULT 'telebirr',
        transaction_id VARCHAR(150) UNIQUE NOT NULL,
        item_id UUID NOT NULL REFERENCES items(item_id) ON DELETE CASCADE,
        user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        amount_etb NUMERIC(10, 2) NOT NULL,
        status ticket_status DEFAULT 'unused',
        created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
        paid_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
        used_at TIMESTAMP WITH TIME ZONE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_tickets_user_item_status ON tickets (user_id, item_id, status)",
    """
    CREATE TABLE IF NOT EXISTS bids (
        bid_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        item_id UUID NOT NULL REFERENCES items(item_id) ON DELETE CASCADE,
        user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        bid_amount NUMERIC(10, 2) NOT NULL CHECK (bid_amount > 0),
        ticket_id UUID UNIQUE REFERENCES tickets(ticket_id),
        bid_time TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
    )
    """,
    "ALTER TABLE bids ADD COLUMN IF NOT EXISTS ticket_id UUID UNIQUE REFERENCES tickets(ticket_id)",
    "CREATE INDEX IF NOT EXISTS idx_bids_item_amount ON bids (item_id, bid_amount)",
    "CREATE UNIQUE INDEX IF NOT EXISTS idx_unique_user_item_bid ON bids (item_id, user_id, bid_amount)",
    """
    CREATE TABLE IF NOT EXISTS telebirr_sms_payments (
        sms_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        queue_id VARCHAR(100),
        transaction_id VARCHAR(100) UNIQUE NOT NULL,
        amount NUMERIC(10, 2) NOT NULL,
        payer_phone VARCHAR(50),
        payer_name VARCHAR(255),
        recipient VARCHAR(255),
        balance NUMERIC(10, 2),
        transaction_type VARCHAR(50) DEFAULT 'RECEIVED',
        raw_body TEXT NOT NULL,
        matched_status VARCHAR(50) DEFAULT 'unmatched',
        matched_purgatory_id UUID,
        received_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_sms_tx_id ON telebirr_sms_payments (transaction_id)",
    "CREATE INDEX IF NOT EXISTS idx_sms_payer_phone ON telebirr_sms_payments (payer_phone)",
    """
    CREATE TABLE IF NOT EXISTS bids_purgatory (
        purgatory_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        item_id UUID NOT NULL REFERENCES items(item_id) ON DELETE CASCADE,
        user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        telebirr_phone VARCHAR(50) NOT NULL,
        telebirr_name VARCHAR(255),
        claimed_tx_id VARCHAR(150),
        claimed_amount NUMERIC(10, 2) NOT NULL,
        bid_amount NUMERIC(10, 2) NOT NULL CHECK (bid_amount > 0),
        status VARCHAR(50) DEFAULT 'pending_match',
        complaint_at TIMESTAMP WITH TIME ZONE,
        complaint_notes TEXT,
        manual_eval_status VARCHAR(50) DEFAULT 'pending',
        idempotency_key VARCHAR(100),
        created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
    )
    """,
    "ALTER TABLE bids_purgatory ADD COLUMN IF NOT EXISTS idempotency_key VARCHAR(100)",
    "CREATE INDEX IF NOT EXISTS idx_purgatory_status ON bids_purgatory (status)",
    "CREATE INDEX IF NOT EXISTS idx_purgatory_tx_id ON bids_purgatory (claimed_tx_id)",
    "CREATE INDEX IF NOT EXISTS idx_purgatory_phone ON bids_purgatory (telebirr_phone)",
    "CREATE INDEX IF NOT EXISTS idx_purgatory_idempotency ON bids_purgatory (user_id, idempotency_key)",
    """
    CREATE TABLE IF NOT EXISTS bids_hell (
        hell_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        purgatory_id UUID NOT NULL,
        item_id UUID NOT NULL REFERENCES items(item_id) ON DELETE CASCADE,
        user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        telebirr_phone VARCHAR(50) NOT NULL,
        telebirr_name VARCHAR(255),
        claimed_tx_id VARCHAR(150),
        claimed_amount NUMERIC(10, 2) NOT NULL,
        bid_amount NUMERIC(10, 2) NOT NULL,
        reason VARCHAR(255) DEFAULT 'auction_closed_unconfirmed',
        moved_to_hell_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
        complaint_deadline TIMESTAMP WITH TIME ZONE NOT NULL,
        complaint_submitted_at TIMESTAMP WITH TIME ZONE,
        complaint_notes TEXT,
        status VARCHAR(50) DEFAULT 'unclaimed'
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_hell_status ON bids_hell (status)",
    "CREATE INDEX IF NOT EXISTS idx_hell_deadline ON bids_hell (complaint_deadline, status)",
    """
    CREATE TABLE IF NOT EXISTS complaints (
        complaint_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        user_id BIGINT NOT NULL REFERENCES users(user_id) ON DELETE CASCADE,
        purgatory_id UUID,
        hell_id UUID,
        item_id UUID,
        telebirr_phone VARCHAR(50) NOT NULL,
        telebirr_name VARCHAR(255),
        claimed_tx_id VARCHAR(150),
        claimed_amount NUMERIC(10, 2),
        bid_amount NUMERIC(10, 2),
        notes TEXT NOT NULL,
        status VARCHAR(50) DEFAULT 'open',
        resolution_notes TEXT,
        resolved_by VARCHAR(100),
        created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
        resolved_at TIMESTAMP WITH TIME ZONE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_complaints_status ON complaints (status, created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_complaints_user ON complaints (user_id)",
    """
    CREATE TABLE IF NOT EXISTS activity_logs (
        log_id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
        event_type VARCHAR(80) NOT NULL,
        actor VARCHAR(120) DEFAULT 'system',
        summary TEXT NOT NULL,
        details TEXT,
        created_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_activity_created ON activity_logs (created_at DESC)",
    "CREATE INDEX IF NOT EXISTS idx_activity_type ON activity_logs (event_type)",
    """
    CREATE TABLE IF NOT EXISTS server_sessions (
        session_id VARCHAR(100) PRIMARY KEY,
        started_at TIMESTAMP WITH TIME ZONE NOT NULL,
        last_heartbeat_at TIMESTAMP WITH TIME ZONE NOT NULL,
        stopped_at TIMESTAMP WITH TIME ZONE,
        downtime_seconds INTEGER DEFAULT 0,
        status VARCHAR(50) DEFAULT 'running'
    )
    """,
]

SQLITE_DDL_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS users (
        user_id INTEGER PRIMARY KEY,
        username TEXT,
        telebirr_phone TEXT,
        telebirr_name TEXT,
        is_banned INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS items (
        item_id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        description TEXT,
        image_url TEXT,
        channel_post_id INTEGER,
        status TEXT DEFAULT 'active',
        deadline TIMESTAMP NOT NULL,
        ticket_price_etb NUMERIC DEFAULT 50.00,
        winner_user_id INTEGER,
        winning_bid NUMERIC,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS tickets (
        ticket_id TEXT PRIMARY KEY,
        provider TEXT NOT NULL DEFAULT 'telebirr',
        transaction_id TEXT UNIQUE NOT NULL,
        item_id TEXT NOT NULL,
        user_id INTEGER NOT NULL,
        amount_etb NUMERIC NOT NULL,
        status TEXT DEFAULT 'unused',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        paid_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        used_at TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bids (
        bid_id TEXT PRIMARY KEY,
        item_id TEXT NOT NULL,
        user_id INTEGER NOT NULL,
        bid_amount NUMERIC NOT NULL,
        ticket_id TEXT UNIQUE,
        bid_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS telebirr_sms_payments (
        sms_id TEXT PRIMARY KEY,
        queue_id TEXT,
        transaction_id TEXT UNIQUE NOT NULL,
        amount NUMERIC NOT NULL,
        payer_phone TEXT,
        payer_name TEXT,
        recipient TEXT,
        balance NUMERIC,
        transaction_type TEXT DEFAULT 'RECEIVED',
        raw_body TEXT NOT NULL,
        matched_status TEXT DEFAULT 'unmatched',
        matched_purgatory_id TEXT,
        received_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bids_purgatory (
        purgatory_id TEXT PRIMARY KEY,
        item_id TEXT NOT NULL,
        user_id INTEGER NOT NULL,
        telebirr_phone TEXT NOT NULL,
        telebirr_name TEXT,
        claimed_tx_id TEXT,
        claimed_amount NUMERIC NOT NULL,
        bid_amount NUMERIC NOT NULL,
        status TEXT DEFAULT 'pending_match',
        complaint_at TIMESTAMP,
        complaint_notes TEXT,
        manual_eval_status TEXT DEFAULT 'pending',
        idempotency_key TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bids_hell (
        hell_id TEXT PRIMARY KEY,
        purgatory_id TEXT NOT NULL,
        item_id TEXT NOT NULL,
        user_id INTEGER NOT NULL,
        telebirr_phone TEXT NOT NULL,
        telebirr_name TEXT,
        claimed_tx_id TEXT,
        claimed_amount NUMERIC NOT NULL,
        bid_amount NUMERIC NOT NULL,
        reason TEXT DEFAULT 'auction_closed_unconfirmed',
        moved_to_hell_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        complaint_deadline TIMESTAMP NOT NULL,
        complaint_submitted_at TIMESTAMP,
        complaint_notes TEXT,
        status TEXT DEFAULT 'unclaimed'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS complaints (
        complaint_id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL,
        purgatory_id TEXT,
        hell_id TEXT,
        item_id TEXT,
        telebirr_phone TEXT NOT NULL,
        telebirr_name TEXT,
        claimed_tx_id TEXT,
        claimed_amount NUMERIC,
        bid_amount NUMERIC,
        notes TEXT NOT NULL,
        status TEXT DEFAULT 'open',
        resolution_notes TEXT,
        resolved_by TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        resolved_at TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS activity_logs (
        log_id TEXT PRIMARY KEY,
        event_type TEXT NOT NULL,
        actor TEXT DEFAULT 'system',
        summary TEXT NOT NULL,
        details TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS server_sessions (
        session_id TEXT PRIMARY KEY,
        started_at TIMESTAMP NOT NULL,
        last_heartbeat_at TIMESTAMP NOT NULL,
        stopped_at TIMESTAMP,
        downtime_seconds INTEGER DEFAULT 0,
        status TEXT DEFAULT 'running'
    )
    """,
]


async def init_db_schema():
    """Ensures all auction, Telebirr SMS, and Realm tables exist on startup."""
    statements = (
        POSTGRES_DDL_STATEMENTS
        if engine.dialect.name == "postgresql"
        else SQLITE_DDL_STATEMENTS
    )
    async with engine.begin() as conn:
        for stmt in statements:
            await conn.execute(text(stmt))


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db_schema()
    await record_server_startup()
    start_worker()

    base_url = get_public_base_url()
    if PRIVATE_URL_CHANNEL_ID and base_url.startswith("https://") and "your-domain.com" not in base_url:
        try:
            await broadcast_url_to_private_channel(
                public_base_url=base_url,
                webhook_url=f"{base_url}/api/telebirr/webhook",
            )
        except Exception as exc:
            logger.warning(f"Startup private URL broadcast skipped: {exc}")

    polling_task = None
    if bot:
        async def _safe_bot_polling():
            try:
                await dp.start_polling(bot, handle_signals=False)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning(f"Telegram bot polling stopped: {exc}")

        polling_task = asyncio.create_task(_safe_bot_polling())

    yield

    if polling_task:
        polling_task.cancel()
    if scheduler.running:
        scheduler.shutdown(wait=False)
    await record_server_shutdown()


app = FastAPI(title="Lowest Unique Bid Auction API with Telebirr Forwarder", lifespan=lifespan)

app.include_router(auction_router)
app.include_router(telebirr_router)

app.mount("/webapp", StaticFiles(directory="webapp", html=True), name="webapp")
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")


@app.get("/")
async def root():
    return RedirectResponse(url="/dashboard")


@app.get("/dashboard")
async def get_dashboard():
    return FileResponse("webapp/dashboard.html")


@app.post("/api/telebirr-webhook", include_in_schema=False)
async def telebirr_webhook_legacy_alias(
    payload: TelebirrWebhookPayload,
    _auth: str = Depends(require_mobile_or_webhook_auth),
    db: AsyncSession = Depends(get_db)
):
    """Compatibility alias for legacy /api/telebirr-webhook URL path."""
    return await receive_telebirr_sms_webhook(payload=payload, _auth=_auth, db=db)


@app.get("/health")
async def health():
    return {"status": "healthy"}
