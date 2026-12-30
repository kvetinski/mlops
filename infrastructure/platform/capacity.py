"""Calculate requested CPU, memory and storage from the single-node lab inputs."""

import json
from collections import Counter
from pathlib import Path

import yaml

BASE = Path(__file__).resolve().parent
DELIVERY = BASE.parent / "delivery"
WORKLOADS = BASE.parents[1] / "workloads"


def load(path):
    return yaml.safe_load(path.read_text())


def requests(spec):
    # These manifests use integer millicores and MiB, with no restartable init containers.
    def quantities(container):
        req = container["resources"]["requests"]
        if not req["cpu"].endswith("m") or not req["memory"].endswith("Mi"):
            raise ValueError("Expected millicores and MiB")
        return Counter(
            cpuMillis=int(req["cpu"][:-1]), memoryMiB=int(req["memory"][:-2])
        )

    total = Counter()
    for container in spec["containers"]:
        total.update(quantities(container))
    for init in spec.get("initContainers", []):
        total |= quantities(init)
    return total


def scenarios():
    manifests = BASE / "manifests"
    shared = Counter()
    tracker = Counter()
    for file in load(manifests / "kustomization.yaml")["resources"]:
        for obj in yaml.safe_load_all((manifests / file).read_text()):
            if obj["kind"] == "Deployment":
                spec = obj["spec"]
                if spec["replicas"] != 1:
                    raise ValueError("Update the model for replicated services")
                row = requests(spec["template"]["spec"])
            elif obj["kind"] == "PersistentVolumeClaim":
                storage = obj["spec"]["resources"]["requests"]["storage"]
                if not storage.endswith("Gi"):
                    raise ValueError("Expected a GiB claim")
                row = Counter(storageMiB=int(storage[:-2]) * 1024)
            else:
                continue
            shared += row
            if obj["metadata"]["namespace"] == "taxi-platform":
                tracker += row
    green = load(WORKLOADS / "green.json")
    yellow = load(WORKLOADS / "yellow.json")
    api = Counter(green["resources"]["requests"])
    job = Counter(yellow["resources"]["requests"])
    client = requests(load(DELIVERY / "client.yaml")["spec"])
    helper = requests(load(BASE / "verify.yaml")["spec"]["template"]["spec"])
    idle = shared + Counter(storageMiB=128)
    surge = idle.copy()
    for _ in range(green["rollout"]["minReplicas"]):
        idle += api
    for _ in range(green["rollout"]["maxReplicas"] + 1):
        surge += api
    return {
        "shared": shared,
        "steady": idle,
        "yellow_replay": idle + job + job,
        "green_surge": surge + client,
        "restore": idle + client + tracker + helper + helper,
    }


if __name__ == "__main__":
    print(json.dumps(scenarios(), indent=2))
