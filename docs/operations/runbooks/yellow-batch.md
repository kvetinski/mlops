# Run the Yellow Taxi batch workload

[Documentation](../../README.md) · [Release specification](../../../workloads/yellow.json) · [Batch contract](../../governance/data-contracts.md#yellow-taxi-batch)

The example owner `taxi-analytics` runs a fixed January 2023 replay. Keep its CronJob suspended. A monthly trigger would rescore the same partition. The exercise uses the verified course model and four synthetic trips. It needs no AWS credentials or access to the shared object store.

## Replay a partition

Start at the repository root with the [Green lab prerequisites](green-rollout.md#start-the-lab). Run one operation at a time. If Green is already healthy in this lab, skip the first command.

```bash
make green-up
make yellow-check
```

The [drill](../../../module06/scripts/check_cluster.sh) runs the shared conformance suite, checks the pinned [course model](../../../module06/homework/model.sha256) and builds the Module 6 image. The first run may download the model. The drill replaces the example digest in a local copy of the declaration with the digest returned by the lab registry. It signs and verifies the release for `taxi-yellow` and checks that `taxi-green` denies the same image. It applies the CronJob directly. Argo CD continues to manage Green.

The batch Pod and a temporary transfer Pod share a dedicated 128 MiB claim named `yellow-lab-data`. The transfer Pod copies the fixture into `/data/in/2023-01.parquet` and reads back the output and manifest under `/data/out/`. Both Pods can write the whole claim. Use only synthetic data here.

The drill starts four manual Jobs in sequence from the installed template. A failed Job in the third step is expected.

| Job | Evidence of success |
| --- | --- |
| Score | Two eligible rides, IDs `2023/01_0` and `2023/01_1`. The [host check](../../../module06/scripts/check_output.py) computes both predictions from independent feature records with the pinned model. Their sum rounds to 36.2773 minutes. |
| Retry | Both Parquet and manifest match the first run byte for byte. |
| Mismatch | Setting the expected model version to `999` fails at the scoring stage. The previous output and manifest remain unchanged. |
| Verify | The scorer checks the partition, model identity, producer and output without loading the pickle. All four events have distinct trace IDs. Green reports the same model before and after the drill. |

## Diagnose and recover

The printed `build/yellow.*/` directory contains the bound declaration, applied template, claim UID, input, output, manifest, Job records, logs and completion events. Match the digest in `manifest.json` to `yellow.json` and the [local signing record](workload-security.md#trace-a-release). Preserve the directory before retrying.

```bash
build/platform/bin/kubectl --kubeconfig build/platform/kubeconfig \
  --context kind-taxi-lab -n taxi-yellow get cronjob,job,pod,pvc
build/platform/bin/kubectl --kubeconfig build/platform/kubeconfig \
  --context kind-taxi-lab -n taxi-yellow get events --sort-by=.lastTimestamp
```

Keep scheduling suspended. Inspect any active Job and wait for it to finish before retrying. If the input differs or the output fails verification, stop consumption and preserve the files. Restore the last reviewed scorer and declaration together, then rerun `make yellow-check` against the same fixture. The script refuses an unfamiliar claim or CronJob. For a changed fixture, preserve anything needed from **all** namespaces before rebuilding the lab.

On success, the Jobs and transfer Pod are deleted. The suspended CronJob and claim remain for another run. `make platform-down` destroys the entire [disposable lab](local-platform.md), including the claim and the platform databases. Local evidence under `build/` remains.

## Check a contract migration

Run the [compatibility check](../../../module06/scripts/check_migration.sh) with Git, tar, Helm, jq and the project Python environments. The command sets up the environments and checks the model. It needs commit `058a35d` in local Git history. A shallow clone may lack this commit. No cluster is required.

```bash
make yellow-migration
```

The drill extracts the baseline into `build/migration.*/` and uses the same dependencies, model and fixture for each CLI. The release digest here comes from the example declaration. Only the cluster drill tests the deployed image.

| Change | Compatibility and rollout order |
| --- | --- |
| Optional batch `dataClaim` in `taxi.local/v1` | The new renderer produces byte-identical resources for the previous Green and batch examples. The old validator rejects the extra key. Upgrade validators and chart to 0.3.0 before submitting the field. Before downgrading, suspend and drain affected jobs and restore the previous declarations. A scorer expecting `/data` needs its mount. |
| Optional `producer` in manifest schema 1 | The new verifier accepts the old manifest and still checks the expected model hash. The previous verifier reads the new manifest and ignores the extra object. Both scorers produce identical Parquet. Deploy readers first and keep the field optional while old writers remain. Legacy files cannot establish image identity. |
