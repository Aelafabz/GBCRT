import asyncio
import hashlib
import hmac
import json
import os
import tempfile
import urllib.parse
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

_TEST_DB_FILE = os.path.join(tempfile.gettempdir(), f"lub_webapp_test_{uuid.uuid4().hex}.db")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TEST_DB_FILE}"
os.environ["BOT_TOKEN"] = "123456:TEST_BOT_TOKEN_FOR_WEBAPP"
os.environ["CHANNEL_ID"] = "0"
os.environ["PUBLIC_BASE_URL"] = "https://demo-auction.trycloudflare.com"
os.environ["ADMIN_DASHBOARD_PASSWORD"] = "test-admin-password-2026"
os.environ["ADMIN_API_TOKEN"] = "test-admin-bearer-token"
os.environ["TELEBIRR_API_KEY"] = "test-mobile-webhook-key"
os.environ["ADMIN_SESSION_SECRET"] = "test-session-secret-hmac-key"
os.environ["TELEBIRR_ENCRYPTION_KEY"] = "test-telebirr-encryption-key-2026-x"
os.environ["URL_SYNC_KEY"] = "test-url-sync-encryption-key-2026-y"

import app.database
import app.activity_service

app.database.engine = create_async_engine(os.environ["DATABASE_URL"], echo=False)
app.database.AsyncSessionLocal = async_sessionmaker(
    app.database.engine, expire_on_commit=False, class_=AsyncSession
)
app.activity_service.AsyncSessionLocal = app.database.AsyncSessionLocal

from main import app as fastapi_app
from app.bot import _webapp_url, main_menu_keyboard


def make_telegram_init_data(user_id: int, username: str = "webapp_bidder") -> str:
    user_json = json.dumps({"id": user_id, "username": username, "first_name": "Bidder"})
    params = {
        "auth_date": str(int(datetime.now(timezone.utc).timestamp())),
        "query_id": "AAHdF6IQAAAAAN0XohDhrOrc",
        "user": user_json,
    }
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(params.items()))
    secret_key = hmac.new(b"WebAppData", os.environ["BOT_TOKEN"].encode("utf-8"), hashlib.sha256).digest()
    sig = hmac.new(secret_key, data_check.encode("utf-8"), hashlib.sha256).hexdigest()
    params["hash"] = sig
    return urllib.parse.urlencode(params)


async def _init_sqlite_tables():
    async with app.database.engine.begin() as conn:
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS users (
                user_id INTEGER PRIMARY KEY,
                username TEXT,
                telebirr_phone TEXT,
                telebirr_name TEXT,
                is_banned INTEGER DEFAULT 0,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """))
        await conn.execute(text("""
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
        """))
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS tickets (
                ticket_id TEXT PRIMARY KEY,
                provider TEXT NOT NULL,
                transaction_id TEXT UNIQUE NOT NULL,
                item_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                amount_etb NUMERIC NOT NULL,
                status TEXT DEFAULT 'unused',
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                paid_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                used_at TIMESTAMP
            )
        """))
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS bids (
                bid_id TEXT PRIMARY KEY,
                item_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                bid_amount NUMERIC NOT NULL,
                ticket_id TEXT UNIQUE,
                bid_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """))
        await conn.execute(text("""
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
        """))
        await conn.execute(text("""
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
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """))
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS bids_hell (
                hell_id TEXT PRIMARY KEY,
                purgatory_id TEXT NOT NULL,
                item_id TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                telebirr_phone TEXT NOT NULL,
                bid_amount NUMERIC NOT NULL,
                status TEXT DEFAULT 'expired',
                moved_to_hell_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                complaint_deadline TIMESTAMP,
                complaint_submitted_at TIMESTAMP
            )
        """))
        await conn.execute(text("""
            CREATE TABLE IF NOT EXISTS activity_logs (
                log_id TEXT PRIMARY KEY,
                event_type TEXT NOT NULL,
                actor TEXT,
                summary TEXT NOT NULL,
                details TEXT,
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            )
        """))


@pytest.fixture(scope="module", autouse=True)
def setup_teardown_db():
    asyncio.run(_init_sqlite_tables())
    yield
    if os.path.exists(_TEST_DB_FILE):
        os.remove(_TEST_DB_FILE)


def test_bot_menu_uses_webapp_buttons():
    kb = main_menu_keyboard()
    buttons = [btn for row in kb.keyboard for btn in row]
    assert len(buttons) == 4
    assert all(btn.web_app is not None for btn in buttons)
    assert buttons[0].web_app.url.endswith("/webapp/index.html")
    assert "view=mybids" in buttons[1].web_app.url
    assert "view=profile" in buttons[2].web_app.url
    assert "view=complaint" in buttons[3].web_app.url
    assert "item_id=abc" in _webapp_url(item_id="abc")


def test_webapp_bid_requires_tx_and_reconciles():
    asyncio.run(_run_webapp_bid_flow())


async def _run_webapp_bid_flow():
    item_id = str(uuid.uuid4())
    deadline = (datetime.now(timezone.utc) + timedelta(hours=2)).strftime("%Y-%m-%d %H:%M:%S")
    sms_tx = "CC49O55U1N"

    async with app.database.AsyncSessionLocal() as db:
        async with db.begin():
            await db.execute(
                text("""
                    INSERT INTO items (item_id, title, description, status, deadline, ticket_price_etb)
                    VALUES (:i, 'MacBook Pro', 'Test auction', 'active', :d, 50.00)
                """),
                {"i": item_id, "d": deadline},
            )
            await db.execute(
                text("""
                    INSERT INTO telebirr_sms_payments (sms_id, transaction_id, amount, transaction_type, raw_body, matched_status)
                    VALUES (:s, :tx, 50.00, 'RECEIVED', 'You have received ETB 50.00. Transaction number is CC49O55U1N.', 'unmatched')
                """),
                {"s": str(uuid.uuid4()), "tx": sms_tx},
            )

    headers = {"X-Telegram-Init-Data": make_telegram_init_data(777001, "webapp_tester")}
    transport = ASGITransport(app=fastapi_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. Missing transaction number is rejected
        bad_resp = await client.post(
            "/api/telebirr/bids/submit",
            headers=headers,
            json={"item_id": item_id, "bid_amount": 12.34, "payment_input": "I already paid 50 birr"},
        )
        assert bad_resp.status_code == 400
        assert "Transaction number is required" in bad_resp.json()["detail"]

        # 2. Valid SMS not yet received by phone -> pending_verification
        pending_resp = await client.post(
            "/api/telebirr/bids/submit",
            headers=headers,
            json={"item_id": item_id, "bid_amount": 12.34, "payment_input": "PENDINGTX99"},
        )
        assert pending_resp.status_code == 200
        pending_data = pending_resp.json()
        assert pending_data["verification_status"] == "pending_verification"
        assert pending_data["transaction_id"] == "PENDINGTX99"

        # 3. Duplicate pending transaction number is rejected
        dup_pending_resp = await client.post(
            "/api/telebirr/bids/submit",
            headers=headers,
            json={"item_id": item_id, "bid_amount": 15.00, "payment_input": "PENDINGTX99"},
        )
        assert dup_pending_resp.status_code == 409

        # 4. Full Telebirr SMS whose transaction number matches phone SMS -> immediate confirmation
        sms_text = (
            "Dear Customer, you have received ETB 50.00 from 0911223344 on 27/12/2026. "
            "Transaction number is CC49O55U1N."
        )
        ok_resp = await client.post(
            "/api/telebirr/bids/submit",
            headers=headers,
            json={"item_id": item_id, "bid_amount": 14.27, "payment_input": sms_text},
        )
        assert ok_resp.status_code == 200
        ok_data = ok_resp.json()
        assert ok_data["verification_status"] == "confirmed"
        assert ok_data["transaction_id"] == sms_tx

        # 5. Polling status endpoint also reports confirmed
        status_resp = await client.get(f"/api/telebirr/purgatory/status/{ok_data['purgatory_id']}")
        assert status_resp.status_code == 200
        assert status_resp.json()["verification_status"] == "confirmed"

        # 6. Reusing already-consumed transaction number is rejected
        reuse_resp = await client.post(
            "/api/telebirr/bids/submit",
            headers=headers,
            json={"item_id": item_id, "bid_amount": 19.99, "payment_input": sms_tx},
        )
        assert reuse_resp.status_code == 409
