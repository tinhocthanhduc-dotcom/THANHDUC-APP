# Gửi Zalo tin anh duyệt trong Office AI ONE

TUẤN 13/12/2026: nhắc nợ, nhắc mực, hỏi thăm sau sửa anh duyệt trong ONE được gửi qua app này.
Từ 29/12/2026 đây là làn riêng: app vẫn tự nhắc như thường, ONE tắt thì chỉ làn này đứng.

## Luồng
1. ONE soạn tin (AI làm thay). Anh xem ở ONE › AI làm thay, bấm **Gửi qua Zalo** cho từng tin. Từ 26/12/2026 anh có thể duyệt
   một **quy tắc tự quyền gửi thật** cho tin nhắc nợ ở ONE (mặc định tắt); tin thuộc quy tắc đi cùng đường này, app không phân biệt.
2. Vòng nền của app (cùng vòng báo điều phối, mỗi 2 phút) gọi `POST http://one-api:8000/ext/v1/outbox/take` với khóa ONE.
3. Mỗi tin (id, mã khách, nội dung): app ghi dòng `one_outbox` rồi gửi qua Zalo Bot công ty vào chat riêng đã gắn với mã khách
   (cùng chỗ gắn ở Tin nhắn Zalo). Tin hiện trong hộp thư Zalo của app như tin gửi tay.
4. App báo ONE `sent` / `no_chat` (khách chưa gắn Zalo, đã nhắn ngừng nhận tin) / `failed` (Zalo lỗi) / `skipped` (app bỏ, kèm lý do).
   `sent` → Việc ở ONE tự sang bước kế. `no_chat`, `failed` → tin quay lại anh ở ONE để tự gửi.

## Khách phàn nàn hoặc xin ngừng → ONE tự dừng gửi
Trước mỗi lần lấy tin, app gọi `POST /ext/v1/outbox/reactions` với các tin ONE (7 ngày gần nhất) mà sau đó khách nhắn lời phàn nàn,
nói nhắc nhầm/sai số, hoặc xin ngừng nhận tin. Chỉ gửi mã tin và loại (`complaint`, `opt_out`), không gửi chữ hay tên khách.
Danh sách rỗng vẫn gửi: quá 60 phút không thấy app báo thì quy tắc tự gửi ở ONE ngừng gửi. Báo lỗi (trừ ONE bản cũ trả 404) thì
lượt đó không lấy tin mới. Nhận ra lời phàn nàn bằng từ khóa (`zalo_cong.HANDOFF`, `one_outbox.WRONG`) nên có thể sót.

## An toàn
- Một tin ONE chỉ gửi **một lần** (id ONE là khóa chính `one_outbox`). ONE trả lại tin cũ thì app chỉ báo lại kết quả.
- Zalo lỗi không tự gửi lại. App dừng giữa chừng (sau khi ghi, trước khi biết kết quả) → báo `failed`, không gửi lại.
- App không tự soạn hay tự chọn khách: chỉ gửi đúng chữ ONE giao cho đúng mã khách.
- Nhật ký không ghi nội dung tin hay khóa.

## Bật trên Z2
1. ONE › Thiết lập › App kết nối: thêm app "App bán hàng Thành Đức", chỉ tick **Gửi Zalo tin anh/chị đã duyệt**. Chép khóa `one_app_…` (hiện một lần).
   Ở dòng app vừa thêm, mục **Nguồn khách** chọn nguồn khách hàng đọc từ app này ("API khách hàng"). ONE chỉ gửi tin cho khách của nguồn đó.
2. Ghi vào `deploy/.env` của app:
   ```
   TD_ONE_URL=http://one-api:8000
   TD_ONE_OUTBOX_KEY=<khóa one_app_…>
   ```
3. Cập nhật app. Có `TD_ONE_OUTBOX_KEY` thì `scripts/_compose.sh` (tự cập nhật) thêm `deploy/docker-compose.one.yml`
   để api vào mạng `one_inquiry_feed` của ONE. ONE đã gỡ khỏi máy (không còn mạng này) thì script bỏ qua tệp đó và app vẫn lên. Lệnh tay:
   ```
   cd ~/THANHDUC-APP && scripts/tu-cap-nhat.sh --ngay
   ```

Tắt: xóa hai dòng trên (hoặc thu hồi khóa ở ONE) rồi cập nhật lại. Quay lại code: downgrade alembic về 0126.

## App tự đủ, không cần ONE (TUẤN 29/12/2026)
"2 app chạy độc lập tất cả chức năng; ONE lấy thông tin, phân tích, đưa kế hoạch; tôi duyệt rồi mới giao". Thay các chốt 14–20/12
(ONE quyết, app chỉ gửi). Biến `TD_ONE_QUYET_NHAC` không còn dùng: có trong `deploy/.env` thì app bỏ qua, xóa lúc nào cũng được.

| Việc | App tự làm, ONE tắt vẫn chạy |
|---|---|
| Nhắc nợ quá hạn cho kế toán, sáng thứ Hai | app gửi danh sách |
| "Khách lâu chưa gọi mực" cho kinh doanh, sáng thứ Hai | app gửi danh sách |
| Đợt ZNS nhắc mực, hỏi thăm | app chọn khách, kinh doanh lập, giám đốc duyệt |
| ZNS tự gửi (đơn hàng, sửa xong, hỏi thăm) | bật/tắt ở app (Zalo OA › Tin tự gửi); **công tắc "Tin gửi đi" của ONE không còn chặn app** |
| Báo cáo sáng cho giám đốc | bản của app, 07:30 |
| Chỉ tiêu doanh thu từng người | giám đốc nhập ở app; số ONE hiện "ONE đề xuất", sửa được, ONE không ghi đè ô người nhập |
| Khách gửi form trên website (30/12) | app tự đọc website, giao kinh doanh, nhắc Zalo (`docs/khach-web.md`) |
| Giám đốc hỏi câu tổng hợp qua Zalo (30/12) | app tự tính 10 chủ đề (`app/hoi_tong_hop.py`) |

**ONE tắt hoặc treo không làm chậm app** (30/12): phần nối ONE và phần đọc website chạy vòng nền riêng (`dispatch_alerts.LOOPS`), không chung với
tin nhắc điều phối. ONE treo thì app chờ một lần rồi nghỉ gọi 3 phút (`one_outbox._hang`).

Tin ONE giao là làn riêng (mục Luồng ở trên), hiện nhãn **ONE giao** trong hộp thư Zalo. Chống trùng, app giữ cả hai chiều:
- Khách vừa nhận (hoặc đang được gửi) tin ONE trong 7 ngày thì không lên đợt ZNS nào, tin ZNS chăm sóc đang chờ của khách đó bị bỏ.
- App hoặc nhân viên đã gửi khách tin chăm sóc (ZNS hỏi thăm/nhắc mực, tin nhắc nợ/hỏi thăm) trong 7 ngày thì tin ONE **không gửi**:
  báo ONE là app bỏ (xem dưới), lý do "App đã nhắn khách này trong 7 ngày" ghi ở `one_outbox.error`. Tin giao dịch (đơn hàng, sửa xong,
  báo giá) không tính.

**Giám đốc hỏi câu tổng hợp qua Zalo**: các câu thường ngày (ai nợ nhiều nhất, nợ quá hạn, nợ nhà cung cấp, khách lâu không mua, cần nhập gì,
hàng tồn lâu, báo giá sửa chưa trả lời, máy chờ trả, sắp hết bảo hành, việc quá hạn) app **tự tính và gửi nguyên văn**, không cần ONE.
Câu ngoài danh mục, hoặc anh nói rõ "hỏi ONE", thì trợ lý mới hỏi ONE (`app/one_hoi.py`, `POST /ext/v1/ask`), cũng gửi nguyên văn.
Cả hai: AI không thấy số, tên khách; không có lãi, giá vốn; chỉ giám đốc có. Phần hỏi ONE:
Cần ONE bản có §152 và quyền **Hỏi ONE thay giám đốc qua Zalo** (`answers.read`) ở ONE › App kết nối › app Bán hàng › Đổi quyền.
Chưa tích thì trợ lý nói cần tích quyền, các câu khác vẫn như cũ. Tắt hẳn: `TD_ONE_HOI=false`.

## Người lạ nhắn Zalo → khách hỏi trong ONE (app/one_khach_hoi.py)
TUẤN 13/12/2026 (việc 3). Cùng vòng nền, cùng khóa ONE: mỗi 2 phút app gửi `POST /ext/v1/inquiries` các chat riêng của
người **chưa gắn** với khách hay nhân viên nào, nhắn lần đầu trong 48 giờ qua. ONE mở khách hỏi (nguồn Zalo) và Việc trả
lời trong 5 phút cho nhân viên bán hàng; nhân viên trả lời trong hộp thư Zalo của app như cũ, lượt sau ONE tự ghi "đã trả lời".
- Gửi: mã `zalo-chat-<số>`, giờ nhắn đầu, chữ tin đầu (ONE tự che số điện thoại), giờ người của công ty trả lời lần đầu.
  Không gửi tên Zalo, chat id. Tin tự động của bot không tính là đã trả lời.
- Bật: ONE › App kết nối › app Bán hàng › Đổi quyền, tick thêm **Gửi khách hỏi mới của kênh app nối**. Khóa giữ nguyên.
- Chat đã gửi ONE được app nhớ (`zalo_chats.one_inquiry_at`, migration 0128): app gửi lại tới khi báo được giờ trả lời,
  tối đa 7 ngày, kể cả khi nhân viên đã gắn chat đó với khách (người lạ hóa ra khách cũ).
- Người lạ có thể là khách cũ nhắn bot lần đầu, nên vẫn thành khách hỏi ở ONE; ONE ghép theo SĐT/MST khi có đơn.
- Chữ tin đầu gửi nguyên văn: ONE chỉ che dãy số, tên/địa chỉ khách tự gõ vẫn còn.
- Khóa chưa có quyền (ONE trả 401/403): app ghi cảnh báo rồi chờ 1 giờ mới thử lại.
- Tắt riêng phần này: `TD_ONE_ZALO_INQUIRIES=false` trong `deploy/.env` rồi cập nhật. Quay lại code: downgrade về 0127.

## Trang Việc ONE giao (`/viec-one-giao`, chỉ giám đốc)
Làn ONE giao có chỗ riêng, không lẫn với việc app tự làm:
- **Công tắc nhận** từng loại: tin nhắc nợ, tin nhắc mua lại, tin khác, chỉ tiêu nhân viên. Mặc định đều nhận. Tắt chỉ tắt phần ONE giao.
- **Trần tin mỗi ngày** (mặc định 20, 0 là không nhận tin nào), tách khỏi giới hạn ZNS app tự gửi. Đủ trần thì app không lấy tin nữa,
  tin chờ bên ONE tới hôm sau. Tin gửi lỗi vẫn tính vào trần, vì có thể khách đã nhận.
- **Danh sách tin** đã nhận với kết quả và lý do.
- **So hai nguồn** 30 ngày: App tự gửi (ZNS và tin nhân viên gửi: nhắc nợ, nhắc mua lại, hỏi thăm) với ONE giao; khách nhắn lại Zalo
  trong 7 ngày, mua hoặc gọi dịch vụ trong 14 ngày. Không phải bằng chứng tin đó làm khách mua.

Lý do bỏ gửi về ONE: `POST /ext/v1/outbox/{id}/result` với `{"result": "skipped", "reason": …}`.

| `reason` | Nghĩa |
|---|---|
| `app_sent` | App hoặc nhân viên đã nhắn khách này trong 7 ngày |
| `app_off` | Giám đốc tắt nhận loại tin này ở app |
| `over_cap` | Đã đủ số tin ONE giao trong ngày |

ONE bản cũ chưa biết `skipped` (trả 422) thì app tự báo lại `no_chat`. App gửi kèm `{"limit": n}` khi lấy tin; ONE bản cũ bỏ qua số này.

## Nhắc giám đốc khi ONE có kế hoạch chờ duyệt (`app/one_ke_hoach_cho.py`)
Mỗi 10 phút, 7:00–21:00, app hỏi `GET /ext/v1/plan-alert` (quyền "Đọc bản tin sáng"). Mỗi kế hoạch nhắn giám đốc một lần, thêm một
lần vào ngày hết hạn. Duyệt ở ONE, app không duyệt thay. Tắt: `TD_ONE_KE_HOACH=false`. ONE bản cũ (404) thì bỏ qua.
