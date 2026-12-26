# Gửi Zalo tin anh duyệt trong Office AI ONE

TUẤN 13/12/2026: nhắc nợ, nhắc mực, hỏi thăm sau sửa do **ONE quyết danh sách và giao Việc**; app này **chỉ là nơi gửi Zalo**.

## Luồng
1. ONE soạn tin (AI làm thay). Anh xem ở ONE › AI làm thay, bấm **Gửi qua Zalo** cho từng tin. Từ 26/12/2026 anh có thể duyệt
   một **quy tắc tự quyền gửi thật** cho tin nhắc nợ ở ONE (mặc định tắt); tin thuộc quy tắc đi cùng đường này, app không phân biệt.
2. Vòng nền của app (cùng vòng báo điều phối, mỗi 2 phút) gọi `POST http://one-api:8000/ext/v1/outbox/take` với khóa ONE.
3. Mỗi tin (id, mã khách, nội dung): app ghi dòng `one_outbox` rồi gửi qua Zalo Bot công ty vào chat riêng đã gắn với mã khách
   (cùng chỗ gắn ở Tin nhắn Zalo). Tin hiện trong hộp thư Zalo của app như tin gửi tay.
4. App báo ONE `sent` / `no_chat` (khách chưa gắn Zalo, hoặc đã nhắn ngừng nhận tin) / `failed` (Zalo lỗi).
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
   để api vào mạng `one_inquiry_feed` của ONE. Lệnh tay:
   ```
   docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.tunnel.yml -f deploy/docker-compose.one.yml --env-file deploy/.env up -d --build
   ```

Tắt: xóa hai dòng trên (hoặc thu hồi khóa ở ONE) rồi cập nhật lại. Quay lại code: downgrade alembic về 0126.

## ONE quyết, app chỉ gửi: tắt nhắc trùng (TUẤN 14/12/2026)
Để khách và nhân viên không nhận cùng một lời nhắc 2 lần. Bật bằng `TD_ONE_QUYET_NHAC=true` trong `deploy/.env` rồi cập nhật.
Chỉ có hiệu lực khi đã có `TD_ONE_URL` + `TD_ONE_OUTBOX_KEY` (chưa nối ONE thì app vẫn tự nhắc như cũ).

| Việc | Trước | Khi bật |
|---|---|---|
| Nhắc nợ quá hạn qua Zalo cho kế toán, sáng thứ Hai | app gửi danh sách | **tắt**; ONE › Thu nợ mở Việc từng khoản, tin nhắc khách gửi qua Zalo ở trên |
| "Khách lâu chưa gọi mực" cho kinh doanh, sáng thứ Hai | app gửi danh sách | **tắt**; ONE › Nhắc mực đúng khách (bỏ khách vừa gọi, còn mực, có hợp đồng) |
| Đợt ZNS "Nhắc kiểm tra mực" | kinh doanh lập, giám đốc duyệt | **không lập/duyệt được**; đợt đang gửi dừng (tin còn lại thành Không gửi); đợt chờ duyệt bỏ, đợt tạm dừng bấm "Đóng đợt" |
| Đợt ZNS "Hỏi thăm sau sửa" | như cũ | như cũ (ONE chưa làm việc này) |
| Báo cáo sáng cho giám đốc | app tự tính, gửi 07:30 | **bản tin sáng của ONE** (TUẤN chọn "Chỉ giữ bản ONE"): app lấy `GET /ext/v1/morning-brief` (ONE lưu 07:45) và gửi; ONE chưa có tới 9:00, hoặc khóa thiếu quyền/mạng lỗi → gửi bản app kèm dòng báo |
| Báo điều phối, sản xuất, Trưởng nhóm AI | như cũ | như cũ (tin nội bộ, không gửi khách) |
| Màn Khách lâu chưa gọi mực, Công nợ khách hàng, Tin gửi khách | như cũ | như cũ (người bấm tay) |

Bản tin sáng ONE cần thêm quyền: ONE › App kết nối › app Bán hàng › Đổi quyền, tick **Đọc bản tin sáng để gửi Zalo cho giám đốc**
(`reports.read`, ONE-158). Chưa tick thì app gửi bản của app kèm dòng "ONE chưa có bản tin sáng hôm nay".

**Giám đốc hỏi ONE qua Zalo** (`app/one_hoi.py`, ONE-228): giám đốc nhắn trợ lý Zalo câu tổng hợp như "tháng này ai nợ nhiều nhất",
trợ lý gọi `POST /ext/v1/ask` và app gửi **nguyên văn** câu trả lời của ONE; AI không thấy số, tên khách. Không có lãi, giá vốn.
Cần ONE bản có §152 và quyền **Hỏi ONE thay giám đốc qua Zalo** (`answers.read`) ở ONE › App kết nối › app Bán hàng › Đổi quyền.
Chưa tích thì trợ lý nói cần tích quyền, các câu khác vẫn như cũ. Tắt hẳn: `TD_ONE_HOI=false`.

Luôn áp dụng (bật hay không): khách vừa nhận (hoặc đang được gửi) tin ONE qua Zalo trong 7 ngày thì không lên đợt ZNS nào,
và tin ZNS của khách đó trong đợt đang gửi bị bỏ (cùng luật 1 tin/7 ngày).

**Lưu ý trước khi bật:**
- Chỉ bật sau khi đã thấy ONE gửi được tin qua Zalo (một tin "Gửi qua Zalo" báo "sent"). Công tắc chỉ xét cấu hình, không biết
  ONE có đang gửi thật không: nếu ONE tắt AI làm thay, anh chưa bấm gửi, hoặc mạng lỗi thì khách không được nhắc mà app không báo.
- ZNS nhắc mực gửi theo SĐT. Tin ONE đi qua chat Zalo Bot đã gắn khách; khách chưa có chat thì tin quay về anh ở ONE ("no_chat")
  để gọi hoặc gửi tay.
Tắt lại: `TD_ONE_QUYET_NHAC=false` rồi cập nhật; không cần migration.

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
