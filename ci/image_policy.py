"""Issue local image signatures at build time and verify them before publishing."""

import argparse
import hashlib
import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from ci.workload import Workload, load


class ImagePolicy:
    """One trust root per disposable cluster. The platform lock serializes writes."""

    def __init__(self, state: Path) -> None:
        cluster = (state / "taxi-lab-control-plane.id").read_text().strip()
        if not re.fullmatch("[a-f0-9]{64}", cluster):
            raise ValueError("Invalid local cluster ID")
        self.key = state / "image-signing.key"
        self.audit = state / "audit" / cluster
        self.public = self.audit / "signer.pub"
        self.log = self.audit / "decisions.jsonl"

    def signer(self) -> Ed25519PrivateKey:
        if not self.audit.exists():
            self.audit.mkdir(mode=0o700, parents=True)
            key = Ed25519PrivateKey.generate()
            with self.key.open("xb") as out:
                os.fchmod(out.fileno(), 0o600)
                out.write(key.private_bytes_raw())
            self.public.write_bytes(key.public_key().public_bytes_raw())
        key = Ed25519PrivateKey.from_private_bytes(self.key.read_bytes())
        if self.public.read_bytes() != key.public_key().public_bytes_raw():
            raise ValueError("Signing key differs from the pinned key")
        return key

    def evaluate(
        self,
        action: str,
        namespace: str,
        spec: Workload,
        revision: str,
        commit: str = "",
    ) -> dict[str, dict[str, str]]:
        if not re.fullmatch("taxi-[a-z0-9-]{1,57}[a-z0-9]", namespace):
            raise ValueError("Invalid workload namespace")
        if not re.fullmatch("[0-9a-f]{40}(-dirty)?", revision):
            raise ValueError("Invalid source revision")
        image = f"{spec.repository}@{spec.digest}"
        subject = {
            "type": "taxi.local/image/v1",
            "namespace": namespace,
            "name": spec.name,
            "owner": spec.owner,
            "image": image,
            "model": spec.model.model_dump(),
            "revision": revision,
        }
        payload = json.dumps(subject, sort_keys=True, separators=(",", ":")).encode()
        identifier = hashlib.sha256(payload).hexdigest()
        signature = self.audit / f"{identifier}.sig"
        if action == "sign":
            signature.write_bytes(self.signer().sign(payload))
        elif action == "published":
            if not re.fullmatch("[0-9a-f]{40}", commit):
                raise ValueError("Invalid release commit")
        elif action not in {"verify", "revoked"}:
            raise ValueError("Unknown policy action")
        if action != "published" and commit:
            raise ValueError("Only a published release has a commit")

        event = {
            "time": datetime.now(UTC).isoformat(),
            "action": action,
            "release": spec.release,
            "statement": identifier,
            "subject": subject,
        }
        if commit:
            event["commit"] = commit
        event["decision"] = "deny"
        try:
            public = Ed25519PublicKey.from_public_bytes(self.public.read_bytes())
            public.verify(signature.read_bytes(), payload)
            event["decision"] = "revoke" if action == "revoked" else "allow"
        except (OSError, InvalidSignature, ValueError) as error:
            raise ValueError("Missing or invalid image signature") from error
        finally:
            if self.audit.is_dir():
                with self.log.open("a") as out:
                    print(json.dumps(event), file=out)
        return {"data": {identifier: f"{namespace}/{image}"}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["sign", "verify", "published", "revoked"])
    parser.add_argument("state", type=Path)
    parser.add_argument("namespace")
    parser.add_argument("workload", type=Path)
    parser.add_argument("revision")
    parser.add_argument("commit", nargs="?", default="")
    args = parser.parse_args()
    try:
        grant = ImagePolicy(args.state).evaluate(
            args.action, args.namespace, load(args.workload), args.revision, args.commit
        )
    except (ValueError, OSError) as error:
        parser.exit(1, f"Image policy failed: {error}\n")
    if args.action == "verify":
        print(json.dumps(grant))


if __name__ == "__main__":
    main()
