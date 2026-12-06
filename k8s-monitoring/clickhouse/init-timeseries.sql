SET allow_experimental_time_series_table = 1;

CREATE TABLE IF NOT EXISTS observability.prometheus_metrics
ENGINE = TimeSeries;

SHOW CREATE TABLE observability.prometheus_metrics;

SELECT name, engine
FROM system.tables
WHERE database = 'observability'
ORDER BY name;
