# Đưa dữ liệu từ Prometheus sang ClickHouse

## 1. Luồng dữ liệu

```
kubelet/cAdvisor, kube-state-metrics, node-exporter (+ pvc-usage-exporter qua textfile)
        │  Prometheus scrape mỗi 30 s (pull)
        ▼
Prometheus (TSDB trên PVC 10 Gi, giữ 3 ngày)  ──► Alertmanager ──webhook──► ClickHouse: alert_notifications_raw
        │  remote_write (protobuf + snappy, HTTP POST)                         └─ MV ─► alert_events
        │  - lọc 15 metric bằng writeRelabelConfigs
        │  - WAL + hàng đợi: ClickHouse lỗi thì giữ lại và gửi bù
        ▼
ClickHouse :9363/write  (handler remote_write tích hợp sẵn của ClickHouse, không cần adapter)
        ▼
observability.prometheus_metrics  (ENGINE = TimeSeries)
   ├─ .inner_id.samples.<uuid>        id, timestamp, value     ─── MV ─► metric_rollup_5m (gộp 5 phút)
   ├─ .inner_id.tags.<uuid>           id ↔ metric_name + nhãn
   ├─ .inner_id.metrics.<uuid>        metadata (type, help, unit)
   └─ .inner_id.recentsamples.<uuid>  bản sao 4 ngày gần nhất (TTL)
        ▼
Grafana (plugin grafana-clickhouse-datasource, user grafana_reader chỉ có quyền SELECT)
```

- Cấu hình phía Prometheus: `monitoring/remote-write-values.yaml`.
  - `remoteTimeout` 30 s, 1 shard, tối đa 2000 mẫu mỗi lần gửi, `batchSendDeadline` 10 s.
  - Xác thực basic auth bằng Secret `clickhouse-auth`.
- Cấu hình phía ClickHouse: `clickhouse/remote-write.xml`, mở cổng 9363 với đường dẫn `/write` và ghi thẳng vào bảng `observability.prometheus_metrics`.

## 2. Cấu trúc bảng

| Bảng / view | Engine | Nội dung | Khóa sắp xếp | Giữ dữ liệu |
|---|---|---|---|---|
| `prometheus_metrics` | TimeSeries | Bảng "mặt tiền" nhận remote write, chia dữ liệu vào 4 bảng trong | – | – |
| `.inner_id.samples.*` | MergeTree | `id Tuple(UInt64,UUID)`, `timestamp DateTime64(3)` (codec DoubleDelta+ZSTD), `value Float64` (ZSTD) | `(id, timestamp)` | **90 ngày** (TTL) |
| `.inner_id.tags.*` | AggregatingMergeTree | `id` = (sipHash64(tên metric), sipHash128(nhãn)), `metric_name`, `tags Map`, `min_time`, `max_time` | `(metric_name, id)` | Không xóa (nhỏ) |
| `.inner_id.metrics.*` | ReplacingMergeTree | Metadata của metric family | `metric_family_name` | – |
| `.inner_id.recentsamples.*` | MergeTree | Bản sao mẫu gần đây | `(id, timestamp)` | 4 ngày (mặc định) |
| `metric_rollup_5m` | AggregatingMergeTree | min/max/sum/count/last theo `id` và khung 5 phút, phân vùng theo tháng | `(id, bucket)` | **730 ngày** (TTL) |
| `metric_samples` | View | JOIN samples với tags, trả về `metric_name, tags, timestamp, value` | – | – |
| `metric_samples_unique` | View | `DISTINCT` trên `metric_samples`, loại các mẫu cAdvisor bị ghi trùng | – | – |
| `metric_rollup_5m_view` | View | Bảng gộp kèm tên metric và nhãn, có `avg_value` | – | – |
| `alert_notifications_raw` | MergeTree | JSON gốc của mỗi webhook từ Alertmanager | – | 365 ngày |
| `alert_events` | MergeTree | Mỗi cảnh báo một dòng: `status`, `alertname`, `severity`, `namespace`, `pod`, `node`, `starts_at`, `ends_at`, `summary`, `labels` | `(received_at, alertname)` | **365 ngày** |

## 3. Cách tổ chức dữ liệu

- **Tách nhãn khỏi mẫu.**
  - Mỗi chuỗi thời gian (series) được định danh bằng `id`, tính từ hash của tên metric và tập nhãn.
  - Bảng `samples` chỉ lưu `(id, timestamp, value)`. Nhờ vậy dữ liệu nén tốt: đo được khoảng 5 byte/mẫu.
  - Bảng `tags` lưu nhãn đúng một lần cho mỗi series.
- **Sắp theo `(id, timestamp)`:** truy vấn một series trong một khoảng thời gian chỉ phải đọc một vùng liên tục trên đĩa.
- **Hai mức độ phân giải:**
  - Dữ liệu thô 30 giây, giữ 90 ngày.
  - Bảng gộp 5 phút, giữ 2 năm. Bảng này được materialized view `metric_rollup_5m_mv` cập nhật ngay khi có mẫu mới. Dữ liệu cũ đã được nạp bù (backfill) một lần.
- **Chỉ gửi metric cần lưu dài hạn:** 15 metric, gồm:
  - `up`, `ALERTS`
  - Trạng thái node và pod, số lần restart, lý do container dừng
  - CPU và bộ nhớ của container
  - Mạng của container
  - Dung lượng filesystem và dung lượng PVC

## 4. Chính sách lưu trữ

| Tầng | Độ phân giải | Thời gian giữ | Mục đích |
|---|---|---|---|
| Prometheus TSDB | 30 s | 3 ngày, tối đa 8 GB | Giám sát thời gian thực, đánh giá luật cảnh báo |
| ClickHouse dữ liệu thô | 30 s | 90 ngày | Điều tra sự cố, so sánh chi tiết |
| ClickHouse gộp 5 phút | 5 phút | 730 ngày | Xu hướng dài hạn, lập kế hoạch tài nguyên |
| ClickHouse lịch sử cảnh báo | Theo sự kiện | 365 ngày | Thống kê sự cố, thời gian phát hiện và khắc phục |

TTL được ClickHouse áp dụng tự động khi gộp các part dữ liệu. Script: `clickhouse/retention-and-alerts.sql`.

## 5. Phân quyền

| User | Quyền |
|---|---|
| `lab_admin` | Quản trị, dùng cho remote write |
| `grafana_reader` | `SELECT ON observability.*`, `SELECT ON system.parts` (để hiển thị dung lượng) |
| `alert_writer` | `INSERT` vào `alert_notifications_raw` và `alert_events`, `SELECT(payload)` (materialized view chạy với quyền của người ghi) |

Mật khẩu `alert_writer` được sinh ngẫu nhiên, lưu trong Secret `clickhouse-alert-writer`, và mount vào Alertmanager qua `password_file`.
