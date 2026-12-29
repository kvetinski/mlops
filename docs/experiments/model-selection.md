# Does tuning improve Green Taxi replay on unseen routes?

[Documentation](../README.md) / Experiments · [Training](../../module02/README.md#tune-and-register) · [Release procedure](../operations/runbooks/model-rollback.md)

The tuned model improved overall March 2023 RMSE by **0.0111 minutes**. On the 2,828 trips whose routes were absent from training, RMSE **increased by 0.0124 minutes**. The larger finding is the gap between routes. The tuned model's error on unseen routes was more than twice its error on familiar ones.

## Comparison design

Both models used the same 63,757 January 2023 training rides, 5,044 encoded features, [replay filters](../governance/data-contracts.md#green-taxi-training-data), scikit-learn 1.6.1 and seed 42. A route is the ordered pickup and drop-off zone pair. Membership is determined from eligible January trips before scoring either model. A new pair has no active route column, leaving distance as the only active feature.

In an isolated registry, the first study supplied a one-trial champion. The 15-trial study included that same initial draw. Each study fit only on January and ranked trials by February RMSE.

| Version in this experiment | Trials | Trees | Max depth | Min samples per leaf | Min samples to split |
| --- | ---: | ---: | ---: | ---: | ---: |
| Champion v1 | 1 | 43 | 13 | 4 | 7 |
| Candidate v2 | 15 | 40 | 15 | 2 | 3 |

## Results

Each row compares the same trips. RMSE is in minutes. Smaller values indicate lower error.

| Period | Route group | Trips | Champion | Candidate |
| --- | --- | ---: | ---: | ---: |
| February 2023 · validation | All | 60,782 | 4.8912 | 4.8762 |
| | Seen | 58,061 | 4.6297 | 4.6145 |
| | Unseen | 2,721 | 8.7773 | 8.7626 |
| March 2023 · holdout | All | 67,183 | 5.0665 | 5.0554 |
| | Seen | 64,355 | 4.7617 | 4.7483 |
| | Unseen | 2,828 | 9.6866 | 9.6990 |
| March 2024 · later sample | All | 53,258 | 4.8695 | 4.8671 |
| | Seen | 51,525 | 4.6694 | 4.6680 |
| | Unseen | 1,733 | 8.9693 | 8.9522 |

The candidate passed the [February release rules](../operations/runbooks/model-rollback.md#compare-and-promote). Reversing the comparison after promotion rejected the old champion because overall validation error rose. A deliberate rollback restored v1. Neither March sample influences the automated gate. The small differences come from one seed and a few months of historical data. They do not establish a reliable improvement on unseen routes or at pickup.

## Reproduce the comparison

1. Follow [local setup and preprocessing](../../module02/README.md#running-locally). Use a new model name, for example `export TAXI_MODEL_NAME=green-replay-check`, in the training and release shell.
2. Run `python module02/hpo.py --trials 1`. Use its printed study ID to [select and register](../../module02/README.md#tune-and-register) v1. Bootstrap v1 as champion.
3. Run `python module02/hpo.py --trials 15` and repeat selection and registration using the new ID. Verify v2 on the March holdout.
4. To include the later sample, supply the [March 2024 source file](../../module05/README.md). Omit the optional argument for 2023 only.

```bash
TAXI_MODEL_VERSION=2 python module02/verify_model.py
python -m module02.release compare --candidate 2 \
  --march-2024 module05/data/green_tripdata_2024-03.parquet
```

The printed evaluation run contains `evaluation.json` with file hashes, versions, counts, full-precision scores, limits and rejection reasons. Registry version numbers are local to each model name.

## Historical cross-check

The original course package had 5,702 columns and a separate encoder. Replaying it under its matching scikit-learn 1.6.1 runtime reproduced the earlier unseen-route gap. This check retained durations from 1 through 60 minutes and finite positive distance, without the current upper distance and partition cutoffs. It used the original encoder's route vocabulary. These populations differ from the comparison above.

| Period | Seen trips | Seen RMSE | Unseen trips | Unseen RMSE |
| --- | ---: | ---: | ---: | ---: |
| February 2023 | 58,275 | 4.6296 | 2,572 | 8.8723 |
| March 2023 | 64,584 | 4.7704 | 2,661 | 9.7848 |
| March 2024 | 51,661 | 4.6686 | 1,620 | 9.1745 |
