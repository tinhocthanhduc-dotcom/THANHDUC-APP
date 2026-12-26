# Cổng chỉ đọc cho Office AI ONE (`/one/v1`)

TUẤN 11/12/2026, theo tài liệu "Yêu cầu kỹ thuật: API dữ liệu bán hàng Thành Đức cho ONE". Cổng này thay việc ONE đọc
thẳng database qua view `one_export.*` (role `one_reader`). View và role cũ **chưa xóa**: chạy song song tới khi ONE
chuyển hẳn sang cổng.

Code: `app/one_api.py` (12 đường chính), `app/one_api_more.py` (6 đường bổ sung + 13 đường tài chính).
Test: `tests/test_one_api.py`, `tests/test_one_api_more.py`. Migration: `0126_cong_one.py`.

## Bật cổng trên Z2

1. Cập nhật Z2 như mọi lần (lệnh cập nhật trong README). Migration 0126 tự chạy.
2. Trong `deploy/.env` đặt `TD_ONE_API_ENABLED=true`, chạy lại lệnh cập nhật. Chưa bật thì mọi đường trả `503 ONE_API_DISABLED`.
3. Giám đốc tạo khóa ở **Quản trị › Trợ lý AI**, dòng **Office AI ONE · Dữ liệu bán hàng (chỉ đọc)** (agent `one`).
   Khóa chỉ hiện một lần, có 3 phạm vi: `one_read` (dữ liệu bán hàng), `one_cost` (giá vốn), `one_finance` (tài chính).
   Muốn bớt phạm vi thì sửa cột `scopes` của khóa; thiếu phạm vi thì đường tương ứng trả `403 AI_SCOPE`.
4. Container ONE nối vào mạng Docker `thanhduc_one_feed` (khai trong compose của ONE: `networks: thanhduc_one_feed: external: true`)
   và gọi `http://thanhduc-api:8000/one/v1/...` với `Authorization: Bearer tdai_…`.

Mạng `thanhduc_one_feed` là mạng `internal`: chỉ có service `api` (tên `thanhduc-api`), **không có database**, không ra Internet,
không mở cổng nào. Yêu cầu đi qua Cloudflare (có `cf-ray` / `cf-connecting-ip`) bị từ chối `403 AI_LOCAL_ONLY`.

Tắt nhanh: giám đốc bấm **Tạm dừng** khóa (`423 AI_PAUSED`), hoặc đặt lại `TD_ONE_API_ENABLED=false`.

## Quy ước chung

- Chỉ có GET. Mọi phương thức khác: `405`. Khóa `one` không mở được `/marketing/v1`, `/dot/v1`, `/n8n`, `/ai/*`.
- Giới hạn mỗi khóa: **120 yêu cầu/phút** và **20.000 yêu cầu/ngày** (ngày theo giờ VN). Vượt: `429 ONE_RATE_LIMIT`
  kèm header `Retry-After` (giây) và `details.window` = `minute` | `day`. Đổi bằng `TD_ONE_RATE_PER_MIN`, `TD_ONE_RATE_PER_DAY`.
- Mỗi lần đọc ghi một dòng nhật ký `ai.one_read` (đường, tham số, số dòng; không ghi dữ liệu khách). Xem ở Trợ lý AI › Nhật ký.
- Mỗi yêu cầu có giới hạn 20 giây trong database; quá thì `503 ONE_TIMEOUT`, gọi lại với `limit` nhỏ hơn.
- Tiền: số nguyên VNĐ. Số lượng, chỉ tiêu, tỉ lệ: **chuỗi số thập phân** (vd. `"2.5"`) để không mất chính xác.
- Thời điểm: ISO 8601 có múi giờ +07:00. Ngày: `YYYY-MM-DD`. Tháng: `YYYY-MM`.
- `status` là từ chung cho ONE; `status_raw` là mã trạng thái gốc trong app.
- Không bao giờ trả: email, địa chỉ, ghi chú, lý do, người liên hệ, nội dung gửi khách, token, SĐT nhân viên, hồ sơ
  nhân viên, lương từng người, số tài khoản/ngân hàng/chủ tài khoản quỹ. SĐT và MST của khách chỉ nằm trong `match_keys`
  để ONE băm và ghép khách. Khách/hàng chạy thử (`is_test`) không bao giờ xuất hiện.

### Đọc tăng dần (đa số đường)

Tham số: `updated_since` (ISO có múi giờ, tùy chọn), `limit` (1–1000, mặc định 500), `cursor` (lấy từ `next_cursor`).

```json
{"as_of": "2026-12-11T09:00:00+07:00", "items": [...], "next_cursor": "eyJ...Ig.3f2a..."}
```

- Sắp theo `(updated_at, external_id)`. `next_cursor` khác null thì gọi tiếp với `cursor=` (giữ nguyên các tham số khác).
  Cursor có chữ ký; sửa tay thì `422 BAD_CURSOR`.
- Lần sau gửi `updated_since` = `updated_at` lớn nhất đã thấy, **lùi lại 5 phút** cho chắc; bản ghi trùng thì ghi đè theo `external_id`.
- Sửa bảng con kéo bản ghi cha đọc lại: dòng báo giá → báo giá; dòng đơn, giao, trả hàng, hoàn tiền, Báo thu → đơn;
  dòng dịch vụ, Báo thu → phiếu dịch vụ; SĐT, địa chỉ → khách; dòng/phiếu nhập/phiếu trả NCC → đơn mua.
  Trigger trong database nên sửa bằng SQL tay cũng được bắt. UPDATE không đổi dữ liệu thì không đổi `updated_at`.
- Chốt đơn **không** kéo khách đọc lại (tránh khóa dòng khách lúc chốt đơn). `first_order_at`, `last_order_at` của
  `/customers` đúng tại lúc đọc khách; ONE cần số mới nhất thì tính từ `/orders` theo `customer_external_id`.
- Bản ghi bị xóa, gộp hoặc chuyển sang chạy thử: đọc ở `/deleted`.

### Ảnh chụp

`/receivables`, `/inventory`, `/payables`, `/funds`, `/cash-categories` trả **toàn bộ tình trạng hiện tại**, phân trang bằng
`cursor` + `limit`, không có `updated_since`. `/pl-monthly` trả một tháng.

### Lỗi

`401 UNAUTHENTICATED` / `401 AI_KEY_EXPIRED` · `403 AI_SCOPE` · `403 AI_LOCAL_ONLY` · `423 AI_PAUSED` · `405` ·
`422 BAD_SINCE` / `BAD_LIMIT` / `BAD_CURSOR` / `BAD_KIND` / `BAD_MONTH` · `429 ONE_RATE_LIMIT` ·
`503 ONE_API_DISABLED` / `ONE_TIMEOUT`. Thân lỗi: `{"error": "MA_LOI", "message": "...", "details": {...}}`.

## Đường chính (phạm vi `one_read`, trừ ghi chú khác)

| Đường | Kiểu | Trường |
|---|---|---|
| `/meta` | — | `api_version`, `as_of`, `scopes`, `counts` (số dòng mỗi đường chính) |
| `/customers` | tăng dần | `external_id` (= mã KTD), `code`, `display_name`, `segment` (`cong_ty`/`ca_nhan`), `status`, `status_raw`, `allow_debt`, `credit_limit`, `due_days`, `match_keys{phones[], tax_code}`, `old_codes`, `first_order_at`, `last_order_at`, `site_count`, `created_at`, `updated_at` |
| `/products` | tăng dần | `external_id` (= mã TD), `code`, `name`, `category`, `unit`, `price` (chưa VAT), `warranty_months`, `track_serial`, `status` (`dang_ban`/`ngung_ban`), `created_at`, `updated_at` |
| `/product-costs` | tăng dần, **`one_cost`** | `product_external_id`, `avg_cost` (bình quân gia quyền các kho loại KHO, làm tròn đồng), `updated_at` |
| `/quotes` | tăng dần | số, khách, `status`, hạn, tiền, `lead_source`, `campaign_code`, `lead_ref`, `replaced_by_external_id`, `staff_external_id` (người tạo), `order_external_id`, `lines[]` |
| `/orders` | tăng dần | số, khách, báo giá, trạng thái, các mốc giờ, tiền (`total_with_vat`, `receivable`, `delivered_net`, `returned_net`, `net_revenue`), nguồn khách, `staff_external_id`, `confirmed_by_staff_external_id`, `delivery_staff_external_id`, `lines[]` (`unit_cost` chỉ khi có `one_cost`), `returns[]`, `refunds[]` |
| `/service-tickets` | tăng dần | chỉ phiếu đã có tiền: số, khách, loại, trạng thái, `priced_at`, `completed_at`, tiền, `staff_external_id` (thợ phụ trách), `lead_source`, `equipment_external_id` (serial), `lines[]` |
| `/service-jobs` | ảnh chụp | phiếu **chưa xong**, kể cả chưa có tiền: số, khách, loại, `status_raw`, `hold_reason`, `staff_external_id`, `equipment_external_id`, `counter_intake`, `appointment_at`, `due_at`, `promised_return_on`, `quote_approved_at`, `quote` (lần báo giá đang chờ khách: `no`, `sent_at`, `valid_until`, `opened`, `total_with_vat`), `ready`, `ready_since`, `repaired` (máy chờ trả; `repaired=false` là khách không sửa). Không trả triệu chứng, ghi chú, liên hệ, link báo giá |
| `/receipts` | tăng dần | Báo thu: `source_type` (`order`/`service_ticket`/`opening_debt`), `source_external_id`, khách, `method`, `amount`, `received_at`, `status`, `decided_at`, `replaced_by_external_id` |
| `/receivables` | ảnh chụp | công nợ khách từng chứng từ: `external_id` (`DB-`/`DV-`/`DK-` + số), nguồn, khách, `amount`, `paid`, `due_date`, `days_overdue`, `status` |
| `/inventory` | ảnh chụp | tồn theo kho × mã: `quantity`, `reserved`, `available`, `min_level`; `avg_cost`, `value` chỉ khi có `one_cost`. `?warehouse_kind=KHO` chỉ lấy kho bán hàng |
| `/deleted` | tăng dần | `entity`, `external_id`, `deleted_at`, `reason` (`deleted`/`merged`/`hidden`), `merged_into` |

Công nợ khách (`/receivables`) dùng chung hàm `finance_reports._debts()` với màn **Công nợ khách hàng**: còn nợ = đã giao − đã thu (đơn trừ cả tiền hoàn).

## Bổ sung: nhân viên, khách cũ, dịch vụ (`one_read`, tăng dần)

| Đường | Trường | Không trả |
|---|---|---|
| `/staff` | `external_id` (= users.id), `display_name`, `roles`, `active`, `main_staff_external_id` (tài khoản chính nếu đây là tài khoản phụ, vd. tài khoản _KT), `updated_at` | email, SĐT, tên đăng nhập, lương, hồ sơ |
| `/kpi-targets` | `external_id`, `month`, `staff_external_id`, `metric_key`, `target`, `updated_at` | người đặt |
| `/equipment` | `external_id` (= serial), `product_external_id`, `model_name`, `customer_external_id`, `site_external_id`, `warranty_until`, `support_until`, `active`, `updated_at` | ghi chú, nơi giữ, người giữ |
| `/contracts` | hợp đồng mực định kỳ: `external_id`, `number`, khách, `status` (`sent`/`active`/`stopped`), `status_raw`, `discount_pct`, `valid_until`, `apply_months`, `signed_on`, `apply_until`, `stopped_at`, `sent_at`, `opened_count`, `updated_at` | người liên hệ, nội dung, token, lý do dừng |
| `/ink-calls` | `external_id`, khách, `result` (`dat_muc`, `hen_lai`, `khong_nghe`, `con_muc`, `chuyen_noi_khac`), `result_raw`, `called_at`, `staff_external_id` | ghi chú |
| `/quick-quotes` | báo giá nhanh sửa chữa: số, khách, `model_name`, `status` (`draft`/`sent`/`accepted`/`rejected`), `ticket_external_id`, `total_low_with_vat`, `total_high_with_vat` (cộng từ các dòng có giá), `created_at`, `decided_at`, `updated_at` | người liên hệ, triệu chứng, ghi chú, nội dung, token |

## Tài chính (phạm vi `one_finance`)

| Đường | Kiểu | Trường |
|---|---|---|
| `/suppliers` | tăng dần | `external_id` (= mã NCC), `name`, `tax_code`, `active` |
| `/purchase-orders` | tăng dần | số, NCC, ngày đặt/dự kiến, `status_raw`, tiền; `lines[]` (mã hàng, kho, SL, đơn giá vốn, VAT, đã nhận), `receipts[]` (ngày, kho, tiền, trạng thái, dòng), `returns[]` |
| `/supplier-payments` | tăng dần | số, NCC, đơn mua, quỹ, `amount`, `paid_at`, `status_raw`, phiếu chi, `voided_at` |
| `/payables` | ảnh chụp | công nợ NCC: `opening`, `received`, `returned`, `paid`, `remaining` — **gọi đúng `supplier_debts._balances()` của màn Công nợ NCC** |
| `/funds` | ảnh chụp | `code`, `name`, `kind`, `active`, `balance` |
| `/cash-categories` | ảnh chụp | `code`, `name`, `direction`, `pl_kind`, `pl_group`, `active` |
| `/cash-docs` | tăng dần | phiếu thu chi: số, loại, ngày, quỹ đi/đến, mục, `amount`, khách, NCC, `source_type`, `source_id`, `is_opening`, `status_raw`, `posted_at` |
| `/service-expenses` | tăng dần | chi phí phát sinh: phiếu/đơn/lần giao, loại, bên trả, `amount_with_vat`, `cost`, VAT, trạng thái, ngày duyệt/chi, `staff_external_id` |
| `/stock-movements` | theo id | sổ kho: kho, mã hàng, chứng từ, `qty_in`, `qty_out`, `unit_cost`, `amount`, tồn sau, `at`, `is_reversal`. Đọc tiếp bằng `after_id=<external_id lớn nhất>` hoặc `cursor` |
| `/pl-monthly?month=YYYY-MM` | một tháng | kết quả màn **Lãi lỗ**: doanh thu (giao hàng, dịch vụ, trả hàng), giá vốn, lãi gộp, lương, chi phí theo nhóm, hư hỏng, chênh lệch kiểm kê (`stock_count`: thiếu âm, thừa dương), điều chỉnh, lãi trước lương GĐ, lương GĐ, lãi ròng, rút vốn, dòng tiền. **Gọi đúng `profit_report.summary_data()`** — cùng hàm với màn hình. Không truyền `month` = tháng hiện tại |
| `/day-closings` | tăng dần | `day`, `status_raw`, `closed_at`, `unlocked_at` |
| `/payroll-monthly` | tăng dần | **chỉ tổng theo tháng**: `people`, `base_pay`, `allowances`, `commission`, `bonus`, `social_insurance`, `income_tax`, `advance`, `other_deduction`, `gross`, `net`, `paid_people`, `approved` |
| `/commissions` | tăng dần | dòng hoa hồng: `month`, `staff_external_id`, nguồn (`order`/`service_ticket`/`production`/`delivery`), cơ sở, %, số tiền, `month_locked` |

Bảng hoa hồng và bảng lương trong app **chỉ thêm, không sửa** (trigger chặn), nên không có cột `updated_at` riêng:
`updated_at` của hoa hồng = muộn nhất (giờ tạo dòng, giờ khóa tháng); của bảng lương = muộn nhất (giờ duyệt tháng, lần chi lương cuối).
Sổ kho cũng chỉ thêm dòng nên đọc theo id.

## Khác với view `one_export` cũ

`external_id` của khách, hàng, báo giá, đơn, phiếu, Báo thu, công nợ giữ **đúng như view**. Khác biệt có chủ ý:

- `/orders` có cả đơn nháp (view bỏ `NHAP`); `status` dùng từ chung, mã gốc ở `status_raw` (view trả `lower(status)`).
- `/products`, `/inventory` bỏ mã `MAY-CU-CARE` (mã kỹ thuật của CARE).
- `/inventory` có cả kho thợ và kho lỗi; muốn giống view thì thêm `?warehouse_kind=KHO`.
- `/receivables`: tiền đã thu của đơn trừ cả tiền hoàn (đúng màn Công nợ của app; view cũ không trừ).
- Báo thu nợ đầu kỳ có `source_external_id` = `DK-` + số phiếu nợ đầu kỳ.

`tests/test_one_api.py::test_so_tung_dong_voi_view_one_export` dựng lại 6 view cũ trong database test và so từng dòng.

## Quay lại

`alembic downgrade 0125` bỏ cột `updated_at` mới, trigger, bảng `one_tombstones`, `one_rate_hits`. Đặt `TD_ONE_API_ENABLED=false`
là đủ để đóng cổng mà không cần quay migration.
