"""Compare two completed replays on the previous model's route cohorts."""

import argparse
import json
import math
from collections import defaultdict

from module02.release import MAX_SEGMENT_INCREASE
from module05.src.replay_store import connect

MIN_LABELS = 20


def compare_pairs(rows):
    """Each row contains one shared outcome, never a substituted or imputed label."""
    errors = defaultdict(list)
    pending = excluded = 0
    for known, baseline, candidate, delivered, actual in rows:
        if not delivered:
            pending += 1
            continue
        if actual is None:
            excluded += 1
            continue
        if not all(map(math.isfinite, (baseline, candidate, actual))):
            raise ValueError("Nonfinite replay value")
        pair = (baseline - actual, candidate - actual)
        errors["overall"].append(pair)
        errors["seen" if known else "unseen"].append(pair)

    segments = {}
    regressions = []
    for name in ("overall", "seen", "unseen"):
        values = errors[name]
        summary = {"labels": len(values)}
        if len(values) >= MIN_LABELS and not pending:
            before, after = [
                math.sqrt(math.fsum(x * x for x in column) / len(values))
                for column in zip(*values, strict=True)
            ]
            summary.update(previous=before, candidate=after, change=after - before)
            if after > before + MAX_SEGMENT_INCREASE:
                regressions.append(name)
        segments[name] = summary
    state = "clear"
    if pending or any(s["labels"] < MIN_LABELS for s in segments.values()):
        state = "insufficient"
    if regressions:
        state = "regression"
    return dict(
        status=state,
        segments=segments,
        regressions=regressions,
        pending=pending,
        excluded=excluded,
        tolerance_minutes=MAX_SEGMENT_INCREASE,
    )


def compare_runs(conn, previous, candidate):
    if previous == candidate:
        raise ValueError("Choose two different runs")
    pair = conn.execute(
        """SELECT count(*), count(distinct dataset_id), count(distinct contract)
           FROM replay_v1.runs WHERE run_id IN (%s, %s)""",
        (previous, candidate),
    ).fetchone()
    if pair != (2, 1, 1):
        raise ValueError("Expected two runs on the same dataset and contract")
    # A full join makes missing predictions visible even when counts happen to match.
    result = conn.execute(
        """WITH attempts AS (
               SELECT p.*, o.available_at, o.actual
               FROM replay_v1.predictions p LEFT JOIN replay_v1.outcomes o USING (run_id,ride_id)
               WHERE run_id IN (%s,%s) AND day >= DATE '2024-03-01' AND day < DATE '2024-04-01'
           )
           SELECT a.seen, a.predicted, b.predicted, a.available_at, b.available_at, a.actual, b.actual
           FROM (SELECT * FROM attempts WHERE run_id=%s) a
           FULL JOIN (SELECT * FROM attempts WHERE run_id=%s) b USING (ride_id, day)""",
        (previous, candidate, previous, candidate),
    )

    def pairs():
        for seen, old, new, at, other_at, actual, other_actual in result:
            if old is None or new is None:
                raise ValueError("Unpaired rides")
            if at and other_at and (actual != other_actual or at != other_at):
                raise ValueError("Outcome mismatch")
            yield seen, old, new, bool(at and other_at), actual

    return compare_pairs(pairs())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--previous", required=True)
    parser.add_argument("--candidate", required=True)
    args = parser.parse_args()
    with connect() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        report = compare_runs(conn, args.previous, args.candidate)
    print(
        json.dumps(
            {"previous_run": args.previous, "candidate_run": args.candidate, **report},
            indent=2,
            allow_nan=False,
        )
    )
    if report["status"] == "regression":
        raise SystemExit(1)
    if report["status"] == "insufficient":
        raise SystemExit(2)


if __name__ == "__main__":
    main()
