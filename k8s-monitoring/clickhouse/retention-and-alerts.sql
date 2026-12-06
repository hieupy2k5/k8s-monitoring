-- Chinh sach luu tru dai han + bang luu lich su canh bao.
-- Chay: bash experiments/chq.sh < k8s-monitoring/clickhouse/retention-and-alerts.sql
-- UUID inner table cua observability.prometheus_metrics: 0da4deb3-57f6-4edb-8852-e02078572ea9

-- 1) Du lieu tho (do phan giai 30 s): giu 90 ngay.
ALTER TABLE observability.`.inner_id.samples.0da4deb3-57f6-4edb-8852-e02078572ea9`
    MODIFY TTL toDateTime(timestamp) + INTERVAL 90 DAY;

-- 2) Bang gop 5 phut (downsampling): giu 730 ngay. Tu dong cap nhat bang materialized view
--    moi khi Prometheus remote write chen mau moi vao bang samples.
CREATE TABLE IF NOT EXISTS observability.metric_rollup_5m
(
    id      Tuple(UInt64, UUID),
    bucket  DateTime,
    min_v   SimpleAggregateFunction(min, Float64),
    max_v   SimpleAggregateFunction(max, Float64),
    sum_v   SimpleAggregateFunction(sum, Float64),
    cnt     SimpleAggregateFunction(sum, UInt64),
    last_v  AggregateFunction(argMax, Float64, DateTime64(3))
)
ENGINE = AggregatingMergeTree
PARTITION BY toYYYYMM(bucket)
ORDER BY (id, bucket)
TTL bucket + INTERVAL 730 DAY;

CREATE MATERIALIZED VIEW IF NOT EXISTS observability.metric_rollup_5m_mv
TO observability.metric_rollup_5m AS
SELECT id,
       toStartOfFiveMinutes(toDateTime(timestamp)) AS bucket,
       min(value) AS min_v, max(value) AS max_v, sum(value) AS sum_v, count() AS cnt,
       argMaxState(value, timestamp) AS last_v
FROM observability.`.inner_id.samples.0da4deb3-57f6-4edb-8852-e02078572ea9`
GROUP BY id, bucket;

-- View doc bang gop kem ten metric va nhan
CREATE OR REPLACE VIEW observability.metric_rollup_5m_view AS
SELECT t.metric_name AS metric_name, t.tags AS tags, r.bucket AS bucket,
       r.mn AS min_value, r.mx AS max_value, r.av AS avg_value, r.lv AS last_value, r.n AS samples
FROM
(
    SELECT id, bucket, min(min_v) AS mn, max(max_v) AS mx, sum(sum_v) / sum(cnt) AS av,
           argMaxMerge(last_v) AS lv, sum(cnt) AS n
    FROM observability.metric_rollup_5m GROUP BY id, bucket
) AS r
INNER JOIN
(
    SELECT DISTINCT id, metric_name, tags
    FROM observability.`.inner_id.tags.0da4deb3-57f6-4edb-8852-e02078572ea9`
) AS t ON r.id = t.id;

-- 3) Lich su thong bao tu Alertmanager (webhook -> ClickHouse HTTP, FORMAT JSONAsString)
CREATE TABLE IF NOT EXISTS observability.alert_notifications_raw
(
    payload String
)
ENGINE = MergeTree
ORDER BY tuple()
TTL toDateTime(parseDateTime64BestEffortOrZero(JSONExtractString(payload, 'alerts', 1, 'startsAt'))) + INTERVAL 365 DAY;

CREATE TABLE IF NOT EXISTS observability.alert_events
(
    received_at  DateTime64(3),
    status       LowCardinality(String),
    alertname    LowCardinality(String),
    severity     LowCardinality(String),
    namespace    String,
    pod          String,
    node         String,
    starts_at    DateTime64(3),
    ends_at      Nullable(DateTime64(3)),
    summary      String,
    labels       Map(String, String),
    fingerprint  String,
    receiver     LowCardinality(String)
)
ENGINE = MergeTree
PARTITION BY toYYYYMM(received_at)
ORDER BY (received_at, alertname)
TTL toDateTime(received_at) + INTERVAL 365 DAY;

CREATE MATERIALIZED VIEW IF NOT EXISTS observability.alert_events_mv
TO observability.alert_events AS
SELECT
    now64(3) AS received_at,
    JSONExtractString(a, 'status') AS status,
    JSONExtractString(a, 'labels', 'alertname') AS alertname,
    JSONExtractString(a, 'labels', 'severity') AS severity,
    JSONExtractString(a, 'labels', 'namespace') AS namespace,
    JSONExtractString(a, 'labels', 'pod') AS pod,
    JSONExtractString(a, 'labels', 'node') AS node,
    parseDateTime64BestEffortOrZero(JSONExtractString(a, 'startsAt'), 3) AS starts_at,
    if(JSONExtractString(a, 'status') = 'resolved',
       parseDateTime64BestEffortOrNull(JSONExtractString(a, 'endsAt'), 3), NULL) AS ends_at,
    JSONExtractString(a, 'annotations', 'summary') AS summary,
    JSONExtract(a, 'labels', 'Map(String, String)') AS labels,
    JSONExtractString(a, 'fingerprint') AS fingerprint,
    JSONExtractString(payload, 'receiver') AS receiver
FROM observability.alert_notifications_raw
ARRAY JOIN JSONExtractArrayRaw(payload, 'alerts') AS a;

-- 4) Grafana doc dung luong bang (panel "Dung lượng trên đĩa")
GRANT SELECT ON system.parts TO grafana_reader;
