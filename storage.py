"""
storage.py -- đọc và ghi dữ liệu JSON xuống đĩa.
"""
import json
import os


def load_json(path):
    """Trả về dict rỗng nếu file chưa có."""
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def save_json(path, data):
    # Ghi ra file tạm rồi mới đổi tên: server tắt giữa chừng thì file cũ vẫn nguyên.
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)
