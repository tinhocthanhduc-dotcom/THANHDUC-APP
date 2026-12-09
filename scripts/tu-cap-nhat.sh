#!/usr/bin/env bash
# Tự cập nhật app Thành Đức trên máy chủ Z2 khi nhánh main có bản mới (TUẤN 08/12/2026).
#
# Đặt cron của user tuan, 15 phút chạy một lần (script tự bỏ qua ngoài khung giờ cho phép):
#   */15 * * * * /home/tuan/THANHDUC-APP/scripts/tu-cap-nhat.sh >> /var/backups/thanhduc/tu-cap-nhat.log 2>&1
#
# Mỗi lần chạy:
#   1. Ngoài khung giờ TU_CAP_NHAT_GIO, đang có file tạm dừng, hoặc main không có gì mới → thoát, không làm gì.
#   2. Sao lưu database vào $BACKUP_DIR/truoc-cap-nhat/ (giữ 10 bản gần nhất).
#   3. Lấy code mới và dựng image mới. Dựng lỗi → trả code về bản cũ; app đang chạy không bị đụng tới.
#   4. Bật bản mới (app tự chạy migration khi khởi động), chờ app trả lời /health và database lên đúng bản mới nhất.
#   5. Không lên trong TU_CAP_NHAT_CHO_GIAY giây → tự quay lại code cũ; nếu migration đã chạy thì khôi phục
#      database từ bản sao lưu ở bước 2, rồi bật lại bản cũ.
#   6. Nhắn Zalo kết quả qua bot canh máy (scripts/canh_may.py --gui-tin). Bản lỗi không thử lại tới khi main có bản mới hơn.
#
# Lệnh tay:
#   scripts/tu-cap-nhat.sh --xem    chỉ xem main có bản mới không, không làm gì
#   scripts/tu-cap-nhat.sh --ngay   cập nhật ngay, bỏ qua khung giờ (vẫn sao lưu, kiểm tra, tự quay lại như trên)
#   touch ~/.thanhduc-tam-dung-cap-nhat   tạm dừng tự cập nhật; xóa file này để bật lại
#
# Biến trong deploy/.env (đều có mặc định):
#   TU_CAP_NHAT_GIO       khung giờ Việt Nam được phép cập nhật, cách nhau dấu phẩy. Mặc định 18:00-22:30 (chỉ buổi tối, TUẤN chốt 08/12/2026)
#   TU_CAP_NHAT_NHANH     nhánh theo dõi, mặc định main
#   TU_CAP_NHAT_CHO_GIAY  thời gian chờ app lên sau khi bật bản mới, mặc định 180
#   TU_CAP_NHAT_DIA_GB    ổ đĩa phải còn trống ít nhất bấy nhiêu GB mới cập nhật, mặc định 5
#   BACKUP_DIR            như backup.sh, mặc định /var/backups/thanhduc
set -uo pipefail

# Git sẽ ghi đè chính file này khi lấy code mới; bash đọc script dần từng đoạn nên phải chạy từ một bản sao.
if [ -z "${TU_CAP_NHAT_BAN_SAO:-}" ]; then
  GOC="$(cd "$(dirname "$0")/.." && pwd)"
  SAO="$(mktemp /tmp/tu-cap-nhat-XXXXXX.sh)"
  cp "$0" "$SAO"
  TU_CAP_NHAT_BAN_SAO="$SAO" TU_CAP_NHAT_GOC="$GOC" exec bash "$SAO" "$@"
fi
trap 'rm -f "$TU_CAP_NHAT_BAN_SAO"' EXIT
cd "$TU_CAP_NHAT_GOC" || exit 1
GOC="$TU_CAP_NHAT_GOC"
source scripts/_compose.sh

XEM=0; NGAY=0
for a in "$@"; do
  case "$a" in
    --xem) XEM=1 ;;
    --ngay) NGAY=1 ;;
    *) echo "Không hiểu tùy chọn $a (dùng --xem hoặc --ngay)" >&2; exit 2 ;;
  esac
done

cau_hinh() { local v="${!1:-}"; [ -n "$v" ] || v="$(env_get "$1")"; echo "${v:-$2}"; }
GIO=$(cau_hinh TU_CAP_NHAT_GIO '18:00-22:30')
NHANH=$(cau_hinh TU_CAP_NHAT_NHANH main)
CHO_GIAY=$(cau_hinh TU_CAP_NHAT_CHO_GIAY 180)
DIA_GB=$(cau_hinh TU_CAP_NHAT_DIA_GB 5)
DIR=$(cau_hinh BACKUP_DIR /var/backups/thanhduc)
TAM_DUNG="$HOME/.thanhduc-tam-dung-cap-nhat"
BAN_LOI="$HOME/.thanhduc-cap-nhat-ban-loi"

log() { echo "$(date -Is) $*"; }
bao() {
  log "TIN: $1"
  python3 "$GOC/scripts/canh_may.py" --gui-tin "$1" >/dev/null 2>&1 || log "Không gửi được Zalo (xem scripts/canh_may.py --thu-zalo)."
}
gio_vn() { TZ=Asia/Ho_Chi_Minh date "+$1"; }

# Giờ hiện tại (giờ Việt Nam) có nằm trong một khung "HH:MM-HH:MM" nào không.
trong_khung_gio() {
  local now khung bd kt
  now=$(gio_vn %H%M)
  IFS=',' read -ra ds <<< "$GIO"
  for khung in "${ds[@]}"; do
    khung=${khung// /}
    [[ "$khung" =~ ^([0-9]{1,2}):([0-9]{2})-([0-9]{1,2}):([0-9]{2})$ ]] || continue
    bd=$(printf '%02d%s' "$((10#${BASH_REMATCH[1]}))" "${BASH_REMATCH[2]}")
    kt=$(printf '%02d%s' "$((10#${BASH_REMATCH[3]}))" "${BASH_REMATCH[4]}")
    if [ "$((10#$now))" -ge "$((10#$bd))" ] && [ "$((10#$now))" -lt "$((10#$kt))" ]; then return 0; fi
  done
  return 1
}

if [ "$XEM" = 0 ] && [ "$NGAY" = 0 ]; then
  trong_khung_gio || exit 0
  [ ! -e "$TAM_DUNG" ] || exit 0
fi

# Hai lần chạy chồng nhau (cron + chạy tay) thì lần sau thoát luôn.
exec 9>"/tmp/thanhduc-tu-cap-nhat.lock"
flock -n 9 || { log "Đang có một lần cập nhật khác chạy, bỏ qua."; exit 0; }

if ! git fetch --quiet origin "$NHANH"; then
  log "Không lấy được thông tin từ GitHub (mạng hoặc đăng nhập gh), thử lại lần sau."
  exit 0
fi
CU=$(git rev-parse HEAD)
MOI=$(git rev-parse FETCH_HEAD)
CU7=${CU:0:7}; MOI7=${MOI:0:7}
THAY_DOI=$(git log --no-merges --format='• %s' "$CU..$MOI" | head -8)

if [ "$CU" = "$MOI" ] || git merge-base --is-ancestor "$MOI" "$CU"; then
  [ "$XEM" = 0 ] || echo "Đang chạy bản mới nhất ($CU7), không có gì để cập nhật."
  exit 0
fi
if [ "$XEM" = 1 ]; then
  echo "Có bản mới $MOI7 (đang chạy $CU7):"
  echo "$THAY_DOI"
  [ ! -e "$TAM_DUNG" ] || echo "Đang TẠM DỪNG tự cập nhật (có file $TAM_DUNG)."
  exit 0
fi
if [ "$NGAY" = 0 ] && [ "$(cat "$BAN_LOI" 2>/dev/null)" = "$MOI" ]; then
  exit 0   # bản này đã lỗi và đã báo; chờ bản mới hơn
fi

log "Bắt đầu cập nhật $CU7 → $MOI7"

if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
  bao "⚠️ Z2 chưa tự cập nhật bản $MOI7: thư mục ~/THANHDUC-APP có file bị sửa tay. Nhờ Claude xem (git status) rồi chạy lại scripts/tu-cap-nhat.sh --ngay."
  echo "$MOI" > "$BAN_LOI"; exit 1
fi
if ! git merge-base --is-ancestor "$CU" "$MOI"; then
  bao "⚠️ Z2 chưa tự cập nhật bản $MOI7: code trên máy có commit riêng không nằm trên $NHANH. Nhờ Claude xem giúp."
  echo "$MOI" > "$BAN_LOI"; exit 1
fi
trong_gb=$(( $(df -Pk "$GOC" | awk 'NR==2 {print $4}') / 1024 / 1024 ))
if [ "$trong_gb" -lt "$DIA_GB" ]; then
  bao "⚠️ Z2 chưa tự cập nhật bản $MOI7: ổ đĩa chỉ còn ${trong_gb} GB (cần ${DIA_GB} GB). Chạy dọn đĩa an toàn: docker builder prune -f"
  echo "$MOI" > "$BAN_LOI"; exit 1
fi

phien_ban_db() {
  "${DC[@]}" exec -T db psql -X -A -t -U thanhduc -d thanhduc \
    -c "select coalesce(string_agg(version_num, ',' order by version_num), '') from alembic_version" </dev/null 2>/dev/null | tr -d '[:space:]'
}

# 1. Sao lưu database trước khi đụng vào bất cứ gì.
mkdir -p "$DIR/truoc-cap-nhat"
DUMP="$DIR/truoc-cap-nhat/thanhduc-$(gio_vn %Y-%m-%d-%H%M)-$CU7.dump"
if ! "${DC[@]}" exec -T db pg_dump -U thanhduc -d thanhduc --format=custom </dev/null > "$DUMP.tmp" || [ ! -s "$DUMP.tmp" ]; then
  rm -f "$DUMP.tmp"
  bao "⚠️ Z2 chưa tự cập nhật bản $MOI7: sao lưu database trước khi cập nhật bị lỗi, nên không cập nhật. App vẫn chạy bản cũ $CU7."
  echo "$MOI" > "$BAN_LOI"; exit 1
fi
mv "$DUMP.tmp" "$DUMP"
find "$DIR/truoc-cap-nhat" -name 'thanhduc-*.dump' | sort -r | tail -n +11 | xargs -r rm --
DB_CU=$(phien_ban_db)
log "Đã sao lưu $DUMP ($(du -h "$DUMP" | cut -f1)), database đang ở bản $DB_CU"

# 2. Lấy code mới và dựng image. Dựng lỗi thì app cũ vẫn chạy nguyên.
git merge --ff-only --quiet "$MOI" || { bao "⚠️ Z2 không lấy được code bản $MOI7 (git merge lỗi). App vẫn chạy bản cũ $CU7."; echo "$MOI" > "$BAN_LOI"; exit 1; }
if ! "${DC[@]}" build </dev/null; then
  git reset --hard --quiet "$CU"
  bao "⚠️ Bản mới $MOI7 dựng (build) bị lỗi nên Z2 KHÔNG cập nhật. App vẫn chạy bản cũ $CU7 bình thường. Bản này sẽ không thử lại tới khi có bản mới hơn."
  echo "$MOI" > "$BAN_LOI"; exit 1
fi

# 3. Bật bản mới rồi chờ app khỏe: /health trả lời và migration đã lên tới bản mới nhất (head).
app_khoe() {
  local lan
  for lan in $(seq $(( (CHO_GIAY + 2) / 3 ))); do
    if "${DC[@]}" exec -T api python -c "import urllib.request;urllib.request.urlopen('http://localhost:8000/health', timeout=5)" </dev/null >/dev/null 2>&1 \
      && "${DC[@]}" exec -T api alembic current </dev/null 2>/dev/null | grep -q '(head)'; then
      return 0
    fi
    sleep 3
  done
  return 1
}

"${DC[@]}" up -d </dev/null
if app_khoe; then
  rm -f "$BAN_LOI"
  docker image prune -f >/dev/null 2>&1 || true   # chỉ xóa image cũ không còn dùng, không đụng dữ liệu
  log "Cập nhật xong $CU7 → $MOI7"
  bao "✅ App Thành Đức đã tự cập nhật lên bản mới lúc $(gio_vn '%H:%M %d/%m') ($CU7 → $MOI7). Đã sao lưu database trước khi cập nhật.
Thay đổi:
$THAY_DOI"
  exit 0
fi

# 4. Bản mới không lên: quay lại bản cũ.
log "App không lên sau $CHO_GIAY giây, quay lại bản $CU7"
"${DC[@]}" logs --tail 60 api </dev/null 2>&1 | sed 's/^/  api| /'
echo "$MOI" > "$BAN_LOI"
git reset --hard --quiet "$CU"
DB_MOI=$(phien_ban_db)
KHOI_PHUC_DB=""
if [ "$DB_MOI" != "$DB_CU" ]; then
  # Migration của bản mới đã chạy (một phần hoặc hết): trả database về đúng bản sao lưu vừa tạo.
  log "Database đã đổi ($DB_CU → $DB_MOI), khôi phục từ $DUMP"
  "${DC[@]}" stop api dang-web-may </dev/null >/dev/null 2>&1 || true
  if "${DC[@]}" exec -T db psql -X -U thanhduc -d postgres -c "DROP DATABASE IF EXISTS thanhduc WITH (FORCE)" </dev/null \
    && "${DC[@]}" exec -T db createdb -U thanhduc thanhduc </dev/null \
    && "${DC[@]}" exec -T db pg_restore -U thanhduc -d thanhduc --no-owner --no-privileges --exit-on-error < "$DUMP"; then
    KHOI_PHUC_DB=" Database đã được trả về bản sao lưu lúc bắt đầu cập nhật."
  else
    bao "🔴 Cập nhật bản $MOI7 lỗi và KHÔI PHỤC DATABASE CŨNG LỖI. App có thể đang hỏng. Nhờ Claude ngay, hoặc chạy: cd ~/THANHDUC-APP && scripts/khoi-phuc.sh $DUMP"
    exit 1
  fi
fi
"${DC[@]}" build </dev/null && "${DC[@]}" up -d </dev/null
if app_khoe; then
  bao "⚠️ Bản mới $MOI7 bật lên bị lỗi nên Z2 đã TỰ QUAY LẠI bản cũ $CU7. App đang chạy bình thường.$KHOI_PHUC_DB Bản lỗi sẽ không thử lại tới khi có bản mới hơn. Nhờ Claude xem log: $DIR/tu-cap-nhat.log"
  exit 1
fi
bao "🔴 Bản mới $MOI7 lỗi, Z2 đã quay lại bản cũ $CU7 nhưng app VẪN CHƯA LÊN. Nhờ Claude ngay. Bản sao lưu trước cập nhật: $DUMP"
exit 1
