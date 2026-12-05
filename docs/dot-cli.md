# Công cụ dòng lệnh Dot trên Z2 (`scripts/dot_cli.py`)

Dot chạy bên ngoài (hạ tầng OpenAI), đi qua kết nối Windows → Z2 sẵn có (SSH), rồi chạy công cụ này trên Z2.
Công cụ tự ký từng yêu cầu theo `docs/dot-api.md` và gọi app ở `http://127.0.0.1:8010` (cổng nội bộ của Z2):
không thêm cổng public, không đọc database hay `deploy/.env`, không chạy lệnh nào khác. Chỉ dùng thư viện có sẵn của Python 3.

| Lệnh | Ai chạy | Làm gì |
|---|---|---|
| `cau-hinh` | Anh Tuấn gõ tay trên Z2 | Nhập ẩn khóa Dot + khóa ký, lưu ngoài repo |
| `quyen` | Dot | Xem đang được bật thao tác nào |
| `tao-phieu-muc …` | Dot | Tạo trọn phiếu Mực định kỳ, không giao thợ |
| `phieu-dich-vu [--trang-thai --q --qua-han --chua-giao --trang]`, `xem-phieu SO`, `tho` | Dot | Xem phiếu dịch vụ, thợ |
| `nhan-don --khach --loai --mo-ta [--ngay-hen --ca-hen …]` | Dot | Nhận đơn dịch vụ, không giao thợ |
| `doi-hen SO --ngay --ca --phien-ban` | Dot | Dời giờ hẹn |
| `giao-tho SO --tho-id --phien-ban` | Dot | Giao / đổi thợ |
| `tim-khach CHU`, `xem-khach MA`, `tao-khach --json`, `sua-khach MA --json` | Dot | Khách hàng |
| `don-ban`, `xem-don ID`, `lap-don --json`, `bao-gia`, `xem-bao-gia ID`, `lap-bao-gia --json` | Dot | Bán hàng (chỉ lập nháp) |
| `phat-hanh-bao-gia ID --phien-ban N` | Dot | Phát hành báo giá nháp → Đã gửi (quyền bật riêng) |
| `pdf-bao-gia ID [--ra tep.pdf]` | Dot | PDF báo giá đã phát hành: mặc định trả `pdf_base64` trong JSON; `--ra` chỉ khi chạy tay trên Z2 (tệp quyền 600), qua SSH bị từ chối |
| `tu-chot-don ID --json -` | Dot | Tự chốt đơn bán khi khách đồng ý rõ (quyền bật riêng) |
| `tu-giao-don ID`, `tu-giao-phieu SO` | Dot | Tự giao người theo gợi ý điều phối (quyền bật riêng) |
| `ton-kho [--q --kho]`, `lap-phieu-kho --json` | Dot | Kho (phiếu nháp) |
| `bao-cao`, `cham-cong [--thang YYYY-MM]` | Dot | Báo cáo vận hành, chấm công |
| `ssh` | Chỉ dùng trong `authorized_keys` | Ép khóa SSH của Dot chỉ chạy được các lệnh trên (trừ `cau-hinh`) |

Lệnh có `--json` nhận nội dung giống API tương ứng (xem `docs/dot-api.md`). `--json -` đọc từ stdin; **qua SSH chỉ được dùng
`--json -`** (không cho đọc tệp trên Z2). Mỗi lệnh chỉ chạy được khi anh đã bật quyền tương ứng ở Trợ lý AI.

Mọi lệnh in kết quả dạng JSON (`"ok": true/false`), mã thoát 0 = thành công.

## Cài (một lần, sau khi Z2 đã cập nhật bản có công cụ này)

Điều kiện: đã làm Bước 1–4 của `huong-dan/bat-dot.md` (bật `TD_DOT_ENABLED`, tạo khóa Dot, bật quyền tạo phiếu Mực định kỳ).

```
ssh tuan@192.168.10.200
cd ~/THANHDUC-APP
python3 scripts/dot_cli.py cau-hinh
```

Dán khóa `tdai_…` rồi khóa ký 64 ký tự khi được hỏi. Gõ/dán sẽ **không hiện** trên màn hình và không vào lịch sử lệnh.
Công cụ lưu ở `~/.config/thanhduc-dot/config.json`, thư mục quyền `700`, tệp quyền `600` (chỉ tài khoản `tuan` đọc được).
Nếu tệp bị mở quyền cho người khác, công cụ từ chối chạy cho tới khi `chmod 600` lại.
Lệnh `cau-hinh` chỉ chạy khi người gõ tay (không nhận khóa qua đường ống hay qua SSH của Dot).

## Nghiệm thu

1. **Kiểm tra quyền trước:**

   ```
   python3 scripts/dot_cli.py quyen
   ```

   Đúng: `"dang_bat": ["Tạo phiếu Mực định kỳ"]`. Nếu danh sách trống thì bật quyền ở Trợ lý AI › Quyền của Dot rồi chạy lại.

2. **Chỉ khi bước 1 thấy "Tạo phiếu Mực định kỳ" đang bật**, thử một phiếu cho **khách thử nghiệm**:

   ```
   python3 scripts/dot_cli.py tao-phieu-muc --khach KTD-xxxxxx --ngay 2026-12-08 --ca SANG --dong TD-xxxx:5:120000 --ghi-chu "Thử Dot"
   ```

   Kết quả có `ma_phieu`, `tong_chua_vat`, `tien_vat`, `tong_cong`, `ma_yeu_cau`, `"lap_lai": false`.
   Chạy lại **đúng lệnh đó** phải ra cùng `ma_phieu` với `"lap_lai": true` (không tạo phiếu thứ hai).
   Xong thì hủy phiếu thử trên app như bình thường.

## Cách gọi `tao-phieu-muc`

- `--khach` mã khách, `--ngay` YYYY-MM-DD, `--ca` `SANG` hoặc `CHIEU`.
- `--dong MA:SO_LUONG:DON_GIA_CHUA_VAT[:VAT]`, mỗi mã một `--dong` (tối đa 20). VAT bỏ trống = mức mặc định của app.
- Tùy chọn: `--ghi-chu`, `--dia-diem <id>`, `--serial`, `--ma-yeu-cau`.

**Mã chống trùng:** không đưa `--ma-yeu-cau` thì công cụ suy ra mã từ nội dung phiếu, nên Dot chạy lại đúng lệnh cũ (thử lại)
luôn giữ nguyên mã và nhận lại phiếu đã tạo. Mất mạng hoặc app trả 502/503/504 thì công cụ tự thử lại tối đa 3 lần với cùng mã.
Muốn cố ý tạo thêm một phiếu giống hệt (khách gọi lần nữa cùng ngày, cùng hàng): đưa `--ma-yeu-cau` mới.

Các lệnh ghi khác (`nhan-don`, `doi-hen`, `giao-tho`, `tao-khach`, `sua-khach`, `lap-don`, `lap-bao-gia`, `lap-phieu-kho`)
cũng tự suy ra mã chống trùng từ lệnh + nội dung và nhận `--ma-yeu-cau` như trên.

## Khóa đường SSH của Dot (khuyên làm)

Cho Dot một khóa SSH riêng, và ép khóa đó chỉ chạy được công cụ này. Trên Z2, thêm **một dòng** vào `~/.ssh/authorized_keys`
(thay `ssh-ed25519 AAAA… dot` bằng khóa công khai của Dot):

```
command="python3 /home/tuan/THANHDUC-APP/scripts/dot_cli.py ssh",no-port-forwarding,no-X11-forwarding,no-agent-forwarding,no-pty ssh-ed25519 AAAA… dot
```

Khi đó, phía Windows gọi:

```
ssh -i <khóa-riêng-của-Dot> tuan@192.168.10.200 quyen
ssh -i <khóa-riêng-của-Dot> tuan@192.168.10.200 "tao-phieu-muc --khach KTD-xxxxxx --ngay 2026-12-08 --ca SANG --dong TD-xxxx:5:120000"
ssh -i <khóa-riêng-của-Dot> tuan@192.168.10.200 "lap-bao-gia --json -" < bao-gia.json
```

Mọi lệnh khác (`bash`, `cau-hinh`, nối thêm `; …`) đều bị từ chối; chữ `$(…)` chỉ là chữ, không bao giờ được chạy.
Thu hồi đường này: xóa dòng đó trong `authorized_keys`.

## Tắt / thu hồi

Như `huong-dan/bat-dot.md` Bước 6 (tắt quyền, tạm dừng, tạo khóa mới, khóa truy cập, `TD_DOT_ENABLED=false`).
Sau khi tạo khóa mới ở Trợ lý AI, chạy lại `python3 scripts/dot_cli.py cau-hinh` để lưu khóa mới.
Xóa cấu hình trên Z2: `rm ~/.config/thanhduc-dot/config.json`.
