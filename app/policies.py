from datetime import datetime, timezone


def normalize_dt(value: datetime) -> datetime:
    """Treat legacy naive timestamps as UTC; preserve explicit timezone values."""
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def refund_percent(purchased_at: datetime, event_at: datetime, requested_at: datetime) -> int:
    """Refund policy: event day is closed; 90% within 6h, otherwise 70%."""
    if normalize_dt(event_at).date() <= normalize_dt(requested_at).date():
        return 0
    elapsed = (normalize_dt(requested_at) - normalize_dt(purchased_at)).total_seconds()
    return 90 if elapsed <= 6 * 3600 else 70


def refund_amount(paid_amount: int, percentage: int) -> int:
    if paid_amount < 0 or not 0 <= percentage <= 100:
        raise ValueError('Refund amount and percentage are outside valid bounds')
    return paid_amount * percentage // 100
