# Bật tự cập nhật app trên máy chủ Z2

Sau khi bật, mỗi lần anh gộp (merge) một PR vào `main`, máy Z2 tự lấy bản mới vào **giờ trưa (11:45–13:15)** hoặc **buổi tối (18:00–22:30)**, rồi nhắn Zalo cho anh qua bot canh máy. Anh không phải gõ lệnh cập nhật nữa.

Mỗi lần cập nhật, máy tự làm theo thứ tự:

1. Sao lưu database vào `/var/backups/thanhduc/truoc-cap-nhat/` (giữ 10 bản gần nhất).
2. Lấy code mới và dựng bản mới. Dựng lỗi thì dừng, app vẫn chạy bản cũ, không ai bị gián đoạn.
3. Bật bản mới, chờ tối đa 3 phút cho app trả lời và database lên đúng bản mới.
4. App không lên thì **tự quay lại bản cũ**. Nếu database đã bị đổi thì trả database về bản sao lưu ở bước 1.
5. Nhắn Zalo: ✅ thành công (kèm danh sách thay đổi), ⚠️ lỗi nhưng đã tự quay lại, hoặc 🔴 cần gọi Claude ngay.

Bản bị lỗi sẽ không thử lại mỗi 15 phút. Máy chờ tới khi `main` có bản mới hơn (thường là bản sửa lỗi).

Cần có trước: bot Zalo canh máy đã chạy (hướng dẫn `bat-canh-may-chu-tren-z2.md`). Không có bot thì máy vẫn tự cập nhật, chỉ là không nhắn tin.

---

## Bước 1. Cập nhật tay lần cuối

Đăng nhập Z2 (ssh từ máy Windows như mọi khi), rồi chạy 2 lệnh cập nhật quen thuộc để Z2 có script mới:

**[Z2]**
```
cd ~/THANHDUC-APP && git pull origin main
docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.tunnel.yml --env-file deploy/.env up -d --build
```

## Bước 2. Thử trước khi bật

**[Z2]**
```
cd ~/THANHDUC-APP
scripts/tu-cap-nhat.sh --xem
python3 scripts/canh_may.py --gui-tin "Thử tin tự cập nhật"
```

- Lệnh thứ nhất phải in: `Đang chạy bản mới nhất (...)`. Nếu báo lỗi GitHub thì chạy `gh auth status` và chụp màn hình gửi Claude.
- Lệnh thứ hai: điện thoại anh phải nhận được tin Zalo "Thử tin tự cập nhật".

## Bước 3. Đặt lịch chạy 15 phút một lần

**[Z2]**
```
crontab -e
```

Thêm **một dòng** này vào cuối file (để nguyên các dòng sao lưu 23:00 và canh máy đang có), lưu lại (nano: Ctrl+O, Enter, Ctrl+X):

```
*/15 * * * * /home/tuan/THANHDUC-APP/scripts/tu-cap-nhat.sh >> /var/backups/thanhduc/tu-cap-nhat.log 2>&1
```

Kiểm tra đã lưu: `crontab -l` phải thấy dòng trên.

Xong. Lần gộp PR tới, trưa hoặc tối anh sẽ nhận tin ✅ trên Zalo.

---

## Lệnh hay dùng

**[Z2]** (chạy trong `~/THANHDUC-APP`)

| Việc | Lệnh |
| --- | --- |
| Xem có bản mới chưa | `scripts/tu-cap-nhat.sh --xem` |
| Cập nhật ngay, không chờ khung giờ | `scripts/tu-cap-nhat.sh --ngay` |
| Tạm dừng tự cập nhật | `touch ~/.thanhduc-tam-dung-cap-nhat` |
| Bật lại tự cập nhật | `rm ~/.thanhduc-tam-dung-cap-nhat` |
| Xem nhật ký cập nhật | `tail -50 /var/backups/thanhduc/tu-cap-nhat.log` |

`--ngay` vẫn sao lưu, kiểm tra và tự quay lại như khi chạy tự động. Chỉ nên dùng ngoài giờ đông khách, vì app tắt khoảng 30 giây lúc đổi bản.

### Đổi khung giờ

Thêm dòng sau vào `deploy/.env` (sửa giờ theo ý anh, giờ Việt Nam, nhiều khung cách nhau dấu phẩy):

```
TU_CAP_NHAT_GIO=11:45-13:15,18:00-22:30
```

Không cần khởi động lại gì, lần chạy sau sẽ dùng giờ mới. Nên tránh 23:00 vì lúc đó máy đang sao lưu.

---

## Khi nhận tin trên Zalo

- **✅ Đã tự cập nhật:** không cần làm gì.
- **⚠️ ... đã tự quay lại bản cũ:** app vẫn chạy bình thường. Anh nhắn Claude "bản mới lỗi, đã tự quay lại", kèm nội dung tin Zalo. Claude sửa xong, gộp PR mới thì máy tự cập nhật lại.
- **⚠️ ... file bị sửa tay / ổ đĩa đầy / sao lưu lỗi:** máy chưa cập nhật, app vẫn chạy bản cũ. Làm theo hướng dẫn trong tin, hoặc nhắn Claude.
- **🔴 ...:** app có thể đang hỏng. Nhắn Claude ngay, gửi kèm kết quả lệnh `tail -100 /var/backups/thanhduc/tu-cap-nhat.log`.

Lưu ý: nếu phải quay lại database, mọi thứ nhập vào app trong khoảng 3 phút lúc bản lỗi đang bật sẽ mất (app lúc đó thường không mở được nên gần như không có ai nhập).

## Tắt hẳn

`crontab -e`, xóa dòng `tu-cap-nhat.sh`, lưu lại. Từ đó cập nhật tay bằng 2 lệnh ở Bước 1 như trước.
