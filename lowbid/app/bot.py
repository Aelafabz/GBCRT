from datetime import datetime, timedelta, timezone
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart, CommandObject, Command
from aiogram.types import Message, InlineKeyboardMarkup, InlineKeyboardButton, WebAppInfo
from sqlalchemy import text

from app.database import AsyncSessionLocal
from app.config import BOT_TOKEN, BOT_USERNAME, CHANNEL_ID, ADMIN_IDS, get_webapp_url

bot = Bot(token=BOT_TOKEN) if BOT_TOKEN else None
dp = Dispatcher()

@dp.message(Command("publish"))
async def publish_item(message: Message, command: CommandObject):
    if message.from_user.id not in ADMIN_IDS:
        return

    if not command.args or "|" not in command.args:
        await message.answer(
            "Usage: `/publish <Item Title> | <Duration Hours> | <Ticket Price ETB>`\n"
            "Example: `/publish PlayStation 5 Pro | 24 | 50`",
            parse_mode="Markdown"
        )
        return

    parts = [x.strip() for x in command.args.split("|")]
    title = parts[0]
    hours = float(parts[1]) if len(parts) > 1 else 24.0
    ticket_price_etb = float(parts[2]) if len(parts) > 2 else 50.0
    deadline = datetime.now(timezone.utc) + timedelta(hours=hours)

    async with AsyncSessionLocal() as db:
        async with db.begin():
            res = await db.execute(
                text("""
                    INSERT INTO items (title, deadline, ticket_price_etb, status)
                    VALUES (:title, :deadline, :ticket_price_etb, 'active')
                    RETURNING item_id
                """),
                {
                    "title": title,
                    "deadline": deadline,
                    "ticket_price_etb": ticket_price_etb
                }
            )
            item_id = str(res.scalar())

            deep_link = f"https://t.me/{BOT_USERNAME}?start=item_{item_id}"
            channel_kb = InlineKeyboardMarkup(inline_keyboard=[
                [InlineKeyboardButton(text="Place Lowest Unique Bid", url=deep_link)]
            ])

            post = await bot.send_message(
                chat_id=CHANNEL_ID,
                text=(
                    f"**NEW AUCTION**\n\n"
                    f"**Item:** {title}\n"
                    f"**Bid Ticket:** `{ticket_price_etb:.2f} ETB`\n"
                    f"**Closes:** `{deadline.strftime('%Y-%m-%d %H:%M UTC')}`\n\n"
                    f"Click below to verify your ticket and submit your lowest unique bid."
                ),
                reply_markup=channel_kb,
                parse_mode="Markdown"
            )

            await db.execute(
                text("UPDATE items SET channel_post_id = :post_id WHERE item_id = :item_id"),
                {"post_id": post.message_id, "item_id": item_id}
            )

    await message.answer(
        f"Published **{title}** (`{item_id}`) with ticket price `{ticket_price_etb:.2f} ETB`.",
        parse_mode="Markdown"
    )

@dp.message(CommandStart(deep_link=True))
async def handle_deep_link(message: Message, command: CommandObject):
    payload = command.args or ""
    if not payload.startswith("item_"):
        await message.answer("Invalid auction link.")
        return

    item_id = payload.replace("item_", "")

    async with AsyncSessionLocal() as db:
        res = await db.execute(
            text("SELECT title, status, deadline, ticket_price_etb FROM items WHERE item_id = :item_id"),
            {"item_id": item_id}
        )
        item = res.mappings().first()

    if not item or item["status"] != "active":
        await message.answer("This auction is closed or no longer available.")
        return

    target_webapp_url = f"{get_webapp_url()}?item_id={item_id}"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(
            text=f"Bid on {item['title']} ({item['ticket_price_etb']:.2f} ETB)",
            web_app=WebAppInfo(url=target_webapp_url)
        )]
    ])

    await message.answer(
        f"You are bidding on **{item['title']}**.\n"
        f"Ticket Fee: `{item['ticket_price_etb']:.2f} ETB`\n"
        f"Deadline: `{item['deadline'].strftime('%Y-%m-%d %H:%M UTC')}`\n\n"
        f"Select the button below to open the bidding terminal:",
        reply_markup=kb,
        parse_mode="Markdown"
    )
