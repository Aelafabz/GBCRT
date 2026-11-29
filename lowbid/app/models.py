import uuid
from datetime import datetime
from decimal import Decimal
from sqlalchemy import BigInteger, Boolean, DateTime, Enum, ForeignKey, Numeric, String, Text, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column
from app.database import Base


class User(Base):
    __tablename__ = "users"
    user_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    username: Mapped[str | None] = mapped_column(String(255))
    telebirr_phone: Mapped[str | None] = mapped_column(String(50))
    telebirr_name: Mapped[str | None] = mapped_column(String(255))
    is_banned: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Item(Base):
    __tablename__ = "items"
    item_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    channel_post_id: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(Enum("active", "closed", "cancelled", name="auction_status", create_type=False), default="active")
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    ticket_price_etb: Mapped[Decimal] = mapped_column(Numeric(10, 2), default=Decimal("50.00"))
    winner_user_id: Mapped[int | None] = mapped_column(ForeignKey("users.user_id"))
    winning_bid: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Ticket(Base):
    __tablename__ = "tickets"
    ticket_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(50), default="telebirr")
    transaction_id: Mapped[str] = mapped_column(String(150), unique=True, nullable=False)
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("items.item_id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    amount_etb: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    status: Mapped[str] = mapped_column(Enum("unused", "used", name="ticket_status", create_type=False), default="unused")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    paid_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


# HEAVEN TABLE: Verified active bids participating in lowest unique bid calculation
class Bid(Base):
    __tablename__ = "bids"
    bid_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("items.item_id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    bid_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    ticket_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("tickets.ticket_id"), unique=True)
    bid_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# TELEBIRR FORWARDER INCOMING SMS TABLE
class TelebirrSmsPayment(Base):
    __tablename__ = "telebirr_sms_payments"
    sms_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    queue_id: Mapped[str | None] = mapped_column(String(100))
    transaction_id: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    payer_phone: Mapped[str | None] = mapped_column(String(50))
    payer_name: Mapped[str | None] = mapped_column(String(255))
    recipient: Mapped[str | None] = mapped_column(String(255))
    balance: Mapped[Decimal | None] = mapped_column(Numeric(10, 2))
    transaction_type: Mapped[str] = mapped_column(String(50), default="RECEIVED")
    raw_body: Mapped[str] = mapped_column(Text, nullable=False)
    matched_status: Mapped[str] = mapped_column(String(50), default="unmatched")
    matched_purgatory_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# PURGATORY TABLE: Bids waiting for SMS confirmation
class BidPurgatory(Base):
    __tablename__ = "bids_purgatory"
    purgatory_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("items.item_id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    telebirr_phone: Mapped[str] = mapped_column(String(50), nullable=False)
    telebirr_name: Mapped[str | None] = mapped_column(String(255))
    claimed_tx_id: Mapped[str | None] = mapped_column(String(150))
    claimed_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    bid_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    status: Mapped[str] = mapped_column(String(50), default="pending_match")  # 'pending_match', 'complaint_submitted', 'matched', 'moved_to_hell'
    complaint_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    complaint_notes: Mapped[str | None] = mapped_column(Text)
    manual_eval_status: Mapped[str] = mapped_column(String(50), default="pending")  # 'pending', 'under_review', 'approved', 'rejected'
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


# HELL TABLE: Unconfirmed bids after auction closes. Held 30 days for customer complaints, then terminated
class BidHell(Base):
    __tablename__ = "bids_hell"
    hell_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    purgatory_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    item_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("items.item_id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.user_id", ondelete="CASCADE"), nullable=False)
    telebirr_phone: Mapped[str] = mapped_column(String(50), nullable=False)
    telebirr_name: Mapped[str | None] = mapped_column(String(255))
    claimed_tx_id: Mapped[str | None] = mapped_column(String(150))
    claimed_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    bid_amount: Mapped[Decimal] = mapped_column(Numeric(10, 2), nullable=False)
    reason: Mapped[str] = mapped_column(String(255), default="auction_closed_unconfirmed")
    moved_to_hell_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    complaint_deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    complaint_submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    complaint_notes: Mapped[str | None] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(50), default="unclaimed")  # 'unclaimed', 'complaint_submitted', 'resolved_refunded', 'resolved_approved', 'terminated'
