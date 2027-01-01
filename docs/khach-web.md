# Khách web: form trên website vào thẳng app (TUẤN 30/12/2026)

Khách gửi yêu cầu báo giá hoặc đặt hàng trên website. App tự đọc website mỗi 1–2 phút, không qua ONE, nên ONE tắt vẫn không sót khách.

## App làm gì
1. Đọc cổng chỉ đọc của website (plugin công cụ Thành Đức, 48 giờ gần nhất). Mỗi yêu cầu ghi một dòng `web_requests`, không nhân đôi.
2. Giao cho nhân viên kinh doanh đang ít việc nhất, hạn trả lời 5 phút trong giờ làm (ngoài giờ thì tính từ đầu giờ làm kế tiếp).
3. Nhắn Zalo cho người được giao, hiện ở **Việc của tôi**; quá hạn thì Trưởng nhóm AI nhắc như các việc khác.
4. Nhân viên mở **Bán hàng › Khách web**: gọi, bấm **Tạo báo giá** (tự điền nguồn Website, mã chiến dịch) rồi bấm **Đã trả lời** hoặc **Bỏ**.

Người bán chỉ thấy khách của mình; giám đốc thấy hết.

## Nối website (giám đốc, làm một lần)
1. Mở wp-admin › **WooCommerce › Cổng ONE**, chép **địa chỉ** và **khóa** đang có. **Đừng bấm "Tạo khóa mới"**: ONE đang dùng chung khóa này, đổi là ONE mất kết nối.
2. Mở app › **Bán hàng › Khách web › Nối website**, dán hai thứ đó, tích bật, bấm Lưu. Khóa được cất dạng mã hóa, không hiện lại. Đừng gửi khóa qua chat.
3. Khoảng 2 phút sau trang này báo giờ đọc gần nhất. Yêu cầu khách gửi **trước** lúc nối chỉ hiện để tra, không giao việc.

Website không đọc được quá 30 phút thì app nhắn Zalo giám đốc một lần mỗi ngày kèm việc cần làm.

## Khi ONE đang chạy
Khóa của app Bán hàng ở ONE › **App kết nối** phải có quyền **"Gửi khách hỏi mới của kênh app nối"**. Thiếu quyền này thì ONE không biết app đã nhận khách
và sau 10 phút vẫn giao thêm một Việc trùng.

App báo ONE mã yêu cầu và giờ đã trả lời (không gửi tên, số điện thoại) để ONE không giao trùng việc. ONE bản cũ chưa hiểu phần này thì app bỏ qua,
mọi thứ ở app vẫn chạy.

## Tắt, quay lại
Bỏ tích ở **Nối website**. Quay lại code: `alembic downgrade 0148` (mất danh sách khách web đã nhận và phần nối).
