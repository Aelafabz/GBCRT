"""Payment verification by Telebirr transaction number. One payment = one ticket."""
import logging
import re
import uuid
from decimal import Decimal
from typing import Optional

from fastapi import HTTPException
from sqlalchemy import text

from app.activity_service import log_activity

logger = logging.getLogger("payments")

TICKET_PRICES = (Decimal("25"), Decimal("50"), Decimal("100"))

_LABELLED = re.compile(
    r"(?:transaction\s*(?:number|id|no\.?)|የግብይት\s*ቁጥር(?:ዎ)?|/receipt/)\s*(?:is\b|:|፡)?\s*([A-Z0-9]{8,20})\b",
    re.IGNORECASE,
)


def extract_transaction_id(message: Optional[str]) -> Optional[str]:
    """Return the single transaction number in an SMS (or a typed ID), else None."""
    cleaned = (message or "").strip()
    if re.fullmatch(r"[A-Za-z0-9]{8,20}", cleaned):
        found = {cleaned.upper()}
    else:
        found = {m.upper() for m in _LABELLED.findall(cleaned)}
    found = {f for f in found if any(c.isdigit() for c in f) and any(c.isalpha() for c in f)}
    return found.pop() if len(found) == 1 else None


def is_incoming_payment(raw_body: str, txn_type: Optional[str]) -> bool:
    body = (raw_body or "").lower()
    return txn_type == "RECEIVED" and ("received" in body or "ደርሶዎታል" in body)


def _is_pg(db) -> bool:
    return bool(db.bind and db.bind.dialect.name == "postgresql")


async def lock_transaction(db, tx_id: str) -> None:
    """Serialises the SMS path and the user-paste path for one transaction number."""
    if _is_pg(db):
        await db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:tx))"), {"tx": tx_id})


async def promote_purgatory_to_heaven(db, purgatory_row, sms_transaction_id, sms_amount,
                                      approval_mode="auto_approval", actor="system") -> dict:
    """Issues ONE ticket for a payment and spends it on the pending bid."""
    tx_id = sms_transaction_id.strip().upper()
    user_id = purgatory_row["user_id"]
    item_id = str(purgatory_row["item_id"])
    pid = str(purgatory_row["purgatory_id"])
    bid_amount = Decimal(str(purgatory_row["bid_amount"]))

    res = await db.execute(
        text("""
            INSERT INTO tickets (ticket_id, provider, transaction_id, item_id, user_id, amount_etb, status)
            VALUES (:tid, 'telebirr', :tx, :item, :uid, :amount, 'unused')
            ON CONFLICT (transaction_id) DO NOTHING
            RETURNING ticket_id
        """),
        {"tid": str(uuid.uuid4()), "tx": tx_id, "item": item_id, "uid": user_id, "amount": float(sms_amount)},
    )
    ticket_id = res.scalar()
    if not ticket_id:
        raise HTTPException(status_code=409, detail="This transaction number has already been used.")

    res = await db.execute(
        text("""
            INSERT INTO bids (bid_id, item_id, user_id, bid_amount, ticket_id)
            VALUES (:bid, :item, :uid, :amount, :tid)
            ON CONFLICT DO NOTHING
            RETURNING bid_id
        """),
        {"bid": str(uuid.uuid4()), "item": item_id, "uid": user_id,
         "amount": float(bid_amount), "tid": str(ticket_id)},
    )
    bid_id = res.scalar()
    if bid_id:
        await db.execute(
            text("UPDATE tickets SET status = 'used', used_at = CURRENT_TIMESTAMP WHERE ticket_id = :tid"),
            {"tid": str(ticket_id)},
        )
    await db.execute(text("UPDATE bids_purgatory SET status = 'matched' WHERE purgatory_id = :pid"), {"pid": pid})
    await db.execute(
        text("""UPDATE telebirr_sms_payments SET matched_status = 'matched_purgatory',
                matched_purgatory_id = :pid WHERE transaction_id = :tx"""),
        {"pid": pid, "tx": tx_id},
    )
    title = (await db.execute(text("SELECT title FROM items WHERE item_id = :i"), {"i": item_id})).scalar()
    await log_activity(
        db, event_type=approval_mode, actor=actor,
        summary=f"Payment {tx_id} verified for '{title}'",
        details={"purgatory_id": pid, "user_id": user_id, "transaction_id": tx_id,
                 "ticket_id": str(ticket_id), "bid_id": str(bid_id) if bid_id else None},
    )
    return {
        "status": "promoted_to_heaven", "purgatory_id": pid, "ticket_id": str(ticket_id),
        "bid_id": str(bid_id) if bid_id else None, "bid_amount": float(bid_amount),
        "user_id": user_id, "title": title, "transaction_id": tx_id,
    }


async def reconcile_sms_with_purgatory(db, sms_transaction_id, sms_amount=None,
                                       payer_phone=None, payer_name=None) -> Optional[dict]:
    """Matches by transaction number and exact amount only. Phone and name are never used.
    The SMS values always come from our own phone's record, not from the caller."""
    tx_id = sms_transaction_id.strip().upper()
    await lock_transaction(db, tx_id)

    sms = (await db.execute(
        text("""SELECT amount FROM telebirr_sms_payments
                WHERE transaction_id = :tx AND matched_status = 'unmatched'
                  AND transaction_type = 'RECEIVED'"""),
        {"tx": tx_id},
    )).mappings().first()
    if not sms:
        return None

    lock = "FOR UPDATE OF p" if _is_pg(db) else ""
    claim = (await db.execute(
        text(f"""
            SELECT p.purgatory_id, p.item_id, p.user_id, p.bid_amount
            FROM bids_purgatory p JOIN items i ON p.item_id = i.item_id
            WHERE p.status IN ('pending_match', 'complaint_submitted')
              AND UPPER(p.claimed_tx_id) = :tx AND p.claimed_amount = :amount
              AND i.status = 'active' AND i.deadline > CURRENT_TIMESTAMP
            ORDER BY p.created_at ASC LIMIT 1 {lock}
        """),
        {"tx": tx_id, "amount": float(sms["amount"])},
    )).mappings().first()
    if not claim:
        return None
    return await promote_purgatory_to_heaven(db, claim, tx_id, sms["amount"], actor="tx_reconciler")


async def notify_payment(result: Optional[dict]) -> None:
    """Call AFTER the database transaction has committed."""
    from app.bot import bot  # imported here to avoid a circular import

    if not result or not bot:
        return
    if result["bid_id"]:
        body = f"Your bid of {result['bid_amount']:.2f} ETB is confirmed."
    else:
        body = "You already hold this bid amount, so your ticket is saved as unused credit."
    try:
        await bot.send_message(
            chat_id=result["user_id"],
            text=f"Payment verified ({result['transaction_id']}) for {result['title']}.\n{body}",
        )
    except Exception as exc:
        logger.warning(f"Could not notify user {result['user_id']}: {exc}")
