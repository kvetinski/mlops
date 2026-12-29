import argparse
from pathlib import Path

from mlops_zoomcamp.yellow_batch import print_summary, score_partition, write_local

BASE_DIR = Path(__file__).resolve().parent


def main(year: int, month: int):
    partition = f"yellow_tripdata_{year:04d}-{month:02d}"
    manifest = score_partition(
        year,
        month,
        str(BASE_DIR / "data" / f"{partition}.parquet"),
        str(BASE_DIR / "output" / f"{partition}_predictions.parquet"),
        BASE_DIR / "model.bin",
        read=lambda path: Path(path).read_bytes(),
        write=write_local,
    )
    print_summary(manifest)
    print(f"Output size: {manifest['output']['bytes'] / 1e6:.2f} MB")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Batch taxi duration prediction")
    parser.add_argument("year", type=int)
    parser.add_argument("month", type=int, choices=range(1, 13))

    args = parser.parse_args()
    main(args.year, args.month)
