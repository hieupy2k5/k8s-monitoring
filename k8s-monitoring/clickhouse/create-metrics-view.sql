CREATE OR REPLACE VIEW observability.metric_samples AS
SELECT
    s.timestamp AS timestamp,
    t.metric_name AS metric_name,
    t.tags AS tags,
    s.value AS value
FROM observability.`.inner_id.samples.0da4deb3-57f6-4edb-8852-e02078572ea9` AS s
INNER JOIN
(
    SELECT DISTINCT id, metric_name, tags
    FROM observability.`.inner_id.tags.0da4deb3-57f6-4edb-8852-e02078572ea9`
) AS t ON s.id = t.id;
