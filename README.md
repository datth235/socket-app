Computer Networks Project: Socket App

Ứng dụng chat nội bộ nhiều người dùng qua TCP socket

- Mọi tài khoản đều thấy nhau và nhắn riêng được cho nhau.
- Ai cũng tạo được nhóm. **Người tạo nhóm là admin của nhóm đó**, có quyền thêm, đuổi thành viên và xóa nhóm.
- Client tự phát hiện mất kết nối, tự kết nối lại và đăng nhập lại.

## Cách chạy

Cần Python 3.8 trở lên, không phải cài thêm thư viện. Đã kiểm thử với 3.13 trên Windows 10 và 3.14 trên Ubuntu (WSL2).

**Một máy** chạy server (thêm `--trace` để in từng bước của socket khi demo):

```
python server.py
```

**Mọi người**, kể cả máy chạy server, chạy một trong hai loại client:

```
python web_client.py 127.0.0.1    giao diện web, tự mở trình duyệt
python client.py 127.0.0.1        dòng lệnh
```

Client ở máy khác thì thay `127.0.0.1` bằng IP của máy chạy server (xem bằng `ipconfig`). Các máy phải chung mạng LAN/Wi-Fi, dùng cùng một bản `packet.py`, và firewall trên máy server phải cho phép Python. Muốn thử nhiều người trên một máy thì mở nhiều terminal, mỗi lần chạy client là một người.

| Lỗi | Nguyên nhân thường gặp |
|---|---|
| `timed out` | Sai IP, khác mạng, hoặc bị firewall chặn |
| `WinError 10061` | Đúng máy nhưng server chưa chạy hoặc sai cổng |
| `WinError 10048` | Cổng đang bị chiếm, thường do một server khác vẫn đang chạy |

## Cấu trúc mã nguồn

| File | Nội dung |
|---|---|
| `packet.py` | Giao thức: định dạng gói tin, đóng gói, cắt gói (framing). Nên đọc trước |
| `server.py` | Server một luồng dùng `select()`: xử lý lệnh, phân quyền, quản lý kết nối |
| `client.py` | Lớp `Connection` (kết nối, heartbeat, kết nối lại) và giao diện dòng lệnh |
| `web_client.py`, `web/` | Giao diện web: cầu nối HTTP ↔ TCP dùng lại lớp `Connection`, và trang HTML/CSS/JS |
| `accounts.py`, `groups.py`, `storage.py` | Tài khoản, nhóm, đọc/ghi file JSON |
| `test_chat.py`, `test_web.py` | Kiểm thử chức năng, kiểm thử cầu nối web |
| `plots/` | Biểu đồ kết quả đo |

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

## Kiểm thử

```
python -m unittest -v test_chat test_web
```

Test tự bật server riêng ở cổng trống với dữ liệu tạm, không đụng tới dữ liệu thật.

## Đo đạc

Bộ đo `do_dac/` và dữ liệu `results/` không nằm trong repo này mà đi kèm gói nộp bài. Chạy trong Linux hoặc WSL, không cần sudo, khoảng 35 phút:

```
bash do_dac/run.sh                                         toàn bộ, ghi vào results/
bash do_dac/run.sh --quick --only KB1a --out /tmp/demo     chạy thử khoảng 30 giây
python do_dac/plot.py                                      vẽ biểu đồ, cần pip install matplotlib
```

Khi chạy thử phải có `--out`, nếu không kết quả thử sẽ ghi đè lên `results/`.

| Kịch bản | Thay đổi |
|---|---|
| KB1a, KB1b | Số client; tốc độ gửi |
| KB2 | Cỡ tin nhắn |
| KB3a, KB3b | Độ trễ; tỷ lệ mất gói, giả lập bằng `tc netem` |
| KB4 | Client chết, client treo, server chết, đứt mạng |

## Hạn chế

- Không mã hóa: mật khẩu và tin nhắn đi trên mạng dạng rõ. Server đọc được cả tin nhắn riêng.
- Không lưu và không gửi bù tin nhắn. Người offline không nhận được tin, kể cả tin nhóm.
- Tin gửi ngay trước khi phát hiện mất kết nối có thể mất mà người gửi không biết, vì chưa có báo nhận ở tầng ứng dụng.
- Chỉ có một server: server dừng thì mọi người mất liên lạc cho tới khi nó chạy lại.
- Tối đa 500 kết nối và 1000 tài khoản.

## Nguồn tham khảo và khai báo AI

- Brian "Beej" Hall, *Beej's Guide to Network Programming*, mục 7.3 (`select()`) và 7.6 (đóng gói dữ liệu).
- Mã nguồn, bài test, bộ đo, giao diện web và README được viết với sự hỗ trợ của Claude Code (Anthropic).
