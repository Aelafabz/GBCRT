import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.database import get_db
from app.auth import get_current_user, require_admin, require_mobile_or_webhook_auth
from app.bot import bot
from app.activity_service import log_activity
from app.validation import (
    check_rate_limit_quota,
    is_user_registered,
    sanitize_text,
    validate_bid_amount,
    validate_complaint_notes,
    validate_ethiopian_phone,
    validate_tx_id,
)
from app.telebirr_service import (
    CHANNEL_STATE,
    broadcast_url_to_private_channel,
    decrypt_envelope,
    get_channel_info,
    set_channel_config,
)
from app.payments import (
    extract_transaction_id,
    is_incoming_payment,
    lock_transaction,
    notify_payment,
    promote_purgatory_to_heaven,
    reconcile_sms_with_purgatory,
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


class WebAppBidSubmitRequest(BaseModel):
    item_id: UUID
    bid_amount: float = Field(..., gt=0)
    payment_input: str = Field(..., min_length=4, max_length=2000)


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

    try:
        amount = Decimal(str(amount_val))
    except (InvalidOperation, ValueError, TypeError):
        return {"status": "ignored", "reason": "Invalid transaction amount."}
    if not amount.is_finite() or amount <= 0:
        return {"status": "ignored", "reason": "Non-positive transaction amount."}
    tx_id = extract_transaction_id(raw_body)
    payer_phone = parsed.get("sender_phone") or parsed.get("payer_phone")
    payer_name = parsed.get("payer_or_sender") or parsed.get("payer_name")
    txn_type = parsed.get("transaction_type")
    if not tx_id or not is_incoming_payment(raw_body, txn_type):
        logger.warning(f"Ignored SMS {queue_id}: not an incoming payment with a transaction number.")
        return {"status": "ignored", "reason": "Not a verifiable incoming payment."}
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

        # Match immediately by transaction number and exact amount
        promotion = await reconcile_sms_with_purgatory(db=db, sms_transaction_id=tx_id)

    await notify_payment(promotion)

    return {
        "status": "success",
        "transaction_id": tx_id,
        "amount": float(amount),
        "reconciled": promotion is not None,
        "promotion_details": promotion
    }


# -------------------------------------------------------------
# 2. Telegram WebApp Bid & Transaction Number Submission
# -------------------------------------------------------------

@router.post("/bids/submit")
async def submit_bid_to_purgatory(
    payload: WebAppBidSubmitRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Submits a bid from the Telegram WebApp using the same modus operandi:
    bid amount + required Telebirr transaction number (or full SMS).
    """
    uid = int(user["id"])
    username = sanitize_text(user.get("username") or f"user_{uid}", max_len=100)

    try:
        amount = validate_bid_amount(str(payload.bid_amount))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    tx_id = extract_transaction_id(payload.payment_input)
    if not tx_id:
        raise HTTPException(
            status_code=400,
            detail="Transaction number is required. Paste the whole Telebirr SMS or enter one valid transaction number.",
        )

    if not await check_rate_limit_quota(None, f"claim:{uid}", max_attempts=5, window_seconds=600):
        raise HTTPException(status_code=429, detail="Too many attempts. Please wait 10 minutes.")

    item_id_str = str(payload.item_id)
    purgatory_id = str(uuid.uuid4())
    reconcile_result = None

    async with db.begin():
        item = (await db.execute(
            text("""
                SELECT title, ticket_price_etb
                FROM items
                WHERE item_id = :i AND status = 'active' AND deadline > CURRENT_TIMESTAMP
            """),
            {"i": item_id_str},
        )).mappings().first()
        if not item:
            raise HTTPException(status_code=400, detail="This auction is closed or unavailable.")

        await db.execute(
            text("""
                INSERT INTO users (user_id, username)
                VALUES (:u, :n)
                ON CONFLICT (user_id) DO UPDATE SET username = EXCLUDED.username
            """),
            {"u": uid, "n": username},
        )
        user_row = (await db.execute(
            text("SELECT telebirr_phone, telebirr_name, is_banned FROM users WHERE user_id = :u"),
            {"u": uid},
        )).mappings().first()
        if user_row and user_row["is_banned"]:
            raise HTTPException(status_code=403, detail="Your account is restricted from bidding.")

        params = {"u": uid, "i": item_id_str, "a": float(amount)}
        taken = (await db.execute(
            text("""
                SELECT 1 FROM bids WHERE user_id = :u AND item_id = :i AND bid_amount = :a
                UNION ALL
                SELECT 1 FROM bids_purgatory WHERE user_id = :u AND item_id = :i AND bid_amount = :a
                  AND status IN ('pending_match', 'complaint_submitted')
                  AND claimed_tx_id IS NOT NULL
            """),
            params,
        )).first()
        if taken:
            raise HTTPException(status_code=409, detail="You already have that bid on this item. Enter a different amount.")

        await lock_transaction(db, tx_id)
        used = (await db.execute(
            text("SELECT 1 FROM tickets WHERE transaction_id = :t"),
            {"t": tx_id},
        )).first()
        if used:
            raise HTTPException(status_code=409, detail="That transaction number has already been used.")

        pending_same_tx = (await db.execute(
            text("""
                SELECT 1 FROM bids_purgatory
                WHERE UPPER(claimed_tx_id) = :t
                  AND status IN ('pending_match', 'complaint_submitted')
            """),
            {"t": tx_id},
        )).first()
        if pending_same_tx:
            raise HTTPException(status_code=409, detail="That transaction number is already pending verification.")

        # Clean up any prior unpaid draft order for this user
        await db.execute(
            text("""
                DELETE FROM bids_purgatory
                WHERE user_id = :u AND status = 'pending_match' AND claimed_tx_id IS NULL
            """),
            {"u": uid},
        )

        ticket_price = float(item["ticket_price_etb"])
        await db.execute(
            text("""
                INSERT INTO bids_purgatory (
                    purgatory_id, item_id, user_id, telebirr_phone,
                    telebirr_name, claimed_amount, bid_amount, claimed_tx_id, status
                )
                VALUES (:p, :i, :u, :phone, :name, :price, :a, :tx, 'pending_match')
            """),
            {
                **params,
                "p": purgatory_id,
                "phone": (user_row["telebirr_phone"] if user_row else None) or "",
                "name": user_row["telebirr_name"] if user_row else None,
                "price": ticket_price,
                "tx": tx_id,
            },
        )

        reconcile_result = await reconcile_sms_with_purgatory(db, tx_id)

    if reconcile_result:
        await notify_payment(reconcile_result)
        return {
            "status": "confirmed",
            "verification_status": "confirmed",
            "purgatory_id": purgatory_id,
            "transaction_id": tx_id,
            "bid_amount": float(amount),
            "title": reconcile_result["title"],
            "message": f"Payment verified ({tx_id})! Your bid of {float(amount):.2f} ETB is confirmed.",
        }

    return {
        "status": "pending_verification",
        "verification_status": "pending_verification",
        "purgatory_id": purgatory_id,
        "transaction_id": tx_id,
        "bid_amount": float(amount),
        "title": item["title"],
        "message": f"Received {tx_id}. Verifying payment — you will be notified as soon as our phone confirms it.",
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
            text("UPDATE bids_purgatory SET manual_eval_status = 'approved' WHERE purgatory_id = :p_id"),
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

    await notify_payment(promotion)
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
    if payload.action == "approve" and _auth == "mobile_api_key":
        raise HTTPException(status_code=403, detail="Approve from the admin dashboard.")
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
                        text("UPDATE bids_purgatory SET manual_eval_status = 'approved' WHERE purgatory_id = :pid"),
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

        promotion = await reconcile_sms_with_purgatory(db=db, sms_transaction_id=tx_id)

    await notify_payment(promotion)

    return {
        "status": "success",
        "simulated": True,
        "transaction_id": tx_id,
        "matched": promotion is not None,
        "promotion": promotion
    }
