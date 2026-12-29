# What can we predict when the meter starts?

[Documentation](../README.md) / Experiments · [Prediction-time decision](../decisions/001-prediction-time-contract.md)

**Keep the current API for historical replay.** It requires the final drop-off zone and actual metered distance. A pickup-time forecast can use the pickup zone and local clock. It needs its own evaluation and acceptance criteria.

## What changed on the same rides?

The [experiment](../../module02/compare_features.py) fits three Random Forests on January 2023 Green Taxi rides. It fits each encoder only on January. All three use the [same settings](../../src/mlops_zoomcamp/config.py) as the Prefect flow, including 11 trees, depth 19 and seed 42. February is validation and March is the holdout. RMSE is in minutes. Lower is better.

| Model inputs | Eligible rides for training and scoring | February RMSE | March RMSE |
| --- | --- | ---: | ---: |
| Observed route pair and metered miles | Replay | 4.8783 | 5.0492 |
| Pickup zone, local hour and weekday | Same replay rides | 8.7129 | 8.9581 |
| Pickup zone, local hour and weekday | All eligible labeled pickups | 8.9555 | 9.2298 |

On the same 67,183 March rides, switching feature sets raised RMSE by **3.91 minutes**. The difference measures the combined change in available features and encoding for this model. It cannot tell us how much each feature contributed.

The paired comparison still selects rides using information from the end of the trip. For a pickup-time benchmark, use **9.23 minutes** on the broader population. This includes 2,201 additional March rides and the model also trained on more rides. It still excludes rides with missing or out-of-range duration labels. Performance on all pickup requests remains unknown.

## Which records were excluded?

The [green-v1 contract](../governance/data-contracts.md#green-taxi-training-data) defines the two populations. Both require a pickup in the assigned month, an eligible duration and a valid pickup zone. Replay also requires a valid drop-off zone and metered miles in `(0, 100]`. January and February use only labels available before the next month. March is scored after the labels arrive.

| 2023 file | Raw | Eligible pickups | Eligible replays | Wrong pickup month | Duration outside 1–60 | Label late | Zero miles | Over 100 miles |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| January | 68,211 | 65,938 | 63,757 | 4 | 2,265 | 16 | 3,350 | 37 |
| February | 64,809 | 62,545 | 60,782 | 26 | 2,235 | 12 | 2,857 | 40 |
| March | 72,044 | 69,384 | 67,183 | 9 | 2,652 | — | 3,382 | 55 |

Each rule counts failures across the raw file. A row may fail several rules. Use the raw count minus the eligible count for distinct exclusions. For example, 16 January rows ended after the training cutoff or exactly at it. Five of those were otherwise eligible pickups.

## Reproduce and inspect

Download the [three Green Taxi files](../../module02/README.md#running-locally), then run these commands from the repository root. The comparison requires no services. Its only experiment output is an ignored JSON file, separate from training matrices and packaged models.

```bash
make compare-features
sha256sum module02/output/feature-comparison.json
.venvs/green/bin/python -m pytest -q module02/tests/test_contract.py
```

The report records each input file's SHA-256, the source files, Python and package versions, platform, lockfile hash, model parameters, rule counts and full-precision metrics. Run the comparison twice and compare the hashes to check reproducibility. Changing the code, data or runtime can change the report hash even with identical scores.

[Module 2](../../module02/README.md) separately tunes a replay model and logs its data audit with the selected run. A fresh 15-trial experiment scored 4.8762 on February and 5.0554 on March. The original model's historical 5.5674 March score used different rows. Compare candidates on the same population before making a release decision.
