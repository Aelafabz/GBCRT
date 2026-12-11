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

# Configure isolated SQLite test DB before importing app modules
_TEST_DB_FILE = os.path.join(tempfile.gettempdir(), f"lub_features_test_{uuid.uuid4().hex}.db")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{_TEST_DB_FILE}"
os.environ["BOT_TOKEN"] = "123456:TEST_BOT_TOKEN_FOR_HMAC"
os.environ["CHANNEL_ID"] = "0"
os.environ["ADMIN_DASHBOARD_PASSWORD"] = "test-admin-password-2026"
os.environ["ADMIN_API_TOKEN"] = "test-admin-bearer-token"
os.environ["TELEBIRR_API_KEY"] = "test-mobile-webhook-key"
os.environ["ADMIN_SESSION_SECRET"] = "test-session-secret-hmac-key"

import app.database
import app.auth
import app.api
import app.activity_service

app.database.engine = create_async_engine(os.environ["DATABASE_URL"], echo=False)
app.database.AsyncSessionLocal = async_sessionmaker(
    app.database.engine, expire_on_commit=False, class_=AsyncSession
)
app.activity_service.AsyncSessionLocal = app.database.AsyncSessionLocal

from main import app as fastapi_app, init_db_schema
from app.telebirr_service import DEFAULT_ENCRYPTION_KEY, decrypt_envelope, encrypt_envelope
from app.validation import (
    validate_bid_amount,
    validate_complaint_notes,
    validate_ethiopian_phone,
    validate_full_name,
    validate_tx_id,
)


def make_telegram_init_data(user_id: int, username: str = "tester") -> str:
    user_json = json.dumps({"id": user_id, "username": username, "first_name": "Test"})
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


@pytest.fixture(scope="module", autouse=True)
def setup_teardown_db():
    asyncio.run(init_db_schema())
    yield
    if os.path.exists(_TEST_DB_FILE):
        os.remove(_TEST_DB_FILE)


def test_validation_filters():
    assert validate_ethiopian_phone("+251911223344") == "0911223344"
    assert validate_ethiopian_phone("0712345678") == "0712345678"
    assert validate_full_name("<b>Abebe</b> Kebede") == "Abebe Kebede"
    assert validate_tx_id(" cc49o55u1n ") == "CC49O55U1N"
    assert str(validate_bid_amount("12.5")) == "12.50"
    assert validate_complaint_notes("Paid 50 ETB <script>alert(1)</script> yesterday") == "Paid 50 ETB alert(1) yesterday"

    with pytest.raises(ValueError):
        validate_ethiopian_phone("12345")
    with pytest.raises(ValueError):
        validate_full_name("12345")
    with pytest.raises(ValueError):
        validate_full_name("Abebe; DROP TABLE users")
    with pytest.raises(ValueError):
        validate_tx_id("bad tx!")
    with pytest.raises(ValueError):
        validate_bid_amount("-5")


def test_url_broadcast_encryption_roundtrip():
    payload = {
        "event": "server_url_update",
        "public_base_url": "https://demo-tunnel.trycloudflare.com",
        "webhook_url": "https://demo-tunnel.trycloudflare.com/api/telebirr/webhook",
    }
    env = encrypt_envelope(payload, DEFAULT_ENCRYPTION_KEY)
    dec = decrypt_envelope(env, DEFAULT_ENCRYPTION_KEY)
    assert dec["webhook_url"] == payload["webhook_url"]


def test_end_to_end_user_admin_mobile_flows():
    asyncio.run(_run_end_to_end())


async def _run_end_to_end():
    # Disable Redis in rate limit so test does not require running Redis server
    app.api.redis_client = None

    user1_id = 555001
    user2_id = 555002
    hdr1 = {"X-Telegram-Init-Data": make_telegram_init_data(user1_id, "abebe")}
    hdr2 = {"X-Telegram-Init-Data": make_telegram_init_data(user2_id, "unregistered_user")}
    mobile_hdr = {"X-API-KEY": os.environ["TELEBIRR_API_KEY"]}
    admin_hdr = {"Authorization": f"Bearer {os.environ['ADMIN_API_TOKEN']}"}

    transport = ASGITransport(app=fastapi_app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 0. Security gate checks: unauthenticated requests MUST be rejected (401)
        for method, path in [
            ("GET", "/api/telebirr/dashboard/info"),
            ("POST", "/api/telebirr/channel/config"),
            ("POST", "/api/admin/items"),
            ("GET", "/api/admin/auctions"),
            ("GET", "/api/admin/activity"),
            ("POST", "/api/telebirr/webhook"),
            ("POST", "/api/telebirr-webhook"),
            ("GET", "/api/telebirr/mobile/complaints"),
        ]:
            unauth = await client.request(method, path, json={})
            assert unauth.status_code == 401, f"Expected 401 for unauthenticated {method} {path}, got {unauth.status_code}"

        # Wrong password rejected
        bad_login = await client.post("/api/admin/auth/login", json={"password": "wrong"})
        assert bad_login.status_code == 401

        # Valid admin login sets HttpOnly cookie and grants access; dashboard does NOT expose raw encryption_key
        good_login = await client.post(
            "/api/admin/auth/login",
            json={"password": os.environ["ADMIN_DASHBOARD_PASSWORD"]},
        )
        assert good_login.status_code == 200
        assert good_login.json()["authenticated"] is True

        dash_resp = await client.get("/api/telebirr/dashboard/info")
        assert dash_resp.status_code == 200
        assert "encryption_key" not in dash_resp.json()["channel"]
        assert dash_resp.json()["channel"]["encryption_key_configured"] is True

        # 1. Unregistered user cannot submit a complaint (p.2)
        comp_unreg = await client.post(
            "/api/user/complaints",
            headers=hdr2,
            json={"complaint_notes": "My payment has not been processed yet."},
        )
        assert comp_unreg.status_code == 400
        assert "registration required" in comp_unreg.json()["detail"].lower()

        # 2. User registers account (Name & Phone) + edits profile (p.1)
        prof_put = await client.put(
            "/api/user/profile",
            headers=hdr1,
            json={"telebirr_name": "Abebe Kebede", "telebirr_phone": "+251911223344"},
        )
        assert prof_put.status_code == 200
        assert prof_put.json()["telebirr_phone"] == "0911223344"
        assert prof_put.json()["is_registered"] is True

        prof_get = await client.get("/api/user/profile", headers=hdr1)
        assert prof_get.status_code == 200
        assert prof_get.json()["telebirr_name"] == "Abebe Kebede"

        # 3. Admin posts an auction item (f.1) using Bearer token
        item_resp = await client.post(
            "/api/admin/items",
            headers=admin_hdr,
            json={
                "title": "MacBook Air M3",
                "ticket_price_etb": 50.00,
                "duration_hours": 12,
                "description": "Brand new sealed unit",
                "image_url": "https://example.com/macbook.jpg",
            },
        )
        assert item_resp.status_code == 200
        item_id = item_resp.json()["item_id"]

        # 4. Double-submit / idempotency protection (p.3) & temporary profile override (p.1)
        idem_key = f"idem-{uuid.uuid4().hex}"
        bid1_payload = {
            "item_id": item_id,
            "bid_amount": "11.10",
            "telebirr_phone": "0922334455",  # Temporary override phone
            "telebirr_name": "Abebe Temp",
            "idempotency_key": idem_key,
            "save_to_profile": False,
        }
        r1 = await client.post("/api/telebirr/bids/submit", headers=hdr1, json=bid1_payload)
        assert r1.status_code == 200
        p1_id = r1.json()["purgatory_id"]

        # Re-click submit with same idempotency_key -> does NOT create a duplicate bid
        r1_dup = await client.post("/api/telebirr/bids/submit", headers=hdr1, json=bid1_payload)
        assert r1_dup.status_code == 200
        assert r1_dup.json()["purgatory_id"] == p1_id
        assert r1_dup.json().get("duplicate_prevented") is True

        # Verify saved profile was NOT overwritten by temporary override
        prof_after = await client.get("/api/user/profile", headers=hdr1)
        assert prof_after.json()["telebirr_phone"] == "0911223344"
        assert prof_after.json()["telebirr_name"] == "Abebe Kebede"

        # 5. Multiple bids on same item -> FCFS verification (p.3)
        r2 = await client.post(
            "/api/telebirr/bids/submit",
            headers=hdr1,
            json={
                "item_id": item_id,
                "bid_amount": "12.20",
                "telebirr_phone": "0922334455",
                "telebirr_name": "Abebe Temp",
                "idempotency_key": f"idem-{uuid.uuid4().hex}",
            },
        )
        assert r2.status_code == 200
        p2_id = r2.json()["purgatory_id"]
        assert p2_id != p1_id

        # Also submit a 3rd bid to later test complaint resolution
        r3 = await client.post(
            "/api/telebirr/bids/submit",
            headers=hdr1,
            json={
                "item_id": item_id,
                "bid_amount": "13.30",
                "telebirr_phone": "0911223344",
                "telebirr_name": "Abebe Kebede",
                "claimed_tx_id": "TXMANUAL99",
                "idempotency_key": f"idem-{uuid.uuid4().hex}",
            },
        )
        assert r3.status_code == 200
        p3_id = r3.json()["purgatory_id"]

        # Unencrypted webhook payload MUST be rejected when encryption is enabled
        plain_rejected = await client.post(
            "/api/telebirr/webhook",
            headers=mobile_hdr,
            json={
                "queue_id": "q-plain",
                "is_encrypted": False,
                "parsed_transaction": {"transaction_id": "PLAIN01", "amount": 50.00},
            },
        )
        assert plain_rejected.status_code == 400

        # First encrypted payment SMS arrives from 0922334455 -> MUST verify Bid 1 (11.10 ETB) first!
        env1 = encrypt_envelope(
            {
                "queue_id": "q1",
                "parsed_transaction": {
                    "transaction_id": "FCFS0001",
                    "amount": 50.00,
                    "sender_phone": "2519****4455",
                    "payer_or_sender": "ABEBE TEMP",
                    "transaction_type": "RECEIVED",
                },
                "raw_body": "Received ETB 50.00 from 2519****4455. Txn FCFS0001",
            },
            DEFAULT_ENCRYPTION_KEY,
        )
        sms1 = await client.post(
            "/api/telebirr/webhook",
            headers=mobile_hdr,
            json={"queue_id": "q1", "is_encrypted": True, "encrypted_envelope": env1},
        )
        assert sms1.status_code == 200
        assert sms1.json()["reconciled"] is True
        assert sms1.json()["promotion_details"]["purgatory_id"] == p1_id
        assert sms1.json()["promotion_details"]["bid_amount"] == 11.10

        # Second encrypted payment SMS arrives from 0922334455 -> MUST verify Bid 2 (12.20 ETB) second!
        env2 = encrypt_envelope(
            {
                "queue_id": "q2",
                "parsed_transaction": {
                    "transaction_id": "FCFS0002",
                    "amount": 50.00,
                    "sender_phone": "2519****4455",
                    "payer_or_sender": "ABEBE TEMP",
                    "transaction_type": "RECEIVED",
                },
                "raw_body": "Received ETB 50.00 from 2519****4455. Txn FCFS0002",
            },
            DEFAULT_ENCRYPTION_KEY,
        )
        sms2 = await client.post(
            "/api/telebirr/webhook",
            headers=mobile_hdr,
            json={"queue_id": "q2", "is_encrypted": True, "encrypted_envelope": env2},
        )
        assert sms2.status_code == 200
        assert sms2.json()["reconciled"] is True
        assert sms2.json()["promotion_details"]["purgatory_id"] == p2_id
        assert sms2.json()["promotion_details"]["bid_amount"] == 12.20

        # 6. Registered user views My Bids (standard terms only, no heaven/hell/purgatory!)
        my_bids_resp = await client.get("/api/user/bids", headers=hdr1)
        assert my_bids_resp.status_code == 200
        my_bids_text = json.dumps(my_bids_resp.json()).lower()
        for forbidden in ("heaven", "purgatory", "hell"):
            assert forbidden not in my_bids_text
        assert len(my_bids_resp.json()["bids"]) == 3

        # 7. Registered user submits complaint on Bid 3 -> Mobile app fetches & approves it (p.2, f.1)
        comp_resp = await client.post(
            "/api/user/complaints",
            headers=hdr1,
            json={
                "reference_id": p3_id,
                "claimed_tx_id": "TXMANUAL99",
                "complaint_notes": "Paid 50 ETB with TXMANUAL99 but SMS forwarder missed it.",
            },
        )
        assert comp_resp.status_code == 200
        complaint_id = comp_resp.json()["complaint_id"]

        mob_list = await client.get("/api/telebirr/mobile/complaints?status=open", headers=mobile_hdr)
        assert mob_list.status_code == 200
        assert mob_list.json()["open_count"] >= 1
        assert any(c["complaint_id"] == complaint_id for c in mob_list.json()["complaints"])

        mob_resolve = await client.post(
            f"/api/telebirr/mobile/complaints/{complaint_id}/resolve",
            headers=mobile_hdr,
            json={
                "action": "approve",
                "transaction_id": "TXMANUAL99",
                "resolution_notes": "Confirmed manually on Telebirr phone",
            },
        )
        assert mob_resolve.status_code == 200
        assert mob_resolve.json()["new_status"] == "resolved_approved"

        # 8. Admin View Bids & Auctions page API (f.2)
        auctions_resp = await client.get("/api/admin/auctions")
        assert auctions_resp.status_code == 200
        auctions = auctions_resp.json()["auctions"]
        mac_auction = next(a for a in auctions if a["item_id"] == item_id)
        assert mac_auction["confirmed_bids_count"] == 3
        assert mac_auction["total_bidders"] == 1
        assert mac_auction["total_revenue_etb"] == 150.00
        assert mac_auction["remaining_seconds"] > 0

        # 9. Admin Activity & Uptime Monitor API (f.3)
        act_resp = await client.get("/api/admin/activity")
        assert act_resp.status_code == 200
        act_data = act_resp.json()
        assert act_data["summary_counts"]["auto_approvals"] >= 2
        assert act_data["summary_counts"]["manual_approvals"] >= 1
        assert act_data["summary_counts"]["auctions_published"] >= 1
        assert act_data["uptime"]["uptime_seconds"] >= 0
