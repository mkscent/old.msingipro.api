"""Outbound SMS providers. Called from workers only; API code enqueues jobs.

    primary, backup = providers(settings, flag_value)
    outcomes = await primary.send(client, sender_id, text, phones)

`console` (development) prints messages, OTP codes included, to the worker log.
`africastalking` is the primary aggregator. A failed message is retried once through
the backup (`SMS_BACKUP_PROVIDER`); the ops flag `sms.provider.primary` switches the
primary without a deployment.
"""

import logging
import uuid
from dataclasses import dataclass
from typing import Protocol

import httpx

from app.core.config import Settings

logger = logging.getLogger("msingipro.sms")

GSM_CHARS = frozenset(
    "@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !\"#¤%&'()*+,-./0123456789:;<=>?¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§"
    "¿abcdefghijklmnopqrstuvwxyzäöñüà"
)


def segments(text: str) -> int:
    """SMS units for a text: 160/153 characters per part in GSM-7, 70/67 otherwise."""
    gsm = all(ch in GSM_CHARS for ch in text)
    single, part = (160, 153) if gsm else (70, 67)
    n = len(text)
    return 1 if n <= single else -(-n // part)


@dataclass(frozen=True, slots=True)
class Outcome:
    phone: str
    ok: bool
    provider_message_id: str | None = None
    error: str | None = None


class Provider(Protocol):
    name: str

    async def send(self, client: httpx.AsyncClient, sender_id: str | None, text: str, phones: list[str]) -> list[Outcome]: ...


class ConsoleProvider:
    name = "console"

    async def send(self, client: httpx.AsyncClient, sender_id: str | None, text: str, phones: list[str]) -> list[Outcome]:
        for phone in phones:
            # Development only: the text (which may hold an OTP) is printed so it can be used.
            logger.warning("sms.console to=%s from=%s text=%r", phone, sender_id or "-", text)
        return [Outcome(p, True, f"console-{uuid.uuid4().hex[:16]}") for p in phones]


class AfricasTalking:
    """Bulk send: one request carries up to 1,000 recipients of the same text."""

    name = "africastalking"
    # 100 processed, 101 sent, 102 queued; anything else is a failure for that number.
    OK_CODES = frozenset({100, 101, 102})

    def __init__(self, settings: Settings) -> None:
        if not settings.at_username or not settings.at_api_key:
            raise RuntimeError("AT_USERNAME and AT_API_KEY are required for Africa's Talking")
        self.username = settings.at_username
        self.api_key = settings.at_api_key
        self.url = settings.at_base_url.rstrip("/") + "/version1/messaging"

    async def send(self, client: httpx.AsyncClient, sender_id: str | None, text: str, phones: list[str]) -> list[Outcome]:
        form = {"username": self.username, "to": ",".join(phones), "message": text}
        if sender_id:
            form["from"] = sender_id
        try:
            resp = await client.post(self.url, data=form, headers={"apiKey": self.api_key, "Accept": "application/json"})
            resp.raise_for_status()
            recipients = resp.json()["SMSMessageData"]["Recipients"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            logger.warning("sms.africastalking_error error=%s", type(exc).__name__)
            return [Outcome(p, False, error=f"africastalking: {type(exc).__name__}") for p in phones]
        by_phone = {r.get("number"): r for r in recipients}
        out = []
        for phone in phones:
            r = by_phone.get(phone)
            if r is not None and r.get("statusCode") in self.OK_CODES:
                out.append(Outcome(phone, True, r.get("messageId")))
            else:
                out.append(Outcome(phone, False, error=f"africastalking: {r.get('status') if r else 'no status'}"))
        return out


def get_provider(settings: Settings, name: str | None) -> Provider | None:
    if not name:
        return None
    if name == "console":
        return ConsoleProvider()
    if name == "africastalking":
        return AfricasTalking(settings)
    logger.error("sms.unknown_provider name=%s", name)
    return None


def providers(settings: Settings, primary_flag: str | None = None) -> tuple[Provider, Provider | None]:
    """(primary, backup). SMS_PROVIDER=console overrides everything (development)."""
    if settings.sms_provider == "console":
        return ConsoleProvider(), None
    primary = get_provider(settings, primary_flag) or get_provider(settings, settings.sms_provider)
    if primary is None:
        raise RuntimeError(f"SMS provider {settings.sms_provider!r} is not available")
    backup = get_provider(settings, settings.sms_backup_provider)
    return primary, backup if backup is not None and backup.name != primary.name else None


async def send_sms(settings: Settings, phone: str, text: str, primary_flag: str | None = None) -> None:
    """One message straight to a provider, with failover (OTP codes). Not charged to a wallet."""
    primary, backup = providers(settings, primary_flag)
    async with httpx.AsyncClient(timeout=15) as client:
        for provider in (primary, backup):
            if provider is None:
                continue
            outcome = (await provider.send(client, settings.sms_shared_sender_id, text, [phone]))[0]
            if outcome.ok:
                return
            logger.warning("sms.send_failed provider=%s error=%s", provider.name, outcome.error)
    raise RuntimeError("SMS could not be sent through any provider")
