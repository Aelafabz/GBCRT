import logging
from datetime import datetime
from urllib.parse import urlencode
from uuid import UUID

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, CommandObject, Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    WebAppInfo,
)
from sqlalchemy import text

from app.config import BOT_TOKEN, WEBAPP_URL
from app.database import AsyncSessionLocal
from app.validation import is_user_registered, check_rate_limit_quota

logger = logging.getLogger("userbot")

bot = Bot(token=BOT_TOKEN) if BOT_TOKEN else None
dp = Dispatcher(storage=MemoryStorage())

from app.payments import (  # noqa: E402
    extract_transaction_id, lock_transaction, notify_payment, reconcile_sms_with_purgatory,
)

BTN_AUCTIONS = "Active Auctions"
BTN_MY_BIDS = "My Bids"
BTN_PROFILE = "Register / Edit Profile"
BTN_COMPLAINT = "Submit Complaint"


def _webapp_url(item_id: str | None = None, view: str | None = None) -> str:
    base = WEBAPP_URL.split("?", 1)[0]
    params: dict[str, str] = {}
    if item_id:
        params["item_id"] = item_id
    if view:
        params["view"] = view
    return f"{base}?{urlencode(params)}" if params else base


def main_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text=BTN_AUCTIONS, web_app=WebAppInfo(url=_webapp_url())),
                KeyboardButton(text=BTN_MY_BIDS, web_app=WebAppInfo(url=_webapp_url(view="mybids"))),
            ],
            [
                KeyboardButton(text=BTN_PROFILE, web_app=WebAppInfo(url=_webapp_url(view="profile"))),
                KeyboardButton(text=BTN_COMPLAINT, web_app=WebAppInfo(url=_webapp_url(view="complaint"))),
            ],
        ],
        resize_keyboard=True,
    )


async def _fetch_user(user_id: int) -> dict | None:
    async with AsyncSessionLocal() as db:
        res = await db.execute(
            text("SELECT user_id, username, telebirr_name, telebirr_phone, is_banned FROM users WHERE user_id = :uid"),
            {"uid": user_id},
        )
        row = res.mappings().first()
        return dict(row) if row else None


async def _open_item(db, item_id: str):
    res = await db.execute(
        text("""SELECT title, ticket_price_etb, deadline FROM items
                WHERE item_id = :i AND status = 'active' AND deadline > CURRENT_TIMESTAMP"""),
        {"i": item_id},
    )
    return res.mappings().first()


@dp.message(Command("cancel"))
async def cancel_flow(message: Message, state: FSMContext):
    await state.clear()
    await message.answer("Action cancelled. Use the menu below anytime.", reply_markup=main_menu_keyboard())


@dp.message(CommandStart(deep_link=True))
async def handle_deep_link(message: Message, command: CommandObject, state: FSMContext):
    await state.clear()
    try:
        payload = command.args or ""
        if not payload.startswith("item_"):
            raise ValueError
        item_id = str(UUID(payload[5:]))
    except ValueError:
        await message.answer("Invalid auction link.", reply_markup=main_menu_keyboard())
        return

    async with AsyncSessionLocal() as db:
        item = await _open_item(db, item_id)
    if not item:
        await message.answer("This auction is closed or unavailable.", reply_markup=main_menu_keyboard())
        return

    deadline = item["deadline"]
    if isinstance(deadline, str):
        deadline = datetime.fromisoformat(deadline.replace("Z", "+00:00"))

    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Open Auction & Place Bid", web_app=WebAppInfo(url=_webapp_url(item_id=item_id)))]
    ])
    await message.answer(
        f"**{item['title']}**\n"
        f"Ticket fee: `{float(item['ticket_price_etb']):.2f} ETB`\n"
        f"Closes: `{deadline.strftime('%Y-%m-%d %H:%M UTC')}`\n\n"
        "Tap below to enter your bid amount, pay via Telebirr, and submit your transaction number in the WebApp.",
        reply_markup=kb,
        parse_mode="Markdown",
    )


@dp.message(CommandStart())
async def handle_start(message: Message, state: FSMContext):
    await state.clear()
    user_row = await _fetch_user(message.from_user.id)
    registered = is_user_registered(user_row)

    if registered:
        profile_summary = (
            f"Registered Name: `{user_row['telebirr_name']}`\n"
            f"Phone Number: `{user_row['telebirr_phone']}`"
        )
    else:
        profile_summary = "Account Status: Not registered yet. Open the WebApp to register your Name and Phone number."

    inline_kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Open Gibi Chereta WebApp", web_app=WebAppInfo(url=_webapp_url()))]
    ])

    await message.answer(
        "Welcome to **Gibi Chereta**!\n\n"
        f"{profile_summary}\n\n"
        "Use the **WebApp** buttons below to browse active auctions, place bids with your Telebirr transaction number, track your bids, update your profile, or submit complaints.",
        reply_markup=inline_kb,
        parse_mode="Markdown",
    )
    await message.answer("Quick WebApp Menu:", reply_markup=main_menu_keyboard())


@dp.message(Command("profile", "register"))
async def open_profile_webapp(message: Message, state: FSMContext):
    await state.clear()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Open Profile in WebApp", web_app=WebAppInfo(url=_webapp_url(view="profile")))]
    ])
    await message.answer("Manage your registered Telebirr Name & Phone in the WebApp:", reply_markup=kb)


@dp.message(Command("auctions", "bid"))
async def open_auctions_webapp(message: Message, state: FSMContext):
    await state.clear()
    async with AsyncSessionLocal() as db:
        res = await db.execute(
            text("""
                SELECT item_id, title, ticket_price_etb
                FROM items
                WHERE status = 'active' AND deadline > CURRENT_TIMESTAMP
                ORDER BY deadline ASC
                LIMIT 10
            """)
        )
        items = res.mappings().all()

    if not items:
        await message.answer("There are no active auctions right now. Check back soon!", reply_markup=main_menu_keyboard())
        return

    buttons = [
        [
            InlineKeyboardButton(
                text=f"Bid: {item['title']} ({float(item['ticket_price_etb']):.2f} ETB)",
                web_app=WebAppInfo(url=_webapp_url(item_id=str(item["item_id"]))),
            )
        ]
        for item in items
    ]
    await message.answer(
        "Select an auction below to open it in the WebApp:",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
    )


@dp.message(Command("mybids"))
async def open_mybids_webapp(message: Message, state: FSMContext):
    await state.clear()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="View My Bids in WebApp", web_app=WebAppInfo(url=_webapp_url(view="mybids")))]
    ])
    await message.answer("View your submitted bids and verification status in the WebApp:", reply_markup=kb)


@dp.message(Command("complaint"))
async def open_complaint_webapp(message: Message, state: FSMContext):
    await state.clear()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="Submit Complaint in WebApp", web_app=WebAppInfo(url=_webapp_url(view="complaint")))]
    ])
    await message.answer("Submit or track payment complaints in the WebApp:", reply_markup=kb)


# Fallback for any pending legacy chat order or stray SMS pasted in chat
@dp.message(StateFilter(None), F.text, ~F.text.startswith("/"))
async def receive_payment_sms(message: Message):
    uid = message.from_user.id
    tx_id = extract_transaction_id(message.text)
    if not tx_id:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Open Gibi Chereta WebApp", web_app=WebAppInfo(url=_webapp_url()))]
        ])
        await message.answer(
            "Bidding now happens in the WebApp. Tap below to choose an auction, enter your bid, and submit your Telebirr transaction number.",
            reply_markup=kb,
        )
        return

    if not await check_rate_limit_quota(None, f"claim:{uid}", max_attempts=5, window_seconds=600):
        await message.answer("Too many attempts. Please wait 10 minutes.")
        return

    result = None
    async with AsyncSessionLocal() as db:
        async with db.begin():
            await lock_transaction(db, tx_id)
            used = (await db.execute(
                text("SELECT 1 FROM tickets WHERE transaction_id = :t"), {"t": tx_id}
            )).first()
            if used:
                await message.answer("That transaction number has already been used.")
                return
            open_claim = (await db.execute(
                text("""SELECT 1 FROM bids_purgatory
                        WHERE UPPER(claimed_tx_id) = :t
                          AND status IN ('pending_match', 'complaint_submitted')"""),
                {"t": tx_id},
            )).first()
            if open_claim:
                await message.answer("That transaction number is already pending verification.")
                return
            order = (await db.execute(
                text("""SELECT purgatory_id FROM bids_purgatory
                        WHERE user_id = :u AND status = 'pending_match'
                        ORDER BY created_at DESC LIMIT 1"""),
                {"u": uid},
            )).mappings().first()
            if not order:
                kb = InlineKeyboardMarkup(inline_keyboard=[
                    [InlineKeyboardButton(text="Open WebApp to Bid", web_app=WebAppInfo(url=_webapp_url()))]
                ])
                await message.answer(
                    "You have no pending order waiting for payment. Open the WebApp to place a bid and submit your transaction number.",
                    reply_markup=kb,
                )
                return
            await db.execute(
                text("UPDATE bids_purgatory SET claimed_tx_id = :t WHERE purgatory_id = :p"),
                {"t": tx_id, "p": order["purgatory_id"]},
            )
            result = await reconcile_sms_with_purgatory(db, tx_id)

    if result:
        await notify_payment(result)
    else:
        await message.answer(
            f"Received {tx_id}. Verifying: I'll message you when our phone confirms it.\n"
            "You can also check live status in My Bids inside the WebApp."
        )
