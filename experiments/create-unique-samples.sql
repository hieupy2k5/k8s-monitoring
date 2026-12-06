CREATE VIEW IF NOT EXISTS observability.metric_samples_unique AS
SELECT DISTINCT metric_name, tags, timestamp, value
FROM observability.metric_samples;
