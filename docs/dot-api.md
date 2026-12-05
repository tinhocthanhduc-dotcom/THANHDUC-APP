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

| Nhóm | Mã quyền | Cửa | Giới hạn |
|---|---|---|---|
| Dịch vụ | `muc_dinh_ky.tao` | `POST /muc-dinh-ky` | Tạo phiếu + ca hẹn, không giao thợ |
| Dịch vụ | `dich_vu.xem` | `GET /phieu-dich-vu`, `/phieu-dich-vu/{so}`, `/tho` | Không giá vốn |
| Dịch vụ | `dich_vu.lap` | `POST /phieu-dich-vu` | Sửa tại chỗ, mang về, bảo hành; không giao thợ |
| Lịch kỹ thuật | `lich.sua` | `POST /phieu-dich-vu/{so}/hen` | Chỉ khi phiếu chưa bắt đầu làm; cần `phien_ban` |
| Phân công | `phan_cong.giao` | `POST /phieu-dich-vu/{so}/giao-tho` | Giao / đổi thợ; cần `phien_ban` |
| Phân công | `phan_cong.tu_giao` *(bật riêng, cần cả `phan_cong.giao`)* | `POST /don-ban/{id}/tu-giao`, `/phieu-dich-vu/{so}/tu-giao`; tự chạy sau `tu-chot`, `POST /phieu-dich-vu`, `POST /muc-dinh-ky` | Theo gợi ý điều phối sẵn có; không người phù hợp thì vào hàng chờ, không hứa giờ |
| Khách hàng | `khach_hang.xem` | `GET /khach-hang?q=`, `/khach-hang/{ma}` | Tìm từ 2 ký tự |
| Khách hàng | `khach_hang.sua` | `POST /khach-hang`, `/khach-hang/{ma}/sua` | Không đổi hạn mức nợ, cho nợ, trạng thái (`FIELD_FORBIDDEN`) |
| Bán hàng | `ban_hang.xem` | `GET /don-ban`, `/don-ban/{id}`, `/bao-gia`, `/bao-gia/{id}` | |
| Bán hàng | `ban_hang.lap` | `POST /don-ban`, `/bao-gia` | Chỉ tạo bản **nháp**; người làm chốt |
| Bán hàng | `bao_gia.phat_hanh` *(bật riêng)* | `POST /bao-gia/{id}/phat-hanh` `{"phien_ban": n}` | Nháp → Đã gửi bằng đúng hàm nút "Gửi"; không nhắn khách, không tạo đơn / hóa đơn; báo giá hết hiệu lực bị từ chối |
| Bán hàng | `bao_gia.pdf` *(bật riêng)* | `GET /bao-gia/{id}/pdf` | Chỉ báo giá Đã gửi / Chấp nhận; đúng mẫu `bao_gia_in.jinja`, trả tệp qua kết nối đã ký, không lưu, không link công khai |
| Bán hàng | `ban_hang.tu_chot` *(bật riêng)* | `POST /don-ban/{id}/tu-chot` | Chỉ chốt khi đủ điều kiện ở mục "Tự chốt đơn"; thiếu thì chuyển người |
| Kho | `kho.xem` | `GET /ton-kho?q=&kho=` | Tồn, đặt giữ, khả dụng; không giá vốn |
| Kho | `kho.phieu` | `POST /phieu-kho` | Phiếu **nháp**, chưa đổi tồn; thủ kho ghi sổ |
| Báo cáo | `bao_cao.xem` | `GET /bao-cao/van-hanh` | Số phiếu, việc trễ; không số tiền |
| Chấm công | `cham_cong.xem` | `GET /cham-cong?thang=YYYY-MM` | Ngày công, đi trễ; không lương |
| **Nhạy cảm** | `nguoi_dung.doi_quyen`, `hang_loat.huy`, `hoa_don.xuat`, `tien.duyet_chi` | Chưa có cửa | Bản sau: Dot chỉ gửi đề xuất, giám đốc bấm Duyệt mới chạy |

Mọi đường trên nằm dưới `/dot/v1`. Đường ghi (`POST`) cần `Idempotency-Key`, ký như mục dưới, làm trọn trong một giao dịch
(lỗi giữa chừng thì không lưu gì), trả 201 (mới) hoặc 200 với `"lap_lai": true` (gửi lại cùng mã). Nội dung JSON của
khách / đơn bán / báo giá / phiếu kho giống các API `/customers`, `/sales-orders`, `/quotes`, `/stock-docs` sẵn có, và đi qua
đúng kiểm tra nghiệp vụ của các API đó. Chưa bật quyền → 403 `DOT_PERMISSION`.

"Bật tất cả vận hành" không bao giờ bật nhóm Nhạy cảm và các quyền *bật riêng*. Không có thao tác ghi thẳng database, chạy lệnh, xóa cứng hay sửa nhật ký.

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

## PDF báo giá

Máy chủ dựng đúng trang in A4 nhân viên đang dùng (`/bao-gia/{id}/in`), nhúng sẵn CSS và logo, rồi cho Chromium
(`--headless --print-to-pdf`) in ra PDF như bấm "In / Lưu PDF". Chromium chỉ được tải font chữ Google, không mở địa chỉ
nào khác. Ảnh Docker cài sẵn `chromium` (`TD_PDF_BROWSER=/usr/bin/chromium`). Thiếu Chromium thì trả 503 `PDF_UNAVAILABLE`.
Mỗi lần xuất ghi nhật ký `dot.bao_gia.pdf` (số báo giá, kích thước tệp).

## Tự chốt đơn (`POST /don-ban/{id}/tu-chot`)

Nội dung: `phien_ban`, `ma_tin_zalo` (id tin khách trong Hộp thư Zalo của app), `mat_hang` [`{ma_hang | mo_ta, so_luong}`],
`tong_cong_gom_vat`, `cach_nhan` (`TAI_QUAY` / `KHACH_LAY_SAU` / `THO_GIAO` / `VAN_CHUYEN`).

App chỉ chốt (đúng hàm nút Chốt) khi **tất cả** đúng:
1. Tin là tin chữ khách gửi, ở hội thoại riêng đã gắn đúng mã khách của đơn, đến sau lúc lập đơn (đã gửi báo giá không phải là đồng ý).
2. Lời khách đồng ý rõ; không hỏi lại, không lưỡng lự, không xin giảm giá, công nợ, khiếu nại (dùng bộ lọc chuyển người của cổng Zalo).
3. Đơn còn Nháp, đúng `phien_ban`; đúng mặt hàng, số lượng, cách nhận hàng.
4. Đủ tồn khả dụng từng mã; tổng gồm VAT tính lại ngay lúc chốt khớp `tong_cong_gom_vat`; không vượt hạn mức công nợ; không lỗi nghiệp vụ (bán dưới giá vốn...).

Kết quả `ket_qua`: `DA_CHOT`, `CHUYEN_NGUOI` (không chốt; máy dừng ở hội thoại đó, ghi lý do để nhân viên xử lý),
`TIN_LAP` (tin này đã xét, không làm gì), `DA_XU_LY` (đơn không còn Nháp). Mọi quyết định ghi `audit_log`
(`dot.tu_chot.quyet_dinh`) và nhật ký cổng Zalo (`TU_CHOT` / `CHUYEN_NGUOI` / `BO_QUA`). App không nhắn khách.

## Tự giao việc

Đơn bán Thợ giao đã chốt → người giao hàng; phiếu dịch vụ Mới → thợ. Dùng bảng gợi ý của điều phối
(`delivery_claim.rank_orders`, `service_suggest.rank_many`), chỉ lấy người không nghỉ, đã vào ca (trong giờ làm), chưa đủ
số việc mở (`TD_SELF_CLAIM_MAX_OPEN`), không trùng hẹn (phiếu). Không có ai thì `HANG_CHO`: việc nằm ở hàng chờ như cũ,
`hen_gio` luôn `null`. Đơn đi theo phiếu, đơn khách lấy / vận chuyển: `BO_QUA`. Giao lỗi không làm hỏng việc đã lưu.
