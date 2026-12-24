"""
accounts.py -- lưu tài khoản vào file users.json.

Không lưu mật khẩu gốc, chỉ lưu kết quả băm (hash): từ mật khẩu tính ra hash thì dễ,
từ hash suy ngược lại mật khẩu thì rất khó. salt là chuỗi ngẫu nhiên riêng cho từng
người, để hai người trùng mật khẩu vẫn có hash khác nhau.
"""
import hashlib
import hmac
import os

from storage import load_json, save_json

# scrypt cố ý chạy chậm (vài chục ms) để kẻ lấy được file khó dò thử hàng loạt mật khẩu.
# n càng lớn càng chậm. Mỗi tài khoản ghi lại n của mình để lần sau tính lại cho đúng.
SCRYPT_N = 2**14


def hash_password(password, salt, n):
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=n, r=8, p=1).hex()


class Accounts:
    def __init__(self, path):
        self.path = path
        self.users = load_json(path)        # tên -> {"salt", "n", "hash"}

    def save(self):
        save_json(self.path, self.users)

    def add(self, name, password, n=SCRYPT_N):
        """Thêm vào bộ nhớ, chưa ghi file. Trả về False nếu tên đã có người dùng."""
        if name in self.users:
            return False
        salt = os.urandom(16)
        self.users[name] = {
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
        """Trả về True nếu đúng tên và mật khẩu."""
        user = self.users.get(name)
        if user is None:
            return False
        computed = hash_password(password, bytes.fromhex(user["salt"]), user["n"])
        return hmac.compare_digest(computed, user["hash"])
