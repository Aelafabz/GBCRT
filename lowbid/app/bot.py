import logging
import uuid
from datetime import datetime, timezone
from uuid import UUID

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, CommandObject, Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
    WebAppInfo,
)
from sqlalchemy import text

from app.activity_service import log_activity
from app.config import BOT_TOKEN, get_webapp_url
from app.database import AsyncSessionLocal
from app.config import MERCHANT_ACCOUNTS, MERCHANT_ACCOUNT_HOLDER
from app.validation import (
    is_user_registered,
    sanitize_text,
    validate_complaint_notes,
    validate_ethiopian_phone,
    validate_full_name,
    validate_tx_id,
    validate_bid_amount,
    check_rate_limit_quota,
)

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


class RegistrationStates(StatesGroup):
    waiting_name = State()
    waiting_phone = State()


class ComplaintStates(StatesGroup):
    selecting_target = State()
    waiting_tx_id = State()
    waiting_notes = State()


def main_menu_keyboard() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_AUCTIONS), KeyboardButton(text=BTN_MY_BIDS)],
            [KeyboardButton(text=BTN_PROFILE), KeyboardButton(text=BTN_COMPLAINT)],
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
    await start_order(message, state, item_id)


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
        profile_summary = "Account Status: Not registered yet. Please register your Name and Phone number to autofill bids and submit complaints."

    await message.answer(
        "Welcome to **Gibi Chereta**!\n\n"
        f"{profile_summary}\n\n"
        "Available actions:\n"
        "• **Active Auctions** — Place bids\n"
        "• **My Bids** — View your submitted bids & status\n"
        "• **Register / Edit Profile** — Save or update your Name & Phone\n"
        "• **Submit Complaint** — Report an unprocessed payment or issue",
        reply_markup=main_menu_keyboard(),
        parse_mode="Markdown",
    )


# -------------------------------------------------------------
# p.1 Register Account & Edit Profile
# -------------------------------------------------------------

@dp.message(Command("profile", "register"))
@dp.message(F.text == BTN_PROFILE)
async def show_or_edit_profile(message: Message, state: FSMContext):
    await state.clear()
    user_row = await _fetch_user(message.from_user.id)

    if is_user_registered(user_row):
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Edit Profile", callback_data="profile:edit")]
        ])
        await message.answer(
            "**Your Registered Profile**\n\n"
            f"Full Name: `{user_row['telebirr_name']}`\n"
            f"Phone Number: `{user_row['telebirr_phone']}`\n\n"
            "These details are autofilled on bidding forms (you can also temporarily adjust them per bid).",
            reply_markup=kb,
            parse_mode="Markdown",
        )
    else:
        await state.set_state(RegistrationStates.waiting_name)
        await message.answer(
            "**Account Registration (Step 1 of 2)**\n\n"
            "Please enter your **Full Name** (as shown on Telebirr):\n"
            "_Send /cancel anytime to cancel._",
            parse_mode="Markdown",
        )


@dp.callback_query(F.data == "profile:edit")
async def start_profile_edit_cb(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.set_state(RegistrationStates.waiting_name)
    await callback.message.answer(
        "**Edit Profile (Step 1 of 2)**\n\n"
        "Enter your updated **Full Name**:\n"
        "_Send /cancel to abort._",
        parse_mode="Markdown",
    )


@dp.message(RegistrationStates.waiting_name)
async def process_profile_name(message: Message, state: FSMContext):
    try:
        clean_name = validate_full_name(message.text)
    except ValueError as exc:
        await message.answer(f"Invalid name: {exc}\nPlease enter a valid full name:")
        return

    await state.update_data(telebirr_name=clean_name)
    await state.set_state(RegistrationStates.waiting_phone)
    await message.answer(
        "**Account Registration (Step 2 of 2)**\n\n"
        f"Name: `{clean_name}`\n"
        "Now enter your **Telebirr Phone Number** (e.g. `0911223344`):",
        parse_mode="Markdown",
    )


@dp.message(RegistrationStates.waiting_phone)
async def process_profile_phone(message: Message, state: FSMContext):
    try:
        clean_phone = validate_ethiopian_phone(message.text)
    except ValueError as exc:
        await message.answer(f"Invalid phone number: {exc}\nPlease enter a valid Ethiopian phone number (e.g. 0911223344):")
        return

    data = await state.get_data()
    clean_name = data["telebirr_name"]
    user_id = message.from_user.id
    username = sanitize_text(message.from_user.username or f"user_{user_id}", max_len=100)

    async with AsyncSessionLocal() as db:
        async with db.begin():
            await db.execute(
                text("""
                    INSERT INTO users (user_id, username, telebirr_name, telebirr_phone)
                    VALUES (:uid, :username, :name, :phone)
                    ON CONFLICT (user_id) DO UPDATE SET
                        username = EXCLUDED.username,
                        telebirr_name = EXCLUDED.telebirr_name,
                        telebirr_phone = EXCLUDED.telebirr_phone
                """),
                {"uid": user_id, "username": username, "name": clean_name, "phone": clean_phone},
            )
            await log_activity(
                db,
                event_type="profile_updated",
                actor=f"user:{user_id}",
                summary=f"User {username} registered/updated profile via bot",
                details={"user_id": user_id, "telebirr_name": clean_name, "telebirr_phone": clean_phone},
            )

    await state.clear()
    await message.answer(
        "Your account profile has been saved!\n\n"
        f"Full Name: `{clean_name}`\n"
        f"Phone Number: `{clean_phone}`\n\n"
        "Your details will now autofill on the bidding page.",
        reply_markup=main_menu_keyboard(),
        parse_mode="Markdown",
    )


# -------------------------------------------------------------
# p.3 Bidding: View Active Auctions & View Submitted Bids
# -------------------------------------------------------------

@dp.message(Command("auctions", "bid"))
@dp.message(F.text == BTN_AUCTIONS)
async def list_active_auctions(message: Message, state: FSMContext):
    await state.clear()
    async with AsyncSessionLocal() as db:
        res = await db.execute(
            text("""
                SELECT item_id, title, ticket_price_etb, deadline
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

    buttons = []
    lines = ["**Active Auctions**\nSelect an item below to open the bidding page:\n"]
    base_url = get_webapp_url()
    for item in items:
        iid = str(item["item_id"])
        price = float(item["ticket_price_etb"])
        deadline = item["deadline"]
        if isinstance(deadline, str):
            deadline = datetime.fromisoformat(deadline.replace("Z", "+00:00"))
        lines.append(f"• **{item['title']}** — Ticket: `{price:.2f} ETB` (Closes `{deadline.strftime('%m-%d %H:%M UTC')}`)")
        buttons.append([
            InlineKeyboardButton(
                text=f"Bid: {item['title']} ({price:.2f} ETB)",
                callback_data=f"order:{iid}",
            )
        ])

    await message.answer(
        "\n".join(lines),
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="Markdown",
    )


@dp.message(Command("mybids"))
@dp.message(F.text == BTN_MY_BIDS)
async def view_my_bids(message: Message, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id

    async with AsyncSessionLocal() as db:
        confirmed_res = await db.execute(
            text("""
                SELECT b.bid_amount, b.bid_time, i.title AS item_title, t.transaction_id
                FROM bids b
                JOIN items i ON b.item_id = i.item_id
                LEFT JOIN tickets t ON b.ticket_id = t.ticket_id
                WHERE b.user_id = :uid
                ORDER BY b.bid_time DESC
                LIMIT 15
            """),
            {"uid": user_id},
        )
        pending_res = await db.execute(
            text("""
                SELECT p.bid_amount, p.status, p.claimed_tx_id, p.created_at, i.title AS item_title
                FROM bids_purgatory p
                JOIN items i ON p.item_id = i.item_id
                WHERE p.user_id = :uid AND p.status IN ('pending_match', 'complaint_submitted')
                ORDER BY p.created_at DESC
                LIMIT 15
            """),
            {"uid": user_id},
        )
        expired_res = await db.execute(
            text("""
                SELECT h.bid_amount, h.status, h.moved_to_hell_at, i.title AS item_title
                FROM bids_hell h
                JOIN items i ON h.item_id = i.item_id
                WHERE h.user_id = :uid AND h.status != 'terminated'
                ORDER BY h.moved_to_hell_at DESC
                LIMIT 10
            """),
            {"uid": user_id},
        )

        confirmed = confirmed_res.mappings().all()
        pending = pending_res.mappings().all()
        expired = expired_res.mappings().all()

    if not confirmed and not pending and not expired:
        await message.answer("You have not submitted any bids yet.", reply_markup=main_menu_keyboard())
        return

    lines = ["**Your Submitted Bids**\n"]
    if pending:
        lines.append("**Pending Verification:**")
        for row in pending:
            status_text = "Complaint Under Review" if row["status"] == "complaint_submitted" else "Pending Payment Verification"
            tx_part = f" (Ref: `{row['claimed_tx_id']}`)" if row["claimed_tx_id"] else ""
            lines.append(f"• {row['item_title']} — `{float(row['bid_amount']):.2f} ETB` — _{status_text}_{tx_part}")
        lines.append("")

    if confirmed:
        lines.append("**Confirmed & Active:**")
        for row in confirmed:
            tx_part = f" (Ref: `{row['transaction_id']}`)" if row["transaction_id"] else ""
            lines.append(f"• {row['item_title']} — `{float(row['bid_amount']):.2f} ETB` — Confirmed{tx_part}")
        lines.append("")

    if expired:
        lines.append("**Unconfirmed (Auction Closed):**")
        for row in expired:
            status_text = "Dispute Under Review" if row["status"] == "complaint_submitted" else "Unconfirmed"
            lines.append(f"• {row['item_title']} — `{float(row['bid_amount']):.2f} ETB` — _{status_text}_")

    await message.answer("\n".join(lines), reply_markup=main_menu_keyboard(), parse_mode="Markdown")


# -------------------------------------------------------------
# p.2 Submit Complaints (Requires Registered Account)
# -------------------------------------------------------------

@dp.message(Command("complaint"))
@dp.message(F.text == BTN_COMPLAINT)
async def start_complaint_flow(message: Message, state: FSMContext):
    await state.clear()
    user_id = message.from_user.id
    user_row = await _fetch_user(user_id)

    if user_row and user_row.get("is_banned"):
        await message.answer("Your account is restricted from submitting complaints.")
        return

    if not is_user_registered(user_row):
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="Register Account Now", callback_data="profile:edit")]
        ])
        await message.answer(
            "**Account Registration Required**\n\n"
            "You must register your Name and Phone number before submitting a complaint.",
            reply_markup=kb,
            parse_mode="Markdown",
        )
        return

    async with AsyncSessionLocal() as db:
        pending_res = await db.execute(
            text("""
                SELECT p.purgatory_id, p.bid_amount, p.claimed_tx_id, i.title AS item_title
                FROM bids_purgatory p
                JOIN items i ON p.item_id = i.item_id
                WHERE p.user_id = :uid AND p.status = 'pending_match'
                ORDER BY p.created_at DESC
                LIMIT 8
            """),
            {"uid": user_id},
        )
        pending_bids = pending_res.mappings().all()

    buttons = []
    for b in pending_bids:
        pid = str(b["purgatory_id"])
        buttons.append([
            InlineKeyboardButton(
                text=f"Bid {float(b['bid_amount']):.2f} ETB — {b['item_title']}",
                callback_data=f"complaint_bid:{pid}",
            )
        ])
    buttons.append([InlineKeyboardButton(text="General / Unprocessed Payment Issue", callback_data="complaint_bid:general")])

    await state.set_state(ComplaintStates.selecting_target)
    await message.answer(
        "**Submit a Complaint**\n\n"
        "Select the unverified bid this complaint is about, or choose General Payment Issue:\n"
        "_Send /cancel anytime to cancel._",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=buttons),
        parse_mode="Markdown",
    )


@dp.callback_query(ComplaintStates.selecting_target, F.data.startswith("complaint_bid:"))
async def select_complaint_target(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    target = callback.data.split(":", 1)[1]
    purgatory_id = None if target == "general" else target
    await state.update_data(purgatory_id=purgatory_id)
    await state.set_state(ComplaintStates.waiting_tx_id)
    await callback.message.answer(
        "Enter your **Telebirr Transaction Reference ID** (e.g. `CC49O55U1N`), or type `skip` if you don't have it:",
        parse_mode="Markdown",
    )


@dp.message(ComplaintStates.waiting_tx_id)
async def process_complaint_tx_id(message: Message, state: FSMContext):
    raw = (message.text or "").strip()
    if raw.lower() == "skip":
        clean_tx = None
    else:
        try:
            clean_tx = validate_tx_id(raw)
        except ValueError as exc:
            await message.answer(f"Invalid Transaction ID: {exc}\nEnter a valid ID or type `skip`:", parse_mode="Markdown")
            return

    await state.update_data(claimed_tx_id=clean_tx)
    await state.set_state(ComplaintStates.waiting_notes)
    await message.answer(
        "Please describe your issue (e.g., payment time, amount sent, or what went wrong):",
    )


@dp.message(ComplaintStates.waiting_notes)
async def process_complaint_notes(message: Message, state: FSMContext):
    try:
        clean_notes = validate_complaint_notes(message.text)
    except ValueError as exc:
        await message.answer(f"Invalid description: {exc}\nPlease enter at least 5 characters:")
        return

    user_id = message.from_user.id
    user_row = await _fetch_user(user_id)
    if not is_user_registered(user_row):
        await state.clear()
        await message.answer("Account registration required before submitting a complaint.", reply_markup=main_menu_keyboard())
        return

    data = await state.get_data()
    purgatory_id = data.get("purgatory_id")
    clean_tx = data.get("claimed_tx_id")
    complaint_id = str(uuid.uuid4())

    async with AsyncSessionLocal() as db:
        async with db.begin():
            item_id = None
            claimed_amount = None
            bid_amount = None

            if purgatory_id:
                p_res = await db.execute(
                    text("SELECT * FROM bids_purgatory WHERE purgatory_id = :pid AND user_id = :uid"),
                    {"pid": purgatory_id, "uid": user_id},
                )
                purg = p_res.mappings().first()
                if purg:
                    item_id = str(purg["item_id"])
                    claimed_amount = float(purg["claimed_amount"])
                    bid_amount = float(purg["bid_amount"])
                    clean_tx = clean_tx or purg["claimed_tx_id"]
                    await db.execute(
                        text("""
                            UPDATE bids_purgatory
                            SET status = 'complaint_submitted',
                                complaint_at = CURRENT_TIMESTAMP,
                                complaint_notes = :notes,
                                claimed_tx_id = COALESCE(:tx_id, claimed_tx_id),
                                manual_eval_status = 'pending_review'
                            WHERE purgatory_id = :pid
                        """),
                        {"pid": purgatory_id, "notes": clean_notes, "tx_id": clean_tx},
                    )
                else:
                    purgatory_id = None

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
                    "pid": purgatory_id,
                    "item_id": item_id,
                    "phone": user_row["telebirr_phone"],
                    "name": user_row["telebirr_name"],
                    "tx_id": clean_tx,
                    "claimed_amount": claimed_amount,
                    "bid_amount": bid_amount,
                    "notes": clean_notes,
                },
            )

            await log_activity(
                db,
                event_type="complaint_submitted",
                actor=f"user:{user_id}",
                summary=f"Complaint submitted via bot by {user_row['telebirr_name']} ({user_row['telebirr_phone']})",
                details={"complaint_id": complaint_id, "purgatory_id": purgatory_id, "claimed_tx_id": clean_tx},
            )

    await state.clear()
    await message.answer(
        "Your complaint has been submitted!\n\n"
        f"Reference ID: `{complaint_id[:8].upper()}`\n"
        "Our team will review your payment and update you here.",
        reply_markup=main_menu_keyboard(),
        parse_mode="Markdown",
    )


# -------------------------------------------------------------
# Chat payment flow: choose bid -> pay -> paste SMS
# (appended to app/bot.py; the pending order lives in bids_purgatory)
# -------------------------------------------------------------

class OrderStates(StatesGroup):
    waiting_bid = State()


async def _open_item(db, item_id: str):
    res = await db.execute(
        text("""SELECT title, ticket_price_etb FROM items
                WHERE item_id = :i AND status = 'active' AND deadline > CURRENT_TIMESTAMP"""),
        {"i": item_id},
    )
    return res.mappings().first()


async def start_order(message: Message, state: FSMContext, item_id: str):
    async with AsyncSessionLocal() as db:
        item = await _open_item(db, item_id)
    if not item:
        await message.answer("This auction is closed or unavailable.", reply_markup=main_menu_keyboard())
        return
    await state.set_state(OrderStates.waiting_bid)
    await state.update_data(item_id=item_id)
    await message.answer(
        f"{item['title']}\nTicket price: {float(item['ticket_price_etb']):.0f} ETB (one ticket = one bid)\n\n"
        "Type your bid amount (for example 14.27), or /cancel."
    )


@dp.callback_query(F.data.startswith("order:"))
async def order_from_list(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await start_order(callback.message, state, callback.data.split(":", 1)[1])


@dp.message(OrderStates.waiting_bid)
async def receive_bid_amount(message: Message, state: FSMContext):
    try:
        amount = validate_bid_amount((message.text or "").strip())
    except ValueError as exc:
        await message.answer(f"{exc} Try again, or /cancel.")
        return
    item_id = (await state.get_data())["item_id"]
    uid = message.from_user.id
    username = sanitize_text(message.from_user.username or f"user_{uid}", max_len=100)

    async with AsyncSessionLocal() as db:
        async with db.begin():
            item = await _open_item(db, item_id)
            if not item:
                await state.clear()
                await message.answer("This auction has closed. Do not send payment.")
                return
            await db.execute(
                text("""INSERT INTO users (user_id, username) VALUES (:u, :n)
                        ON CONFLICT (user_id) DO UPDATE SET username = EXCLUDED.username"""),
                {"u": uid, "n": username},
            )
            user = (await db.execute(
                text("SELECT telebirr_phone, telebirr_name, is_banned FROM users WHERE user_id = :u"),
                {"u": uid},
            )).mappings().first()
            if user["is_banned"]:
                await state.clear()
                await message.answer("Your account is restricted from bidding.")
                return
            params = {"u": uid, "i": item_id, "a": float(amount)}
            taken = (await db.execute(
                text("""SELECT 1 FROM bids WHERE user_id = :u AND item_id = :i AND bid_amount = :a
                        UNION ALL
                        SELECT 1 FROM bids_purgatory WHERE user_id = :u AND item_id = :i AND bid_amount = :a
                          AND status IN ('pending_match', 'complaint_submitted')
                          AND claimed_tx_id IS NOT NULL"""),
                params,
            )).first()
            if taken:
                await message.answer("You already have that bid on this item. Type a different amount.")
                return
            # Only one unpaid order per user, so a pasted SMS is never ambiguous.
            await db.execute(
                text("""DELETE FROM bids_purgatory
                        WHERE user_id = :u AND status = 'pending_match' AND claimed_tx_id IS NULL"""),
                {"u": uid},
            )
            await db.execute(
                text("""INSERT INTO bids_purgatory (purgatory_id, item_id, user_id, telebirr_phone,
                            telebirr_name, claimed_amount, bid_amount, status)
                        VALUES (:p, :i, :u, :phone, :name, :price, :a, 'pending_match')"""),
                {**params, "p": str(uuid.uuid4()), "phone": user["telebirr_phone"] or "",
                 "name": user["telebirr_name"], "price": float(item["ticket_price_etb"])},
            )
    await state.clear()
    await message.answer(
        f"Send exactly {float(item['ticket_price_etb']):.0f} ETB by Telebirr to "
        f"{MERCHANT_ACCOUNTS['telebirr']['account']} ({MERCHANT_ACCOUNT_HOLDER}).\n\n"
        "Then paste the whole Telebirr SMS here. Do not share that SMS with anyone else."
    )


@dp.message(StateFilter(None), F.text, ~F.text.startswith("/"))
async def receive_payment_sms(message: Message):
    uid = message.from_user.id
    tx_id = extract_transaction_id(message.text)
    if not tx_id:
        await message.answer("I couldn't find one transaction number. Paste the whole Telebirr SMS, "
                             "or type only the transaction number.")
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
            order = (await db.execute(
                text("""SELECT purgatory_id FROM bids_purgatory
                        WHERE user_id = :u AND status = 'pending_match'
                        ORDER BY created_at DESC LIMIT 1"""),
                {"u": uid},
            )).mappings().first()
            if not order:
                await message.answer("You have no order waiting for payment. Choose an auction first.",
                                     reply_markup=main_menu_keyboard())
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
            "If nothing arrives, check the number and amount, paste again, or use Submit Complaint."
        )
