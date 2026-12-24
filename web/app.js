// app.js -- phần chạy trong trình duyệt.
//
//   GET /events  -> onEvent() sửa "state" -> render() vẽ lại màn hình từ "state"
//   bấm nút      -> call() gửi POST /api/<lệnh> cho web_client.py
//
// Tên người, tên nhóm và nội dung tin đều do người khác gõ, nên luôn gán bằng textContent.
// Dùng innerHTML thì một tin nhắn chứa thẻ HTML có thể chạy được mã trong trang này.

const $ = (id) => document.getElementById(id);
const openedAt = Date.now() / 1000;     // sự kiện cũ hơn lúc này là được phát lại

const state = {
  connected: false,
  server: "",
  me: null,             // tên mình, null = chưa đăng nhập
  users: [],            // {name, online}
  groups: [],           // {name, admin, members}
  messages: {},         // "user:an" hoặc "group:doan" -> [{id, sender, text, time, state, error}]
  unread: {},           // như trên -> số tin chưa đọc
  open: null,           // cuộc trò chuyện đang mở, ví dụ "user:an"
  busy: false,          // đang chờ server trả lời đăng nhập/đăng ký
  authError: "",
};


// ---------- Nhận sự kiện ----------

function onEvent(event) {
  const isNew = event.time >= openedAt;
  switch (event.type) {
    case "reset":
      Object.assign(state, { me: null, users: [], groups: [], messages: {}, unread: {},
                             open: null, busy: false, authError: "" });
      document.querySelectorAll("dialog[open]").forEach((dialog) => dialog.close());
      break;
    case "status":
      state.connected = event.connected;
      state.server = event.server;
      state.busy = false;
      break;
    case "auth_error":
      state.busy = false;
      if (isNew) state.authError = event.text;
      break;
    case "welcome":
      state.me = event.name;
      state.busy = false;
      document.querySelectorAll(".auth form").forEach((form) => form.reset());
      history.replaceState(null, "", "/");  // bỏ "#dang-ky", để đăng xuất thì về trang đăng nhập
      break;
    case "lists":
      state.users = event.users;
      state.groups = event.groups;
      if (state.open?.startsWith("group:") && !openGroup()) {
        state.open = null;                  // vừa rời nhóm hoặc bị đưa ra khỏi nhóm
        $("dialog-members").close();
      }
      break;
    case "message":
      (state.messages[event.chat] ??= []).push(event);
      if (isNew && event.sender !== state.me && event.chat !== state.open) {
        state.unread[event.chat] = (state.unread[event.chat] ?? 0) + 1;
      }
      break;
    case "result": {
      const message = Object.values(state.messages).flat().find((m) => m.id === event.id);
      if (message) {
        message.state = event.ok ? "sent" : "failed";
        message.error = event.text;
      }
      break;
    }
    case "notice":
      if (isNew) toast(event.text);
      break;
    case "error":
      if (isNew) toast(event.text, true);
      break;
  }
  scheduleRender();
}

const source = new EventSource("/events");
source.onmessage = (e) => onEvent(JSON.parse(e.data));
source.onerror = () => {                    // web_client.py đã tắt; trình duyệt sẽ tự nối lại
  state.connected = false;
  state.busy = false;
  scheduleRender();
};


// ---------- Gửi lệnh ----------

// Trả về câu báo lỗi, hoặc null nếu lệnh đã được gửi đi.
async function call(command, ...args) {
  try {
    const response = await fetch("/api/" + command, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(args),
    });
    return (await response.json()).error;
  } catch {
    return "chương trình web_client.py đã dừng, hãy chạy lại";
  }
}

async function callOrToast(command, ...args) {
  const error = await call(command, ...args);
  if (error) toast(error, true);
  return !error;
}

async function authenticate(command, name, password) {
  state.busy = true;
  state.authError = "";
  render();
  const error = await call(command, name, password);
  if (error) {
    state.busy = false;
    state.authError = error;
    render();
  }
}

$("form-login").addEventListener("submit", (e) => {
  e.preventDefault();
  const form = e.target.elements;
  authenticate("login", form.name.value.trim(), form.password.value);
});

$("form-register").addEventListener("submit", (e) => {
  e.preventDefault();
  const form = e.target.elements;
  if (form.password.value !== form.again.value) {
    state.authError = "hai mật khẩu không giống nhau";
    render();
    return;
  }
  authenticate("register", form.name.value.trim(), form.password.value);
});

$("form-message").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = e.target.elements.text;
  const text = input.value;
  if (!text.trim() || !state.open) return;
  input.value = "";
  const [kind, name] = splitKey(state.open);
  const sent = await callOrToast(kind === "user" ? "pm" : "msg", name, text);
  if (!sent && !input.value) input.value = text;    // chưa gửi được: trả lại chữ đã gõ
});

$("form-create").addEventListener("submit", async (e) => {
  e.preventDefault();
  const input = e.target.elements.group;
  if (await callOrToast("create", input.value.trim())) {
    input.value = "";
    $("dialog-create").close();
  }
});

$("form-add").addEventListener("submit", (e) => {
  e.preventDefault();
  callOrToast("add", openGroup().name, e.target.elements.name.value);
});

$("leave").addEventListener("click", () => {
  const { name } = openGroup();
  if (confirm(`Rời nhóm ${name}? Muốn vào lại, bạn phải nhờ admin thêm.`)) callOrToast("leave", name);
});

$("logout").addEventListener("click", () => callOrToast("logout"));
$("back").addEventListener("click", () => openChat(null));

for (const button of document.querySelectorAll("[data-open]")) {
  button.addEventListener("click", () => $(button.dataset.open).showModal());
}
for (const button of document.querySelectorAll("[data-close]")) {
  button.addEventListener("click", () => button.closest("dialog").close());
}

window.addEventListener("hashchange", () => {
  state.authError = "";
  render();
});


// ---------- Vẽ màn hình ----------

// Nhiều sự kiện tới dồn dập (lúc phát lại) thì chỉ vẽ một lần.
let renderPlanned = false;
function scheduleRender() {
  if (renderPlanned) return;
  renderPlanned = true;
  requestAnimationFrame(render);
}

function render() {
  renderPlanned = false;
  const registering = location.hash === "#dang-ky";
  $("page-login").hidden = state.me !== null || registering;
  $("page-register").hidden = state.me !== null || !registering;
  $("page-home").hidden = state.me === null;

  $("nav-user").hidden = state.me === null;
  $("my-name").textContent = state.me ?? "";
  $("status").textContent = state.connected ? "Đã kết nối"
    : `Chưa kết nối được server ${state.server}, đang thử lại…`;
  $("status").classList.toggle("offline", !state.connected);

  if (state.me === null) renderAuth();
  else renderHome();
}

function renderAuth() {
  for (const form of [$("form-login"), $("form-register")]) {
    form.querySelector(".form-error").textContent = sentence(state.authError);
    form.querySelector(".button").disabled = state.busy || !state.connected;
  }
}

function renderHome() {
  const focused = document.activeElement?.dataset.key;      // vẽ lại sẽ làm mất ô đang chọn

  // Người đang online lên trước, còn lại giữ thứ tự tên của server.
  const users = [...state.users].sort((a, b) => b.online - a.online);
  fill($("users"), users, "Chưa có ai khác đăng ký.", (user) =>
    chatRow("user:" + user.name, userInfo(user), state.connected && user.online));
  fill($("groups"), state.groups, "Bạn chưa ở nhóm nào.", (group) =>
    chatRow("group:" + group.name, groupInfo(group)));

  const online = state.users.filter((user) => user.online).length;
  $("hello").textContent = `Chào ${state.me}.`;
  $("summary").textContent = !state.connected ? "Đang kết nối lại với server."
    : online ? `${online} người đang online. Chọn một người để bắt đầu.`
    : "Chưa có ai online. Tạo nhóm trước, mời mọi người sau.";

  $("welcome").hidden = state.open !== null;
  $("chat").hidden = state.open === null;
  $("page-home").classList.toggle("chatting", state.open !== null);
  if (state.open) renderChat();

  if (focused) document.querySelector(`[data-key="${CSS.escape(focused)}"]`)?.focus();
}

function renderChat() {
  const [kind, name] = splitKey(state.open);
  const group = openGroup();
  const user = state.users.find((u) => u.name === name);
  $("chat-name").textContent = name;
  $("chat-info").textContent = group ? groupInfo(group) : userInfo(user);
  $("open-members").hidden = !group;
  if (group) renderMembers(group);

  const list = $("messages");
  const atBottom = list.scrollHeight - list.scrollTop - list.clientHeight < 40;
  fill(list, state.messages[state.open] ?? [], "Chưa có tin nhắn nào.", (message) => {
    const mine = message.sender === state.me;
    const item = element("li", mine ? "message mine" : "message");
    if (kind === "group" && !mine) item.append(element("span", "sender", message.sender));
    item.append(element("p", "bubble", message.text));
    const time = new Date(message.time * 1000)
      .toLocaleTimeString("vi", { hour: "2-digit", minute: "2-digit" });
    const failed = message.state === "failed";
    const note = failed ? `Chưa gửi được: ${message.error}`
      : { sending: "Đang gửi…", sent: `${time} · Đã chuyển` }[message.state] ?? time;
    item.append(element("span", failed ? "note failed" : "note", note));
    return item;
  });
  if (atBottom) list.scrollTop = list.scrollHeight;
  $("form-message").querySelector(".button").disabled = !state.connected;
}

function renderMembers(group) {
  const isAdmin = group.admin === state.me;
  $("members-title").textContent = `Nhóm ${group.name}.`;
  fill($("members"), group.members, "", (name) => {
    const item = element("li", "member");
    item.append(element("span", "", name === state.me ? `${name} (bạn)` : name));
    if (name === group.admin) {
      item.append(element("span", "tag", "Admin"));
    } else if (isAdmin) {
      const button = element("button", "link danger", "Đưa ra khỏi nhóm");
      button.type = "button";
      button.addEventListener("click", () => callOrToast("kick", group.name, name));
      item.append(button);
    }
    return item;
  });

  // Chỉ admin thấy ô thêm người. Server vẫn tự kiểm tra quyền, không dựa vào việc ẩn nút này.
  const others = state.users.filter((user) => !group.members.includes(user.name));
  $("form-add").hidden = !isAdmin || others.length === 0;
  const select = $("form-add").elements.name;
  const chosen = select.value;
  select.replaceChildren(...others.map((user) => new Option(user.name)));
  if (others.some((user) => user.name === chosen)) select.value = chosen;
}


// ---------- Hàm nhỏ ----------

function element(tag, className, text = "") {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

// Thay toàn bộ nội dung danh sách; danh sách rỗng thì hiện câu emptyText.
function fill(list, items, emptyText, makeItem) {
  list.replaceChildren(...(items.length ? items.map(makeItem) : [element("li", "empty", emptyText)]));
}

function chatRow(key, info, online = false) {
  const [, name] = splitKey(key);
  const button = element("button", online ? "row online" : "row");
  button.type = "button";
  button.dataset.key = key;
  if (key === state.open) button.setAttribute("aria-current", "true");
  button.addEventListener("click", () => openChat(key));

  const text = element("span", "row-text");
  text.append(element("strong", "", name), element("small", "", info));
  button.append(element("span", "avatar", [...name][0].toUpperCase()), text);
  if (state.unread[key]) {
    const badge = element("span", "badge", state.unread[key]);
    badge.setAttribute("aria-label", `${state.unread[key]} tin chưa đọc`);
    button.append(badge);
  }
  const item = document.createElement("li");
  item.append(button);
  return item;
}

function openChat(key) {
  state.open = key;
  if (key) delete state.unread[key];
  $("form-message").reset();
  render();
  $("messages").scrollTop = $("messages").scrollHeight;
  if (key) $("form-message").elements.text.focus();
}

function openGroup() {
  return state.groups.find((group) => "group:" + group.name === state.open);
}

function userInfo(user) {
  if (!state.connected) return "Chưa rõ trạng thái";      // danh sách đang có có thể đã cũ
  return user?.online ? "Đang online" : "Offline";
}

function groupInfo(group) {
  const count = `${group.members.length} thành viên`;
  return group.admin === state.me ? `${count} · Bạn là admin` : count;
}

function splitKey(key) {
  const colon = key.indexOf(":");
  return [key.slice(0, colon), key.slice(colon + 1)];
}

function sentence(text) {
  return text && text[0].toUpperCase() + text.slice(1) + ".";
}

let toastTimer;
function toast(text, isError = false) {
  const node = $("toast");
  // Viết hoa đầu câu, trừ khi câu bắt đầu bằng tên người: "binh" và "Binh" là hai tài khoản.
  const startsWithName = state.users.some((user) => text.startsWith(user.name + " "));
  node.textContent = startsWithName ? text : text[0].toUpperCase() + text.slice(1);
  node.classList.toggle("error", isError);
  // popover nằm trên cả hộp thoại đang mở; đóng rồi mở lại để nó luôn ở trên cùng.
  node.hidePopover();
  node.showPopover();
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => node.hidePopover(), 4000);
}

render();
