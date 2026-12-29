"""Evaluate server attempts and default monthly schedule slots from completion events."""

import argparse
import json
from collections import Counter
from datetime import UTC, datetime, timedelta
from pathlib import Path

from mlops_zoomcamp.green_data import shift_month


def budget(total, bad, allowance):
    if not 0 <= bad <= total or not 0 <= allowance <= total:
        raise ValueError("Invalid event counts")
    return {
        "total": total,
        "bad": bad,
        "allowed": allowance,
        "remaining": allowance - bad,
        "status": "no_data" if not total else "breach" if bad > allowance else "met",
    }


def service_budget(counts):
    if set(counts) - {"good", "slow", "error"} or any(n < 0 for n in counts.values()):
        raise ValueError("Unexpected service outcome counts")
    total = sum(counts.values())
    return budget(total, counts.get("error", 0) + counts.get("slow", 0), total // 100)


def timestamp(value):
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise ValueError("Expected a timestamp with a UTC offset")
    return dt.astimezone(UTC)


def due_slots(now):
    """Twelve closed monthly deadlines at noon UTC, six hours after the default cron."""
    month = now.strftime("%Y-%m")
    if now.day == 1 and now.hour < 12:
        month = shift_month(month, -1)
    return [
        timestamp(shift_month(month, offset) + "-01T06:00:00+00:00")
        for offset in range(-11, 1)
    ]


def evaluate(events, now, lag_months):
    if now.tzinfo is None or lag_months < 0:
        raise ValueError("Expected an aware cutoff and nonnegative lag")
    now = now.astimezone(UTC)
    slots = due_slots(now)
    fresh = set()
    attempts = {}
    for event in events:
        if event.get("service") == "green-replay" and "service_outcome" in event:
            finished = timestamp(event["timestamp"])
            if now - timedelta(hours=1) < finished <= now:
                outcome = event["service_outcome"]
                if outcome not in ("good", "slow", "error"):
                    raise ValueError("Unexpected service outcome")
                # Retried business operations count separately. Duplicated logs do not.
                key = event["trace_id"], event["span_id"]
                if attempts.setdefault(key, outcome) != outcome:
                    raise ValueError("Conflicting outcomes for one HTTP attempt")
        if event.get("event") != "green-training" or "scheduled_for" not in event:
            continue
        slot = timestamp(event["scheduled_for"])
        if slot not in slots or event["lag_months"] != lag_months:
            continue
        expected = shift_month(slot.strftime("%Y-%m"), -3 - lag_months)
        if (
            event["outcome"] == "succeeded"
            and event.get("partition") == expected
            and event.get("input_lag_days") == 0
            and slot <= timestamp(event["timestamp"]) <= slot + timedelta(hours=6)
        ):
            fresh.add(slot)
    counts = Counter(attempts.values())
    missed = [slot.isoformat() for slot in slots if slot not in fresh]
    return {
        "as_of": now.isoformat(),
        "service": {**service_budget(counts), "outcomes": dict(counts)},
        "freshness": {
            **budget(12, len(missed), 1),
            "missed_slots": missed,
            "lag_months": lag_months,
        },
    }


def read_events(paths):
    for path in paths:
        with path.open() as stream:
            for line in stream:
                if line.lstrip().startswith("{"):
                    yield json.loads(line)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("logs", type=Path, nargs="+")
    parser.add_argument("--as-of", type=timestamp, default=datetime.now(UTC))
    parser.add_argument("--lag-months", type=int, default=0)
    args = parser.parse_args()
    report = evaluate(read_events(args.logs), args.as_of, args.lag_months)
    print(json.dumps(report, indent=2))
    if any(report[key]["status"] != "met" for key in ("service", "freshness")):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
