# Data card for Green Taxi replay

[Documentation](../README.md) · [Model card](green-model-card.md) · [Field checks](data-contracts.md#green-taxi-training-data)

**Scope.** The historical benchmark uses monthly [NYC Taxi and Limousine Commission trip records](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page) for Green taxis. Each row describes a recorded trip. The local release lab generates six rows separately. The example owner `taxi-serving` maintains the replay contract and reviews changes to the training population.

## Historical sample

The [feature comparison](../experiments/pickup-time-feature-comparison.md) reads three Parquet files. The hashes below identify the exact local copies. Check them again after downloading or replacing a partition.

| Pickup month and use | Raw rows | Eligible replay rows | File SHA-256 |
| --- | ---: | ---: | --- |
| January 2023 training | 68,211 | 63,757 | `9f0e03dd7f8f94ecc15949cdbfd2a4e1fc9ebb41a11882215158c9fc95012e31` |
| February 2023 selection | 64,809 | 60,782 | `bcc2821d639197cbb09aeb8994121a7004f2a6568a64bf4839015db802f62743` |
| March 2023 holdout | 72,044 | 67,183 | `69ab2c3b515ad1dd686a8ac3375370b8a44b003d95d340655d94828db0681d9d` |

The target is drop-off time minus pickup time in minutes. The estimator sees the ordered zone pair and metered miles. We keep trips in the assigned pickup month with positive integer zones, duration from 1 through 60 minutes and distance above zero through 100 miles. Training and selection require the drop-off before the next month. The holdout allows later labels. Fit the route vocabulary on January only.

**Coverage limits.** These filters exclude long trips and rides with incomplete or implausible records. The March filter removes 4,861 rows. A trip can violate several rules. Local timestamps leave daylight-saving transitions ambiguous. Neither the month-end check nor successful parsing proves complete coverage. Results apply to recorded, eligible Green trips. Yellow trips, unfulfilled requests and future pickup forecasts need separate evidence.

**Handling.** Keep local timestamps, zone pairs, raw rows and per-trip outputs in the ignored data and output directories. A rare route and time can make a trip distinctive. Share aggregate counts and hashes for review. Avoid request bodies in logs. Delete unused local copies after reproduction and agree on retention and permitted reuse before sharing a dataset.

## Reproduce or update

Follow the [download instructions](../../module02/README.md#running-locally), then run the following from the repository root.

```bash
sha256sum module02/data/green_tripdata_2023-0[123].parquet
make compare-features
jq '.splits[] | {month, sha256, rows, replay_rows, violations}' module02/output/feature-comparison.json
```

If bytes, filtering or coverage change, preserve the old report, investigate the source and repeat the paired comparison on the revised splits. Record both cohorts before changing the benchmark.

## Synthetic release data

The [fixture generator](../../ci/green_fixture.py) creates two trips on the first day of each month. Durations are 10 and 15 minutes. It repeats one route and introduces an unseen pair in validation and holdout. This deliberately tiny example tests packaging, identity and HTTP behavior. It cannot measure representativeness, freshness or prediction quality.
