"""Validate the taxi.local/v1 release contract before rendering or publishing."""

import argparse
import json
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Literal, Self

from cronsim import CronSim, CronSimError
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    TypeAdapter,
    field_validator,
    model_validator,
)

ROOT = Path(__file__).resolve().parents[1]
CHART = ROOT / "infrastructure/delivery/chart"
Slug = Annotated[str, Field(pattern=r"^[a-z][a-z0-9]*(-[a-z0-9]+)*$", max_length=52)]
# An explicit registry, optional port and lowercase repository path, with no tag.
HOST = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
REPOSITORY = rf"^(?:localhost|{HOST}(?:\.{HOST})+)(?::[1-9][0-9]{{0,4}})?(?:/[a-z0-9]+(?:[._-][a-z0-9]+)*)+$"


class Contract(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)


class Model(Contract):
    name: Slug
    version: str = Field(pattern=r"^[1-9][0-9]*$", max_length=32)
    sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    contract: str = Field(pattern=r"^[a-z][a-z0-9-]*-v[1-9][0-9]*$", max_length=63)


class Capacity(Contract):
    cpuMillis: int = Field(gt=0, le=2**31 - 1)
    memoryMiB: int = Field(gt=0, le=2**31 - 1)


class Resources(Contract):
    requests: Capacity
    limits: Capacity

    @model_validator(mode="after")
    def fits(self) -> Self:
        if (
            self.requests.cpuMillis > self.limits.cpuMillis
            or self.requests.memoryMiB > self.limits.memoryMiB
        ):
            raise ValueError("CPU and memory requests must fit within limits")
        return self


class Telemetry(Contract):
    logs: Literal["json"]
    traces: Literal["trace_id"]


class OnlineTelemetry(Telemetry):
    metrics: Literal["prometheus"]


class BatchTelemetry(Telemetry):
    metrics: Literal["completion-event"]


class SecretRef(Contract):
    name: Slug
    key: str = Field(pattern=r"^[a-zA-Z0-9_-][a-zA-Z0-9_.-]*$", max_length=253)


SecretEnv = Annotated[str, Field(pattern=r"^WORKLOAD_[A-Z][A-Z0-9_]*$", max_length=64)]


class Release(Contract):
    apiVersion: Literal["taxi.local/v1"]
    name: Slug
    owner: Slug
    runbook: str = Field(pattern=r"^docs/operations/runbooks/[a-z0-9-]+\.md$")
    repository: str = Field(pattern=REPOSITORY, max_length=255)
    digest: str = Field(pattern=r"^sha256:[a-f0-9]{64}$")
    release: str = Field(pattern=r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$")
    model: Model
    resources: Resources
    secretRefs: dict[SecretEnv, SecretRef] = Field(default_factory=dict, max_length=16)

    @field_validator("runbook")
    @classmethod
    def runbook_exists(cls, value: str) -> str:
        path = ROOT / value
        if not path.is_file() or not path.resolve().is_relative_to(
            ROOT / "docs/operations/runbooks"
        ):
            raise ValueError("Expected a runbook in this checkout")
        return value

    @field_validator("repository")
    @classmethod
    def valid_port(cls, value: str) -> str:
        _, _, port = value.split("/", 1)[0].partition(":")
        if port and int(port) > 65535:
            raise ValueError("Invalid registry port")
        return value


class Canary(Contract):
    strategy: Literal["canary"]
    weightPercent: int = Field(ge=1, le=50)
    minReplicas: int = Field(ge=2)
    maxReplicas: int = Field(ge=2, le=2**31 - 1)
    targetCPU: int = Field(ge=1, le=100)
    minRequests: int = Field(ge=100, le=2**31 - 1)
    minGoodPercent: int = Field(ge=99, le=100)

    @model_validator(mode="after")
    def replica_range(self) -> Self:
        if self.maxReplicas < self.minReplicas:
            raise ValueError("maxReplicas must cover minReplicas")
        if self.minReplicas * self.weightPercent < 100:
            raise ValueError("Canary must have at least one replica at minimum scale")
        return self


class Schedule(Contract):
    cron: str = Field(max_length=128)
    timeZone: Literal["Etc/UTC"]
    concurrencyPolicy: Literal["Forbid"]
    suspend: bool
    activeDeadlineSeconds: int = Field(gt=0, le=86400)
    backoffLimit: int = Field(ge=0, le=3)

    @field_validator("cron")
    @classmethod
    def valid_schedule(cls, value: str) -> str:
        # Kubernetes uses five fields and Sunday=0. Exclude CronSim's extra syntax.
        parts = value.split(" ")
        if len(parts) != 5 or not all(
            re.fullmatch(r"(?:\*|[0-9]+(?:-[0-9]+)?)(?:/[1-9][0-9]*)?", item)
            for item in parts
        ):
            raise ValueError(
                "Expected five UTC cron fields using numbers, *, ranges or steps"
            )
        if any(int(day) > 6 for day in re.findall(r"[0-9]+", parts[-1].split("/")[0])):
            raise ValueError("Day of week must be 0 to 6")
        try:
            next(CronSim(value, datetime(2024, 1, 1, tzinfo=UTC)))
        except (CronSimError, StopIteration, OverflowError) as exc:
            raise ValueError("Invalid cron schedule") from exc
        return value


class Online(Release):
    kind: Literal["online"]
    telemetry: OnlineTelemetry
    rollout: Canary


class Batch(Release):
    kind: Literal["batch"]
    dataClaim: Slug | None = None
    telemetry: BatchTelemetry
    args: list[Annotated[str, Field(min_length=1, max_length=1024)]] = Field(
        max_length=64
    )
    schedule: Schedule


Workload = Annotated[Online | Batch, Field(discriminator="kind")]
V1 = TypeAdapter(Workload, config=ConfigDict(hide_input_in_errors=True))


def unique_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"Duplicate field {key!r}")
        result[key] = value
    return result


def load(path: Path) -> Workload:
    data = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=unique_keys)
    return V1.validate_python(data)


def check_catalog(directory: Path) -> list[Workload]:
    files = sorted(directory.rglob("*.json"))
    if not files:
        raise ValueError(f"No workload JSON files in {directory}")
    workloads = []
    names = set()
    for path in files:
        try:
            spec = load(path)
            if spec.name in names or spec.name != path.stem:
                raise ValueError(
                    "Workload names must be unique and match the file stem"
                )
        except ValueError as exc:
            raise ValueError(f"{path}: {exc}") from exc
        names.add(spec.name)
        workloads.append(spec)
    return workloads


def bind_green(fixture: Path, digest: str, release: str) -> Online:
    """Resolve local build outputs without overriding the reviewed model or policy."""
    spec = load(ROOT / "workloads/green.json")
    if (
        not isinstance(spec, Online)
        or spec.name != "green"
        or spec.repository != "localhost:5001/taxi/green"
    ):
        raise ValueError("Green publisher expects the local Green online workload")
    build = json.loads(fixture.read_text(), object_pairs_hook=unique_keys)
    if not isinstance(build, dict):
        raise ValueError("Expected the fixture to be a JSON object")
    model = Model.model_validate(build.get("model"))
    if model.model_dump(exclude={"sha256"}) != spec.model.model_dump(
        exclude={"sha256"}
    ):
        raise ValueError("Packaged model name, version or contract differs from Green")
    return Online.model_validate(
        {**spec.model_dump(), "model": model, "digest": digest, "release": release}
    )


def render(spec: Workload) -> str:
    return subprocess.run(
        ["helm", "template", spec.name, str(CHART), "-f", "-"],
        input=spec.model_dump_json(),
        text=True,
        stdout=subprocess.PIPE,
        check=True,
    ).stdout


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True, dest="command")
    commands.add_parser("schema")
    check = commands.add_parser("check")
    check.add_argument("path", type=Path, nargs="?", default=ROOT / "workloads")
    check.add_argument("--helm", action="store_true", help="also render each release")
    commands.add_parser("render").add_argument("path", type=Path)
    bind = commands.add_parser("bind-green")
    bind.add_argument("path", type=Path, help="build fixture JSON")
    bind.add_argument("digest")
    bind.add_argument("release")
    args = parser.parse_args()
    try:
        if args.command == "schema":
            print(json.dumps(V1.json_schema(), indent=2))
        elif args.command == "bind-green":
            print(
                bind_green(args.path, args.digest, args.release).model_dump_json(
                    indent=2
                )
            )
        elif args.command == "render":
            sys.stdout.write(render(load(args.path)))
        else:
            specs = (
                check_catalog(args.path) if args.path.is_dir() else [load(args.path)]
            )
            for spec in specs:
                if args.helm:
                    render(spec)
                print(f"OK {spec.apiVersion} {spec.kind} {spec.name} ({spec.owner})")
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"{args.path}: {exc}\n")


if __name__ == "__main__":
    main()
