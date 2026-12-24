"""
groups.py -- các nhóm chat, lưu vào file groups.json.

Người tạo nhóm là admin của nhóm đó. Quyền admin chỉ có tác dụng trong nhóm của mình:
một người có thể là admin nhóm này và là thành viên thường ở nhóm khác.
"""
from storage import load_json, save_json


class Groups:
    def __init__(self, path):
        self.path = path
        self.groups = load_json(path)       # tên nhóm -> {"admin": tên, "members": [tên, ...]}

    def save(self):
        save_json(self.path, self.groups)

    def create(self, group, creator):
        """Trả về False nếu tên nhóm đã có."""
        if group in self.groups:
            return False
        self.groups[group] = {"admin": creator, "members": [creator]}
        self.save()
        return True

    def members(self, group):
        """Danh sách thành viên, rỗng nếu không có nhóm này."""
        return self.groups[group]["members"] if group in self.groups else []

    def admin(self, group):
        return self.groups[group]["admin"]

    def of(self, name):
        """Các nhóm mà một người đang tham gia."""
        return sorted(g for g, info in self.groups.items() if name in info["members"])

    def add(self, group, name):
        self.groups[group]["members"].append(name)
        self.save()

    def delete(self, group):
        """Xóa hẳn nhóm, tên nhóm dùng lại được."""
        del self.groups[group]
        self.save()

    def remove(self, group, name):
        """Bỏ một người khỏi nhóm.

        Nếu đó là admin thì người vào nhóm sớm nhất trong số còn lại lên thay,
        để nhóm không bao giờ thiếu admin. Không còn ai thì xóa nhóm.
        """
        info = self.groups[group]
        info["members"].remove(name)
        if not info["members"]:
            del self.groups[group]
        elif info["admin"] == name:
            info["admin"] = info["members"][0]
        self.save()
