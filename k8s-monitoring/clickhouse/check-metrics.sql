SELECT
    t.metric_name,
    count() AS sample_count,
    min(s.timestamp) AS first_sample,
    max(s.timestamp) AS latest_sample
FROM observability.`.inner_id.samples.0da4deb3-57f6-4edb-8852-e02078572ea9` AS s
INNER JOIN
(
    SELECT DISTINCT id, metric_name
    FROM observability.`.inner_id.tags.0da4deb3-57f6-4edb-8852-e02078572ea9`
) AS t ON s.id = t.id
GROUP BY t.metric_name
ORDER BY t.metric_name;
