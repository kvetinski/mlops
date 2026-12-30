"""Measure two synthetic candidate releases separately from the repair commit."""

import json
import sys
from datetime import datetime
from pathlib import Path


def measure(report):
    good, bad, repair = (
        json.loads(row) for row in (report / "releases.jsonl").read_text().splitlines()
    )
    if (
        len({r["commit"] for r in (good, bad, repair)}) != 3
        or good["digest"] == bad["digest"]
        or (good["digest"], good["release"]) != (repair["digest"], repair["release"])
    ):
        raise ValueError("Expected distinct candidate commits and a stable repair")

    def analysis(release):
        path = report / f"{release['release']}-analysis.json"
        status = json.loads(path.read_text())["status"]
        return status["phase"], int(
            datetime.fromisoformat(status["completedAt"]).timestamp()
        )

    def verified(stage):
        return int((report / f"{stage}.verified").read_text())

    outcomes, completed = zip(analysis(good), analysis(bad), strict=True)
    if outcomes != ("Successful", "Failed"):
        raise ValueError("Unexpected analysis phase")
    times = [
        good["committedAt"],
        completed[0],
        verified("promoted"),
        bad["committedAt"],
        completed[1],
        verified("restored"),
        repair["committedAt"],
        verified("reconciled"),
    ]
    if times != sorted(times):
        raise ValueError("Invalid release timeline, check host and cluster clocks")
    return {
        "candidate_commits": [good["commit"], bad["commit"]],
        "repair_commit": repair["commit"],
        "failed_changes": outcomes.count("Failed"),
        "attempted_changes": len(outcomes),
        "promotion_lead_seconds": times[2] - times[0],
        "rejection_seconds": times[4] - times[3],
        "rollback_seconds": times[5] - times[4],
        "reconciliation_from_failure_seconds": times[7] - times[4],
    }


if __name__ == "__main__":
    print(json.dumps(measure(Path(sys.argv[1])), indent=2))
