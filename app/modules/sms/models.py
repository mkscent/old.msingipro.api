"""SMS: the prepaid wallet, sender IDs, templates, campaigns and their messages, delivery
reports and opt-outs. Tenant schema. `messages` is partitioned by month on `created_at`.

The wallet counts SMS units: one unit is one 160-character (GSM) segment.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    PrimaryKeyConstraint,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import TenantBase
from app.core.ids import uuid7
from app.core.models import Timestamps, UUIDPrimaryKey

TRANSACTION_KINDS = ("topup", "debit", "refund", "adjustment")
CAMPAIGN_KINDS = ("announcement", "results", "fee_reminder", "missing_marks", "custom")
CAMPAIGN_STATUSES = ("queued", "sending", "done", "failed")
MESSAGE_STATUSES = ("queued", "sending", "sent", "delivered", "failed")
SENDER_STATUSES = ("pending", "active", "rejected")


class SmsWallet(TenantBase):
    """A single row (id 1) holding the school's balance in SMS units."""

    __tablename__ = "sms_wallets"
    __table_args__ = (CheckConstraint("id = 1", name="single_row"), CheckConstraint("balance >= 0", name="balance"))

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, server_default="1")
    balance: Mapped[int] = mapped_column(Integer, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class WalletTransaction(TenantBase):
    __tablename__ = "wallet_transactions"
    __table_args__ = (
        CheckConstraint(f"kind IN {TRANSACTION_KINDS}", name="kind"),
        Index("ix_wallet_transactions_created_at", "created_at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    kind: Mapped[str] = mapped_column(Text)
    # Signed: top-ups and refunds positive, debits negative.
    units: Mapped[int] = mapped_column(Integer)
    balance_after: Mapped[int] = mapped_column(Integer)
    campaign_id: Mapped[uuid.UUID | None] = mapped_column()
    reference: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class SenderId(UUIDPrimaryKey, Timestamps, TenantBase):
    """The school's own alphanumeric sender ID, once approved by the aggregator. Without an
    active one, messages go out under the platform's shared sender ID."""

    __tablename__ = "sender_ids"
    __table_args__ = (
        CheckConstraint(f"status IN {SENDER_STATUSES}", name="status"),
        Index("uq_sender_ids_default", "is_default", unique=True, postgresql_where=text("is_default")),
    )

    sender_id: Mapped[str] = mapped_column(Text, unique=True)
    status: Mapped[str] = mapped_column(Text, server_default="pending")
    is_default: Mapped[bool] = mapped_column(Boolean, server_default="false")


class MessageTemplate(UUIDPrimaryKey, Timestamps, TenantBase):
    __tablename__ = "message_templates"
    __table_args__ = (CheckConstraint(f"kind IN {CAMPAIGN_KINDS}", name="kind"),)

    name: Mapped[str] = mapped_column(Text, unique=True)
    kind: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column()


class Campaign(UUIDPrimaryKey, Timestamps, TenantBase):
    """One send to an audience. Expanded into `messages` by a worker."""

    __tablename__ = "campaigns"
    __table_args__ = (
        CheckConstraint(f"kind IN {CAMPAIGN_KINDS}", name="kind"),
        CheckConstraint(f"status IN {CAMPAIGN_STATUSES}", name="status"),
        Index("ix_campaigns_created_at", "created_at"),
    )

    kind: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    # {"type": "stream", "ids": [...], "guardians": "primary"}; see schemas.Audience.
    audience: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Transactional messages (results, receipts, staff reminders) ignore opt-outs.
    transactional: Mapped[bool] = mapped_column(Boolean)
    status: Mapped[str] = mapped_column(Text, server_default="queued")
    spread_minutes: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    exam_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("exams.id", ondelete="SET NULL"))
    recipients: Mapped[int] = mapped_column(Integer, server_default="0")
    units: Mapped[int] = mapped_column(Integer, server_default="0")
    # When the messages were inserted: their partition key, shared by the whole campaign.
    expanded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[uuid.UUID] = mapped_column()


class Message(TenantBase):
    """One SMS to one phone. Partitioned by month; partitions are created ahead by a cron."""

    __tablename__ = "messages"
    __table_args__ = (
        # created_at first: a campaign's rows share it, so its inserts stay together in the index.
        PrimaryKeyConstraint("created_at", "id", name="pk_messages"),
        CheckConstraint(f"status IN {MESSAGE_STATUSES}", name="status"),
        Index("ix_messages_campaign_id_status", "campaign_id", "status"),
        Index("ix_messages_provider_message_id", "provider_message_id"),
        {"postgresql_partition_by": "RANGE (created_at)"},
    )

    id: Mapped[uuid.UUID] = mapped_column(default=uuid7)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    campaign_id: Mapped[uuid.UUID] = mapped_column()
    phone: Mapped[str] = mapped_column(Text)
    body: Mapped[str] = mapped_column(Text)
    units: Mapped[int] = mapped_column(SmallInteger)
    learner_id: Mapped[uuid.UUID | None] = mapped_column()
    guardian_id: Mapped[uuid.UUID | None] = mapped_column()
    staff_id: Mapped[uuid.UUID | None] = mapped_column()
    status: Mapped[str] = mapped_column(Text, server_default="queued")
    send_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    provider: Mapped[str | None] = mapped_column(Text)
    provider_message_id: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(SmallInteger, server_default="0")
    error: Mapped[str | None] = mapped_column(Text)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DeliveryReport(TenantBase):
    """Raw delivery reports as the provider sent them. Idempotent on provider + id + status."""

    __tablename__ = "delivery_reports"
    __table_args__ = (
        UniqueConstraint("provider", "provider_message_id", "status", name="uq_delivery_reports_event"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    provider: Mapped[str] = mapped_column(Text)
    provider_message_id: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class OptOut(TenantBase):
    """Phones that asked not to receive non-transactional messages from this school."""

    __tablename__ = "opt_outs"

    phone: Mapped[str] = mapped_column(Text, primary_key=True)
    source: Mapped[str] = mapped_column(Text)
    created_by: Mapped[uuid.UUID | None] = mapped_column()
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
