# Giám sát Kubernetes với Prometheus, Grafana và ClickHouse

Mã nguồn của đề tài *Thiết kế và triển khai nền tảng giám sát Kubernetes dùng Prometheus, Grafana, Docker và Linux; tích hợp ClickHouse để lưu trữ và phân tích dữ liệu quan sát dài hạn* (INT3132 – Dự án công nghệ, Trường Đại học Công nghệ, ĐHQGHN).

Prometheus thu thập số liệu từ cụm Kubernetes và gửi một phần sang ClickHouse bằng remote write để lưu dài hạn. Alertmanager gửi cảnh báo qua Telegram và ghi lịch sử vào ClickHouse. Grafana đọc cả Prometheus lẫn ClickHouse. Hệ thống có thêm hai bộ phát hiện bất thường: z-score 1 giờ trên Prometheus và robust z-score trên ClickHouse.

## Cấu trúc thư mục

| Đường dẫn | Nội dung |
|---|---|
| `k8s-monitoring/infrastructure/kind/` | Cấu hình cụm kind 2 node |
| `k8s-monitoring/monitoring/` | Values của kube-prometheus-stack: remote write, luật cảnh báo, Alertmanager, Telegram, exporter dung lượng PVC |
| `k8s-monitoring/clickhouse/` | StatefulSet ClickHouse, cấu hình remote write, SQL tạo bảng, view, TTL, lịch sử cảnh báo |
| `k8s-monitoring/anomaly/` | Luật bất thường, SQL robust z-score, workload mẫu `demo-api` |
| `k8s-monitoring/grafana/` | Script sinh 3 dashboard và tệp JSON/ConfigMap |
| `k8s-monitoring/telegram/` | Script tạo Secret cho bot Telegram |
| `k8s-monitoring/helm-upgrade.sh` | Nâng cấp kube-prometheus-stack với đủ các tệp values |
| `k8s-monitoring/docs/` | Ghi chú kiến trúc dữ liệu |
| `experiments/` | Script thực nghiệm: khởi động lại, kịch bản sự cố, phát hiện bất thường, vận hành liên tục, dung lượng và tốc độ truy vấn |

## Yêu cầu

Docker, kind, kubectl, Helm 3, Python 3 (chạy trong Linux hoặc WSL2). Các script mặc định dùng context `kind-monitoring` và namespace `monitoring`.

## Bí mật

Repo không chứa mật khẩu hay token. Các thông tin này nằm trong Secret của Kubernetes:

- `clickhouse-auth`: tài khoản ClickHouse cho remote write, tạo thủ công trước khi cài ClickHouse;
- `clickhouse-alert-writer`, `clickhouse-metrics-reader`: do `clickhouse/create-alert-writer.sh` và `anomaly/setup-clickhouse-anomaly.sh` sinh mật khẩu ngẫu nhiên;
- `alertmanager-telegram`: do `telegram/setup-telegram.sh` tạo, token được nhập ẩn trong terminal.

## Triển khai tóm tắt

```bash
kind create cluster --config k8s-monitoring/infrastructure/kind/cluster.yaml
kubectl create namespace monitoring
# tạo Secret clickhouse-auth, rồi:
kubectl -n monitoring apply -f k8s-monitoring/clickhouse/configmap.yaml \
  -f k8s-monitoring/clickhouse/clickhouse.yaml -f k8s-monitoring/clickhouse/remote-write-service.yaml
# tạo bảng, view, TTL (xem chú thích đầu mỗi tệp .sql)
bash k8s-monitoring/clickhouse/create-alert-writer.sh
helm repo add prometheus-community https://prometheus-community.github.io/helm-charts
helm install monitoring prometheus-community/kube-prometheus-stack -n monitoring --version 92.17.1 \
  -f k8s-monitoring/monitoring/values.yaml
bash k8s-monitoring/helm-upgrade.sh
bash k8s-monitoring/anomaly/setup-clickhouse-anomaly.sh
```

Thứ tự chạy các thực nghiệm có trong `experiments/run_all.sh` và `experiments/repeat_all.sh`.
