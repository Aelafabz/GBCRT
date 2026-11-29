from decimal import Decimal
from uuid import UUID
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, condecimal
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
import redis.asyncio as redis

from app.database import get_db
from app.auth import get_current_user
from app.config import REDIS_URL, MERCHANT_ACCOUNTS, MERCHANT_ACCOUNT_HOLDER

router = APIRouter(prefix="/api", tags=["auction"])
redis_client = redis.from_url(REDIS_URL)

class BidRequest(BaseModel):
    item_id: UUID
    bid_amount: condecimal(gt=Decimal("0.00"), max_digits=10, decimal_places=2)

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
                i.item_id, i.title, i.status, i.deadline, i.ticket_price_etb,
                COUNT(t.ticket_id) FILTER (WHERE t.status = 'unused') AS unused_tickets
            FROM items i
            LEFT JOIN tickets t 
                ON t.item_id = i.item_id AND t.user_id = :user_id
            WHERE i.item_id = :item_id
            GROUP BY i.item_id
        """),
        {"item_id": item_id, "user_id": user_id}
    )
    item = result.mappings().first()
    if not item:
        raise HTTPException(status_code=404, detail="Auction item not found")

    return {
        **dict(item),
        "merchant_holder": MERCHANT_ACCOUNT_HOLDER,
        "merchant_accounts": MERCHANT_ACCOUNTS
    }

@router.post("/bids")
async def place_bid(
    payload: BidRequest,
    user: dict = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    user_id = int(user["id"])
    username = user.get("username", f"user_{user_id}")

    rate_key = f"rate_limit:bid:{user_id}"
    if await redis_client.exists(rate_key):
        raise HTTPException(status_code=429, detail="Rate limit exceeded. Please wait 2 seconds before bidding again.")
    await redis_client.set(rate_key, "1", ex=2)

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

        item_row = await db.execute(
            text("""
                SELECT status, deadline FROM items
                WHERE item_id = :item_id FOR SHARE
            """),
            {"item_id": payload.item_id}
        )
        item = item_row.mappings().first()
        if not item or item["status"] != "active" or item["deadline"] <= datetime.now(timezone.utc):
            raise HTTPException(status_code=400, detail="This auction has ended.")

        ticket_row = await db.execute(
            text("""
                SELECT ticket_id FROM tickets
                WHERE item_id = :item_id
                  AND user_id = :user_id
                  AND status = 'unused'
                ORDER BY paid_at ASC NULLS LAST, created_at ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            """),
            {"item_id": payload.item_id, "user_id": user_id}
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
                    "item_id": payload.item_id,
                    "user_id": user_id,
                    "bid_amount": payload.bid_amount,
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
