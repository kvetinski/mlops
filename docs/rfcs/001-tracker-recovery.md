# RFC 001 · Restore tracking state before resuming writes

[Documentation](../README.md) · [Runbook](../operations/runbooks/tracker-recovery.md) · [Capacity and results](../experiments/platform-recovery.md) · [Threat model](../governance/threat-model.md)

**Status** — Proposed for shared use. The local prototype covers synthetic data on one node. Platform maintainers own the recovery procedure. Training and serving owners review data loss, downtime and release implications before any shared deployment.

## Decision requested

Adopt a coordinated recovery point for MLflow metadata and artifacts. Require an isolated restore and a client read and write before accepting a backup as usable. Keep Green serving its packaged model during tracking outages. Pause training, model promotion and artifact-dependent backfills until the tracker passes verification.

The current [verification Job](../../infrastructure/platform/verify.py) checks a previous run against the same volumes. The lab loses those volumes when the node is removed. Restoring just PostgreSQL can bring back a run that points to a missing object. Restoring just MinIO leaves artifact bytes without corresponding tracking history.

## Scope and alternatives

| Option | Benefit | Cost or failure mode | Decision |
| --- | --- | --- | --- |
| Restart services on retained claims | Fast response to a stopped process | Cannot recover deleted or inconsistent data | Keep for transient dependency failures |
| Stop writers and copy both stores to a single checkpoint | Simple consistency boundary and exact comparison in an idle lab | Interrupts tracking and requires temporary storage for a second tracker | Exercise now with synthetic markers |
| Continuous database recovery plus versioned objects and a common checkpoint ledger | Shorter write pauses and a choice of recovery times | Requires an independent storage location, version reconciliation, retention budget and operating ownership | Evaluate before accepting real workloads |

The [prototype](../../infrastructure/platform/recovery.py) stops the single MLflow writer under the lab lock, dumps PostgreSQL, exports the marker bucket, and resumes the source. A later write creates a known recovery gap. Restore uses new Secrets, new claims, the same image digests and namespace-local service discovery. Each marker is checked against its run ID. A new write proves the restored service functions. The source stays authoritative throughout.

The disposable registry, signing key, in-cluster Git, observability history, Yellow volume, module experiments and Prefect state are outside this recovery point. Yellow can recreate the synthetic partition from its pinned inputs. A real workload needs its own durable source and replay policy. Keep releases frozen if the trusted signer or approved image cannot be recovered.

## Acceptance criteria

These are proposed lab objectives on a warm host. They bound feedback during a short rehearsal. No external service commitments have been made.

| Objective | Target | Measurement |
| --- | --- | --- |
| Restore time (RTO) | At most 240 seconds | From starting restore, including checksum checks and provisioning, through a verified read and new write on the independent tracker. Excludes infrastructure bootstrap and traffic cutover. |
| Recovery point (RPO) | At most 60 seconds old and at most one missing marker | Time from the quiesced checkpoint to simulated loss at restore start. Compare the restored objects and database to the saved inventory, then to the source. Only the single deliberately later write may differ. |
| Dependency recovery | At most 120 seconds and all 100 Green predictions correct | From starting MinIO interruption through detected failure, restart, a fresh healthy probe and a successful read and write through the original tracker. |
| Evidence quality | Every series present with no gap above eight seconds | Keep raw five-second probes, record both volume identities, compare checksums, and retain release and recovery timestamps. Reject unknown changes and partial matches. |

The restore gets twice the dependency budget because it provisions both stores and a tracker. The one-minute objective tests whether the writer can restart and accept a later change promptly. A manual backup cannot guarantee a maximum checkpoint age between drills. The measured write pause is a cost even when the restore meets its target.

## Migration and deprecation

1. **Inventory and prepare.** The platform owner inventories writers, object prefixes, retention commitments, model aliases, release digests and credential dependencies. Workload owners identify replayable inputs and agree on loss and downtime limits. Keep the old endpoint and backup path available. Reject a shared cutover until all state has an owner and an independent backup location.
2. **Run in parallel.** Extend the marker-only exporter to reconcile the full supported inventory, including registered versions and aliases. Add monitored backups, access controls, an independently verified backup manifest, encryption and tested key recovery. Restore into an isolated environment twice, including once after simulated node loss. Require matched metadata, object hashes, representative model predictions and an approved capacity budget. The local results cover only the marker case.
3. **Cut over under a write freeze.** Stop all writer paths, drain jobs, capture a final checkpoint and compare the restored inventory to the frozen source. The tracking owner directs read-only smoke traffic to the new endpoint. Resume a single writer only after release owners verify the expected aliases and artifacts. Keep the old store read-only. Never allow two independent writers.
4. **Roll back on any discrepancy or missed target.** Before new writes, route clients back to the intact source, verify the last marker and reopen writes. After new writes, freeze both sides, inventory and reconcile the delta, and obtain tracking-owner approval for any loss before redirecting. Rehearse this branch before migrating a shared tracker.
5. **Retire deliberately.** Announce the old endpoint's retirement at least 30 days ahead. Require two successful scheduled restores, a tested reversal, zero old-endpoint clients for 14 days and workload-owner sign-off. Extend the window on a failed gate. Revoke old access and remove the old endpoint only after the final export passes retention review. Keep `make platform-verify` as the lower-cost service check.

For this synthetic lab, review and remove local snapshots within seven days. This is a proposed manual retention period. The lab does not schedule backups or deletion. A shared deployment needs a separate retention agreement for data, audit records and recovery keys.

## Open decisions

- How long can training wait during a freeze, and which writes can be replayed without changing model identity?
- Which independent failure domain holds backups, keys and release evidence, and who can authorize restore and deletion?
- At what measured database size, artifact count or write rate should the team switch to continuous recovery? Repeat the sizing exercise with representative data before setting that threshold.
