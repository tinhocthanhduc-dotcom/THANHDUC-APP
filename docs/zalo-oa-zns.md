# Zalo OA + tin ZNS (TUẤN 11/12/2026)

Gửi tin Zalo theo số điện thoại khách (ZBS Template Message, quen gọi là ZNS) cho 2 việc:

| Loại | Lấy danh sách từ | Mẫu Zalo | Tag |
| --- | --- | --- | --- |
| Hỏi thăm sau sửa | Phiếu dịch vụ (trừ Mực định kỳ) hoàn thành 2–7 ngày trước | `template_hoi_tham` | Tag 2 (chăm sóc) |
| Nhắc kiểm tra mực | Tab "Cần gọi" của Khách lâu chưa gọi mực (`ink_rhythm.collect`) | `template_nhac_muc` | Thử Tag 2; Zalo có thể đòi Tag 3 |

Tin "nhắc mua lại" Zalo xếp Tag 3, OA mới chưa gửi được (cần sản lượng Tag 1/2 lớn). Nếu Zalo không duyệt mẫu nhắc mực ở Tag 2,
để trống Template ID nhắc mực; nhắc mực tiếp tục bằng gọi điện / Zalo cá nhân ở màn Khách lâu chưa gọi mực.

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

## Tin tự gửi (TUẤN duyệt mẫu 16/12/2026, migration 0129)

Trang **Zalo OA › Tin tự gửi** (`/zalo-oa/tu-gui`, giám đốc). 3 mẫu đã duyệt trong app Zalo "Thanh Duc Marketing", mỗi mẫu một
công tắc, mặc định tắt; chỉ gửi việc xảy ra **sau** lúc bật:

| Mẫu | Template ID | Gửi khi | Tham số | Phí |
| --- | --- | --- | --- | --- |
| Xác nhận đơn hàng | 684279 | Đơn bán chốt (`confirmed_at`) | `customer_name, ma_don, san_pham, tong_tien` (tổng gồm VAT) | 300đ |
| Báo sửa xong máy in | 684280 | Phiếu chuyển "Sửa xong, chờ trả máy" | `customer_name, ma_phieu, ten_may, ngay_xong` | 300đ |
| Hỏi thăm sau sửa | 684281 | Từ 9:00, phiếu (trừ Mực định kỳ) hoàn thành 2–3 ngày trước | như đợt Hỏi thăm | 800đ |

- `app/zns_tu_gui.py`: vòng nền mỗi phút (khóa pg 7_301_032) chỉ ĐỌC đơn/phiếu đã lưu rồi xếp tin vào `zns_messages`
  (`batch_id` trống, `kind`, `order_id`/`ticket_id`, chỉ mục duy nhất mỗi việc một tin mỗi loại). Không móc vào luồng chốt đơn hay
  phiếu, nên Zalo lỗi không chặn gì.
- Khách thử / ngừng dùng / không có di động / số chặn / "ngừng nhận" → tin **Bỏ qua** kèm lý do. Hỏi thăm giữ luật 1 tin/7 ngày
  (tính cả đợt duyệt tay và tin ONE).
- Gửi 8:00–20:00; giới hạn tin/ngày (mặc định 50, quá thì nhắn giám đốc một lần/ngày). Tin chờ quá 3 ngày thì bỏ.
- Lỗi token / ví / mẫu → dừng tự gửi (`auto_paused`), nhắn giám đốc qua Zalo Bot một lần; giám đốc bấm **Gửi tiếp** (kết nối lại
  OA cũng tự gửi tiếp). Tắt công tắc thì tin đang chờ của mẫu đó thành Bỏ qua.
- **Nhật ký tin** (`/zalo-oa/nhat-ky`): mọi tin ZNS (tự gửi + đợt) kèm phí; "Ví ước còn" = số dư anh ghi lúc nạp − phí từ lúc đó.
- Callback URL của app Zalo đang trỏ app marketing: lúc bấm Kết nối, đổi tạm sang `https://quanlythanhduc.com/zalo-oa/callback`,
  kết nối xong đổi lại.

Quay lại: `alembic downgrade 0128` (xóa nhật ký tin tự gửi, bỏ cột mới; tin đã gửi vẫn ở phía Zalo).

## Office AI ONE (từ 29/12/2026)
App tự chọn khách, tự gửi, không hỏi ONE. Đã nối ONE thì app chỉ **báo số** qua `sent-log` (loại tin, mã khách, đã gửi/lỗi/bị chặn).
- Hỏi thăm sau sửa: phiếu hoàn thành 2–3 ngày trước (tự gửi) hoặc 2–7 ngày (đợt duyệt tay), **mỗi khách tối đa 1 lần/90 ngày**
  (`FOLLOWUP_DAYS`; trước 29/12 ONE giữ luật này).
- Muốn dừng một loại tin: tắt ở Zalo OA › Tin tự gửi. Tắt ở ONE không còn tác dụng với app.
- Cột `zns_messages.one_ref`, `one_reported_at` (0130) giữ lại để báo nốt các lượt ONE giao trước 29/12.

## Tin kẹt quá 30 phút (TUẤN 24/12/2026)
Tin tự gửi nằm Chờ quá **30 phút** trong giờ gửi thì app nhắn giám đốc qua Zalo Bot, mỗi lần kẹt chỉ nhắn một lần (mốc theo tin kẹt
lâu nhất), kèm lý do ghi ở tin.
