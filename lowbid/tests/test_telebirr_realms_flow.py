import asyncio
import os
import uuid
import base64
import json
from datetime import datetime, timezone, timedelta

# Set test environment
if os.path.exists("test_realms.db"):
    os.remove("test_realms.db")
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///test_realms.db"
os.environ["BOT_TOKEN"] = ""
os.environ["TELEBIRR_ENCRYPTION_KEY"] = "test-telebirr-encryption-key-2026-x"
os.environ["URL_SYNC_KEY"] = "test-url-sync-encryption-key-2026-y"

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

import app.database
app.database.engine = create_async_engine(os.environ["DATABASE_URL"], echo=False)
app.database.AsyncSessionLocal = async_sessionmaker(app.database.engine, expire_on_commit=False, class_=AsyncSession)

from app.config import TELEBIRR_ENCRYPTION_KEY
from app.database import AsyncSessionLocal
from app.payments import reconcile_sms_with_purgatory
from app.telebirr_service import derive_aes_key, decrypt_envelope
from app.worker import process_expired_auctions, purge_expired_hell_records


async def setup_test_db(db: AsyncSession):
    # Create SQLite tables for testing
    await db.execute(text("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER PRIMARY KEY,
            username TEXT,
            telebirr_phone TEXT,
            telebirr_name TEXT,
            is_banned INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """))
    await db.execute(text("""
        CREATE TABLE IF NOT EXISTS items (
            item_id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            description TEXT,
            channel_post_id INTEGER,
            status TEXT DEFAULT 'active',
            deadline TIMESTAMP NOT NULL,
            ticket_price_etb NUMERIC DEFAULT 50.00,
            winner_user_id INTEGER,
            winning_bid NUMERIC,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """))
    await db.execute(text("""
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
        );
    """))
    await db.execute(text("""
        CREATE TABLE IF NOT EXISTS bids (
            bid_id TEXT PRIMARY KEY,
            item_id TEXT NOT NULL,
            user_id INTEGER NOT NULL,
            bid_amount NUMERIC NOT NULL,
            ticket_id TEXT UNIQUE,
            bid_time TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """))
    await db.execute(text("""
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
        );
    """))
    await db.execute(text("""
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
        );
    """))
    await db.execute(text("""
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
        );
    """))
    await db.execute(text("""
        CREATE TABLE IF NOT EXISTS activity_logs (
            log_id TEXT PRIMARY KEY,
            event_type TEXT NOT NULL,
            actor TEXT DEFAULT 'system',
            summary TEXT NOT NULL,
            details TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        );
    """))
    await db.commit()


def encrypt_payload_aes(payload_dict: dict, key_str: str) -> dict:
    key = derive_aes_key(key_str)
    aesgcm = AESGCM(key)
    nonce = os.urandom(12)
    data = json.dumps(payload_dict).encode("utf-8")
    ct = aesgcm.encrypt(nonce, data, None)
    return {
        "algorithm": "AES-256-GCM",
        "iv": base64.b64encode(nonce).decode("utf-8"),
        "ciphertext": base64.b64encode(ct).decode("utf-8")
    }


async def run_tests():
    print("=" * 65)
    print("RUNNING TELEBIRR FORWARDER & REALMS (PURGATORY, HEAVEN, HELL) TESTS")
    print("=" * 65)

    async with AsyncSessionLocal() as db:
        await setup_test_db(db)

        # 1. Create Active Item & Bidder
        item_id = str(uuid.uuid4())
        user_id = 987654321
        deadline = datetime.now(timezone.utc) + timedelta(hours=2)

        await db.execute(
            text("""
                INSERT INTO items (item_id, title, deadline, ticket_price_etb, status)
                VALUES (:item_id, 'Sony PlayStation 5', :deadline, 50.00, 'active')
            """),
            {"item_id": item_id, "deadline": deadline}
        )
        await db.execute(
            text("""
                INSERT INTO users (user_id, username, telebirr_phone, telebirr_name)
                VALUES (:user_id, 'abebe_k', '0911223344', 'Abebe Kebede')
            """),
            {"user_id": user_id}
        )
        await db.commit()
        print("✓ Created auction item and registered bidder with Telebirr phone (0911223344)")

        # 2. Bidder Submits Bid -> Enters PURGATORY
        purgatory_id = str(uuid.uuid4())
        claimed_tx = "CC49O55U1N"
        await db.execute(
            text("""
                INSERT INTO bids_purgatory (
                    purgatory_id, item_id, user_id, telebirr_phone, telebirr_name,
                    claimed_tx_id, claimed_amount, bid_amount, status
                )
                VALUES (
                    :p_id, :item_id, :user_id, '0911223344', 'Abebe Kebede',
                    :claimed_tx, 50.00, 14.25, 'pending_match'
                )
            """),
            {"p_id": purgatory_id, "item_id": item_id, "user_id": user_id, "claimed_tx": claimed_tx}
        )
        await db.commit()

        # Check Purgatory state
        purg_check = await db.execute(text("SELECT status, bid_amount FROM bids_purgatory WHERE purgatory_id = :p_id"), {"p_id": purgatory_id})
        purg_row = purg_check.mappings().first()
        assert purg_row["status"] == "pending_match"
        print(f"✓ Bid of 14.25 ETB successfully entered PURGATORY (status: {purg_row['status']})")

        # 3. Simulate Phone Forwarder delivering AES-256-GCM Encrypted SMS
        sms_dict = {
            "queue_id": "queue-spool-001",
            "parsed_transaction": {
                "transaction_id": claimed_tx,
                "amount": 50.00,
                "sender_phone": "0911223344",
                "payer_or_sender": "ABEBE KEBEDE",
                "balance": 1420.50,
                "transaction_type": "RECEIVED"
            },
            "raw_body": f"Dear Customer, you have received ETB 50.00 from 0911223344 (ABEBE KEBEDE)... Transaction number is {claimed_tx}."
        }
        envelope = encrypt_payload_aes(sms_dict, TELEBIRR_ENCRYPTION_KEY)
        decrypted = decrypt_envelope(envelope, TELEBIRR_ENCRYPTION_KEY)
        assert decrypted["parsed_transaction"]["transaction_id"] == claimed_tx
        print("✓ Phone SMS forwarder payload encrypted and decrypted with AES-256-GCM successfully")

        # 4. Insert SMS Payment & Trigger Comparison Engine
        sms_id = str(uuid.uuid4())
        await db.execute(
            text("""
                INSERT INTO telebirr_sms_payments (
                    sms_id, queue_id, transaction_id, amount, payer_phone, payer_name,
                    raw_body, matched_status
                )
                VALUES (
                    :sms_id, 'queue-spool-001', :tx_id, 50.00, '0911223344', 'ABEBE KEBEDE',
                    :raw_body, 'unmatched'
                )
            """),
            {"sms_id": sms_id, "tx_id": claimed_tx, "raw_body": sms_dict["raw_body"]}
        )
        await db.commit()

        # Run comparison / reconciliation (matches strictly by tx_id and exact amount)
        match_result = await reconcile_sms_with_purgatory(
            db=db,
            sms_transaction_id=claimed_tx,
        )
        await db.commit()

        assert match_result is not None
        assert match_result["status"] == "promoted_to_heaven"
        print(f"✓ Comparison Engine matched SMS with Purgatory! Bid PROMOTED TO HEAVEN: {match_result}")

        # Check Heaven (bids table)
        heaven_check = await db.execute(text("SELECT bid_amount, user_id FROM bids WHERE item_id = :item_id"), {"item_id": item_id})
        heaven_bid = heaven_check.mappings().first()
        assert heaven_bid is not None
        assert float(heaven_bid["bid_amount"]) == 14.25
        print(f"✓ Verified in HEAVEN (bids table): Bid {heaven_bid['bid_amount']} ETB is now active!")

        # Check Purgatory updated to 'matched'
        purg_updated = await db.execute(text("SELECT status FROM bids_purgatory WHERE purgatory_id = :p_id"), {"p_id": purgatory_id})
        assert purg_updated.scalar() == "matched"
        print("✓ Purgatory record status updated to 'matched'")

        # 5. Test Stalled Purgatory & Customer Dispute (>10 minutes)
        stalled_purg_id = str(uuid.uuid4())
        ten_mins_ago = datetime.now(timezone.utc) - timedelta(minutes=12)
        await db.execute(
            text("""
                INSERT INTO bids_purgatory (
                    purgatory_id, item_id, user_id, telebirr_phone, telebirr_name,
                    claimed_tx_id, claimed_amount, bid_amount, status, created_at
                )
                VALUES (
                    :p_id, :item_id, :user_id, '0911998877', 'Dawit Lemma',
                    'UNCONFIRMED_123', 50.00, 22.50, 'pending_match', :created_at
                )
            """),
            {"p_id": stalled_purg_id, "item_id": item_id, "user_id": user_id, "created_at": ten_mins_ago}
        )
        await db.commit()

        # Customer files complaint
        await db.execute(
            text("""
                UPDATE bids_purgatory
                SET status = 'complaint_submitted',
                    complaint_notes = 'Paid 50 ETB via telebirr app at 14:00 but no SMS confirmed yet',
                    complaint_at = CURRENT_TIMESTAMP,
                    manual_eval_status = 'pending_review'
                WHERE purgatory_id = :p_id
            """),
            {"p_id": stalled_purg_id}
        )
        await db.commit()

        stalled_row = (await db.execute(text("SELECT status, manual_eval_status FROM bids_purgatory WHERE purgatory_id = :p_id"), {"p_id": stalled_purg_id})).mappings().first()
        assert stalled_row["status"] == "complaint_submitted"
        print(f"✓ Customer complaint filed on 10+ min stalled bid. Status: {stalled_row['status']}, Eval: {stalled_row['manual_eval_status']}")

        # 6. Test Auction Expiry -> Unconfirmed Purgatory Bids CAST INTO HELL!
        # Set auction deadline to past
        past_deadline = datetime.now(timezone.utc) - timedelta(minutes=1)
        await db.execute(text("UPDATE items SET deadline = :deadline WHERE item_id = :item_id"), {"deadline": past_deadline, "item_id": item_id})
        await db.commit()

        await process_expired_auctions()

        # Check Hell table
        hell_check = await db.execute(
            text("SELECT hell_id, purgatory_id, status, complaint_deadline FROM bids_hell WHERE purgatory_id = :p_id"),
            {"p_id": stalled_purg_id}
        )
        hell_row = hell_check.mappings().first()
        assert hell_row is not None
        print(f"✓ Unconfirmed Purgatory bid automatically CAST INTO HELL upon auction close! (Hell ID: {hell_row['hell_id']}, Status: {hell_row['status']})")
        print(f"✓ 30-day complaint deadline set to: {hell_row['complaint_deadline']}")

        # 7. Test Hell Expiration Cleanup (Records past 30 days terminated)
        expired_hell_id = str(uuid.uuid4())
        thirty_one_days_ago = datetime.now(timezone.utc) - timedelta(days=31)
        past_hell_deadline = datetime.now(timezone.utc) - timedelta(days=1)

        await db.execute(
            text("""
                INSERT INTO bids_hell (
                    hell_id, purgatory_id, item_id, user_id, telebirr_phone,
                    claimed_amount, bid_amount, reason, moved_to_hell_at, complaint_deadline, status
                )
                VALUES (
                    :h_id, 'dummy_purg', :item_id, :user_id, '0911000000',
                    50.00, 30.00, 'auction_closed_unconfirmed', :moved_at, :deadline, 'unclaimed'
                )
            """),
            {"h_id": expired_hell_id, "item_id": item_id, "user_id": user_id, "moved_at": thirty_one_days_ago, "deadline": past_hell_deadline}
        )
        await db.commit()

        await purge_expired_hell_records()

        # Verify it was terminated
        terminated_check = await db.execute(text("SELECT hell_id FROM bids_hell WHERE hell_id = :h_id"), {"h_id": expired_hell_id})
        assert terminated_check.scalar() is None
        print("✓ Expired unclaimed Hell record (>30 days) permanently TERMINATED by background cleanup worker!")

        # 8. Check Auction Winner Evaluation (Lowest Unique Bid from Heaven)
        item_winner_check = await db.execute(text("SELECT status, winning_bid, winner_user_id FROM items WHERE item_id = :item_id"), {"item_id": item_id})
        winner_row = item_winner_check.mappings().first()
        assert winner_row["status"] == "closed"
        assert float(winner_row["winning_bid"]) == 14.25
        assert winner_row["winner_user_id"] == user_id
        print(f"✓ Lowest Unique Bid Algorithm in HEAVEN verified: Winner {winner_row['winner_user_id']} with lowest unique bid of {winner_row['winning_bid']} ETB!")

    print("=" * 65)
    print("ALL INTEGRATION TESTS PASSED WITH 100% SUCCESS!")
    print("=" * 65)


if __name__ == "__main__":
    try:
        asyncio.run(run_tests())
    finally:
        if os.path.exists("test_realms.db"):
            os.remove("test_realms.db")
