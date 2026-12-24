Computer Networks Project: Socket App

Ứng dụng chat nội bộ nhiều người dùng qua TCP socket

- Mọi tài khoản đều thấy nhau và nhắn riêng được cho nhau.
- Ai cũng tạo được nhóm. **Người tạo nhóm là admin của nhóm đó**, có quyền thêm, đuổi thành viên và xóa nhóm.
- Client tự phát hiện mất kết nối, tự kết nối lại và đăng nhập lại.

## Các lệnh

| Lệnh | Tác dụng | Ai dùng được |
|---|---|---|
| `/register <tên> <mật khẩu>` | Đăng ký | Mọi người |
| `/login <tên> <mật khẩu>` | Đăng nhập | Mọi người |
| `/users` | Xem mọi tài khoản, ai đang online | Đã đăng nhập |
| `/pm <tên> <nội dung>` | Nhắn riêng | Đã đăng nhập |
| `/create <nhóm>` | Tạo nhóm và trở thành admin | Đã đăng nhập |
| `/groups` | Xem các nhóm của mình | Đã đăng nhập |
| `/chat <nhóm>` | Chọn nhóm, sau đó gõ chữ rồi Enter để chat | Thành viên nhóm |
| `/leave` | Rời nhóm đang chọn | Thành viên nhóm |
| `/add <tên>` | Thêm người vào nhóm đang chọn | Admin nhóm |
| `/kick <tên>` | Đuổi người khỏi nhóm đang chọn | Admin nhóm |
| `/delete` | Xóa nhóm đang chọn | Admin nhóm |

Admin rời nhóm thì người vào nhóm sớm nhất trong số còn lại lên thay. Người cuối cùng rời thì nhóm bị xóa.

## Giao thức

Tầng giao vận là TCP, cổng 9034. TCP chỉ chuyển một luồng byte, không giữ ranh giới tin nhắn, nên mỗi gói tự mang độ dài:

```
+-------------+----------+----------+----------+-----
| độ dài (2)  | loại (1) | trường 1 | trường 2 | ...       trường = độ dài (2) + nội dung UTF-8
+-------------+----------+----------+----------+-----
```

Số nguyên theo thứ tự byte mạng (big-endian). Danh sách loại tin nằm ở đầu file `packet.py`.

Ví dụ `an` nhắn "hi" vào nhóm `doan`, trong nhóm còn có `binh`:

```
  an                         server                        binh
   |---- LOGIN an, *** ------->|                             |
   |<--- WELCOME an -----------|---- NOTICE an đã online --->|
   |---- MSG doan, hi -------->|                             |
   |                           |---- CHAT doan, an, hi ----->|
   |---- PING ---------------->|          (mỗi 2 giây)       |
   |<--- PONG -----------------|                             |
```

Lỗi trả về bằng gói `ERROR` gồm mã lỗi và lời giải thích. Các mã: `BAD_NAME`, `BAD_PASSWORD`, `NAME_TAKEN`, `SERVER_FULL`,
`BAD_LOGIN`, `ALREADY_LOGGED_IN`, `REPLACED`, `NOT_LOGGED_IN`, `NOT_MEMBER`, `NO_PERMISSION`, `NO_USER`, `USER_OFFLINE`,
`ALREADY_MEMBER`, `BAD_TEXT`, `BAD_REQUEST`.

## Hạn chế

- Không mã hóa: mật khẩu và tin nhắn đi trên mạng dạng rõ. Server đọc được cả tin nhắn riêng.
- Không lưu và không gửi bù tin nhắn. Người offline không nhận được tin, kể cả tin nhóm.
- Tin gửi ngay trước khi phát hiện mất kết nối có thể mất mà người gửi không biết, vì chưa có báo nhận ở tầng ứng dụng.
- Chỉ có một server: server dừng thì mọi người mất liên lạc cho tới khi nó chạy lại.
- Tối đa 500 kết nối và 1000 tài khoản.

## Nguồn tham khảo 

- Brian "Beej" Hall, *Beej's Guide to Network Programming*, mục 7.3 (`select()`) và 7.6 (đóng gói dữ liệu).

