"""
packet.py -- giao thức tầng ứng dụng, dùng chung cho server và client.

Định dạng gói tin (Beej mục 7.6 "Son of Data Encapsulation"):

    +---------+----------+------------------------+
    | len (1) | name (8) | chatdata (0..128 byte) |
    +---------+----------+------------------------+

    len  = 8 + số byte chatdata (KHÔNG tính chính byte len)
    name = tên người gửi, thiếu thì chèn byte 0

Gói đầu tiên client gửi có chatdata rỗng, nghĩa là "tôi vào phòng, tên là name".
"""

PORT = 9034
NAME_LEN = 8
DATA_MAX = 128


def pack(name, text):
    """Đóng gói: đổi (tên, nội dung) thành dãy byte để gửi đi."""
    name_bytes = name.encode("utf-8")      # socket chỉ gửi được byte, không gửi được chữ
    text_bytes = text.encode("utf-8")
    if len(name_bytes) > NAME_LEN or len(text_bytes) > DATA_MAX:
        raise ValueError("tên hoặc nội dung quá dài")

    length = NAME_LEN + len(text_bytes)
    return bytes([length]) + name_bytes.ljust(NAME_LEN, b"\0") + text_bytes


class PacketReader:
    """Ghép các mảnh recv() lại và cắt ra từng gói. Mỗi kết nối cần một cái RIÊNG."""

    def __init__(self):
        self.buffer = b""

    def feed(self, data):
        """Nối dữ liệu vừa recv() được vào cuối bộ đệm."""
        self.buffer += data

    def next_packet(self):
        """Trả về (tên, nội dung), hoặc None nếu chưa đủ byte cho một gói."""
        if len(self.buffer) < 1:
            return None                     # chưa có cả byte len

        length = self.buffer[0]
        if not NAME_LEN <= length <= NAME_LEN + DATA_MAX:
            raise ValueError("độ dài gói vô lý")   # không tin dữ liệu từ mạng

        total = 1 + length
        if len(self.buffer) < total:
            return None                     # mới có một phần gói, chờ recv() lần sau

        name = self.buffer[1:1 + NAME_LEN].rstrip(b"\0")
        text = self.buffer[1 + NAME_LEN:total]
        self.buffer = self.buffer[total:]   # giữ lại phần thừa: đầu của gói sau

        # errors="replace": byte không phải UTF-8 thì hiện ký tự thay thế, không làm sập chương trình
        return name.decode("utf-8", "replace"), text.decode("utf-8", "replace")
