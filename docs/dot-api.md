# Cửa /dot/v1 cho trợ lý Dot

Dot là trợ lý chạy **bên ngoài máy chủ** (hạ tầng OpenAI), gọi app qua tên miền `https://quanlythanhduc.com/dot/v1`.
Không mở cổng mới, không mở SSH hay database ra internet: yêu cầu đi qua đường Cloudflare Tunnel sẵn có tới app.
Nếu Dot gọi qua kết nối Windows → Z2 bằng công cụ dòng lệnh thay vì gọi thẳng: xem `docs/dot-cli.md`.

## Ba lớp bảo vệ

1. **Công tắc máy chủ** `TD_DOT_ENABLED` (mặc định `false`). Tắt thì mọi đường `/dot/v1` trả `503 DOT_DISABLED`.
2. **Khóa Dot** (`Authorization: Bearer tdai_…`): giám đốc tạo ở *Trợ lý AI › Dot · Tích hợp*. App chỉ lưu mã băm.
   Hết hạn sau 90 ngày, có Tạm dừng (`423`), Khóa truy cập (`401`), Tạo khóa mới (khóa cũ chết ngay).
   Khóa riêng của Dot, không dùng chung với AWAI hay AI khác. Các khóa AI khác vẫn chỉ dùng được trong máy chủ.
3. **Chữ ký từng yêu cầu** (cùng cách AWAI: HMAC-SHA256 + cửa sổ thời gian, nhưng khóa ký riêng):

```
X-Dot-Timestamp: <giây Unix>              lệch giờ máy chủ tối đa TD_DOT_CLOCK_SKEW_SECONDS (mặc định 300)
X-Dot-Signature: hex(HMAC-SHA256(khóa_ký, chuỗi))
chuỗi = "TD-DOT-1\n" + timestamp + "\n" + METHOD + "\n" + path + "\n" + (Idempotency-Key hoặc rỗng) + "\n" + sha256_hex(thân yêu cầu)
```

Khóa ký hiện **một lần** cùng khóa Dot lúc tạo. App không lưu khóa ký (suy ra từ `TD_SECRET_KEY` và mã băm khóa Dot),
nên tạo khóa mới thì khóa ký cũng đổi. Hai chuỗi này chỉ chép vào phần cấu hình bí mật của Dot, không dán vào chat, log hay repo.

Sau ba lớp trên, mỗi thao tác còn phải được bật trong **bảng Quyền của Dot** (mặc định tắt hết).

## Tài khoản đứng tên

Việc Dot làm đứng tên tài khoản hệ thống `Dot · Tích hợp` (`dot-tich-hop`): không đăng nhập được, ẩn khỏi danh sách tài khoản
và nhân viên. Nhật ký (`audit_log`) ghi rõ Dot làm, kèm mã yêu cầu và tiền tố khóa (không ghi khóa đầy đủ).

## Bảng quyền

| Nhóm | Thao tác | Trạng thái |
|---|---|---|
| Dịch vụ | Tạo phiếu Mực định kỳ (`muc_dinh_ky.tao`) | **Có cửa (PR 1)** |
| Dịch vụ | Xem phiếu; nhận đơn loại khác, chuyển trạng thái | Bản sau (hàm có sẵn ở `service_tickets`) |
| Lịch kỹ thuật | Đặt / dời giờ hẹn | Bản sau (`service_tickets.reschedule`) |
| Phân công | Giao / đổi thợ | Bản sau, quyền riêng (`assign`) |
| Khách hàng | Tra cứu; tạo / sửa | Bản sau (`customers`) |
| Bán hàng | Xem; lập báo giá, đơn bán | Bản sau (`quotes`, `sales_orders`) |
| Kho | Xem tồn; lập phiếu nhập/xuất/chuyển | Bản sau (`stock_docs`, luôn qua phiếu) |
| Báo cáo | Xem báo cáo | Bản sau, phải viết thêm (hiện chỉ có màn web) |
| Chấm công | Tra cứu | Bản sau, phải viết thêm (`attendance.month_summary`) |
| **Nhạy cảm** | Đổi quyền người dùng · Hủy/ngừng hàng loạt · Xuất hóa đơn · Duyệt hoặc chi tiền | Bản sau; Dot chỉ gửi đề xuất, giám đốc bấm Duyệt mới chạy |

"Bật tất cả vận hành" không bao giờ bật nhóm Nhạy cảm. Không có thao tác ghi thẳng database, chạy lệnh, xóa cứng hay sửa nhật ký.

## GET /dot/v1/quyen

Trả danh sách thao tác và trạng thái bật/tắt để Dot biết mình được làm gì.

## POST /dot/v1/muc-dinh-ky

Header bắt buộc thêm `Idempotency-Key` (8–64 ký tự chữ, số, `- _ . :`), nằm trong chữ ký.

```json
{
  "ma_khach": "KTD-000001",
  "dia_diem_id": null,
  "serial": null,
  "ngay_giao": "2026-12-08",
  "ca_giao": "SANG",
  "ghi_chu": "Khách gọi lúc 9h",
  "dong": [{"ma_hang": "TD-0002", "so_luong": 5, "don_gia_chua_vat": 120000, "vat": null}]
}
```

- Một transaction: phiếu DV loại Mực định kỳ (hẹn đầu ca Sáng/Chiều), mỗi mã một yêu cầu cấp mực *Chờ cấp*, mỗi dòng một dòng phí chưa VAT.
  Lỗi ở bất kỳ bước nào thì không còn gì được lưu, kể cả mã yêu cầu.
- `vat` bỏ trống = thuế suất mặc định của app (`config.DEFAULT_VAT_RATE`); gửi 0/5/8/10 để đổi theo dòng.
  Máy chủ tự tính tiền, VAT và tổng gồm VAT như dòng phí phiếu dịch vụ hiện tại.
- Không giao thợ: Điều phối AI phân công như hiện tại.
- `201` lần đầu, `200` + `"lap_lai": true` khi gửi lại cùng mã và cùng nội dung (trả đúng kết quả cũ).
  Quyền được kiểm trước cả khi trả kết quả cũ: giám đốc đã tắt quyền thì gửi lại cũng bị `403 DOT_PERMISSION`.
  Hai yêu cầu cùng mã đến cùng lúc chỉ tạo một phiếu; yêu cầu sau nhận kết quả của yêu cầu trước.
  Cùng mã khác nội dung: `409 IDEMPOTENCY_MISMATCH`.

```json
{"ma_phieu": "DV-…", "phieu_id": 123, "trang_thai": "MOI", "ma_khach": "KTD-000001", "hen": "2026-12-08T07:30+07:00",
 "ca_giao": "SANG", "yeu_cau_kho": ["YC-…"], "tong_chua_vat": 600000, "tien_vat": 48000, "tong_cong": 648000, "lap_lai": false}
```

Lỗi trả `{"error": "<mã>", "message": "…", "details": {}}`: `DOT_DISABLED` 503, `UNAUTHENTICATED`/`AI_KEY_EXPIRED`/`DOT_SIGNATURE`/`DOT_TIMESTAMP` 401,
`AI_SCOPE`/`DOT_PERMISSION` 403, `AI_PAUSED` 423, `REQUEST_ID_REQUIRED`/`BAD_CUSTOMER`/`BAD_PRODUCT`/`BAD_APPOINTMENT` 400, `IDEMPOTENCY_MISMATCH` 409, 422 sai dữ liệu.

## Bật thử (sau khi anh duyệt PR)

1. Cập nhật Z2 như thường lệ, thêm `TD_DOT_ENABLED=true` vào `deploy/.env` rồi chạy lại lệnh cập nhật
   (`deploy/docker-compose.yml` truyền biến này vào container api; không đặt thì là `false`).
2. Trợ lý AI › Dot · Tích hợp › Tạo khóa: chép **khóa** và **khóa ký** vào cấu hình bí mật của Dot.
3. Bảng Quyền của Dot: bật "Tạo phiếu Mực định kỳ".
4. Thử trước với khách thử nghiệm; muốn dừng ngay: Tạm dừng hoặc Khóa truy cập, hoặc đặt `TD_DOT_ENABLED=false`.
