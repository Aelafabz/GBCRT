import logging
from sqlalchemy import text
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from app.database import AsyncSessionLocal
from app.bot import bot
from app.config import CHANNEL_ID
from app.activity_service import log_activity, update_server_heartbeat

logger = logging.getLogger("auction_worker")
scheduler = AsyncIOScheduler()


async def process_expired_auctions():
    """
    Evaluates completed auctions:
    1. Determines Lowest Unique Bid winner from Heaven (bids table).
    2. Closes the auction.
    3. Casts remaining unconfirmed Purgatory bids into Hell with a 30-day complaint deadline.
    """
    async with AsyncSessionLocal() as db:
        async with db.begin():
            lock_clause = "FOR UPDATE SKIP LOCKED" if db.bind and db.bind.dialect.name == "postgresql" else ""
            expired_rows = await db.execute(
                text(f"""
                    SELECT item_id, title, channel_post_id
                    FROM items
                    WHERE status = 'active' AND deadline <= CURRENT_TIMESTAMP
                    {lock_clause}
                """)
            )
            expired_items = expired_rows.mappings().all()

            for item in expired_items:
                item_id = item["item_id"]

                # 1. Evaluate lowest unique bid from HEAVEN (bids)
                winner_res = await db.execute(
                    text("""
                        WITH unique_bids AS (
                            SELECT bid_amount
                            FROM bids
                            WHERE item_id = :item_id
                            GROUP BY bid_amount
                            HAVING COUNT(*) = 1
                            ORDER BY bid_amount ASC
                            LIMIT 1
                        )
                        SELECT b.user_id, u.username, b.bid_amount
                        FROM bids b
                        JOIN unique_bids ub ON b.bid_amount = ub.bid_amount
                        JOIN users u ON b.user_id = u.user_id
                        WHERE b.item_id = :item_id
                        LIMIT 1
                    """),
                    {"item_id": item_id}
                )
                winner = winner_res.mappings().first()

                if winner:
                    await db.execute(
                        text("""
                            UPDATE items
                            SET status = 'closed',
                                winner_user_id = :user_id,
                                winning_bid = :bid_amount
                            WHERE item_id = :item_id
                        """),
                        {
                            "user_id": winner["user_id"],
                            "bid_amount": float(winner["bid_amount"]),
                            "item_id": item_id
                        }
                    )

                    if bot:
                        try:
                            await bot.send_message(
                                chat_id=winner["user_id"],
                                text=(
                                    f"**Auction Won**\n\n"
                                    f"You won **{item['title']}** "
                                    f"with the lowest unique bid of **{winner['bid_amount']:.2f} ETB**."
                                ),
                                parse_mode="Markdown"
                            )
                        except Exception:
                            pass

                        if CHANNEL_ID:
                            try:
                                await bot.send_message(
                                    chat_id=CHANNEL_ID,
                                    reply_to_message_id=item["channel_post_id"],
                                    text=(
                                        f"**AUCTION CLOSED: {item['title']}**\n\n"
                                        f"Winner: @{winner['username']}\n"
                                        f"Lowest Unique Bid: `{winner['bid_amount']:.2f} ETB`"
                                    ),
                                    parse_mode="Markdown"
                                )
                            except Exception:
                                pass
                else:
                    await db.execute(
                        text("UPDATE items SET status = 'closed' WHERE item_id = :item_id"),
                        {"item_id": item_id}
                    )
                    if bot and CHANNEL_ID:
                        try:
                            await bot.send_message(
                                chat_id=CHANNEL_ID,
                                reply_to_message_id=item["channel_post_id"],
                                text=f"**AUCTION CLOSED: {item['title']}**\n\nNo unique bids were found.",
                                parse_mode="Markdown"
                            )
                        except Exception:
                            pass

                # 2. PURGATORY -> HELL TRANSITION:
                # Any transactions still in Purgatory for this item are sent to Hell!
                await db.execute(
                    text("DELETE FROM bids_purgatory WHERE item_id = :item_id "
                         "AND status = 'pending_match' AND claimed_tx_id IS NULL"),
                    {"item_id": item_id}
                )
                from datetime import datetime, timezone, timedelta
                deadline_30d = datetime.now(timezone.utc) + timedelta(days=30)
                hell_cast = await db.execute(
                    text("""
                        INSERT INTO bids_hell (
                            purgatory_id, item_id, user_id, telebirr_phone, telebirr_name,
                            claimed_tx_id, claimed_amount, bid_amount, reason,
                            moved_to_hell_at, complaint_deadline, complaint_submitted_at, complaint_notes, status
                        )
                        SELECT
                            purgatory_id, item_id, user_id, telebirr_phone, telebirr_name,
                            claimed_tx_id, claimed_amount, bid_amount, 'auction_closed_unconfirmed',
                            CURRENT_TIMESTAMP, :deadline,
                            complaint_at, complaint_notes,
                            CASE WHEN status = 'complaint_submitted' THEN 'complaint_submitted' ELSE 'unclaimed' END
                        FROM bids_purgatory
                        WHERE item_id = :item_id
                          AND status IN ('pending_match', 'complaint_submitted')
                    """),
                    {"item_id": item_id, "deadline": deadline_30d}
                )
                count_moved = hell_cast.rowcount if hasattr(hell_cast, "rowcount") else 0

                # Mark purgatory items as moved_to_hell
                await db.execute(
                    text("""
                        UPDATE bids_purgatory
                        SET status = 'moved_to_hell'
                        WHERE item_id = :item_id
                          AND status IN ('pending_match', 'complaint_submitted')
                    """),
                    {"item_id": item_id}
                )

                if count_moved and count_moved > 0:
                    logger.info(f"Auction {item_id} closed: {count_moved} unconfirmed bids moved to Hell with 30-day deadline.")

                await log_activity(
                    db,
                    event_type="auction_closed",
                    actor="worker",
                    summary=f"Auction closed: {item['title']}",
                    details={
                        "item_id": str(item_id),
                        "winner_user_id": winner["user_id"] if winner else None,
                        "winning_bid": float(winner["bid_amount"]) if winner else None,
                        "unconfirmed_moved_to_hell": count_moved or 0,
                    },
                )


async def purge_expired_hell_records():
    """
    Terminates records from Hell where the 30-day complaint window has elapsed
    and no customer complaint was submitted.
    """
    async with AsyncSessionLocal() as db:
        async with db.begin():
            purge_res = await db.execute(
                text("""
                    DELETE FROM bids_hell
                    WHERE CURRENT_TIMESTAMP > complaint_deadline
                      AND status = 'unclaimed'
                """)
            )
            purged_count = purge_res.rowcount if hasattr(purge_res, "rowcount") else 0
            if purged_count and purged_count > 0:
                logger.info(f"Terminated {purged_count} expired records from Hell after 30-day timeout.")


def start_worker():
    scheduler.add_job(process_expired_auctions, "interval", seconds=5, max_instances=1)
    scheduler.add_job(purge_expired_hell_records, "interval", minutes=30, max_instances=1)
    scheduler.add_job(update_server_heartbeat, "interval", seconds=30, max_instances=1)
    scheduler.start()
