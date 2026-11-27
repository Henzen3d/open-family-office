"""Injectable clock and canonical money/date helpers (America/Sao_Paulo)."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Callable, Optional

try:
    from zoneinfo import ZoneInfo
    SAO_PAULO_TZ = ZoneInfo("America/Sao_Paulo")
except Exception:
    SAO_PAULO_TZ = timezone(timedelta(hours=-3), name="America/Sao_Paulo")


ClockFn = Callable[[], datetime]

_custom_clock: Optional[ClockFn] = None


def set_clock(clock_fn: Optional[ClockFn]) -> None:
    """Sets a custom clock callable (for deterministic testing) or resets to system clock."""
    global _custom_clock
    _custom_clock = clock_fn


def now_sp() -> datetime:
    """Returns current datetime in America/Sao_Paulo (or injected test clock)."""
    if _custom_clock is not None:
        dt = _custom_clock()
        if dt.tzinfo is None:
            return dt.replace(tzinfo=SAO_PAULO_TZ)
        return dt.astimezone(SAO_PAULO_TZ)
    return datetime.now(SAO_PAULO_TZ)


def today_sp() -> date:
    """Returns current local date in America/Sao_Paulo."""
    return now_sp().date()


def now_utc_iso() -> str:
    """Returns current UTC ISO timestamp (derived from injected clock if set)."""
    return now_sp().astimezone(timezone.utc).isoformat()


def to_cents(amount: Decimal | float | int | str) -> int:
    """Converts a monetary value to integer minor units (cents) using Decimal ROUND_HALF_UP."""
    dec = amount if isinstance(amount, Decimal) else Decimal(str(amount))
    return int((dec * Decimal("100")).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def from_cents(cents: int) -> Decimal:
    """Converts integer cents back to Decimal with 2 decimal places."""
    return (Decimal(int(cents)) / Decimal("100")).quantize(Decimal("0.01"))


def format_money_ptbr(amount_cents: int, currency: str = "BRL") -> str:
    """Formats integer cents in pt-BR style with currency symbol."""
    dec = from_cents(amount_cents)
    sign = "-" if dec < 0 else ""
    abs_dec = abs(dec)
    formatted_num = f"{abs_dec:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    cur = (currency or "BRL").upper()
    if cur == "BRL":
        return f"{sign}R$ {formatted_num}"
    if cur == "USD":
        return f"{sign}US$ {formatted_num}"
    if cur == "EUR":
        return f"{sign}€ {formatted_num}"
    return f"{sign}{cur} {formatted_num}"
