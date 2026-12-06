#!/usr/bin/env bash
# Ket noi Alertmanager voi bot Telegram.
#  1. Tao bot bang @BotFather (/newbot) va bam Start trong chat voi bot.
#  2. Chay script nay trong WSL: bash k8s-monitoring/telegram/setup-telegram.sh
#     -> nhap token (khong hien tren man hinh), script tu lay chat_id, tao Secret, helm upgrade, gui tin thu.
set -euo pipefail
cd "$(dirname "$0")/.."
K="kubectl --context kind-monitoring -n monitoring"

read -r -s -p "Dan token cua bot (tu @BotFather) roi Enter: " TOKEN; echo
[ -n "$TOKEN" ] || { echo "Chua nhap token"; exit 1; }
API="https://api.telegram.org/bot${TOKEN}"
NAME=$(curl -fsS "$API/getMe" | python3 -c 'import sys,json; r=json.load(sys.stdin); print(r["result"]["username"] if r.get("ok") else "")') || true
[ -n "$NAME" ] || { echo "Token khong hop le (getMe that bai)"; exit 1; }
echo "Bot: @$NAME"

echo "Mo Telegram, vao chat voi @$NAME va gui mot tin bat ky (vd /start). Dang cho..."
CHAT=""
for i in $(seq 1 60); do
  CHAT=$(curl -fsS "$API/getUpdates" | python3 -c '
import sys, json
r = json.load(sys.stdin).get("result", [])
ids = [u[k]["chat"]["id"] for u in r for k in ("message", "my_chat_member") if k in u]
print(ids[-1] if ids else "")') || true
  [ -n "$CHAT" ] && break
  sleep 3
done
[ -n "$CHAT" ] || { echo "Khong thay tin nhan nao gui toi bot trong 3 phut"; exit 1; }
echo "Da lay duoc chat id."

$K delete secret alertmanager-telegram --ignore-not-found >/dev/null
$K create secret generic alertmanager-telegram --from-literal=bot_token="$TOKEN" --from-literal=chat_id="$CHAT" >/dev/null
echo "Da tao Secret alertmanager-telegram"

bash helm-upgrade.sh >/dev/null && echo "Da cap nhat Alertmanager (helm upgrade)"

curl -fsS "$API/sendMessage" --data-urlencode "chat_id=$CHAT" --data-urlencode "parse_mode=HTML" \
  --data-urlencode "text=✅ <b>Kết nối thành công</b>
Bot sẽ gửi cảnh báo của hệ thống giám sát Kubernetes (kind-monitoring) vào đây." >/dev/null && echo "Da gui tin nhan thu. Kiem tra Telegram!"
