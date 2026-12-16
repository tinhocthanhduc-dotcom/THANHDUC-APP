# Zalo OA + tin ZNS (TUẤN 11/12/2026)

Gửi tin Zalo theo số điện thoại khách (ZBS Template Message, quen gọi là ZNS) cho 2 việc:

| Loại | Lấy danh sách từ | Mẫu Zalo | Tag |
| --- | --- | --- | --- |
| Hỏi thăm sau sửa | Phiếu dịch vụ (trừ Mực định kỳ) hoàn thành 2–7 ngày trước | `template_hoi_tham` | Tag 2 (chăm sóc) |
| Nhắc kiểm tra mực | Tab "Cần gọi" của Khách lâu chưa gọi mực (`ink_rhythm.collect`) | `template_nhac_muc` | Thử Tag 2; Zalo có thể đòi Tag 3 |

Tin "nhắc mua lại" Zalo xếp Tag 3, OA mới chưa gửi được (cần sản lượng Tag 1/2 lớn). Nếu Zalo không duyệt mẫu nhắc mực ở Tag 2,
để trống Template ID nhắc mực; nhắc mực tiếp tục bằng gọi điện / Zalo cá nhân ở màn Khách lâu chưa gọi mực.

## Cập nhật 16/12/2026 (2 mẫu Zalo đã duyệt: 684279, 684281)

| Loại | Ai chọn khách | Duyệt | Công tắc ONE (Tin gửi đi) |
| --- | --- | --- | --- |
| Hỏi thăm sau sửa + mời đánh giá (`template_hoi_tham`) | Office AI ONE khi `TD_ONE_QUYET_NHAC` bật (`POST /ext/v1/followups/take`); chưa nối ONE thì app tự chọn như cũ | Giám đốc duyệt đợt trong app | `zns_followup` |
| Xác nhận đơn hàng (`template_don_hang`, `app/zns_don_hang.py`) | App, khi đơn chốt (trong 24 giờ, trừ đơn tại quầy nếu `TD_ZNS_DON_TAI_QUAY` không bật) | Không duyệt từng tin (tin giao dịch) | `zns_order_confirm` |

- Tên tham số: trước khi gửi app đọc tham số mẫu từ Zalo (`template/info/v2`, nhớ 6 giờ) và điền theo tên app hoặc tên đồng nghĩa
  (`zalo_oa.ALIASES`). Mẫu cần tham số app không có giá trị → dừng (đợt Tạm dừng / tin xác nhận đơn chờ), không gửi thiếu.
  Nút **Kiểm mẫu với Zalo** liệt kê tham số của từng mẫu và tham số app chưa có.
- Hỏi thăm do ONE chọn: khách app không gửi được (không số di động, đã chặn, vừa nhận tin trong 7 ngày, phiếu không khớp)
  báo ONE ngay; tin trong đợt báo ONE khi đã gửi / lỗi / bỏ (`zns_messages.one_ref`, `one_reported_at`); ONE lỗi mạng thì
  vòng nền báo lại.
- Xác nhận đơn: mỗi đơn tối đa 1 tin (`zns_order_confirms`), giành CHO→DANG trước khi gửi; tin xác nhận đơn không tính vào luật
  7 ngày của tin chăm sóc. Tin có tổng tiền đơn (gồm VAT) vì là tin giao dịch.
- Migration 0129; quay lại: `alembic downgrade 0128`.

## Luồng

1. Kinh doanh (hoặc giám đốc) vào **Bán hàng › Tin ZNS khách** (`/zalo-oa/dot`), bấm **Lập đợt**.
2. App gom danh sách, bỏ: khách thử, khách ngừng dùng, khách không có số di động, số đã chặn (`zns_blocks`),
   khách đã nhắn bot "ngừng nhận" (`zalo_chats.opt_out_at`), khách có tin ZNS trong 7 ngày, phiếu đã hỏi thăm (ZNS hoặc
   Tin gửi khách đã gửi), khách đã được nhắc mực trong nhịp lấy mực hiện tại. Tối đa 200 tin một đợt; mỗi loại chỉ một đợt mở.
3. Người lập bấm **Không gửi** / **Khách không muốn nhận** (chặn số mãi về sau) từng dòng.
4. Giám đốc bấm **Duyệt và gửi** (chỉ 8:00–20:00). App gửi nền từng tin; mỗi tin được "giành" bằng `UPDATE CHO→DANG` nên
   không gửi trùng. Lỗi token / hết hạn mức / hết tiền ví / mẫu chưa duyệt → đợt **Tạm dừng**, giám đốc sửa rồi **Gửi tiếp**.
   Lỗi riêng một số (vd số không dùng Zalo) → tin đó **Lỗi**, các tin khác gửi tiếp.

Tin không bao giờ chứa giá. Mọi tạo/duyệt/bỏ/chặn ghi `audit_log`.

## Cài đặt (giám đốc, `/zalo-oa`)

- App ID + Secret key của app Zalo for Developers; Callback URL `https://quanlythanhduc.com/zalo-oa/callback`.
- Xác thực domain: dán thẻ meta hoặc tên file `zalo_verifier….html`; app trả file đó ở gốc và thẻ meta ở trang chủ cho người
  chưa đăng nhập.
- **Kết nối Zalo OA**: OAuth v4 có PKCE. Access token ~25 giờ, refresh token 3 tháng và chỉ dùng một lần; app tự đổi khi gửi.
  Không gửi gì quá 3 tháng thì phải bấm Kết nối lại.
- Secret key, access/refresh token lưu mã hóa AES-GCM bằng khóa suy từ `TD_SECRET_KEY`. Đổi `TD_SECRET_KEY` thì phải dán lại
  Secret key và kết nối lại.
- **Kiểm mẫu với Zalo**: đọc trạng thái mẫu và tên tham số, báo nếu lệch với tham số app gửi:
  - Hỏi thăm: `customer_name, ma_phieu, ten_may, ngay_xong`
  - Nhắc mực: `customer_name, ma_khach, so_ngay, ngay_lan_truoc`
- **Gửi thử tới số của tôi**: 1 tin dữ liệu mẫu (tốn phí như tin thật).

## API Zalo dùng

- `https://oauth.zaloapp.com/v4/oa/permission`, `.../v4/oa/access_token` (header `secret_key`).
- `POST https://business.openapi.zalo.me/message/template` (header `access_token`; `phone` dạng 84…, `template_id`,
  `template_data`, `tracking_id`).
- `GET https://business.openapi.zalo.me/template/info/v2?template_id=`.

## Bảng (migration 0125)

`zalo_oa_config` (1 dòng), `zns_batches`, `zns_messages` (`tracking_id` duy nhất), `zns_blocks`.
Quay lại: `alembic downgrade 0124` xóa 4 bảng; tin đã gửi vẫn ở phía Zalo.
