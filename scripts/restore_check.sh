#!/usr/bin/env bash
# Kiểm tra cặp tệp sao lưu và khôi phục database thử trong PostgreSQL riêng.
# Không đụng tới dữ liệu thật. Chạy mỗi tháng:  scripts/restore_check.sh [file.dump]
set -euo pipefail
cd "$(dirname "$0")/.."
exec scripts/khoi-phuc.sh --chi-thu "$@"
