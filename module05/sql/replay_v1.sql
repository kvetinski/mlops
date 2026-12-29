-- Additive migration. The original course tables stay in public.
CREATE SCHEMA IF NOT EXISTS replay_v1;

CREATE TABLE IF NOT EXISTS replay_v1.datasets (
    dataset_id text PRIMARY KEY,
    january_2023 text NOT NULL,
    march_2023 text NOT NULL,
    march_2024 text NOT NULL,
    UNIQUE (january_2023, march_2023, march_2024)
);

CREATE TABLE IF NOT EXISTS replay_v1.runs (
    run_id text PRIMARY KEY,
    dataset_id text NOT NULL REFERENCES replay_v1.datasets,
    model_uri text NOT NULL,
    model_sha256 text NOT NULL,
    mlflow_run_id text,
    model_format text NOT NULL,
    contract text NOT NULL,
    label_cutoff timestamp,
    UNIQUE (dataset_id, model_uri, model_sha256)
);

CREATE TABLE IF NOT EXISTS replay_v1.predictions (
    run_id text NOT NULL REFERENCES replay_v1.runs,
    ride_id uuid NOT NULL,
    prediction_id uuid NOT NULL,
    day date NOT NULL,
    seen boolean NOT NULL,
    predicted double precision NOT NULL CHECK (abs(predicted) < 'Infinity'),
    PRIMARY KEY (run_id, ride_id),
    UNIQUE (run_id, prediction_id)
);

-- Only delivered labels are stored. A delivered but rejected duration has a NULL actual.
CREATE TABLE IF NOT EXISTS replay_v1.outcomes (
    run_id text NOT NULL,
    ride_id uuid NOT NULL,
    available_at timestamp NOT NULL,
    actual double precision CHECK (actual BETWEEN 1 AND 60),
    PRIMARY KEY (run_id, ride_id),
    FOREIGN KEY (run_id, ride_id) REFERENCES replay_v1.predictions
);

CREATE TABLE IF NOT EXISTS replay_v1.drift (
    dataset_id text NOT NULL REFERENCES replay_v1.datasets,
    day date NOT NULL,
    baseline text NOT NULL CHECK (baseline IN ('jan-all', 'jan-matched', 'mar-matched')),
    feature text NOT NULL,
    method text NOT NULL,
    threshold double precision NOT NULL CHECK (threshold > 0 AND threshold < 'Infinity'),
    score double precision NOT NULL CHECK (score >= 0 AND score < 'Infinity'),
    current_rows integer NOT NULL CHECK (current_rows > 0),
    reference_rows integer NOT NULL CHECK (reference_rows > 0),
    PRIMARY KEY (dataset_id, day, baseline, feature, method, threshold)
);

CREATE OR REPLACE VIEW replay_v1.daily AS
SELECT run_id, day, extract(isodow FROM day) >= 6 AS weekend,
       CASE WHEN grouping(seen) = 1 THEN 'overall'
            WHEN seen THEN 'seen' ELSE 'unseen' END AS segment,
       count(*) AS predictions,
       count(*) FILTER (WHERE seen) AS known,
       count(*) - count(available_at) AS pending,
       count(available_at) - count(actual) AS excluded,
       count(actual) AS labeled,
       sum(power(predicted - actual, 2)) AS squared_error,
       sqrt(avg(power(predicted - actual, 2))) AS rmse,
       avg(abs(predicted - actual)) AS mae
FROM replay_v1.predictions LEFT JOIN replay_v1.outcomes USING (run_id, ride_id)
GROUP BY run_id, day, GROUPING SETS ((seen), ());

-- Pool squared errors across rides of the same day type. Never average daily RMSEs.
CREATE OR REPLACE VIEW replay_v1.comparison AS
WITH reference AS (
    SELECT run_id, segment, weekend,
           sqrt(sum(squared_error) / nullif(sum(labeled), 0)) AS reference_rmse
    FROM replay_v1.daily
    WHERE day >= DATE '2023-03-01' AND day < DATE '2023-04-01'
    GROUP BY run_id, segment, weekend
    HAVING sum(pending) = 0
)
SELECT d.*, r.reference_rmse,
       CASE WHEN d.pending = 0 THEN d.rmse - r.reference_rmse END AS rmse_change
FROM replay_v1.daily d LEFT JOIN reference r USING (run_id, segment, weekend)
WHERE d.day >= DATE '2024-03-01' AND d.day < DATE '2024-04-01';
