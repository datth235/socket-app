"""
accounts.py -- lưu tài khoản vào file users.json.

Không lưu mật khẩu gốc, chỉ lưu kết quả băm (hash): từ mật khẩu tính ra hash thì dễ,
từ hash suy ngược lại mật khẩu thì rất khó. salt là chuỗi ngẫu nhiên riêng cho từng
người, để hai người trùng mật khẩu vẫn có hash khác nhau.

Tài khoản đăng ký ĐẦU TIÊN là admin, các tài khoản sau là user thường.
"""
import hashlib
import hmac
import json
import os

# scrypt cố ý chạy chậm (vài chục ms) để kẻ lấy được file khó dò thử hàng loạt mật khẩu.
# n càng lớn càng chậm. Mỗi tài khoản ghi lại n của mình để lần sau tính lại cho đúng.
SCRYPT_N = 2**14


def hash_password(password, salt, n):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=8, p=1).hex()


class Accounts:
    def __init__(self, path):
        self.path = path
        self.users = {}         # tên -> {"role", "salt", "n", "hash"}
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                self.users = json.load(f)

    def save(self):
        # Ghi ra file tạm rồi mới đổi tên: server tắt giữa chừng thì file cũ vẫn nguyên.
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.users, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    def add(self, name, password, n=SCRYPT_N):
        """Thêm vào bộ nhớ, chưa ghi file. Trả về False nếu tên đã có người dùng."""
        if name in self.users:
            return False
        salt = os.urandom(16)
        self.users[name] = {
            "role": "user" if self.users else "admin",
            "salt": salt.hex(),
            "n": n,
            "hash": hash_password(password, salt, n),
        }
        return True

    def register(self, name, password):
        if not self.add(name, password):
            return False
        self.save()
        return True

    def check(self, name, password):
        """Trả về vai trò ("admin" hoặc "user") nếu đúng tên và mật khẩu, None nếu sai."""
        user = self.users.get(name)
        if user is None:
            return None
        computed = hash_password(password, bytes.fromhex(user["salt"]), user["n"])
        return user["role"] if hmac.compare_digest(computed, user["hash"]) else None
