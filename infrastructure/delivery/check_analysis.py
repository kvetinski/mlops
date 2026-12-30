"""Run the rendered canary query through promtool without a Kubernetes cluster."""

import subprocess
from pathlib import Path

import yaml


def series(revision: str, outcome: str, count: int) -> dict:
    return {
        "series": f'taxi_prediction_slo_total{{job="green",revision="{revision}",outcome="{outcome}"}}',
        "values": f"0 0 {count}x6",
    }


def main():
    chart = Path(__file__).parent / "chart"
    rendered = subprocess.check_output(
        [
            "helm",
            "template",
            "green",
            str(chart),
            "--set-string",
            "release=test,digest=sha256:" + "a" * 64,
            "--show-only",
            "templates/analysis.yaml",
        ],
        text=True,
    )
    metric = yaml.safe_load(rendered)["spec"]["metrics"][0]
    query = metric["provider"]["prometheus"]["query"].replace(
        "{{args.revision}}", "new"
    )
    cases = [
        ("No candidate samples", [], 0),
        ("Insufficient volume", [series("new", "good", 10)], 0),
        (
            "Budget boundary",
            [series("new", "good", 99), series("new", "error", 1)],
            0.99,
        ),
        (
            "Slow and failed",
            [
                series("new", "good", 98),
                series("new", "error", 1),
                series("new", "slow", 1),
            ],
            0.98,
        ),
        ("Missing numerator", [series("new", "error", 100)], 0),
        ("Healthy candidate", [series("new", "good", 100)], 1),
    ]
    tests = [
        {
            "name": name,
            "interval": "5s",
            "input_series": [series("stable", "good", 10000), *samples],
            "promql_expr_test": [
                {
                    "expr": query,
                    "eval_time": "40s",
                    "exp_samples": [{"labels": "{}", "value": expected}],
                }
            ],
        }
        for name, samples, expected in cases
    ]
    subprocess.run(
        [
            "docker",
            "run",
            "--rm",
            "-i",
            "--network",
            "none",
            "--entrypoint",
            "promtool",
            "prom/prometheus:v3.5.0",
            "test",
            "rules",
            "/dev/stdin",
        ],
        input=yaml.safe_dump({"evaluation_interval": "5s", "tests": tests}),
        text=True,
        check=True,
    )


if __name__ == "__main__":
    main()
