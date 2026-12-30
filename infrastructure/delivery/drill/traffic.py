"""Send synthetic requests from a short-lived client inside the Green namespace."""

import json
import sys
import time
from collections import Counter
from urllib.error import HTTPError
from urllib.request import Request, urlopen

service, samples, delay = sys.argv[1:]
request = Request(
    f"http://{service}/v1/predict",
    data=b'{"PULocationID":161,"DOLocationID":141,"trip_distance":3.5}',
    headers={"Content-Type": "application/json"},
)
statuses = Counter()
models = set()
for _ in range(int(samples)):
    try:
        with urlopen(request, timeout=3) as response:
            data = json.load(response)
            statuses[response.status] += 1
            models.add(
                (
                    data["model"]["sha256"],
                    data["model"]["run_id"],
                    data["duration_minutes"],
                )
            )
    except HTTPError as error:
        statuses[error.code] += 1
        error.close()
    time.sleep(float(delay))
print(
    json.dumps({"service": service, "counts": statuses, "predictions": sorted(models)})
)
