"""Validate the launch window before changing any cloud settings."""
import datetime as dt
import os
import re


def deadline(value, *, now=None):
    # Accept the same absolute timestamps in preflight, deployment and status.
    if not isinstance(value, str) or not re.fullmatch(
        r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(?::[0-9]{2})?"
        r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])",
        value,
    ):
        raise SystemExit("Set STOP_AT with a time zone, e.g. YYYY-MM-DDTHH:MM:SSZ")
    try:
        until = dt.datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(dt.timezone.utc)
    except (ValueError, OverflowError):
        raise SystemExit("Invalid STOP_AT") from None
    if until <= (now or dt.datetime.now(dt.timezone.utc)) + dt.timedelta(minutes=30):
        raise SystemExit("Provisioning window closed. STOP_AT must be more than 30 minutes ahead.")
    return until


if __name__ == "__main__":
    print(deadline(os.environ.get("STOP_AT")).isoformat().replace("+00:00", "Z"))
