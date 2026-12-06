SELECT
    tags['namespace'] AS namespace,
    tags['pod'] AS pod,
    tags['container'] AS container,
    round(argMax(value, timestamp) / 1024 / 1024, 2) AS memory_mib,
    max(timestamp) AS latest_sample
FROM observability.metric_samples
WHERE metric_name = 'container_memory_working_set_bytes'
  AND timestamp >= now() - INTERVAL 5 MINUTE
  AND tags['namespace'] = 'monitoring'
  AND tags['container'] != ''
  AND tags['container'] != 'POD'
GROUP BY namespace, pod, container
ORDER BY memory_mib DESC
LIMIT 15;
