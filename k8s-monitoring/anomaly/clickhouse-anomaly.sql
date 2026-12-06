-- Phat hien bat thuong DAI HAN trong ClickHouse (so voi baseline 7 ngay).
-- Refreshable materialized view tinh lai moi 5 phut:
--   * moi workload/container: gia tri hien tai = trung binh 2 khung 5 phut gan nhat
--   * baseline = trung vi (median) va MAD (median of absolute deviations) cua cac khung 5 phut
--     trong 7 ngay truoc (bo 20 phut gan nhat de dot bien khong lam lech baseline ngay)
--   * robust z = 0.6745 * (hien tai - trung vi) / MAD   (Iglewicz & Hoaglin)
-- Prometheus scrape bang anomaly_scores qua HTTP (FORMAT Prometheus) -> luat LongTermBaselineAnomaly.
-- Chay: bash experiments/chq.sh < k8s-monitoring/anomaly/clickhouse-anomaly.sql

CREATE TABLE IF NOT EXISTS observability.anomaly_scores
(
    computed_at      DateTime,
    metric           LowCardinality(String),   -- memory | cpu
    namespace        String,
    workload         String,
    container        String,
    current          Float64,
    baseline_median  Float64,
    baseline_mad     Float64,
    zscore           Float64,
    baseline_points  UInt32
)
ENGINE = MergeTree
ORDER BY (metric, namespace, workload, container);

CREATE TABLE IF NOT EXISTS observability.anomaly_history AS observability.anomaly_scores
ENGINE = MergeTree
PARTITION BY toYYYYMM(computed_at)
ORDER BY (computed_at, metric, namespace, workload, container)
TTL computed_at + INTERVAL 365 DAY;

-- Ham tinh diem dung chung cho 2 view duoi (tham so: khong co -> dung now())
CREATE OR REPLACE VIEW observability.anomaly_scores_now AS
WITH
    now() AS t,
    series AS
    (
        SELECT metric, namespace, workload, container, bucket, max(v) AS v
        FROM
        (
            SELECT
                if(metric_name = 'container_memory_working_set_bytes', 'memory', 'cpu') AS metric,
                tags['namespace'] AS namespace,
                -- pod Deployment: <ten>-<hash ReplicaSet co chu so>-<5 ky tu>
                multiIf(match(tags['pod'], '-[a-z0-9]{8,10}-[a-z0-9]{5}$') AND match(extract(tags['pod'], '-([a-z0-9]{8,10})-[a-z0-9]{5}$'), '[0-9]'), replaceRegexpOne(tags['pod'], '-[a-z0-9]{8,10}-[a-z0-9]{5}$', ''),
                        -- pod DaemonSet co hau to 5 ky tu; bo qua pod tinh (ten ket thuc bang ten node)
                        match(tags['pod'], '-[a-z0-9]{5}$') AND NOT match(tags['pod'], '-(control-plane|worker)$'),
                            replaceRegexpOne(tags['pod'], '-[a-z0-9]{5}$', ''),
                        tags['pod']) AS workload,
                tags['container'] AS container,
                bucket,
                -- bo nho: trung binh trong khung; CPU: muc tang cua bo dem / 300 s = so core trung binh
                if(metric_name = 'container_memory_working_set_bytes', avg_value, greatest(max_value - min_value, 0) / 300) AS v
            FROM observability.metric_rollup_5m_view
            WHERE metric_name IN ('container_memory_working_set_bytes', 'container_cpu_usage_seconds_total')
              AND tags['container'] NOT IN ('', 'POD')
              AND bucket >= t - INTERVAL 7 DAY AND bucket <= t - INTERVAL 5 MINUTE
        )
        GROUP BY metric, namespace, workload, container, bucket
    ),
    base AS
    (
        SELECT metric, namespace, workload, container, median(v) AS med, count() AS n
        FROM series WHERE bucket < t - INTERVAL 20 MINUTE
        GROUP BY metric, namespace, workload, container
    ),
    mad AS
    (
        SELECT s.metric AS metric, s.namespace AS namespace, s.workload AS workload, s.container AS container,
               median(abs(s.v - b.med)) AS mad
        FROM series AS s
        INNER JOIN base AS b USING (metric, namespace, workload, container)
        WHERE s.bucket < t - INTERVAL 20 MINUTE
        GROUP BY metric, namespace, workload, container
    ),
    cur AS
    (
        SELECT metric, namespace, workload, container, avg(v) AS current
        FROM series WHERE bucket >= t - INTERVAL 15 MINUTE
        GROUP BY metric, namespace, workload, container
    )
SELECT
    t AS computed_at, c.metric AS metric, c.namespace AS namespace, c.workload AS workload, c.container AS container,
    c.current AS current, b.med AS baseline_median, m.mad AS baseline_mad,
    -- MAD toi thieu: 2% trung vi va 4 MiB (bo nho) / 5% trung vi va 0.002 core (CPU), tranh chia cho 0
    0.6745 * (c.current - b.med) / greatest(m.mad,
        if(c.metric = 'memory', greatest(0.02 * b.med, 4194304), greatest(0.05 * b.med, 0.002))) AS zscore,
    toUInt32(b.n) AS baseline_points
FROM cur AS c
INNER JOIN base AS b USING (metric, namespace, workload, container)
INNER JOIN mad AS m USING (metric, namespace, workload, container)
WHERE b.n >= 12;   -- can it nhat 12 khung 5 phut (1 gio) lam baseline

CREATE MATERIALIZED VIEW IF NOT EXISTS observability.anomaly_scores_mv
REFRESH EVERY 5 MINUTE OFFSET 1 MINUTE
TO observability.anomaly_scores AS
SELECT * FROM observability.anomaly_scores_now;

-- Lich su: chi giu cac lan bi danh dau bat thuong (z > 5: tang bat thuong; giam sau khi khoi dong lai la binh thuong)
DROP VIEW IF EXISTS observability.anomaly_history_mv;
CREATE MATERIALIZED VIEW observability.anomaly_history_mv
REFRESH EVERY 5 MINUTE OFFSET 1 MINUTE APPEND
TO observability.anomaly_history AS
SELECT * FROM observability.anomaly_scores_now WHERE zscore > 5;

-- Du lieu cho Prometheus scrape (FORMAT Prometheus can cac cot name, value, help, type, labels)
CREATE OR REPLACE VIEW observability.anomaly_prometheus AS
SELECT 'lab_longterm_anomaly_zscore' AS name, zscore AS value, 'Robust z-score so voi baseline 7 ngay (ClickHouse)' AS help, 'gauge' AS type,
       map('metric', metric, 'namespace', namespace, 'workload', workload, 'container', container) AS labels
FROM observability.anomaly_scores
UNION ALL
SELECT 'lab_longterm_current', current, 'Gia tri hien tai (trung binh 10 phut)', 'gauge',
       map('metric', metric, 'namespace', namespace, 'workload', workload, 'container', container)
FROM observability.anomaly_scores
UNION ALL
SELECT 'lab_longterm_baseline_median', baseline_median, 'Trung vi 7 ngay', 'gauge',
       map('metric', metric, 'namespace', namespace, 'workload', workload, 'container', container)
FROM observability.anomaly_scores;
