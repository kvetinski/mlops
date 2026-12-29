"""Local CLI for one window, a bounded backfill or a monthly Prefect runner."""

import argparse
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from prefect.schedules import Cron
from prefect.types.entrypoint import EntrypointType

from mlops_zoomcamp.green_data import DEFAULT_TRAIN_MONTH, shift_month, window

ROOT = Path(__file__).resolve().parents[1]


def months_between(start, end):
    """Inclusive training months, always in chronological order."""
    window(start)
    window(end)
    if end < start:
        raise ValueError("Backfill end precedes start")
    months = [start]
    while months[-1] != end:
        months.append(shift_month(months[-1], 1))
    return months


def backfill(months, concurrency, params):
    # Separate processes keep MLflow active runs and Prefect contexts isolated.
    def run_one(month):
        command = [sys.executable, "-m", "module03.pipeline", "--train-month", month]
        for key in ("health_retries", "request_timeout", "timeout_seconds"):
            command.extend(["--" + key.replace("_", "-"), str(params[key])])
        if params["register"]:
            command.append("--register")
        return subprocess.run(command, cwd=ROOT, check=False).returncode

    with ThreadPoolExecutor(max_workers=concurrency) as pool:
        results = dict(zip(months, pool.map(run_one, months), strict=True))
    failed = [month for month, code in results.items() if code]
    if failed:
        raise SystemExit("Failed training months: " + ", ".join(failed))
    print("Completed training months:", ", ".join(months))


def main(training_pipeline, argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--train-month", metavar="YYYY-MM", help="Default 2023-01")
    mode.add_argument(
        "--backfill",
        nargs=2,
        metavar=("FIRST", "LAST"),
        help="Inclusive training months",
    )
    mode.add_argument(
        "--serve", action="store_true", help="Start a local scheduled runner"
    )
    parser.add_argument(
        "--register",
        action="store_true",
        help="Register eligible models without moving aliases",
    )
    parser.add_argument(
        "--concurrency", type=int, help="Maximum simultaneous windows (default 1)"
    )
    parser.add_argument("--health-retries", type=int, default=2)
    parser.add_argument(
        "--request-timeout", type=int, default=5, help="Health request seconds"
    )
    parser.add_argument(
        "--timeout-seconds", type=int, default=300, help="Per-task and lock wait limit"
    )
    parser.add_argument(
        "--cron", help="UTC schedule for --serve (default 06:00 on day 1)"
    )
    parser.add_argument(
        "--lag-months",
        type=int,
        help="Additional closed months to skip for data delivery",
    )
    args = parser.parse_args(argv)
    if args.concurrency is not None and not (args.backfill or args.serve):
        parser.error("--concurrency requires --backfill or --serve")
    if (args.cron is not None or args.lag_months is not None) and not args.serve:
        parser.error("--cron and --lag-months require --serve")
    concurrency = args.concurrency if args.concurrency is not None else 1
    lag = args.lag_months or 0
    if min(concurrency, args.timeout_seconds, args.request_timeout) <= 0:
        parser.error("Concurrency and timeouts must be positive")
    if lag < 0 or not 0 <= args.health_retries <= 50:
        parser.error("Expected nonnegative lag and 0 to 50 health retries")
    params = dict(
        register=args.register,
        health_retries=args.health_retries,
        request_timeout=args.request_timeout,
        timeout_seconds=args.timeout_seconds,
    )
    if args.serve:
        # Import by module name so a runner subprocess can resolve the entrypoint.
        from module03.pipeline import training_pipeline as scheduled_flow

        scheduled_flow.serve(
            name="monthly-replay",
            schedule=Cron(args.cron or "0 6 1 * *", timezone="UTC"),
            parameters={**params, "train_month": None, "lag_months": lag},
            limit=concurrency,
            global_limit=concurrency,
            entrypoint_type=EntrypointType.MODULE_PATH,
        )
        return
    try:
        if args.backfill:
            months = months_between(*args.backfill)
        else:
            month = args.train_month or DEFAULT_TRAIN_MONTH
            window(month)
    except ValueError as exc:
        parser.error(str(exc))
    if args.backfill:
        backfill(months, concurrency, params)
    else:
        training_pipeline(train_month=month, **params)
