import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal
from typing import Dict, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field, condecimal
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.auth import get_current_user, require_admin, require_mobile_or_webhook_auth
from app.bot import bot
from app.activity_service import log_activity
from app.validation import (
    is_user_registered,
    sanitize_text,
    validate_bid_amount,
    validate_complaint_notes,
    validate_ethiopian_phone,
    validate_full_name,
    validate_tx_id,
)
from app.telebirr_service import (
    CHANNEL_STATE,
    broadcast_url_to_private_channel,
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

# In-memory idempotency cache for instant-verified bids (key -> response dict)
_IDEMPOTENCY_CACHE: Dict[str, dict] = {}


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
    telebirr_name: Optional[str] = Field(default=None, max_length=100)
    claimed_tx_id: Optional[str] = Field(default=None, max_length=40)
    idempotency_key: Optional[str] = Field(default=None, max_length=100)
    save_to_profile: bool = False


class CustomerComplaintRequest(BaseModel):
    complaint_notes: str = Field(..., min_length=5, max_length=1000)
    claimed_tx_id: Optional[str] = Field(default=None, max_length=40)


class MobileComplaintResolveRequest(BaseModel):
    action: str = Field(..., pattern="^(approve|reject)$")
    transaction_id: Optional[str] = Field(default=None, max_length=40)
    resolution_notes: Optional[str] = Field(default=None, max_length=500)


class ChannelConfigRequest(BaseModel):
    channel: str
    production_url: Optional[str] = None
    public_base_url: Optional[str] = None
    encryption_key: Optional[str] = None
    encryption_enabled: Optional[bool] = None
    private_url_channel_id: Optional[int] = None
    broadcast_now: bool = False


class SimulateSmsRequest(BaseModel):
    transaction_id: str = Field(..., min_length=3, max_length=40)
    amount: float = Field(..., gt=0)
    payer_phone: str = Field(..., min_length=7, max_length=20)
    payer_name: Optional[str] = "TEST BIDDER"
    raw_body: Optional[str] = None


# -------------------------------------------------------------
# 1. Incoming SMS Webhook from Android Phone APK
# -------------------------------------------------------------

@router.post("/webhook")
async def receive_telebirr_sms_webhook(
    payload: TelebirrWebhookPayload,
    _auth: str = Depends(require_mobile_or_webhook_auth),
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

    # Process encrypted or plaintext envelope (enforce encryption when enabled)
    data = {}
    if CHANNEL_STATE.get("encryption_enabled", True) and (
        not payload.is_encrypted or not payload.encrypted_envelope
    ):
        raise HTTPException(status_code=400, detail="Encrypted payload required.")

    if payload.is_encrypted and payload.encrypted_envelope:
        try:
            key_str = CHANNEL_STATE["encryption_key"]
            envelope_dict = payload.encrypted_envelope.model_dump()
            data = decrypt_envelope(envelope_dict, key_str)
            logger.info("Successfully decrypted AES-256-GCM payload from phone.")
        except Exception as e:
            logger.error(f"Decryption failed for queue item {queue_id}: {e}")
            raise HTTPException(status_code=400, detail="Payload decryption failed.")
    else:
        data = payload.model_dump()

    parsed = data.get("parsed_transaction") or {}
    device = data.get("device_metadata") or payload.device_metadata
    if device:
        CHANNEL_STATE["last_phone_device"] = device

    raw_body = data.get("raw_body") or payload.raw_body or ""
    amount_val = parsed.get("amount")
    if amount_val is None:
        return {"status": "ignored", "reason": "No financial transaction amount parsed."}

    amount = Decimal(str(amount_val))
    tx_id = (parsed.get("transaction_id") or f"TX-{queue_id[:12]}").strip().upper()
    payer_phone = parsed.get("sender_phone") or parsed.get("payer_phone")
    payer_name = parsed.get("payer_or_sender") or parsed.get("payer_name")
    txn_type = parsed.get("transaction_type") or "RECEIVED"
    balance = Decimal(str(parsed["balance"])) if parsed.get("balance") is not None else None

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
                    sms_id, queue_id, transaction_id, amount, payer_phone, payer_name,
                    balance, transaction_type, raw_body, matched_status
                )
                VALUES (
                    :sms_id, :queue_id, :tx_id, :amount, :phone, :name,
                    :balance, :tx_type, :raw_body, 'unmatched'
                )
            """),
            {
                "sms_id": str(uuid.uuid4()),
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

        # Run comparison engine immediately (FCFS order by created_at ASC)
        promotion = await reconcile_sms_with_purgatory(
            db=db,
            sms_transaction_id=tx_id,
            sms_amount=amount,
            payer_phone=payer_phone,
            payer_name=payer_name
        )

    return {
        "status": "success",
        "transaction_id": tx_id,
        "amount": float(amount),
        "reconciled": promotion is not None,
        "promotion_details": promotion
    }


# -------------------------------------------------------------
# 2. Bidder Submits Bid (with Validation, Idempotency & FCFS Verification)
# -------------------------------------------------------------

@router.post("/bids/submit")
async def submit_bid_to_purgatory(
    payload: BidSubmitRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Submits a bid into the auction system.
    - Enforces input validation and idempotency_key deduplication (prevents duplicate clicks).
    - Allows temporary Name/Phone override without overwriting registered profile unless requested.
    - Multiple distinct bids on the same item are verified on a First-Come-First-Serve basis.
    """
    user_id = int(user["id"])
    username = sanitize_text(user.get("username") or f"user_{user_id}", max_len=100)

    try:
        clean_phone = validate_ethiopian_phone(payload.telebirr_phone)
        clean_name = validate_full_name(payload.telebirr_name) if payload.telebirr_name and payload.telebirr_name.strip() else None
        clean_tx = validate_tx_id(payload.claimed_tx_id)
        clean_bid_amount = validate_bid_amount(payload.bid_amount)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    clean_idem = sanitize_text(payload.idempotency_key, max_len=80) if payload.idempotency_key else None
    idem_cache_key = f"{user_id}:{clean_idem}" if clean_idem else None
    if idem_cache_key and idem_cache_key in _IDEMPOTENCY_CACHE:
        return _IDEMPOTENCY_CACHE[idem_cache_key]

    async with db.begin():
        # Check idempotency key in DB (handles pending bids across server workers)
        if clean_idem:
            existing_idem = await db.execute(
                text("""
                    SELECT purgatory_id, created_at, status, bid_amount
                    FROM bids_purgatory
                    WHERE user_id = :user_id AND idempotency_key = :idem
                    LIMIT 1
                """),
                {"user_id": user_id, "idem": clean_idem}
            )
            prev_row = existing_idem.mappings().first()
            if prev_row:
                created_iso = (
                    prev_row["created_at"].isoformat()
                    if hasattr(prev_row["created_at"], "isoformat")
                    else str(prev_row["created_at"])
                )
                return {
                    "status": "pending_verification",
                    "purgatory_id": str(prev_row["purgatory_id"]),
                    "created_at": created_iso,
                    "duplicate_prevented": True,
                    "message": "Your bid was already received and is awaiting payment verification."
                }

        # Ensure user exists; only fill profile if empty or explicitly saving to profile
        existing_user_res = await db.execute(
            text("SELECT telebirr_phone, telebirr_name, is_banned FROM users WHERE user_id = :uid"),
            {"uid": user_id}
        )
        existing_user = existing_user_res.mappings().first()
        if existing_user and existing_user["is_banned"]:
            raise HTTPException(status_code=403, detail="Your account is restricted from bidding.")

        if not existing_user:
            await db.execute(
                text("""
                    INSERT INTO users (user_id, username, telebirr_phone, telebirr_name)
                    VALUES (:user_id, :username, :phone, :name)
                """),
                {"user_id": user_id, "username": username, "phone": clean_phone, "name": clean_name}
            )
        elif payload.save_to_profile or not existing_user["telebirr_phone"]:
            await db.execute(
                text("""
                    UPDATE users
                    SET username = :username,
                        telebirr_phone = :phone,
                        telebirr_name = COALESCE(:name, telebirr_name)
                    WHERE user_id = :user_id
                """),
                {"user_id": user_id, "username": username, "phone": clean_phone, "name": clean_name}
            )
        else:
            await db.execute(
                text("UPDATE users SET username = :username WHERE user_id = :user_id"),
                {"user_id": user_id, "username": username}
            )

        is_pg = bool(db.bind and db.bind.dialect.name == "postgresql")
        share_clause = "FOR SHARE" if is_pg else ""
        lock_clause = "FOR UPDATE SKIP LOCKED" if is_pg else ""

        # Check auction item validity
        item_res = await db.execute(
            text(f"SELECT item_id, title, status, deadline, ticket_price_etb FROM items WHERE item_id = :item_id {share_clause}"),
            {"item_id": str(payload.item_id)}
        )
        item = item_res.mappings().first()
        item_deadline = item["deadline"] if item else None
        if isinstance(item_deadline, str):
            item_deadline = datetime.fromisoformat(item_deadline.replace("Z", "+00:00"))
        if item_deadline and item_deadline.tzinfo is None:
            item_deadline = item_deadline.replace(tzinfo=timezone.utc)
        if not item or item["status"] != "active" or item_deadline <= datetime.now(timezone.utc):
            raise HTTPException(status_code=400, detail="Auction has ended or is inactive.")

        ticket_price = Decimal(str(item["ticket_price_etb"]))

        # Prevent duplicate exact bid amount in confirmed bids OR active pending bids for this item
        dup_bid = await db.execute(
            text("SELECT bid_id FROM bids WHERE item_id = :item_id AND user_id = :user_id AND bid_amount = :bid_amount"),
            {"item_id": str(payload.item_id), "user_id": user_id, "bid_amount": float(clean_bid_amount)}
        )
        if dup_bid.scalar():
            raise HTTPException(status_code=409, detail="You already have a confirmed bid of this exact amount on this item.")

        dup_pending = await db.execute(
            text("""
                SELECT purgatory_id FROM bids_purgatory
                WHERE item_id = :item_id
                  AND user_id = :user_id
                  AND bid_amount = :bid_amount
                  AND status IN ('pending_match', 'complaint_submitted')
                LIMIT 1
            """),
            {"item_id": str(payload.item_id), "user_id": user_id, "bid_amount": float(clean_bid_amount)}
        )
        if dup_pending.scalar():
            raise HTTPException(
                status_code=409,
                detail="You already have a pending bid with this exact amount. Please enter a different amount."
            )

        # --- INSTANT MATCH ATTEMPT (FIFO by received_at ASC) ---
        sms_match = None
        if clean_tx:
            sms_res = await db.execute(
                text(f"""
                    SELECT sms_id, transaction_id, amount
                    FROM telebirr_sms_payments
                    WHERE transaction_id = :clean_tx
                      AND amount = :ticket_price
                      AND matched_status = 'unmatched'
                    ORDER BY received_at ASC
                    LIMIT 1
                    {lock_clause}
                """),
                {"clean_tx": clean_tx, "ticket_price": float(ticket_price)}
            )
            sms_match = sms_res.mappings().first()

        if not sms_match and clean_phone:
            cand_res = await db.execute(
                text("""
                    SELECT sms_id, transaction_id, amount, payer_phone, payer_name
                    FROM telebirr_sms_payments
                    WHERE amount = :ticket_price
                      AND matched_status = 'unmatched'
                    ORDER BY received_at ASC
                    LIMIT 50
                """),
                {"ticket_price": float(ticket_price)}
            )
            candidates = [
                row for row in cand_res.mappings().all()
                if match_masked_or_full_phone(row["payer_phone"], clean_phone)
            ]
            if candidates:
                name_matched = [c for c in candidates if names_match_loosely(c["payer_name"], clean_name)]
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

        # If unmatched SMS already arrived -> verify immediately
        if sms_match:
            tx_id = sms_match["transaction_id"]
            t_res = await db.execute(
                text("""
                    INSERT INTO tickets (ticket_id, provider, transaction_id, item_id, user_id, amount_etb, status, used_at)
                    VALUES (:tid, 'telebirr', :tx_id, :item_id, :user_id, :amount, 'used', CURRENT_TIMESTAMP)
                    ON CONFLICT (transaction_id) DO UPDATE SET status = 'used'
                    RETURNING ticket_id
                """),
                {
                    "tid": str(uuid.uuid4()),
                    "tx_id": tx_id,
                    "item_id": str(payload.item_id),
                    "user_id": user_id,
                    "amount": float(ticket_price),
                }
            )
            ticket_id = t_res.scalar()

            b_res = await db.execute(
                text("""
                    INSERT INTO bids (bid_id, item_id, user_id, bid_amount, ticket_id)
                    VALUES (:bid_id, :item_id, :user_id, :bid_amount, :ticket_id)
                    RETURNING bid_id
                """),
                {
                    "bid_id": str(uuid.uuid4()),
                    "item_id": str(payload.item_id),
                    "user_id": user_id,
                    "bid_amount": float(clean_bid_amount),
                    "ticket_id": ticket_id,
                }
            )
            bid_id = b_res.scalar()

            await db.execute(
                text("UPDATE telebirr_sms_payments SET matched_status = 'matched_purgatory' WHERE transaction_id = :tx_id"),
                {"tx_id": tx_id}
            )

            await log_activity(
                db,
                event_type="auto_approval",
                actor="instant_match",
                summary=f"Instant payment match for bid {clean_bid_amount:.2f} ETB on '{item['title']}' (Txn: {tx_id})",
                details={
                    "bid_id": str(bid_id),
                    "user_id": user_id,
                    "item_id": str(payload.item_id),
                    "transaction_id": tx_id,
                    "bid_amount": float(clean_bid_amount),
                },
            )

            resp = {
                "status": "confirmed",
                "bid_id": str(bid_id),
                "transaction_id": tx_id,
                "bid_amount": float(clean_bid_amount),
                "message": f"Payment verified! Your bid of {clean_bid_amount:.2f} ETB is confirmed and active."
            }
            if idem_cache_key:
                _IDEMPOTENCY_CACHE[idem_cache_key] = resp
                if len(_IDEMPOTENCY_CACHE) > 2000:
                    _IDEMPOTENCY_CACHE.clear()
            return resp

        # Otherwise, queue into Purgatory (internal) waiting for FCFS payment verification
        purgatory_id = str(uuid.uuid4())
        purgatory_res = await db.execute(
            text("""
                INSERT INTO bids_purgatory (
                    purgatory_id, item_id, user_id, telebirr_phone, telebirr_name,
                    claimed_tx_id, claimed_amount, bid_amount, status, idempotency_key
                )
                VALUES (
                    :purgatory_id, :item_id, :user_id, :phone, :name,
                    :tx_id, :amount, :bid_amount, 'pending_match', :idem
                )
                RETURNING purgatory_id, created_at
            """),
            {
                "purgatory_id": purgatory_id,
                "item_id": str(payload.item_id),
                "user_id": user_id,
                "phone": clean_phone,
                "name": clean_name,
                "tx_id": clean_tx,
                "amount": float(ticket_price),
                "bid_amount": float(clean_bid_amount),
                "idem": clean_idem,
            }
        )
        row = purgatory_res.mappings().first()

        await log_activity(
            db,
            event_type="bid_submitted",
            actor=f"user:{user_id}",
            summary=f"Bid {clean_bid_amount:.2f} ETB queued awaiting payment for '{item['title']}'",
            details={
                "purgatory_id": purgatory_id,
                "user_id": user_id,
                "item_id": str(payload.item_id),
                "phone": clean_phone,
                "bid_amount": float(clean_bid_amount),
            },
        )

        created_iso = row["created_at"].isoformat() if hasattr(row["created_at"], "isoformat") else str(row["created_at"])
        return {
            "status": "pending_verification",
            "purgatory_id": str(row["purgatory_id"]),
            "bid_amount": float(clean_bid_amount),
            "created_at": created_iso,
            "message": "Bid submitted! Awaiting Telebirr payment verification (processed first-come, first-served)."
        }


# -------------------------------------------------------------
# 3. Check Bid Verification Status (Standard Terms for Bidders)
# -------------------------------------------------------------

@router.get("/purgatory/status/{purgatory_id}")
async def get_purgatory_bid_status(
    purgatory_id: UUID,
    db: AsyncSession = Depends(get_db)
):
    """Returns the current verification status of a bid using standard user-facing terms."""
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
        {"purgatory_id": str(purgatory_id)}
    )
    purgatory = res.mappings().first()
    if not purgatory:
        hell_res = await db.execute(
            text("""
                SELECT h.hell_id, h.item_id, h.telebirr_phone, h.bid_amount, h.status,
                       h.moved_to_hell_at, h.complaint_deadline, h.complaint_submitted_at,
                       i.title AS item_title
                FROM bids_hell h
                JOIN items i ON h.item_id = i.item_id
                WHERE h.purgatory_id = :purgatory_id
            """),
            {"purgatory_id": str(purgatory_id)}
        )
        hell = hell_res.mappings().first()
        if hell:
            deadline = hell["complaint_deadline"]
            if isinstance(deadline, str):
                deadline = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
            if deadline and deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)
            moved_at = hell["moved_to_hell_at"]
            return {
                "verification_status": "expired_unconfirmed",
                "record_id": str(hell["hell_id"]),
                "status": hell["status"],
                "expired_at": moved_at.isoformat() if hasattr(moved_at, "isoformat") else str(moved_at),
                "complaint_deadline": deadline.isoformat() if deadline else None,
                "can_file_complaint": datetime.now(timezone.utc) <= deadline if deadline else False,
                "item_title": hell["item_title"]
            }
        raise HTTPException(status_code=404, detail="Bid record not found.")

    now = datetime.now(timezone.utc)
    created_at = purgatory["created_at"]
    if isinstance(created_at, str):
        created_at = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
    if created_at and created_at.tzinfo is None:
        created_at = created_at.replace(tzinfo=timezone.utc)
    age_seconds = int((now - created_at).total_seconds())

    confirmed_bid_id = None
    if purgatory["status"] == "matched":
        bid_q = await db.execute(
            text("""
                SELECT bid_id FROM bids
                WHERE item_id = :item_id AND user_id = :user_id AND bid_amount = :bid_amount
                ORDER BY bid_time DESC LIMIT 1
            """),
            {
                "item_id": str(purgatory["item_id"]),
                "user_id": purgatory["user_id"],
                "bid_amount": float(purgatory["bid_amount"])
            }
        )
        confirmed_bid_id = bid_q.scalar()

    return {
        "verification_status": "confirmed" if purgatory["status"] == "matched" else "pending_verification",
        "purgatory_id": str(purgatory["purgatory_id"]),
        "item_title": purgatory["item_title"],
        "status": purgatory["status"],
        "bid_amount": float(purgatory["bid_amount"]),
        "claimed_tx_id": purgatory["claimed_tx_id"],
        "age_seconds": age_seconds,
        "can_file_complaint": purgatory["status"] == "pending_match",
        "manual_eval_status": purgatory["manual_eval_status"],
        "created_at": created_at.isoformat(),
        "confirmed_bid_id": str(confirmed_bid_id) if confirmed_bid_id else None
    }


# -------------------------------------------------------------
# 4. Customer Files Complaint for Unprocessed / Stalled Bid
# -------------------------------------------------------------

@router.post("/purgatory/{purgatory_id}/complaint")
async def file_purgatory_complaint(
    purgatory_id: UUID,
    payload: CustomerComplaintRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Submits a payment dispute/complaint for an unverified bid.
    Requires the user account to be registered (Name + Phone).
    """
    user_id = int(user["id"])
    now = datetime.now(timezone.utc)

    try:
        clean_notes = validate_complaint_notes(payload.complaint_notes)
        clean_tx = validate_tx_id(payload.claimed_tx_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    async with db.begin():
        user_res = await db.execute(
            text("SELECT user_id, telebirr_name, telebirr_phone, is_banned FROM users WHERE user_id = :uid"),
            {"uid": user_id}
        )
        user_row = user_res.mappings().first()
        if user_row and user_row["is_banned"]:
            raise HTTPException(status_code=403, detail="Account is restricted from submitting complaints.")
        if not is_user_registered(dict(user_row) if user_row else None):
            raise HTTPException(
                status_code=400,
                detail="Account registration required: please register your name and phone number before submitting a complaint."
            )

        res = await db.execute(
            text("SELECT * FROM bids_purgatory WHERE purgatory_id = :p_id AND user_id = :user_id"),
            {"p_id": str(purgatory_id), "user_id": user_id}
        )
        purgatory = res.mappings().first()

        if purgatory:
            if purgatory["status"] == "matched":
                raise HTTPException(status_code=400, detail="This bid is already confirmed.")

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
                    "p_id": str(purgatory_id),
                    "notes": clean_notes,
                    "tx_id": clean_tx,
                }
            )

            complaint_id = str(uuid.uuid4())
            await db.execute(
                text("""
                    INSERT INTO complaints (
                        complaint_id, user_id, purgatory_id, item_id,
                        telebirr_phone, telebirr_name, claimed_tx_id,
                        claimed_amount, bid_amount, notes, status
                    )
                    VALUES (
                        :cid, :uid, :pid, :item_id,
                        :phone, :name, :tx_id,
                        :claimed_amount, :bid_amount, :notes, 'open'
                    )
                """),
                {
                    "cid": complaint_id,
                    "uid": user_id,
                    "pid": str(purgatory_id),
                    "item_id": str(purgatory["item_id"]),
                    "phone": user_row["telebirr_phone"],
                    "name": user_row["telebirr_name"],
                    "tx_id": clean_tx or purgatory["claimed_tx_id"],
                    "claimed_amount": float(purgatory["claimed_amount"]),
                    "bid_amount": float(purgatory["bid_amount"]),
                    "notes": clean_notes,
                }
            )

            await log_activity(
                db,
                event_type="complaint_submitted",
                actor=f"user:{user_id}",
                summary=f"Payment complaint filed for bid {float(purgatory['bid_amount']):.2f} ETB",
                details={"complaint_id": complaint_id, "purgatory_id": str(purgatory_id), "tx_id": clean_tx},
            )

            return {
                "status": "success",
                "complaint_id": complaint_id,
                "message": "Complaint submitted for manual payment review. Our support team will verify your Telebirr receipt."
            }

        # If not in Purgatory, check Hell (30-day window)
        hell_res = await db.execute(
            text("SELECT * FROM bids_hell WHERE purgatory_id = :p_id AND user_id = :user_id"),
            {"p_id": str(purgatory_id), "user_id": user_id}
        )
        hell = hell_res.mappings().first()
        if hell:
            deadline = hell["complaint_deadline"]
            if isinstance(deadline, str):
                deadline = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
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
                    "p_id": str(purgatory_id),
                    "notes": clean_notes,
                    "tx_id": clean_tx,
                }
            )

            complaint_id = str(uuid.uuid4())
            await db.execute(
                text("""
                    INSERT INTO complaints (
                        complaint_id, user_id, purgatory_id, hell_id, item_id,
                        telebirr_phone, telebirr_name, claimed_tx_id,
                        claimed_amount, bid_amount, notes, status
                    )
                    VALUES (
                        :cid, :uid, :pid, :hid, :item_id,
                        :phone, :name, :tx_id,
                        :claimed_amount, :bid_amount, :notes, 'open'
                    )
                """),
                {
                    "cid": complaint_id,
                    "uid": user_id,
                    "pid": str(purgatory_id),
                    "hid": str(hell["hell_id"]),
                    "item_id": str(hell["item_id"]),
                    "phone": user_row["telebirr_phone"],
                    "name": user_row["telebirr_name"],
                    "tx_id": clean_tx or hell["claimed_tx_id"],
                    "claimed_amount": float(hell["claimed_amount"]),
                    "bid_amount": float(hell["bid_amount"]),
                    "notes": clean_notes,
                }
            )

            await log_activity(
                db,
                event_type="complaint_submitted",
                actor=f"user:{user_id}",
                summary=f"Post-auction dispute filed for bid {float(hell['bid_amount']):.2f} ETB",
                details={"complaint_id": complaint_id, "hell_id": str(hell["hell_id"]), "tx_id": clean_tx},
            )

            return {
                "status": "success",
                "complaint_id": complaint_id,
                "message": "Dispute submitted. A support administrator will evaluate your Telebirr payment."
            }

        raise HTTPException(status_code=404, detail="No matching transaction record found.")


# -------------------------------------------------------------
# 5. Dashboard Data & Channel Control Endpoints
# -------------------------------------------------------------

@router.get("/dashboard/info")
async def get_dashboard_info(
    _admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Returns channel config, realms status, open complaints, and recent SMS transactions for Admin GUI."""
    channel_info = get_channel_info()

    purg_count = await db.execute(text("SELECT COUNT(*) FROM bids_purgatory WHERE status IN ('pending_match', 'complaint_submitted')"))
    heaven_count = await db.execute(text("SELECT COUNT(*) FROM bids"))
    hell_count = await db.execute(text("SELECT COUNT(*) FROM bids_hell WHERE status != 'terminated'"))
    sms_count = await db.execute(text("SELECT COUNT(*) FROM telebirr_sms_payments"))
    open_complaints_count = await db.execute(text("SELECT COUNT(*) FROM complaints WHERE status = 'open'"))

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
        s["received_at"] = s["received_at"].isoformat() if hasattr(s["received_at"], "isoformat") else str(s["received_at"])
        s["amount"] = float(s["amount"])
        s["sms_id"] = str(s["sms_id"])

    purg_res = await db.execute(
        text("""
            SELECT p.purgatory_id, p.item_id, p.user_id, p.telebirr_phone,
                   p.claimed_tx_id, p.claimed_amount, p.bid_amount, p.status,
                   p.created_at, p.complaint_notes, i.title AS item_title,
                   u.username
            FROM bids_purgatory p
            JOIN items i ON p.item_id = i.item_id
            LEFT JOIN users u ON p.user_id = u.user_id
            WHERE p.status IN ('pending_match', 'complaint_submitted')
            ORDER BY p.created_at DESC
            LIMIT 30
        """)
    )
    purg_bids = [dict(row) for row in purg_res.mappings().all()]
    now = datetime.now(timezone.utc)
    for b in purg_bids:
        b["purgatory_id"] = str(b["purgatory_id"])
        b["item_id"] = str(b["item_id"])
        b["bid_amount"] = float(b["bid_amount"])
        b["claimed_amount"] = float(b["claimed_amount"])
        created_at = b["created_at"]
        if isinstance(created_at, str):
            created_at = datetime.fromisoformat(created_at.replace("Z", "+00:00"))
        if created_at and created_at.tzinfo is None:
            created_at = created_at.replace(tzinfo=timezone.utc)
        b["age_seconds"] = int((now - created_at).total_seconds()) if created_at else 0
        b["created_at"] = created_at.isoformat() if created_at else None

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
        h["moved_to_hell_at"] = h["moved_to_hell_at"].isoformat() if hasattr(h["moved_to_hell_at"], "isoformat") else str(h["moved_to_hell_at"])
        h["complaint_deadline"] = h["complaint_deadline"].isoformat() if hasattr(h["complaint_deadline"], "isoformat") else str(h["complaint_deadline"])

    return {
        "channel": channel_info,
        "counts": {
            "purgatory": purg_count.scalar() or 0,
            "heaven": heaven_count.scalar() or 0,
            "hell": hell_count.scalar() or 0,
            "total_sms": sms_count.scalar() or 0,
            "open_complaints": open_complaints_count.scalar() or 0,
        },
        "recent_sms": recent_sms,
        "purgatory_bids": purg_bids,
        "hell_bids": hell_bids
    }


@router.post("/channel/config")
async def update_channel_config(
    payload: ChannelConfigRequest,
    _admin: str = Depends(require_admin),
):
    """Updates the active connection channel and broadcasts new production URLs to the private channel."""
    set_channel_config(
        channel=payload.channel,
        production_url=payload.production_url,
        encryption_key=payload.encryption_key,
        encryption_enabled=payload.encryption_enabled,
        public_base_url=payload.public_base_url,
        private_url_channel_id=payload.private_url_channel_id,
    )
    broadcast_result = None
    if payload.broadcast_now or payload.production_url or payload.public_base_url:
        broadcast_result = await broadcast_url_to_private_channel(
            public_base_url=payload.public_base_url,
            webhook_url=payload.production_url,
        )
    return {
        "status": "success",
        "updated": get_channel_info(),
        "broadcast": broadcast_result,
    }


@router.post("/channel/broadcast")
async def manual_broadcast_channel_url(_admin: str = Depends(require_admin)):
    """Manually broadcasts the active server webhook URL to the private Telegram URL channel."""
    result = await broadcast_url_to_private_channel()
    return {
        "status": "success" if result.get("broadcasted") else "skipped",
        "broadcast": result,
        "channel": get_channel_info(),
    }


# -------------------------------------------------------------
# 6. Manual Payment Evaluation by Admin & Mobile Complaint Accepter (f.1)
# -------------------------------------------------------------

@router.post("/admin/manual-match")
async def manual_match_purgatory_bid(
    purgatory_id: UUID,
    transaction_id: str,
    _admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    """Allows an administrator to manually approve a stalled/complaint bid in Purgatory."""
    try:
        clean_tx = validate_tx_id(transaction_id)
        if not clean_tx:
            raise ValueError("Transaction ID is required.")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    async with db.begin():
        res = await db.execute(
            text("SELECT * FROM bids_purgatory WHERE purgatory_id = :p_id"),
            {"p_id": str(purgatory_id)}
        )
        purgatory = res.mappings().first()
        if not purgatory:
            raise HTTPException(status_code=404, detail="Purgatory bid not found.")

        amount = Decimal(str(purgatory["claimed_amount"]))
        promotion = await promote_purgatory_to_heaven(
            db,
            purgatory,
            clean_tx,
            amount,
            approval_mode="manual_approval",
            actor="admin_dashboard",
        )
        await db.execute(
            text("""
                UPDATE bids_purgatory
                SET status = 'matched', manual_eval_status = 'approved'
                WHERE purgatory_id = :p_id
            """),
            {"p_id": str(purgatory_id)}
        )
        await db.execute(
            text("""
                UPDATE complaints
                SET status = 'resolved_approved',
                    resolution_notes = :rnotes,
                    resolved_by = 'admin_dashboard',
                    resolved_at = CURRENT_TIMESTAMP
                WHERE purgatory_id = :p_id AND status = 'open'
            """),
            {"p_id": str(purgatory_id), "rnotes": f"Approved manually with Txn {clean_tx}"}
        )

    return {"status": "success", "message": "Bid manually approved and transferred to Heaven!", "details": promotion}


@router.get("/mobile/complaints")
async def mobile_list_complaints(
    status: str = Query(default="all", pattern="^(all|open|resolved)$"),
    _auth: str = Depends(require_mobile_or_webhook_auth),
    db: AsyncSession = Depends(get_db)
):
    """
    Dedicated endpoint for the Mobile App Complaints Tab (f.1):
    Returns ONLY complaints so the phone can view and resolve them on a dedicated tab.
    """
    where_clause = ""
    if status == "open":
        where_clause = "WHERE c.status = 'open'"
    elif status == "resolved":
        where_clause = "WHERE c.status != 'open'"

    res = await db.execute(
        text(f"""
            SELECT c.complaint_id, c.user_id, c.purgatory_id, c.hell_id, c.item_id,
                   c.telebirr_phone, c.telebirr_name, c.claimed_tx_id,
                   c.claimed_amount, c.bid_amount, c.notes, c.status,
                   c.resolution_notes, c.resolved_by, c.created_at, c.resolved_at,
                   i.title AS item_title, u.username
            FROM complaints c
            LEFT JOIN items i ON c.item_id = i.item_id
            LEFT JOIN users u ON c.user_id = u.user_id
            {where_clause}
            ORDER BY CASE WHEN c.status = 'open' THEN 0 ELSE 1 END, c.created_at DESC
            LIMIT 100
        """)
    )

    complaints = []
    for row in res.mappings().all():
        d = dict(row)
        for k in ("complaint_id", "purgatory_id", "hell_id", "item_id"):
            if d.get(k) is not None:
                d[k] = str(d[k])
        for k in ("claimed_amount", "bid_amount"):
            if d.get(k) is not None:
                d[k] = float(d[k])
        for k in ("created_at", "resolved_at"):
            if d.get(k) is not None and hasattr(d[k], "isoformat"):
                d[k] = d[k].isoformat()
        complaints.append(d)

    return {
        "complaints": complaints,
        "open_count": sum(1 for c in complaints if c["status"] == "open"),
    }


@router.post("/mobile/complaints/{complaint_id}/resolve")
async def mobile_resolve_complaint(
    complaint_id: UUID,
    payload: MobileComplaintResolveRequest,
    _auth: str = Depends(require_mobile_or_webhook_auth),
    db: AsyncSession = Depends(get_db)
):
    """
    Resolves a customer complaint from the Mobile App Complaints Tab (or Admin Dashboard).
    Supports 'approve' (promotes linked pending/expired bid to active) or 'reject'.
    """
    clean_notes = sanitize_text(payload.resolution_notes or "", max_len=500, allow_newlines=True)
    try:
        clean_tx = validate_tx_id(payload.transaction_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    async with db.begin():
        comp_res = await db.execute(
            text("SELECT * FROM complaints WHERE complaint_id = :cid"),
            {"cid": str(complaint_id)}
        )
        complaint = comp_res.mappings().first()
        if not complaint:
            raise HTTPException(status_code=404, detail="Complaint not found.")
        if complaint["status"] != "open":
            raise HTTPException(status_code=400, detail="Complaint has already been resolved.")

        user_id = complaint["user_id"]
        purgatory_id = complaint["purgatory_id"]
        hell_id = complaint["hell_id"]
        tx_to_use = clean_tx or complaint["claimed_tx_id"] or f"MANUAL-{str(complaint_id)[:8].upper()}"

        if payload.action == "approve":
            if purgatory_id:
                p_res = await db.execute(
                    text("SELECT * FROM bids_purgatory WHERE purgatory_id = :pid"),
                    {"pid": str(purgatory_id)}
                )
                purgatory = p_res.mappings().first()
                if purgatory and purgatory["status"] != "matched":
                    amount = Decimal(str(purgatory["claimed_amount"]))
                    await promote_purgatory_to_heaven(
                        db,
                        purgatory,
                        tx_to_use,
                        amount,
                        approval_mode="manual_approval",
                        actor="mobile_app",
                    )
                    await db.execute(
                        text("""
                            UPDATE bids_purgatory
                            SET status = 'matched', manual_eval_status = 'approved'
                            WHERE purgatory_id = :pid
                        """),
                        {"pid": str(purgatory_id)}
                    )
            elif hell_id:
                h_res = await db.execute(
                    text("SELECT * FROM bids_hell WHERE hell_id = :hid"),
                    {"hid": str(hell_id)}
                )
                hell = h_res.mappings().first()
                if hell:
                    await db.execute(
                        text("""
                            UPDATE bids_hell
                            SET status = 'resolved_approved'
                            WHERE hell_id = :hid
                        """),
                        {"hid": str(hell_id)}
                    )
                    await log_activity(
                        db,
                        event_type="manual_approval",
                        actor="mobile_app",
                        summary=f"Post-auction dispute approved for user {user_id} (Txn: {tx_to_use})",
                        details={"complaint_id": str(complaint_id), "hell_id": str(hell_id), "tx_id": tx_to_use},
                    )

            new_status = "resolved_approved"
            res_note = clean_notes or f"Approved via mobile forwarder (Txn: {tx_to_use})"
            user_msg = (
                f"**Complaint Resolved — Approved**\n\n"
                f"Reference: `{tx_to_use}`\n"
                f"Details: {res_note}"
            )
        else:
            new_status = "resolved_rejected"
            res_note = clean_notes or "Rejected: matching payment could not be verified."
            if purgatory_id:
                await db.execute(
                    text("UPDATE bids_purgatory SET manual_eval_status = 'rejected' WHERE purgatory_id = :pid"),
                    {"pid": str(purgatory_id)}
                )
            if hell_id:
                await db.execute(
                    text("UPDATE bids_hell SET status = 'resolved_refunded' WHERE hell_id = :hid"),
                    {"hid": str(hell_id)}
                )
            user_msg = (
                f"**Complaint Reviewed**\n\n"
                f"Status: Not Approved\n"
                f"Note: {res_note}"
            )

        await db.execute(
            text("""
                UPDATE complaints
                SET status = :status,
                    resolution_notes = :rnotes,
                    resolved_by = 'mobile_app',
                    resolved_at = CURRENT_TIMESTAMP
                WHERE complaint_id = :cid
            """),
            {"status": new_status, "rnotes": res_note, "cid": str(complaint_id)}
        )

        await log_activity(
            db,
            event_type="complaint_resolved",
            actor="mobile_app",
            summary=f"Complaint {str(complaint_id)[:8]} {new_status} via mobile app",
            details={"complaint_id": str(complaint_id), "action": payload.action, "tx_id": tx_to_use},
        )

    if bot:
        try:
            await bot.send_message(chat_id=user_id, text=user_msg, parse_mode="Markdown")
        except Exception as exc:
            logger.warning(f"Failed to notify user {user_id} about complaint resolution: {exc}")

    return {
        "status": "success",
        "complaint_id": str(complaint_id),
        "new_status": new_status,
        "message": f"Complaint marked as {new_status}.",
    }


@router.post("/admin/simulate-sms")
async def simulate_incoming_sms(
    payload: SimulateSmsRequest,
    _admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    """GUI Tool: Simulates an incoming Telebirr SMS from the phone for rapid local testing."""
    try:
        tx_id = validate_tx_id(payload.transaction_id)
        if not tx_id:
            raise ValueError("Invalid transaction ID")
        amount = validate_bid_amount(payload.amount)
        payer_phone = validate_ethiopian_phone(payload.payer_phone)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    payer_name = sanitize_text(payload.payer_name or "TEST BIDDER", max_len=100)
    raw_body = payload.raw_body or f"Dear Customer, you have received ETB {amount:.2f} from {payer_phone} ({payer_name}). Transaction number is {tx_id}."

    async with db.begin():
        await db.execute(
            text("""
                INSERT INTO telebirr_sms_payments (
                    sms_id, queue_id, transaction_id, amount, payer_phone, payer_name,
                    transaction_type, raw_body, matched_status
                )
                VALUES (
                    :sms_id, 'simulated-gui', :tx_id, :amount, :phone, :name,
                    'RECEIVED', :raw_body, 'unmatched'
                )
                ON CONFLICT (transaction_id) DO UPDATE SET amount = EXCLUDED.amount
            """),
            {
                "sms_id": str(uuid.uuid4()),
                "tx_id": tx_id,
                "amount": float(amount),
                "phone": payer_phone,
                "name": payer_name,
                "raw_body": raw_body
            }
        )

        promotion = await reconcile_sms_with_purgatory(
            db=db,
            sms_transaction_id=tx_id,
            sms_amount=amount,
            payer_phone=payer_phone,
            payer_name=payer_name,
        )

    return {
        "status": "success",
        "simulated": True,
        "transaction_id": tx_id,
        "matched": promotion is not None,
        "promotion": promotion
    }
