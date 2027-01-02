import hmac
import logging
import os
import uuid
from decimal import Decimal
from typing import Optional
from uuid import UUID
from datetime import datetime, timedelta, timezone

from aiogram.types import InlineKeyboardMarkup, InlineKeyboardButton, FSInputFile
from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field, condecimal
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
import redis.asyncio as redis

from app.database import get_db
from app.auth import (
    ADMIN_SESSION_COOKIE_NAME,
    create_admin_session_token,
    get_current_user,
    require_admin,
    verify_admin_session_token,
)
from app.bot import bot
import app.config as config
from app.config import (
    BOT_USERNAME,
    CHANNEL_ID,
    MERCHANT_ACCOUNTS,
    MERCHANT_ACCOUNT_HOLDER,
    REDIS_URL,
    UPLOAD_DIR,
    get_public_base_url,
)
from app.activity_service import SERVER_START_TIME, CURRENT_SESSION_ID, log_activity
from app.payments import TICKET_PRICES
from app.validation import (
    check_rate_limit,
    check_rate_limit_quota,
    is_user_registered,
    sanitize_text,
    validate_complaint_notes,
    validate_ethiopian_phone,
    validate_full_name,
    validate_tx_id,
)

logger = logging.getLogger("auction_api")

router = APIRouter(prefix="/api", tags=["auction"])
redis_client = redis.from_url(REDIS_URL)

ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB


# -------------------------------------------------------------
# Request Schemas
# -------------------------------------------------------------

class BidRequest(BaseModel):
    item_id: UUID
    bid_amount: condecimal(gt=Decimal("0.00"), max_digits=10, decimal_places=2)


class UserProfileUpdateRequest(BaseModel):
    telebirr_name: str = Field(..., min_length=2, max_length=100)
    telebirr_phone: str = Field(..., min_length=9, max_length=20)


class UserComplaintCreateRequest(BaseModel):
    complaint_notes: str = Field(..., min_length=5, max_length=1000)
    claimed_tx_id: Optional[str] = Field(default=None, max_length=40)
    purgatory_id: Optional[UUID] = None
    reference_id: Optional[UUID] = None
    item_id: Optional[UUID] = None


class AdminLoginRequest(BaseModel):
    password: str = Field(..., min_length=1, max_length=256)


class AdminCreateItemRequest(BaseModel):
    title: str = Field(..., min_length=2, max_length=200)
    ticket_price_etb: condecimal(gt=Decimal("0.00"), max_digits=10, decimal_places=2)
    duration_hours: Optional[float] = Field(default=24.0, gt=0.05, le=720.0)
    deadline: Optional[datetime] = None
    description: Optional[str] = Field(default="", max_length=2000)
    image_url: Optional[str] = Field(default=None, max_length=1000)


# -------------------------------------------------------------
# Public / Bidder Endpoints
# -------------------------------------------------------------

@router.get("/items")
async def list_active_items(db: AsyncSession = Depends(get_db)):
    """Lists active auction items for bidders."""
    res = await db.execute(
        text("""
            SELECT item_id, title, description, image_url, status, deadline, ticket_price_etb, created_at
            FROM items
            WHERE status = 'active' AND deadline > CURRENT_TIMESTAMP
            ORDER BY deadline ASC
        """)
    )
    items = []
    for row in res.mappings().all():
        d = dict(row)
        d["item_id"] = str(d["item_id"])
        d["ticket_price_etb"] = float(d["ticket_price_etb"])
        d["deadline"] = d["deadline"].isoformat() if hasattr(d["deadline"], "isoformat") else str(d["deadline"])
        d["created_at"] = d["created_at"].isoformat() if hasattr(d["created_at"], "isoformat") else str(d["created_at"])
        items.append(d)
    return {"items": items}


@router.get("/items/{item_id}")
async def get_item_details(
    item_id: UUID,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    user_id = int(user["id"])
    result = await db.execute(
        text("""
            SELECT
                i.item_id, i.title, i.description, i.image_url, i.status, i.deadline, i.ticket_price_etb,
                COUNT(t.ticket_id) FILTER (WHERE t.status = 'unused') AS unused_tickets
            FROM items i
            LEFT JOIN tickets t
                ON t.item_id = i.item_id AND t.user_id = :user_id
            WHERE i.item_id = :item_id
            GROUP BY i.item_id
        """),
        {"item_id": str(item_id), "user_id": user_id}
    )
    item = result.mappings().first()
    if not item:
        raise HTTPException(status_code=404, detail="Auction item not found")

    data = dict(item)
    data["item_id"] = str(data["item_id"])
    data["ticket_price_etb"] = float(data["ticket_price_etb"])
    if hasattr(data["deadline"], "isoformat"):
        data["deadline"] = data["deadline"].isoformat()

    return {
        **data,
        "merchant_holder": MERCHANT_ACCOUNT_HOLDER,
        "merchant_accounts": MERCHANT_ACCOUNTS
    }


@router.get("/user/profile")
async def get_user_profile(
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Returns the authenticated bidder's registered profile."""
    user_id = int(user["id"])
    username = sanitize_text(user.get("username") or f"user_{user_id}", max_len=100)
    res = await db.execute(
        text("""
            SELECT user_id, username, telebirr_name, telebirr_phone, is_banned, created_at
            FROM users
            WHERE user_id = :user_id
        """),
        {"user_id": user_id}
    )
    row = res.mappings().first()
    if not row:
        return {
            "user_id": user_id,
            "username": username,
            "telebirr_name": "",
            "telebirr_phone": "",
            "is_registered": False,
        }
    row_dict = dict(row)
    return {
        "user_id": row_dict["user_id"],
        "username": row_dict["username"] or username,
        "telebirr_name": row_dict["telebirr_name"] or "",
        "telebirr_phone": row_dict["telebirr_phone"] or "",
        "is_registered": is_user_registered(row_dict),
    }


@router.put("/user/profile")
async def update_user_profile(
    payload: UserProfileUpdateRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Registers or updates the authenticated bidder's Name and Phone number."""
    user_id = int(user["id"])
    username = sanitize_text(user.get("username") or f"user_{user_id}", max_len=100)

    if not await check_rate_limit(redis_client, f"rate_limit:profile:{user_id}", ttl_seconds=2):
        raise HTTPException(status_code=429, detail="Please wait a moment before updating your profile again.")

    try:
        clean_name = validate_full_name(payload.telebirr_name)
        clean_phone = validate_ethiopian_phone(payload.telebirr_phone)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    async with db.begin():
        await db.execute(
            text("""
                INSERT INTO users (user_id, username, telebirr_name, telebirr_phone)
                VALUES (:user_id, :username, :name, :phone)
                ON CONFLICT (user_id) DO UPDATE SET
                    username = EXCLUDED.username,
                    telebirr_name = EXCLUDED.telebirr_name,
                    telebirr_phone = EXCLUDED.telebirr_phone
            """),
            {
                "user_id": user_id,
                "username": username,
                "name": clean_name,
                "phone": clean_phone,
            }
        )
        await log_activity(
            db,
            event_type="profile_updated",
            actor=f"user:{user_id}",
            summary=f"User {username} updated profile ({clean_phone})",
            details={"user_id": user_id, "telebirr_name": clean_name, "telebirr_phone": clean_phone},
        )

    return {
        "status": "success",
        "user_id": user_id,
        "username": username,
        "telebirr_name": clean_name,
        "telebirr_phone": clean_phone,
        "is_registered": True,
        "message": "Account profile saved successfully."
    }


@router.get("/user/bids")
async def get_user_bids(
    item_id: Optional[UUID] = None,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Returns all bids submitted by the authenticated user using standard user-facing terms
    (Confirmed, Pending Verification, Expired - Unconfirmed).
    """
    user_id = int(user["id"])
    item_filter = "AND b.item_id = :item_id" if item_id else ""
    purg_filter = "AND p.item_id = :item_id" if item_id else ""
    hell_filter = "AND h.item_id = :item_id" if item_id else ""
    params = {"user_id": user_id}
    if item_id:
        params["item_id"] = str(item_id)

    # 1. Confirmed bids
    confirmed_res = await db.execute(
        text(f"""
            SELECT b.bid_id, b.item_id, b.bid_amount, b.bid_time,
                   i.title AS item_title, i.status AS auction_status, i.ticket_price_etb,
                   t.transaction_id
            FROM bids b
            JOIN items i ON b.item_id = i.item_id
            LEFT JOIN tickets t ON b.ticket_id = t.ticket_id
            WHERE b.user_id = :user_id {item_filter}
            ORDER BY b.bid_time DESC
        """),
        params
    )

    # 2. Pending verification bids
    pending_res = await db.execute(
        text(f"""
            SELECT p.purgatory_id, p.item_id, p.bid_amount, p.claimed_amount,
                   p.claimed_tx_id, p.telebirr_phone, p.telebirr_name,
                   p.status, p.created_at, i.title AS item_title, i.status AS auction_status
            FROM bids_purgatory p
            JOIN items i ON p.item_id = i.item_id
            WHERE p.user_id = :user_id
              AND p.status IN ('pending_match', 'complaint_submitted')
              {purg_filter}
            ORDER BY p.created_at DESC
        """),
        params
    )

    # 3. Expired unconfirmed bids
    expired_res = await db.execute(
        text(f"""
            SELECT h.hell_id, h.purgatory_id, h.item_id, h.bid_amount, h.claimed_amount,
                   h.claimed_tx_id, h.status, h.moved_to_hell_at, h.complaint_deadline,
                   i.title AS item_title
            FROM bids_hell h
            JOIN items i ON h.item_id = i.item_id
            WHERE h.user_id = :user_id
              AND h.status != 'terminated'
              {hell_filter}
            ORDER BY h.moved_to_hell_at DESC
        """),
        params
    )

    bids_list = []

    for row in confirmed_res.mappings().all():
        bids_list.append({
            "id": str(row["bid_id"]),
            "reference_id": str(row["bid_id"]),
            "item_id": str(row["item_id"]),
            "item_title": row["item_title"],
            "auction_status": row["auction_status"],
            "bid_amount": float(row["bid_amount"]),
            "ticket_price_etb": float(row["ticket_price_etb"]),
            "transaction_id": row["transaction_id"],
            "status": "confirmed",
            "status_label": "Confirmed & Active",
            "can_complain": False,
            "created_at": row["bid_time"].isoformat() if hasattr(row["bid_time"], "isoformat") else str(row["bid_time"]),
        })

    for row in pending_res.mappings().all():
        is_disputed = row["status"] == "complaint_submitted"
        bids_list.append({
            "id": str(row["purgatory_id"]),
            "reference_id": str(row["purgatory_id"]),
            "item_id": str(row["item_id"]),
            "item_title": row["item_title"],
            "auction_status": row["auction_status"],
            "bid_amount": float(row["bid_amount"]),
            "ticket_price_etb": float(row["claimed_amount"]),
            "transaction_id": row["claimed_tx_id"],
            "telebirr_phone": row["telebirr_phone"],
            "telebirr_name": row["telebirr_name"],
            "status": "complaint_submitted" if is_disputed else "pending_verification",
            "status_label": "Complaint Under Review" if is_disputed else "Pending Payment Verification",
            "can_complain": not is_disputed,
            "created_at": row["created_at"].isoformat() if hasattr(row["created_at"], "isoformat") else str(row["created_at"]),
        })

    for row in expired_res.mappings().all():
        is_disputed = row["status"] == "complaint_submitted"
        bids_list.append({
            "id": str(row["hell_id"]),
            "reference_id": str(row["purgatory_id"]),
            "item_id": str(row["item_id"]),
            "item_title": row["item_title"],
            "auction_status": "closed",
            "bid_amount": float(row["bid_amount"]),
            "ticket_price_etb": float(row["claimed_amount"]),
            "transaction_id": row["claimed_tx_id"],
            "status": row["status"] if row["status"] in ("resolved_refunded", "resolved_approved") else (
                "complaint_submitted" if is_disputed else "expired_unconfirmed"
            ),
            "status_label": (
                "Complaint Under Review" if is_disputed
                else ("Resolved" if row["status"].startswith("resolved_") else "Unconfirmed (Auction Closed)")
            ),
            "can_complain": row["status"] == "unclaimed",
            "complaint_deadline": row["complaint_deadline"].isoformat() if hasattr(row["complaint_deadline"], "isoformat") else str(row["complaint_deadline"]),
            "created_at": row["moved_to_hell_at"].isoformat() if hasattr(row["moved_to_hell_at"], "isoformat") else str(row["moved_to_hell_at"]),
        })

    bids_list.sort(key=lambda x: x.get("created_at") or "", reverse=True)
    return {"bids": bids_list}


@router.get("/user/complaints")
async def get_user_complaints(
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """Returns complaints submitted by the authenticated user."""
    user_id = int(user["id"])
    res = await db.execute(
        text("""
            SELECT c.complaint_id, c.purgatory_id, c.item_id, c.telebirr_phone, c.telebirr_name,
                   c.claimed_tx_id, c.claimed_amount, c.bid_amount, c.notes, c.status,
                   c.resolution_notes, c.created_at, c.resolved_at,
                   i.title AS item_title
            FROM complaints c
            LEFT JOIN items i ON c.item_id = i.item_id
            WHERE c.user_id = :user_id
            ORDER BY c.created_at DESC
        """),
        {"user_id": user_id}
    )
    rows = []
    for r in res.mappings().all():
        d = dict(r)
        for k in ("complaint_id", "purgatory_id", "item_id"):
            if d.get(k) is not None:
                d[k] = str(d[k])
        for k in ("claimed_amount", "bid_amount"):
            if d.get(k) is not None:
                d[k] = float(d[k])
        for k in ("created_at", "resolved_at"):
            if d.get(k) is not None and hasattr(d[k], "isoformat"):
                d[k] = d[k].isoformat()
        rows.append(d)
    return {"complaints": rows}


@router.post("/user/complaints")
async def submit_user_complaint(
    payload: UserComplaintCreateRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    """
    Allows a registered user to submit a payment/bidding complaint.
    Requires the user account to be registered (Name + Phone number).
    """
    user_id = int(user["id"])

    if not await check_rate_limit(redis_client, f"rate_limit:complaint:{user_id}", ttl_seconds=3):
        raise HTTPException(status_code=429, detail="Please wait a few seconds before submitting another complaint.")

    try:
        clean_notes = validate_complaint_notes(payload.complaint_notes)
        clean_tx = validate_tx_id(payload.claimed_tx_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))

    async with db.begin():
        user_res = await db.execute(
            text("SELECT user_id, username, telebirr_name, telebirr_phone, is_banned FROM users WHERE user_id = :uid"),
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

        linked_purgatory = None
        linked_hell = None
        item_id = str(payload.item_id) if payload.item_id else None
        claimed_amount = None
        bid_amount = None

        target_ref_id = payload.reference_id or payload.purgatory_id
        if target_ref_id:
            p_res = await db.execute(
                text("SELECT * FROM bids_purgatory WHERE purgatory_id = :pid AND user_id = :uid"),
                {"pid": str(target_ref_id), "uid": user_id}
            )
            linked_purgatory = p_res.mappings().first()
            if linked_purgatory and linked_purgatory["status"] != "moved_to_hell":
                if linked_purgatory["status"] == "matched":
                    raise HTTPException(status_code=400, detail="This bid is already confirmed.")
                if linked_purgatory["status"] != "pending_match":
                    raise HTTPException(status_code=400, detail="A complaint has already been submitted for this bid.")
                item_id = str(linked_purgatory["item_id"])
                claimed_amount = float(linked_purgatory["claimed_amount"])
                bid_amount = float(linked_purgatory["bid_amount"])
                await db.execute(
                    text("""
                        UPDATE bids_purgatory
                        SET status = 'complaint_submitted',
                            complaint_at = CURRENT_TIMESTAMP,
                            complaint_notes = :notes,
                            manual_eval_status = 'pending_review'
                        WHERE purgatory_id = :pid
                    """),
                    {"pid": str(target_ref_id), "notes": clean_notes}
                )
            else:
                linked_purgatory = None
                h_res = await db.execute(
                    text("SELECT * FROM bids_hell WHERE purgatory_id = :pid AND user_id = :uid"),
                    {"pid": str(target_ref_id), "uid": user_id}
                )
                linked_hell = h_res.mappings().first()
                if not linked_hell:
                    raise HTTPException(status_code=404, detail="Referenced bid record was not found.")
                if linked_hell["status"] != "unclaimed":
                    raise HTTPException(status_code=400, detail="A complaint has already been submitted or resolved for this bid.")
                deadline = linked_hell["complaint_deadline"]
                if isinstance(deadline, str):
                    deadline = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
                if deadline and deadline.tzinfo is None:
                    deadline = deadline.replace(tzinfo=timezone.utc)
                if deadline and datetime.now(timezone.utc) > deadline:
                    raise HTTPException(status_code=400, detail="The 30-day complaint window for this auction has expired.")
                item_id = str(linked_hell["item_id"])
                claimed_amount = float(linked_hell["claimed_amount"])
                bid_amount = float(linked_hell["bid_amount"])
                await db.execute(
                    text("""
                        UPDATE bids_hell
                        SET status = 'complaint_submitted',
                            complaint_submitted_at = CURRENT_TIMESTAMP,
                            complaint_notes = :notes
                        WHERE purgatory_id = :pid
                    """),
                    {"pid": str(target_ref_id), "notes": clean_notes}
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
                "pid": str(target_ref_id) if linked_purgatory else None,
                "hid": str(linked_hell["hell_id"]) if linked_hell else None,
                "item_id": item_id,
                "phone": user_row["telebirr_phone"],
                "name": user_row["telebirr_name"],
                "tx_id": clean_tx or (linked_purgatory["claimed_tx_id"] if linked_purgatory else (linked_hell["claimed_tx_id"] if linked_hell else None)),
                "claimed_amount": claimed_amount,
                "bid_amount": bid_amount,
                "notes": clean_notes,
            }
        )

        await log_activity(
            db,
            event_type="complaint_submitted",
            actor=f"user:{user_id}",
            summary=f"Complaint submitted by {user_row['telebirr_name']} ({user_row['telebirr_phone']})",
            details={
                "complaint_id": complaint_id,
                "purgatory_id": str(target_ref_id) if target_ref_id else None,
                "claimed_tx_id": clean_tx,
            },
        )

    return {
        "status": "success",
        "complaint_id": complaint_id,
        "message": "Your complaint has been submitted and forwarded to support for review."
    }


@router.post("/bids")
async def place_bid(
    payload: BidRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    user_id = int(user["id"])
    username = user.get("username", f"user_{user_id}")

    if not await check_rate_limit(redis_client, f"rate_limit:bid:{user_id}", ttl_seconds=2):
        raise HTTPException(status_code=429, detail="Rate limit exceeded. Please wait 2 seconds before bidding again.")

    async with db.begin():
        user_row = await db.execute(
            text("""
                INSERT INTO users (user_id, username)
                VALUES (:user_id, :username)
                ON CONFLICT (user_id) DO UPDATE SET username = EXCLUDED.username
                RETURNING is_banned
            """),
            {"user_id": user_id, "username": username}
        )
        if user_row.scalar():
            raise HTTPException(status_code=403, detail="User is banned from auctions.")

        is_pg = bool(db.bind and db.bind.dialect.name == "postgresql")
        share_clause = "FOR SHARE" if is_pg else ""
        lock_clause = "FOR UPDATE SKIP LOCKED" if is_pg else ""

        item_row = await db.execute(
            text(f"""
                SELECT status, deadline FROM items
                WHERE item_id = :item_id {share_clause}
            """),
            {"item_id": str(payload.item_id)}
        )
        item = item_row.mappings().first()
        item_deadline = item["deadline"] if item else None
        if isinstance(item_deadline, str):
            item_deadline = datetime.fromisoformat(item_deadline.replace("Z", "+00:00"))
        if item_deadline and item_deadline.tzinfo is None:
            item_deadline = item_deadline.replace(tzinfo=timezone.utc)
        if not item or item["status"] != "active" or item_deadline <= datetime.now(timezone.utc):
            raise HTTPException(status_code=400, detail="This auction has ended.")

        ticket_row = await db.execute(
            text(f"""
                SELECT ticket_id FROM tickets
                WHERE item_id = :item_id
                  AND user_id = :user_id
                  AND status = 'unused'
                ORDER BY paid_at ASC, created_at ASC
                {lock_clause}
                LIMIT 1
            """),
            {"item_id": str(payload.item_id), "user_id": user_id}
        )
        ticket_id = ticket_row.scalar()

        if not ticket_id:
            raise HTTPException(
                status_code=402,
                detail="Payment required. Please purchase a ticket before placing a bid."
            )

        await db.execute(
            text("""
                UPDATE tickets
                SET status = 'used', used_at = CURRENT_TIMESTAMP
                WHERE ticket_id = :ticket_id
            """),
            {"ticket_id": ticket_id}
        )

        try:
            await db.execute(
                text("""
                    INSERT INTO bids (item_id, user_id, bid_amount, ticket_id)
                    VALUES (:item_id, :user_id, :bid_amount, :ticket_id)
                """),
                {
                    "item_id": str(payload.item_id),
                    "user_id": user_id,
                    "bid_amount": float(payload.bid_amount),
                    "ticket_id": ticket_id
                }
            )
        except Exception as e:
            if "idx_unique_user_item_bid" in str(e):
                raise HTTPException(
                    status_code=409,
                    detail="You already bid this exact amount. Your ticket was not consumed."
                )
            raise HTTPException(status_code=500, detail="Failed to register bid.")

    return {
        "status": "success",
        "message": f"Bid of {payload.bid_amount:.2f} ETB registered."
    }


# -------------------------------------------------------------
# Admin Authentication & Dashboard Endpoints
# -------------------------------------------------------------

@router.get("/admin/auth/status")
async def admin_auth_status(request: Request):
    """Returns whether the caller holds a valid admin session."""
    cookie_token = request.cookies.get(ADMIN_SESSION_COOKIE_NAME)
    return {"authenticated": verify_admin_session_token(cookie_token)}


@router.post("/admin/auth/login")
async def admin_login(payload: AdminLoginRequest, request: Request, response: Response):
    """Verifies the admin dashboard password and sets an HttpOnly session cookie."""
    client_ip = request.client.host if request.client else "unknown"
    if not await check_rate_limit_quota(
        redis_client,
        f"rate_limit:admin_login:{client_ip}",
        max_attempts=5,
        window_seconds=60,
    ):
        raise HTTPException(status_code=429, detail="Too many login attempts. Please wait a minute.")

    if not config.ADMIN_DASHBOARD_PASSWORD or not hmac.compare_digest(
        payload.password, config.ADMIN_DASHBOARD_PASSWORD
    ):
        raise HTTPException(status_code=401, detail="Invalid admin password.")

    token = create_admin_session_token()
    is_https = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").lower() == "https"
    )
    response.set_cookie(
        key=ADMIN_SESSION_COOKIE_NAME,
        value=token,
        httponly=True,
        samesite="strict",
        secure=is_https,
        max_age=43200,
    )
    return {"status": "success", "authenticated": True}


@router.post("/admin/auth/logout")
async def admin_logout(response: Response):
    response.delete_cookie(key=ADMIN_SESSION_COOKIE_NAME)
    return {"status": "success", "authenticated": False}


@router.post("/admin/upload-image")
async def upload_item_image(
    file: UploadFile = File(...),
    _admin: str = Depends(require_admin),
):
    """Uploads an auction item image to /uploads for dashboard posting."""
    orig_name = file.filename or "item.png"
    ext = os.path.splitext(orig_name)[1].lower()
    if ext not in ALLOWED_IMAGE_EXTENSIONS:
        raise HTTPException(status_code=400, detail="Unsupported image type. Use PNG, JPG, WEBP, or GIF.")

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Uploaded image file is empty.")
    if len(content) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=400, detail="Image exceeds 5 MB maximum size.")

    filename = f"{uuid.uuid4().hex}{ext}"
    os.makedirs(UPLOAD_DIR, exist_ok=True)
    dest_path = os.path.join(UPLOAD_DIR, filename)
    with open(dest_path, "wb") as out:
        out.write(content)

    return {
        "status": "success",
        "image_url": f"/uploads/{filename}",
        "filename": filename,
    }


@router.post("/admin/items")
async def admin_create_and_publish_item(
    payload: AdminCreateItemRequest,
    _admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    """
    Creates an auction item from the Admin Dashboard and directly forwards it to the Telegram channel.
    """
    clean_title = sanitize_text(payload.title, max_len=200)
    if len(clean_title) < 2:
        raise HTTPException(status_code=400, detail="Item name must be at least 2 characters.")
    clean_desc = sanitize_text(payload.description or "", max_len=2000, allow_newlines=True)
    clean_image = (payload.image_url or "").strip() or None
    if clean_image and not (
        clean_image.startswith("/uploads/")
        or clean_image.startswith("https://")
        or clean_image.startswith("http://")
    ):
        raise HTTPException(status_code=400, detail="Image URL must be an uploaded path (/uploads/...) or http(s) URL.")

    if payload.deadline:
        deadline = payload.deadline
        if deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)
        if deadline <= datetime.now(timezone.utc):
            raise HTTPException(status_code=400, detail="Deadline must be in the future.")
    else:
        deadline = datetime.now(timezone.utc) + timedelta(hours=float(payload.duration_hours or 24.0))

    if payload.ticket_price_etb not in TICKET_PRICES:
        raise HTTPException(status_code=400, detail="Ticket price must be 25, 50 or 100 ETB.")
    item_id = str(uuid.uuid4())
    ticket_price = float(payload.ticket_price_etb)

    async with db.begin():
        await db.execute(
            text("""
                INSERT INTO items (item_id, title, description, image_url, deadline, ticket_price_etb, status)
                VALUES (:item_id, :title, :description, :image_url, :deadline, :ticket_price_etb, 'active')
            """),
            {
                "item_id": item_id,
                "title": clean_title,
                "description": clean_desc or None,
                "image_url": clean_image,
                "deadline": deadline,
                "ticket_price_etb": ticket_price,
            }
        )

        channel_posted = False
        channel_post_id = None
        channel_error = None

        if bot and CHANNEL_ID:
            try:
                bot_uname = BOT_USERNAME
                if not bot_uname:
                    me = await bot.get_me()
                    bot_uname = me.username or ""

                deep_link = f"https://t.me/{bot_uname}?start=item_{item_id}"
                channel_kb = InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="Place Lowest Unique Bid", url=deep_link)]
                ])

                caption_parts = [
                    "**NEW AUCTION**",
                    "",
                    f"**Item:** {clean_title}",
                ]
                if clean_desc:
                    caption_parts.append(f"**Details:** {clean_desc}")
                caption_parts.extend([
                    f"**Ticket Fee:** `{ticket_price:.2f} ETB`",
                    f"**Closes:** `{deadline.strftime('%Y-%m-%d %H:%M UTC')}`",
                    "",
                    "Tap below to place your lowest unique bid.",
                ])
                caption = "\n".join(caption_parts)

                if clean_image:
                    if clean_image.startswith("/uploads/"):
                        local_file = os.path.join(UPLOAD_DIR, os.path.basename(clean_image))
                        if os.path.isfile(local_file):
                            post = await bot.send_photo(
                                chat_id=CHANNEL_ID,
                                photo=FSInputFile(local_file),
                                caption=caption,
                                reply_markup=channel_kb,
                                parse_mode="Markdown",
                            )
                        else:
                            post = await bot.send_message(
                                chat_id=CHANNEL_ID,
                                text=caption,
                                reply_markup=channel_kb,
                                parse_mode="Markdown",
                            )
                    else:
                        post = await bot.send_photo(
                            chat_id=CHANNEL_ID,
                            photo=clean_image,
                            caption=caption,
                            reply_markup=channel_kb,
                            parse_mode="Markdown",
                        )
                else:
                    post = await bot.send_message(
                        chat_id=CHANNEL_ID,
                        text=caption,
                        reply_markup=channel_kb,
                        parse_mode="Markdown",
                    )

                channel_post_id = post.message_id
                channel_posted = True
                await db.execute(
                    text("UPDATE items SET channel_post_id = :post_id WHERE item_id = :item_id"),
                    {"post_id": channel_post_id, "item_id": item_id}
                )
            except Exception as exc:
                channel_error = str(exc)
                logger.warning(f"Channel post failed for item {item_id}: {exc}")
        else:
            channel_error = "Telegram channel posting is not configured."

        await log_activity(
            db,
            event_type="auction_published",
            actor="admin_dashboard",
            summary=f"Published auction '{clean_title}' (Ticket: {ticket_price:.2f} ETB)",
            details={
                "item_id": item_id,
                "title": clean_title,
                "ticket_price_etb": ticket_price,
                "deadline": deadline.isoformat(),
                "channel_posted": channel_posted,
                "channel_post_id": channel_post_id,
                "channel_error": channel_error,
            },
        )

    return {
        "status": "success",
        "item_id": item_id,
        "title": clean_title,
        "ticket_price_etb": ticket_price,
        "deadline": deadline.isoformat(),
        "image_url": clean_image,
        "channel_posted": channel_posted,
        "channel_post_id": channel_post_id,
        "channel_error": channel_error,
        "public_base_url": get_public_base_url(),
    }


@router.get("/admin/auctions")
async def admin_list_auctions(
    _admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """
    Returns comprehensive auction & bid statistics for the View Bids page:
    total bidders, confirmed bids, pending bids, total revenue, remaining deadline, winner.
    """
    items_res = await db.execute(
        text("""
            SELECT i.item_id, i.title, i.description, i.image_url, i.status, i.deadline,
                   i.ticket_price_etb, i.winner_user_id, i.winning_bid, i.created_at,
                   i.channel_post_id, u.username AS winner_username, u.telebirr_name AS winner_name
            FROM items i
            LEFT JOIN users u ON i.winner_user_id = u.user_id
            ORDER BY i.created_at DESC
        """)
    )
    items = items_res.mappings().all()

    now = datetime.now(timezone.utc)
    result = []
    for item in items:
        item_id = str(item["item_id"])

        confirmed_q = await db.execute(
            text("SELECT COUNT(*), COUNT(DISTINCT user_id) FROM bids WHERE item_id = :item_id"),
            {"item_id": item_id}
        )
        conf_row = confirmed_q.first()
        confirmed_bids = int(conf_row[0] or 0)

        purg_q = await db.execute(
            text("""
                SELECT COUNT(*) FROM bids_purgatory
                WHERE item_id = :item_id AND status IN ('pending_match', 'complaint_submitted')
            """),
            {"item_id": item_id}
        )
        pending_bids = int(purg_q.scalar() or 0)

        hell_q = await db.execute(
            text("SELECT COUNT(*) FROM bids_hell WHERE item_id = :item_id AND status != 'terminated'"),
            {"item_id": item_id}
        )
        expired_unconfirmed = int(hell_q.scalar() or 0)

        bidders_q = await db.execute(
            text("""
                SELECT COUNT(DISTINCT user_id) FROM (
                    SELECT user_id FROM bids WHERE item_id = :item_id
                    UNION
                    SELECT user_id FROM bids_purgatory
                    WHERE item_id = :item_id AND status IN ('pending_match', 'complaint_submitted')
                ) all_bidders
            """),
            {"item_id": item_id}
        )
        total_bidders = int(bidders_q.scalar() or 0)

        rev_q = await db.execute(
            text("SELECT COALESCE(SUM(amount_etb), 0) FROM tickets WHERE item_id = :item_id"),
            {"item_id": item_id}
        )
        total_revenue = float(rev_q.scalar() or 0)

        deadline = item["deadline"]
        if isinstance(deadline, str):
            deadline = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
        if deadline and deadline.tzinfo is None:
            deadline = deadline.replace(tzinfo=timezone.utc)

        remaining_seconds = max(0, int((deadline - now).total_seconds())) if deadline and item["status"] == "active" else 0

        result.append({
            "item_id": item_id,
            "title": item["title"],
            "description": item["description"],
            "image_url": item["image_url"],
            "status": item["status"],
            "ticket_price_etb": float(item["ticket_price_etb"]),
            "deadline": deadline.isoformat() if deadline else None,
            "remaining_seconds": remaining_seconds,
            "confirmed_bids_count": confirmed_bids,
            "pending_bids_count": pending_bids,
            "expired_unconfirmed_count": expired_unconfirmed,
            "total_bids_count": confirmed_bids + pending_bids,
            "total_bidders": total_bidders,
            "total_revenue_etb": total_revenue,
            "winner_user_id": item["winner_user_id"],
            "winner_username": item["winner_username"],
            "winner_name": item["winner_name"],
            "winning_bid": float(item["winning_bid"]) if item["winning_bid"] is not None else None,
            "channel_post_id": item["channel_post_id"],
            "created_at": item["created_at"].isoformat() if hasattr(item["created_at"], "isoformat") else str(item["created_at"]),
        })

    return {"auctions": result}


@router.get("/admin/auctions/{item_id}/bids")
async def admin_get_auction_bids(
    item_id: UUID,
    _admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db),
):
    """Returns detailed confirmed & pending bids for a single auction item."""
    iid = str(item_id)
    conf_res = await db.execute(
        text("""
            SELECT b.bid_id, b.user_id, b.bid_amount, b.bid_time,
                   u.username, u.telebirr_name, u.telebirr_phone,
                   t.transaction_id, t.amount_etb
            FROM bids b
            JOIN users u ON b.user_id = u.user_id
            LEFT JOIN tickets t ON b.ticket_id = t.ticket_id
            WHERE b.item_id = :item_id
            ORDER BY b.bid_amount ASC, b.bid_time ASC
        """),
        {"item_id": iid}
    )
    purg_res = await db.execute(
        text("""
            SELECT p.purgatory_id, p.user_id, p.bid_amount, p.claimed_amount,
                   p.claimed_tx_id, p.telebirr_phone, p.telebirr_name, p.status, p.created_at,
                   u.username
            FROM bids_purgatory p
            LEFT JOIN users u ON p.user_id = u.user_id
            WHERE p.item_id = :item_id AND p.status IN ('pending_match', 'complaint_submitted')
            ORDER BY p.created_at ASC
        """),
        {"item_id": iid}
    )

    heaven_bids = []
    for r in conf_res.mappings().all():
        d = dict(r)
        d["bid_id"] = str(d["bid_id"])
        d["bid_amount"] = float(d["bid_amount"])
        if d.get("amount_etb") is not None:
            d["amount_etb"] = float(d["amount_etb"])
        d["bid_time"] = d["bid_time"].isoformat() if hasattr(d["bid_time"], "isoformat") else str(d["bid_time"])
        heaven_bids.append(d)

    purgatory_bids = []
    for r in purg_res.mappings().all():
        d = dict(r)
        d["purgatory_id"] = str(d["purgatory_id"])
        d["bid_amount"] = float(d["bid_amount"])
        d["claimed_amount"] = float(d["claimed_amount"])
        d["created_at"] = d["created_at"].isoformat() if hasattr(d["created_at"], "isoformat") else str(d["created_at"])
        purgatory_bids.append(d)

    return {"item_id": iid, "heaven_bids": heaven_bids, "purgatory_bids": purgatory_bids}


@router.get("/admin/activity")
async def admin_get_activity_and_uptime(
    event_type: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    _admin: str = Depends(require_admin),
    db: AsyncSession = Depends(get_db)
):
    """Returns server uptime/downtime metrics and recent system/approval activities."""
    now = datetime.now(timezone.utc)
    uptime_seconds = max(0, int((now - SERVER_START_TIME).total_seconds()))

    if event_type and event_type != "all":
        act_res = await db.execute(
            text("""
                SELECT log_id, event_type, actor, summary, details, created_at
                FROM activity_logs
                WHERE event_type = :event_type
                ORDER BY created_at DESC
                LIMIT :limit
            """),
            {"event_type": event_type, "limit": limit}
        )
    else:
        act_res = await db.execute(
            text("""
                SELECT log_id, event_type, actor, summary, details, created_at
                FROM activity_logs
                ORDER BY created_at DESC
                LIMIT :limit
            """),
            {"limit": limit}
        )

    activities = []
    for r in act_res.mappings().all():
        d = dict(r)
        d["log_id"] = str(d["log_id"])
        d["created_at"] = d["created_at"].isoformat() if hasattr(d["created_at"], "isoformat") else str(d["created_at"])
        activities.append(d)

    sess_res = await db.execute(
        text("""
            SELECT session_id, started_at, last_heartbeat_at, stopped_at, downtime_seconds, status
            FROM server_sessions
            ORDER BY started_at DESC
            LIMIT 20
        """)
    )
    sessions = []
    total_downtime = 0
    downtime_events = 0
    for r in sess_res.mappings().all():
        d = dict(r)
        dt_sec = int(d.get("downtime_seconds") or 0)
        total_downtime += dt_sec
        if dt_sec > 5:
            downtime_events += 1
        for k in ("started_at", "last_heartbeat_at", "stopped_at"):
            if d.get(k) is not None and hasattr(d[k], "isoformat"):
                d[k] = d[k].isoformat()
        sessions.append(d)

    counts_res = await db.execute(
        text("""
            SELECT
                COUNT(*) FILTER (WHERE event_type = 'auto_approval') AS auto_approvals,
                COUNT(*) FILTER (WHERE event_type = 'manual_approval') AS manual_approvals,
                COUNT(*) FILTER (WHERE event_type = 'complaint_submitted') AS complaints_submitted,
                COUNT(*) FILTER (WHERE event_type = 'auction_published') AS auctions_published
            FROM activity_logs
        """)
        if db.bind and db.bind.dialect.name == "postgresql"
        else text("""
            SELECT
                SUM(CASE WHEN event_type = 'auto_approval' THEN 1 ELSE 0 END) AS auto_approvals,
                SUM(CASE WHEN event_type = 'manual_approval' THEN 1 ELSE 0 END) AS manual_approvals,
                SUM(CASE WHEN event_type = 'complaint_submitted' THEN 1 ELSE 0 END) AS complaints_submitted,
                SUM(CASE WHEN event_type = 'auction_published' THEN 1 ELSE 0 END) AS auctions_published
            FROM activity_logs
        """)
    )
    c_row = counts_res.mappings().first() or {}

    return {
        "uptime": {
            "current_session_id": CURRENT_SESSION_ID,
            "started_at": SERVER_START_TIME.isoformat(),
            "uptime_seconds": uptime_seconds,
            "total_downtime_seconds": total_downtime,
            "downtime_events_count": downtime_events,
            "sessions": sessions,
        },
        "summary_counts": {
            "auto_approvals": int(c_row.get("auto_approvals") or 0),
            "manual_approvals": int(c_row.get("manual_approvals") or 0),
            "complaints_submitted": int(c_row.get("complaints_submitted") or 0),
            "auctions_published": int(c_row.get("auctions_published") or 0),
        },
        "activities": activities,
    }
