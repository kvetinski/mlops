"""Bind the tested Docker image, integration results and CycloneDX inventory."""

import argparse
import hashlib
import json
import os
import subprocess
from pathlib import Path

FILES = ("image.tar", "sbom.cdx.json", "integration.json")
SOURCES = (
    "pyproject.toml",
    "uv.lock",
    "module06/Dockerfile.batch",
    "module06/scripts/build_image.sh",
    "module06/homework/model.sha256",
    "module06/homework/batch.py",
    "src/mlops_zoomcamp/__init__.py",
    "src/mlops_zoomcamp/trips.py",
    "src/mlops_zoomcamp/telemetry.py",
    "src/mlops_zoomcamp/yellow_batch.py",
)


def sha(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def inventory(bom, requirements, manifest):
    """Compare installed Python distributions under /workspace/.venv with uv."""
    from packaging.requirements import Requirement
    from packaging.utils import canonicalize_name

    if (
        bom["bomFormat"] != "CycloneDX"
        or bom["metadata"]["component"]["version"] != manifest
    ):
        raise ValueError("SBOM does not describe the exported manifest")
    expected = set()
    for line in requirements.splitlines():
        req = Requirement(line)
        if req.marker is None or req.marker.evaluate():
            expected.add(f"{canonicalize_name(req.name)}{req.specifier}")
    actual = set()
    for component in bom["components"]:
        if not component.get("purl", "").startswith("pkg:pypi/"):
            continue
        if any(
            p["name"].startswith("syft:location:")
            and p["name"].endswith(":path")
            and p["value"].startswith("/workspace/.venv/")
            for p in component.get("properties", [])
        ):
            actual.add(
                f"{canonicalize_name(component['name'])}=={component['version']}"
            )
    if not expected or actual != expected:
        raise ValueError(
            f"Runtime differs from lock. Missing {sorted(expected - actual)}, "
            f"unexpected {sorted(actual - expected)}"
        )
    return sorted(actual)


def identity(directory):
    raw = subprocess.check_output(
        ["skopeo", "inspect", "--raw", f"oci-archive:{directory}/image.tar"]
    )
    return "sha256:" + hashlib.sha256(raw).hexdigest(), json.loads(raw)["config"][
        "digest"
    ]


def inputs():
    return {path: sha(Path(path)) for path in SOURCES}


def create(directory, requirements):
    manifest, config = identity(directory)
    result = json.loads((directory / "integration.json").read_text())
    if result["image_id"] != config:
        raise ValueError("Exported image differs from the tested image")
    model = Path("module06/homework/model.sha256").read_text().split()[0]
    for key, rows in (("fixture", 2), ("empty", 0)):
        test = result[key]
        if (
            test["model"]["sha256"] != model
            or test["output"]["rows"] != rows
            or test["contract"] != "yellow-duration-v1"
            or test["sources"]
            != {
                name: sha(Path("src/mlops_zoomcamp") / name)
                for name in ("trips.py", "yellow_batch.py")
            }
        ):
            raise ValueError(f"Unexpected {key} model, code, contract or row count")
    packages = inventory(
        json.loads((directory / "sbom.cdx.json").read_text()),
        requirements.read_text(),
        manifest,
    )
    record = {
        "schema": 1,
        "manifest": manifest,
        "image_id": config,
        "revision": subprocess.check_output(
            ["git", "rev-parse", "HEAD"], text=True
        ).strip(),
        "dirty": bool(subprocess.check_output(["git", "status", "--porcelain"])),
        "run_id": os.getenv("GITHUB_RUN_ID"),
        "model_sha256": model,
        "inputs": inputs(),
        "files": {name: sha(directory / name) for name in FILES},
        "locked_runtime": packages,
    }
    (directory / "provenance.json").write_text(
        json.dumps(record, indent=2, sort_keys=True) + "\n"
    )
    print(f"Matched {len(packages)} locked Python packages in the container")


def verify(directory, proof):
    path = directory / "provenance.json"
    if sha(path) != proof:
        raise ValueError("Provenance differs from the build job")
    record = json.loads(path.read_text())
    if record["schema"] != 1 or record["inputs"] != inputs():
        raise ValueError("Build inputs changed")
    if os.getenv("GITHUB_ACTIONS") == "true" and (
        record["dirty"]
        or record["revision"] != os.environ["GITHUB_SHA"]
        or record["run_id"] != os.environ["GITHUB_RUN_ID"]
    ):
        raise ValueError("Expected a clean checkout of this workflow revision and run")
    for name in FILES:
        if record["files"][name] != sha(directory / name):
            raise ValueError(f"{name} differs from the build job")
    if identity(directory) != (record["manifest"], record["image_id"]):
        raise ValueError("Image identity changed")
    print(f"Verified {record['manifest']}")


def approved(reviews, actor):
    return any(
        item["state"] == "approved"
        and item["user"]["type"] == "User"
        and item["user"]["login"].casefold() != actor.casefold()
        and any(env["name"] == "batch-release" for env in item["environments"])
        for item in reviews
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="mode", required=True)
    build = sub.add_parser("create")
    build.add_argument("directory", type=Path)
    build.add_argument("requirements", type=Path)
    check = sub.add_parser("verify")
    check.add_argument("directory", type=Path)
    check.add_argument("proof")
    check.add_argument("--reviews", type=Path)
    args = parser.parse_args()
    if args.mode == "create":
        create(args.directory, args.requirements)
    else:
        verify(args.directory, args.proof)
        if args.reviews and not approved(
            json.loads(args.reviews.read_text()), os.environ["GITHUB_ACTOR"]
        ):
            raise SystemExit("Missing independent batch-release approval")
