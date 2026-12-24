"""
packet.py -- giao thức tầng ứng dụng, dùng chung cho server và client.

GÓI TIN
    +-------------+----------+----------+----------+-----
    | độ dài (2)  | loại (1) | trường 1 | trường 2 | ...
    +-------------+----------+----------+----------+-----
    độ dài = số byte phía sau nó (loại + các trường)

MỖI TRƯỜNG
    +-------------+------------------+
    | độ dài (2)  | nội dung (UTF-8) |
    +-------------+------------------+
    Nhờ có độ dài riêng, "dat" và "an123" không bị dính thành "datan123".

Mọi số nguyên 2 byte đều là big-endian (network byte order), ký hiệu "!H" trong struct.
Ý tưởng "độ dài đứng trước" lấy từ Beej mục 7.6 (Son of Data Encapsulation).

CLIENT -> SERVER
    REGISTER  tên, mật khẩu
    LOGIN     tên, mật khẩu
    LIST      (không có)              mọi tài khoản, ai đang online
    PM        người nhận, nội dung    nhắn riêng
    MSG       nhóm, nội dung          nhắn vào nhóm        (thành viên của nhóm)
    GROUPS    (không có)              các nhóm của tôi
    CREATE    nhóm                    tạo nhóm, người tạo là admin
    ADD       nhóm, tên               thêm người           (admin của nhóm)
    KICK      nhóm, tên               đuổi người           (admin của nhóm)
    LEAVE     nhóm                    rời nhóm             (thành viên của nhóm)
    DELETE    nhóm                    xóa nhóm             (admin của nhóm)
    PING      (không có)              tôi còn sống

SERVER -> CLIENT
    OK        thông báo
    ERROR     mã lỗi, thông báo
    WELCOME   tên                             đăng nhập xong
    USERS     tên, "online"/"offline", ...    lặp lại cho từng tài khoản
    PRIVATE   người gửi, nội dung             tin riêng
    CHAT      nhóm, người gửi, nội dung       tin nhóm
    GROUP     nhóm, admin, "tên, tên, ..."    một gói cho mỗi nhóm
    NOTICE    thông báo                       ai online/offline, thay đổi trong nhóm
    PONG      (không có)                      trả lời PING
"""
import struct

PORT = 9034
MAX_LEN = 65535         # số lớn nhất ghi được trong 2 byte
MAX_TEXT = 4096         # nội dung tin nhắn, tính bằng byte
MAX_NAME = 32           # tên người dùng, tên nhóm, tính bằng byte

# Heartbeat: client gửi PING đều đặn. Bên nào không nghe thấy gì từ bên kia quá
# DEAD_AFTER giây thì coi như mất kết nối, dù TCP chưa báo lỗi.
PING_EVERY = 2          # giây
DEAD_AFTER = 6          # giây

# Loại tin: client -> server
REGISTER, LOGIN, MSG, PM, LIST, KICK, PING = 1, 2, 3, 4, 5, 6, 7
GROUPS, CREATE, ADD, LEAVE, DELETE = 8, 9, 10, 11, 12
# Loại tin: server -> client
OK, ERROR, WELCOME, CHAT, PRIVATE, USERS, NOTICE, PONG = 101, 102, 103, 104, 105, 106, 107, 108
GROUP = 109


def pack(msg_type, *fields):
    """Đóng gói. Ví dụ: pack(PM, "an", "chào") -> dãy byte để gửi."""
    body = bytes([msg_type])
    for field in fields:
        data = field.encode("utf-8")        # socket chỉ gửi được byte, không gửi được chữ
        if len(data) > MAX_LEN:
            raise ValueError("trường quá dài")
        body += struct.pack("!H", len(data)) + data
    if len(body) > MAX_LEN:
        raise ValueError("gói quá dài")
    return struct.pack("!H", len(body)) + body


def unpack(body):
    """Tách phần thân gói thành (loại, [các trường]). Sai định dạng -> ValueError."""
    if not body:
        raise ValueError("gói rỗng")
    fields = []
    pos = 1                                 # byte 0 là loại tin
    while pos < len(body):
        if pos + 2 > len(body):
            raise ValueError("thiếu độ dài trường")
        (length,) = struct.unpack("!H", body[pos:pos + 2])
        pos += 2
        if pos + length > len(body):
            raise ValueError("trường dài hơn gói")
        # decode() gặp byte không phải UTF-8 báo UnicodeDecodeError, cũng là ValueError
        fields.append(body[pos:pos + length].decode("utf-8"))
        pos += length
    return body[0], fields


class PacketReader:
    """Ghép các mảnh recv() lại và cắt ra từng gói. Mỗi kết nối cần một cái RIÊNG."""

    def __init__(self):
        self.buffer = bytearray()

    def feed(self, data):
        """Nối dữ liệu vừa recv() được vào cuối bộ đệm."""
        self.buffer += data

    def next_packet(self):
        """Trả về (loại, [các trường]), hoặc None nếu chưa đủ byte cho một gói."""
        if len(self.buffer) < 2:
            return None                     # chưa đủ cả phần độ dài
        (length,) = struct.unpack("!H", self.buffer[:2])
        if len(self.buffer) < 2 + length:
            return None                     # mới có một phần gói, chờ recv() lần sau
        body = bytes(self.buffer[2:2 + length])
        del self.buffer[:2 + length]        # phần thừa còn lại là đầu của gói sau
        return unpack(body)
