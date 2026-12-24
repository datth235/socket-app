Computer Networks Project: Socket App

Ứng dụng chat nội bộ nhiều người dùng qua TCP socket (ET4230, đề 12). Viết bằng Python, chỉ dùng thư viện chuẩn.

- Mọi tài khoản đều thấy nhau và nhắn riêng được cho nhau.
- Ai cũng tạo được nhóm. **Người tạo nhóm là admin của nhóm đó**, có quyền thêm, đuổi thành viên và xóa nhóm.
- Client tự phát hiện mất kết nối, tự kết nối lại và đăng nhập lại.

## Cách chạy

Cần Python 3.8 trở lên. Đã kiểm thử với 3.13 trên Windows 10 và 3.14 trên Ubuntu (WSL2).

**Một máy** chạy server:

```
python server.py
```

**Mọi người** (kể cả máy chạy server) chạy client, nhập IP của máy chạy server:

```
python client.py 127.0.0.1        nếu ở cùng máy với server
python client.py 172.20.10.3      nếu ở máy khác, xem IP bằng lệnh ipconfig trên máy server
```

**Giao diện web** thay cho dòng lệnh: chạy `web_client.py` thay `client.py`, trình duyệt sẽ tự mở.

```
python web_client.py 127.0.0.1
```

Mỗi người chạy `web_client.py` trên máy của mình. Muốn thử nhiều người trên một máy thì mở nhiều terminal, mỗi lần chạy là một người.

Các máy phải chung mạng LAN/Wi-Fi và dùng cùng một bản `packet.py`. Firewall trên máy server phải cho phép Python.

| Lỗi | Nguyên nhân thường gặp |
|---|---|
| `timed out` | Sai IP (IP có thể đổi khi vào lại Wi-Fi), khác mạng, hoặc bị firewall chặn |
| `WinError 10061` | Đúng máy nhưng server chưa chạy, sai cổng, hoặc gõ nhầm IP bắt đầu bằng `127` |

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

## Cấu trúc mã nguồn

| File | Nội dung |
|---|---|
| `packet.py` | Giao thức: định dạng gói tin, đóng gói, cắt gói (framing). Nên đọc trước |
| `server.py` | Server một luồng dùng `select()`: xử lý lệnh, phân quyền, quản lý kết nối |
| `client.py` | Lớp `Connection` (kết nối, heartbeat, kết nối lại) và giao diện dòng lệnh |
| `web_client.py`, `web/` | Giao diện web: cầu nối HTTP ↔ TCP dùng lại lớp `Connection`, và trang HTML/CSS/JS |
| `accounts.py`, `groups.py`, `storage.py` | Tài khoản, nhóm, đọc/ghi file JSON |
| `test_chat.py`, `test_web.py` | Kiểm thử chức năng, kiểm thử cầu nối web |
| `do_dac/` | Bot giả lập nhiều client, kịch bản đo, vẽ biểu đồ |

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

## Kiểm thử

```
python -m unittest -v test_chat test_web
```

Test tự bật server riêng ở cổng trống với dữ liệu tạm, không đụng tới dữ liệu thật.

## Đo đạc

Chạy trong Linux hoặc WSL, không cần sudo, khoảng 35 phút:

```
bash do_dac/run.sh
```

Sau đó vẽ biểu đồ (cần `pip install matplotlib`):

```
python do_dac/plot.py
```

Tham số nằm trong `do_dac/config.json`, dữ liệu ở `results/`, biểu đồ ở `plots/`.

## Hạn chế

- Không mã hóa: mật khẩu và tin nhắn đi trên mạng dạng rõ. Server đọc được cả tin nhắn riêng.
- Không lưu và không gửi bù tin nhắn. Người offline không nhận được tin, kể cả tin nhóm.
- Tin gửi ngay trước khi phát hiện mất kết nối có thể mất mà người gửi không biết, vì chưa có báo nhận ở tầng ứng dụng.
- Chỉ có một server: server dừng thì mọi người mất liên lạc cho tới khi nó chạy lại.
- Tối đa 500 kết nối và 1000 tài khoản.

## Nguồn tham khảo 

- Brian "Beej" Hall, *Beej's Guide to Network Programming*, mục 7.3 (`select()`) và 7.6 (đóng gói dữ liệu).

