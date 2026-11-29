import json
import logging
from datetime import datetime, timezone, timedelta
from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Header, Request
from pydantic import BaseModel, Field, condecimal
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.auth import get_current_user
from app.telebirr_service import (
    CHANNEL_STATE,
    decrypt_envelope,
    get_channel_info,
    set_channel_config,
    reconcile_sms_with_purgatory,
    promote_purgatory_to_heaven,
    match_masked_or_full_phone,
    names_match_loosely
)

logger = logging.getLogger("telebirr_routes")

router = APIRouter(prefix="/api/telebirr", tags=["telebirr"])


# -------------------------------------------------------------
# Pydantic Request Models
# -------------------------------------------------------------

class WebhookEncryptedEnvelope(BaseModel):
    algorithm: str = "AES-256-GCM"
    iv: str
    ciphertext: str


class TelebirrWebhookPayload(BaseModel):
    queue_id: Optional[str] = None
    event: str = "telebirr_sms_received"
    is_encrypted: bool = False
    encrypted_envelope: Optional[WebhookEncryptedEnvelope] = None
    sender: Optional[str] = None
    dispatched_at_iso: Optional[str] = None
    retry_count: int = 0
    timestamp: Optional[int] = None
    app: Optional[str] = None
    # Plain payload fields if unencrypted
    parsed_transaction: Optional[dict] = None
    raw_body: Optional[str] = None
    device_metadata: Optional[dict] = None


class BidSubmitRequest(BaseModel):
    item_id: UUID
    bid_amount: condecimal(gt=Decimal("0.00"), max_digits=10, decimal_places=2)
    telebirr_phone: str = Field(..., min_length=9, max_length=20)
    telebirr_name: Optional[str] = None
    claimed_tx_id: Optional[str] = None


class CustomerComplaintRequest(BaseModel):
    complaint_notes: str = Field(..., min_length=5, max_length=1000)
    claimed_tx_id: Optional[str] = None


class ChannelConfigRequest(BaseModel):
    channel: str
    production_url: Optional[str] = None
    encryption_key: Optional[str] = None
    encryption_enabled: Optional[bool] = None


class SimulateSmsRequest(BaseModel):
    transaction_id: str
    amount: float
    payer_phone: str
    payer_name: Optional[str] = "TEST BIDDER"
    raw_body: Optional[str] = None


# -------------------------------------------------------------
# 1. Incoming SMS Webhook from Android Phone APK
# -------------------------------------------------------------

@router.post("/webhook")
async def receive_telebirr_sms_webhook(
    payload: TelebirrWebhookPayload,
    db: AsyncSession = Depends(get_db)
):
    """
    Receives incoming SMS messages forwarded from the Android Telebirr Forwarder APK.
    Decrypts AES-256-GCM envelopes, logs to database, and triggers the comparison engine.
    """
    now = datetime.now(timezone.utc)
    CHANNEL_STATE["last_phone_contact"] = now.isoformat()

    # Handle Test Connection / Heartbeat pings from Android app
    if payload.event == "ping_test":
        return {
            "status": "ok",
            "event": "ping_test",
            "message": "Telebirr Forwarder connected successfully.",
            "server_time": now.isoformat()
        }

    queue_id = payload.queue_id or f"anon-{int(now.timestamp())}"

    # Process encrypted or plaintext envelope
    data = {}
    if payload.is_encrypted and payload.encrypted_envelope:
        try:
            key_str = CHANNEL_STATE["encryption_key"]
            envelope_dict = payload.encrypted_envelope.model_dump()
            data = decrypt_envelope(envelope_dict, key_str)
            logger.info("Successfully decrypted AES-256-GCM payload from phone.")
        except Exception as e:
            logger.error(f"Decryption failed for queue item {queue_id}: {e}")
            raise HTTPException(status_code=400, detail=f"Decryption failed: {str(e)}")
    else:
        data = payload.model_dump()

    parsed = data.get("parsed_transaction") or {}
    device = data.get("device_metadata") or payload.device_metadata
    if device:
        CHANNEL_STATE["last_phone_device"] = device

    raw_body = data.get("raw_body") or payload.raw_body or ""
    amount_val = parsed.get("amount")
    if amount_val is None:
        # Non-transactional SMS (e.g. promotional system alert)
        return {"status": "ignored", "reason": "No financial transaction amount parsed."}

    amount = Decimal(str(amount_val))
    tx_id = (parsed.get("transaction_id") or f"TX-{queue_id[:12]}").strip().upper()
    payer_phone = parsed.get("sender_phone") or parsed.get("payer_phone")
    payer_name = parsed.get("payer_or_sender") or parsed.get("payer_name")
    txn_type = parsed.get("transaction_type") or "RECEIVED"
    balance = Decimal(str(parsed["balance"])) if parsed.get("balance") is not None else None

    # Check for duplicate transaction and store atomically
    async with db.begin():
        existing = await db.execute(
            text("SELECT sms_id, matched_status FROM telebirr_sms_payments WHERE transaction_id = :tx_id"),
            {"tx_id": tx_id}
        )
        dup = existing.mappings().first()
        if dup:
            return {
                "status": "already_recorded",
                "transaction_id": tx_id,
                "matched_status": dup["matched_status"]
            }

        await db.execute(
            text("""
                INSERT INTO telebirr_sms_payments (
                    queue_id, transaction_id, amount, payer_phone, payer_name,
                    balance, transaction_type, raw_body, matched_status
                )
                VALUES (
                    :queue_id, :tx_id, :amount, :phone, :name,
                    :balance, :tx_type, :raw_body, 'unmatched'
                )
            """),
            {
                "queue_id": queue_id,
                "tx_id": tx_id,
                "amount": float(amount),
                "phone": payer_phone,
                "name": payer_name,
                "balance": float(balance) if balance is not None else None,
                "tx_type": txn_type,
                "raw_body": raw_body
            }
        )

        CHANNEL_STATE["stats"]["sms_received"] += 1

        # Run comparison engine immediately to check if any bid in Purgatory is waiting!
        promotion = await reconcile_sms_with_purgatory(
            db=db,
            sms_transaction_id=tx_id,
            sms_amount=amount,
            payer_phone=payer_phone,
            payer_name=payer_name
        )

        if promotion:
            CHANNEL_STATE["stats"]["matched_count"] += 1

    return {
        "status": "success",
        "transaction_id": tx_id,
        "amount": float(amount),
        "reconciled": promotion is not None,
        "promotion_details": promotion
    }


# -------------------------------------------------------------
# 2. Bidder Submits Bid (Direct to Purgatory or Instant Heaven)
# -------------------------------------------------------------

@router.post("/bids/submit")
async def submit_bid_to_purgatory(
    payload: BidSubmitRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Submits a bid into the system.
    - If a matching SMS has already arrived from the phone forwarder, bid is promoted straight to HEAVEN!
    - Otherwise, bid enters PURGATORY waiting for the phone forwarder to transmit the Telebirr SMS.
    """
    user_id = int(user["id"])
    username = user.get("username", f"user_{user_id}")
    clean_tx = payload.claimed_tx_id.strip().upper() if payload.claimed_tx_id else None

    async with db.begin():
        # Update/register user with Telebirr phone & name
        await db.execute(
            text("""
                INSERT INTO users (user_id, username, telebirr_phone, telebirr_name)
                VALUES (:user_id, :username, :phone, :name)
                ON CONFLICT (user_id) DO UPDATE SET
                    username = EXCLUDED.username,
                    telebirr_phone = EXCLUDED.telebirr_phone,
                    telebirr_name = COALESCE(EXCLUDED.telebirr_name, users.telebirr_name)
            """),
            {
                "user_id": user_id,
                "username": username,
                "phone": payload.telebirr_phone,
                "name": payload.telebirr_name
            }
        )

        is_pg = bool(db.bind and db.bind.dialect.name == "postgresql")
        share_clause = "FOR SHARE" if is_pg else ""
        lock_clause = "FOR UPDATE SKIP LOCKED" if is_pg else ""

        # Check auction item validity
        item_res = await db.execute(
            text(f"SELECT item_id, title, status, deadline, ticket_price_etb FROM items WHERE item_id = :item_id {share_clause}"),
            {"item_id": payload.item_id}
        )
        item = item_res.mappings().first()
        item_deadline = item["deadline"] if item else None
        if item_deadline and item_deadline.tzinfo is None:
            item_deadline = item_deadline.replace(tzinfo=timezone.utc)
        if not item or item["status"] != "active" or item_deadline <= datetime.now(timezone.utc):
            raise HTTPException(status_code=400, detail="Auction has ended or is inactive.")

        ticket_price = Decimal(str(item["ticket_price_etb"]))

        # Check if user already bid this exact amount in Heaven (bids table)
        dup_bid = await db.execute(
            text("SELECT bid_id FROM bids WHERE item_id = :item_id AND user_id = :user_id AND bid_amount = :bid_amount"),
            {"item_id": payload.item_id, "user_id": user_id, "bid_amount": float(payload.bid_amount)}
        )
        if dup_bid.scalar():
            raise HTTPException(status_code=409, detail="You already bid this exact amount on this item.")

        # --- INSTANT MATCH ATTEMPT ---
        # Did the SMS from the phone already arrive prior to hitting "Bid"?
        sms_match = None
        if clean_tx:
            sms_res = await db.execute(
                text(f"""
                    SELECT sms_id, transaction_id, amount
                    FROM telebirr_sms_payments
                    WHERE transaction_id = :clean_tx
                      AND amount = :ticket_price
                      AND matched_status = 'unmatched'
                    ORDER BY received_at DESC
                    LIMIT 1
                    {lock_clause}
                """),
                {"clean_tx": clean_tx, "ticket_price": float(ticket_price)}
            )
            sms_match = sms_res.mappings().first()

        if not sms_match and payload.telebirr_phone:
            cand_res = await db.execute(
                text("""
                    SELECT sms_id, transaction_id, amount, payer_phone, payer_name
                    FROM telebirr_sms_payments
                    WHERE amount = :ticket_price
                      AND matched_status = 'unmatched'
                    ORDER BY received_at DESC
                    LIMIT 50
                """),
                {"ticket_price": float(ticket_price)}
            )
            candidates = [
                row for row in cand_res.mappings().all()
                if match_masked_or_full_phone(row["payer_phone"], payload.telebirr_phone)
            ]
            if candidates:
                name_matched = [c for c in candidates if names_match_loosely(c["payer_name"], payload.telebirr_name)]
                chosen = name_matched[0] if name_matched else candidates[0]
                if is_pg:
                    locked = await db.execute(
                        text("""
                            SELECT sms_id, transaction_id, amount
                            FROM telebirr_sms_payments
                            WHERE sms_id = :sms_id
                              AND matched_status = 'unmatched'
                            FOR UPDATE SKIP LOCKED
                        """),
                        {"sms_id": chosen["sms_id"]}
                    )
                    sms_match = locked.mappings().first()
                else:
                    sms_match = chosen

        # If SMS already exists: promote directly to HEAVEN!
        if sms_match:
            tx_id = sms_match["transaction_id"]
            # 1. Create ticket
            t_res = await db.execute(
                text("""
                    INSERT INTO tickets (provider, transaction_id, item_id, user_id, amount_etb, status, used_at)
                    VALUES ('telebirr', :tx_id, :item_id, :user_id, :amount, 'used', CURRENT_TIMESTAMP)
                    ON CONFLICT (transaction_id) DO UPDATE SET status = 'used'
                    RETURNING ticket_id
                """),
                {"tx_id": tx_id, "item_id": payload.item_id, "user_id": user_id, "amount": ticket_price}
            )
            ticket_id = t_res.scalar()

            # 2. Insert into Heaven (bids)
            b_res = await db.execute(
                text("""
                    INSERT INTO bids (item_id, user_id, bid_amount, ticket_id)
                    VALUES (:item_id, :user_id, :bid_amount, :ticket_id)
                    RETURNING bid_id
                """),
                {"item_id": payload.item_id, "user_id": user_id, "bid_amount": payload.bid_amount, "ticket_id": ticket_id}
            )
            bid_id = b_res.scalar()

            # Mark sms matched
            await db.execute(
                text("UPDATE telebirr_sms_payments SET matched_status = 'matched_purgatory' WHERE transaction_id = :tx_id"),
                {"tx_id": tx_id}
            )

            return {
                "status": "heaven",
                "realm": "heaven",
                "bid_id": str(bid_id),
                "transaction_id": tx_id,
                "message": f"Telebirr payment verified immediately! Your bid of {payload.bid_amount:.2f} ETB is active in Heaven."
            }

        # Otherwise, insert into PURGATORY waiting for SMS forwarder
        purgatory_res = await db.execute(
            text("""
                INSERT INTO bids_purgatory (
                    item_id, user_id, telebirr_phone, telebirr_name,
                    claimed_tx_id, claimed_amount, bid_amount, status
                )
                VALUES (
                    :item_id, :user_id, :phone, :name,
                    :tx_id, :amount, :bid_amount, 'pending_match'
                )
                RETURNING purgatory_id, created_at
            """),
            {
                "item_id": payload.item_id,
                "user_id": user_id,
                "phone": payload.telebirr_phone,
                "name": payload.telebirr_name,
                "tx_id": clean_tx,
                "amount": ticket_price,
                "bid_amount": payload.bid_amount
            }
        )
        row = purgatory_res.mappings().first()
        purgatory_id = str(row["purgatory_id"])

        return {
            "status": "purgatory",
            "realm": "purgatory",
            "purgatory_id": purgatory_id,
            "created_at": row["created_at"].isoformat(),
            "message": "Bid submitted. Currently waiting in Purgatory for Telebirr SMS confirmation from phone forwarder."
        }


# -------------------------------------------------------------
# 3. Check Purgatory Bid Status (Polling from WebApp)
# -------------------------------------------------------------

@router.get("/purgatory/status/{purgatory_id}")
async def get_purgatory_bid_status(
    purgatory_id: UUID,
    db: AsyncSession = Depends(get_db)
):
    """Returns the current realm status of a bid (Purgatory, Heaven, or Hell)."""
    res = await db.execute(
        text("""
            SELECT p.purgatory_id, p.item_id, p.user_id, p.telebirr_phone,
                   p.claimed_tx_id, p.claimed_amount, p.bid_amount, p.status,
                   p.created_at, p.complaint_at, p.manual_eval_status,
                   i.title AS item_title
            FROM bids_purgatory p
            JOIN items i ON p.item_id = i.item_id
            WHERE p.purgatory_id = :purgatory_id
        """),
        {"purgatory_id": purgatory_id}
    )
    purgatory = res.mappings().first()
    if not purgatory:
        # Check if it was moved to Hell
        hell_res = await db.execute(
            text("""
                SELECT h.hell_id, h.item_id, h.telebirr_phone, h.bid_amount, h.status,
                       h.moved_to_hell_at, h.complaint_deadline, h.complaint_submitted_at,
                       i.title AS item_title
                FROM bids_hell h
                JOIN items i ON h.item_id = i.item_id
                WHERE h.purgatory_id = :purgatory_id
            """),
            {"purgatory_id": purgatory_id}
        )
        hell = hell_res.mappings().first()
        if hell:
            return {
                "realm": "hell",
                "hell_id": str(hell["hell_id"]),
                "status": hell["status"],
                "moved_to_hell_at": hell["moved_to_hell_at"].isoformat(),
                "complaint_deadline": hell["complaint_deadline"].isoformat(),
                "can_file_complaint": datetime.now(timezone.utc) <= hell["complaint_deadline"],
                "item_title": hell["item_title"]
            }
        raise HTTPException(status_code=404, detail="Bid record not found.")

    now = datetime.now(timezone.utc)
    age_seconds = (now - purgatory["created_at"]).total_seconds()
    can_complain_10min = age_seconds >= 600  # 10 minutes

    # If status is matched, find the bid in Heaven
    heaven_bid_id = None
    if purgatory["status"] == "matched":
        bid_q = await db.execute(
            text("""
                SELECT bid_id FROM bids
                WHERE item_id = :item_id AND user_id = :user_id AND bid_amount = :bid_amount
                ORDER BY bid_time DESC LIMIT 1
            """),
            {
                "item_id": purgatory["item_id"],
                "user_id": purgatory["user_id"],
                "bid_amount": purgatory["bid_amount"]
            }
        )
        heaven_bid_id = bid_q.scalar()

    return {
        "realm": "heaven" if purgatory["status"] == "matched" else "purgatory",
        "purgatory_id": str(purgatory["purgatory_id"]),
        "item_title": purgatory["item_title"],
        "status": purgatory["status"],
        "bid_amount": float(purgatory["bid_amount"]),
        "claimed_tx_id": purgatory["claimed_tx_id"],
        "age_seconds": int(age_seconds),
        "can_file_complaint": can_complain_10min and purgatory["status"] == "pending_match",
        "manual_eval_status": purgatory["manual_eval_status"],
        "created_at": purgatory["created_at"].isoformat(),
        "heaven_bid_id": str(heaven_bid_id) if heaven_bid_id else None
    }


# -------------------------------------------------------------
# 4. Customer Files Complaint for Stalled Purgatory or Hell Bid
# -------------------------------------------------------------

@router.post("/purgatory/{purgatory_id}/complaint")
async def file_purgatory_complaint(
    purgatory_id: UUID,
    payload: CustomerComplaintRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Submits a payment dispute/complaint when confirmation hasn't arrived after 10 minutes,
    or within 30 days of moving to Hell.
    """
    user_id = int(user["id"])
    now = datetime.now(timezone.utc)

    async with db.begin():
        # Check Purgatory first
        res = await db.execute(
            text("SELECT * FROM bids_purgatory WHERE purgatory_id = :p_id AND user_id = :user_id"),
            {"p_id": purgatory_id, "user_id": user_id}
        )
        purgatory = res.mappings().first()

        if purgatory:
            created_at = purgatory["created_at"]
            if created_at and created_at.tzinfo is None:
                created_at = created_at.replace(tzinfo=timezone.utc)
            age_seconds = (now - created_at).total_seconds()
            if age_seconds < 600:
                raise HTTPException(
                    status_code=400,
                    detail=f"Please wait at least 10 minutes from bid submission before filing a complaint. ({int(600 - age_seconds)}s remaining)"
                )

            await db.execute(
                text("""
                    UPDATE bids_purgatory
                    SET status = 'complaint_submitted',
                        complaint_at = CURRENT_TIMESTAMP,
                        complaint_notes = :notes,
                        claimed_tx_id = COALESCE(:tx_id, claimed_tx_id),
                        manual_eval_status = 'pending_review'
                    WHERE purgatory_id = :p_id
                """),
                {
                    "p_id": purgatory_id,
                    "notes": payload.complaint_notes,
                    "tx_id": payload.claimed_tx_id.strip().upper() if payload.claimed_tx_id else None
                }
            )

            return {
                "status": "success",
                "message": "Complaint submitted for manual payment evaluation. Our support team will verify your Telebirr receipt."
            }

        # If not in Purgatory, check Hell (30-day window)
        hell_res = await db.execute(
            text("SELECT * FROM bids_hell WHERE purgatory_id = :p_id AND user_id = :user_id"),
            {"p_id": purgatory_id, "user_id": user_id}
        )
        hell = hell_res.mappings().first()
        if hell:
            deadline = hell["complaint_deadline"]
            if deadline and deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)
            if now > deadline:
                raise HTTPException(status_code=400, detail="The 30-day complaint window for this auction has expired.")

            await db.execute(
                text("""
                    UPDATE bids_hell
                    SET status = 'complaint_submitted',
                        complaint_submitted_at = CURRENT_TIMESTAMP,
                        complaint_notes = :notes,
                        claimed_tx_id = COALESCE(:tx_id, claimed_tx_id)
                    WHERE purgatory_id = :p_id
                """),
                {
                    "p_id": purgatory_id,
                    "notes": payload.complaint_notes,
                    "tx_id": payload.claimed_tx_id.strip().upper() if payload.claimed_tx_id else None
                }
            )

            return {
                "status": "success",
                "message": "Post-auction dispute submitted from Hell. A support administrator will evaluate your Telebirr payment."
            }

        raise HTTPException(status_code=404, detail="No matching transaction found in Purgatory or Hell.")


# -------------------------------------------------------------
# 5. Dashboard Data & Channel Control Endpoints
# -------------------------------------------------------------

@router.get("/dashboard/info")
async def get_dashboard_info(db: AsyncSession = Depends(get_db)):
    """Returns channel config, realms status, and recent SMS transactions for GUI."""
    channel_info = get_channel_info()

    # Query counts for realms
    purg_count = await db.execute(text("SELECT COUNT(*) FROM bids_purgatory WHERE status IN ('pending_match', 'complaint_submitted')"))
    heaven_count = await db.execute(text("SELECT COUNT(*) FROM bids"))
    hell_count = await db.execute(text("SELECT COUNT(*) FROM bids_hell WHERE status != 'terminated'"))
    sms_count = await db.execute(text("SELECT COUNT(*) FROM telebirr_sms_payments"))

    # Recent SMS payments
    sms_res = await db.execute(
        text("""
            SELECT sms_id, transaction_id, amount, payer_phone, payer_name,
                   matched_status, received_at, raw_body
            FROM telebirr_sms_payments
            ORDER BY received_at DESC
            LIMIT 20
        """)
    )
    recent_sms = [dict(row) for row in sms_res.mappings().all()]
    for s in recent_sms:
        s["received_at"] = s["received_at"].isoformat() if s["received_at"] else None
        s["amount"] = float(s["amount"])
        s["sms_id"] = str(s["sms_id"])

    # Recent Purgatory bids
    purg_res = await db.execute(
        text("""
            SELECT p.purgatory_id, p.item_id, p.user_id, p.telebirr_phone,
                   p.claimed_tx_id, p.claimed_amount, p.bid_amount, p.status,
                   p.created_at, p.complaint_notes, i.title AS item_title,
                   u.username
            FROM bids_purgatory p
            JOIN items i ON p.item_id = i.item_id
            JOIN users u ON p.user_id = u.user_id
            WHERE p.status IN ('pending_match', 'complaint_submitted')
            ORDER BY p.created_at DESC
            LIMIT 20
        """)
    )
    purg_bids = [dict(row) for row in purg_res.mappings().all()]
    now = datetime.now(timezone.utc)
    for b in purg_bids:
        b["purgatory_id"] = str(b["purgatory_id"])
        b["item_id"] = str(b["item_id"])
        b["bid_amount"] = float(b["bid_amount"])
        b["claimed_amount"] = float(b["claimed_amount"])
        b["age_seconds"] = int((now - b["created_at"]).total_seconds()) if b["created_at"] else 0
        b["created_at"] = b["created_at"].isoformat() if b["created_at"] else None

    # Recent Hell bids
    hell_res = await db.execute(
        text("""
            SELECT h.hell_id, h.purgatory_id, h.user_id, h.telebirr_phone,
                   h.claimed_tx_id, h.bid_amount, h.status, h.moved_to_hell_at,
                   h.complaint_deadline, h.complaint_notes, i.title AS item_title
            FROM bids_hell h
            JOIN items i ON h.item_id = i.item_id
            WHERE h.status != 'terminated'
            ORDER BY h.moved_to_hell_at DESC
            LIMIT 20
        """)
    )
    hell_bids = [dict(row) for row in hell_res.mappings().all()]
    for h in hell_bids:
        h["hell_id"] = str(h["hell_id"])
        h["purgatory_id"] = str(h["purgatory_id"])
        h["bid_amount"] = float(h["bid_amount"])
        h["moved_to_hell_at"] = h["moved_to_hell_at"].isoformat() if h["moved_to_hell_at"] else None
        h["complaint_deadline"] = h["complaint_deadline"].isoformat() if h["complaint_deadline"] else None

    return {
        "channel": channel_info,
        "counts": {
            "purgatory": purg_count.scalar() or 0,
            "heaven": heaven_count.scalar() or 0,
            "hell": hell_count.scalar() or 0,
            "total_sms": sms_count.scalar() or 0
        },
        "recent_sms": recent_sms,
        "purgatory_bids": purg_bids,
        "hell_bids": hell_bids
    }


@router.post("/channel/config")
async def update_channel_config(payload: ChannelConfigRequest):
    """Updates the active connection channel (Local Network, Emulator, or Production)."""
    set_channel_config(
        channel=payload.channel,
        production_url=payload.production_url,
        encryption_key=payload.encryption_key,
        encryption_enabled=payload.encryption_enabled
    )
    return {
        "status": "success",
        "updated": get_channel_info()
    }


# -------------------------------------------------------------
# 6. Manual Payment Evaluation by Admin
# -------------------------------------------------------------

@router.post("/admin/manual-match")
async def manual_match_purgatory_bid(
    purgatory_id: UUID,
    transaction_id: str,
    db: AsyncSession = Depends(get_db)
):
    """Allows an administrator to manually approve a stalled/complaint bid in Purgatory."""
    clean_tx = transaction_id.strip().upper()

    async with db.begin():
        res = await db.execute(
            text("SELECT * FROM bids_purgatory WHERE purgatory_id = :p_id"),
            {"p_id": purgatory_id}
        )
        purgatory = res.mappings().first()
        if not purgatory:
            raise HTTPException(status_code=404, detail="Purgatory bid not found.")

        amount = Decimal(str(purgatory["claimed_amount"]))
        promotion = await promote_purgatory_to_heaven(db, purgatory, clean_tx, amount)
        await db.execute(
            text("""
                UPDATE bids_purgatory
                SET status = 'matched', manual_eval_status = 'approved'
                WHERE purgatory_id = :p_id
            """),
            {"p_id": purgatory_id}
        )

    return {"status": "success", "message": "Bid manually approved and transferred to Heaven!", "details": promotion}


@router.post("/admin/simulate-sms")
async def simulate_incoming_sms(
    payload: SimulateSmsRequest,
    db: AsyncSession = Depends(get_db)
):
    """GUI Tool: Simulates an incoming Telebirr SMS from the phone for rapid local testing."""
    tx_id = payload.transaction_id.strip().upper()
    amount = Decimal(str(payload.amount))
    raw_body = payload.raw_body or f"Dear Customer, you have received ETB {amount:.2f} from {payload.payer_phone} ({payload.payer_name}). Transaction number is {tx_id}."

    async with db.begin():
        await db.execute(
            text("""
                INSERT INTO telebirr_sms_payments (
                    queue_id, transaction_id, amount, payer_phone, payer_name,
                    transaction_type, raw_body, matched_status
                )
                VALUES (
                    'simulated-gui', :tx_id, :amount, :phone, :name,
                    'RECEIVED', :raw_body, 'unmatched'
                )
                ON CONFLICT (transaction_id) DO UPDATE SET amount = EXCLUDED.amount
            """),
            {
                "tx_id": tx_id,
                "amount": amount,
                "phone": payload.payer_phone,
                "name": payload.payer_name,
                "raw_body": raw_body
            }
        )

        promotion = await reconcile_sms_with_purgatory(
            db=db,
            sms_transaction_id=tx_id,
            sms_amount=amount,
            payer_phone=payload.payer_phone
        )

    return {
        "status": "success",
        "simulated": True,
        "transaction_id": tx_id,
        "matched": promotion is not None,
        "promotion": promotion
    }
