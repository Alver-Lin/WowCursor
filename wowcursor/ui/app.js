import { createLayoutEditor } from "./layout.js";

const $ = (id) => document.getElementById(id);
const token = document.querySelector('meta[name="wowcursor-local"]').content;
let role = "host";
let state = { mode: "idle", addresses: [], port: 24810, edge: "right", os: "macOS" };
let pending = false;
const layoutEditor = createLayoutEditor(async (layout) => {
  pending = true;
  try {
    state = await api("layout", layout);
  } finally {
    pending = false;
    render();
  }
});

async function api(path, body) {
  const response = await fetch("/api/" + path, {
    method: body === undefined ? "GET" : "POST",
    headers: { "X-WowCursor-Local": token, "Content-Type": "application/json" },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "请检查填写的连接信息。");
  return result;
}

function notice(message = "", isError = false) {
  const element = $("notice");
  element.textContent = message;
  element.hidden = !message;
  element.dataset.error = String(isError);
}

function hostAddress() {
  return state.addresses.length ? `${state.addresses[0]}:${$("port").value}` : "";
}

function render() {
  const host = role === "host";
  const live = state.mode !== "idle";
  const label = pending ? "请稍候…" : live ? (state.mode === "host" ? "停止主控" : "断开连接") : host ? "启动主控" : "连接主控";
  const button = $("connect-button");
  button.firstChild.textContent = label + " ";
  button.dataset.live = String(live);
  button.disabled = pending;
  $("role-host").setAttribute("aria-pressed", host);
  $("role-client").setAttribute("aria-pressed", !host);
  $("role-host").disabled = $("role-client").disabled = pending || live;
  $("host-fields").hidden = !host;
  $("client-fields").hidden = host;
  $("address").disabled = $("pairing").disabled = live;
  $("port").disabled = live;
  $("port").required = host;
  $("address").required = $("pairing").required = !host && !live;
  $("host-address").value = hostAddress() || "未检测到局域网地址";
  $("copy-address").disabled = !hostAddress();
  $("pairing-row").hidden = !state.pairing;
  $("connection-description").textContent = host ? "让另一台电脑连接到本机" : "输入主控端提供的地址和配对码";
  $("local-os").textContent = state.os;
  $("local-name").textContent = state.name || "本机";
  const peer = state.peer;
  layoutEditor.render(state);
  const status = state.active ? "active" : peer ? "connected" : state.mode;
  $("status").dataset.state = status;
  $("status-text").textContent = ({
    idle: "尚未连接", host: "等待被控端连接", connected: "已连接", active: "正在共享键鼠", joining: "正在连接", stopping: "正在断开",
  })[status] || "尚未连接";
}

for (const type of ["host", "client"]) {
  $("role-" + type).addEventListener("click", () => {
    role = type;
    notice();
    render();
  });
}

$("connection-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (pending) return;
  pending = true;
  notice();
  render();
  try {
    if (state.mode !== "idle") {
      state = await api("stop", {});
      $("pairing").value = "";
    } else if (role === "host") {
      state = await api("host", { port: Number($("port").value) });
    } else {
      state = await api("join", { address: $("address").value, pairing: $("pairing").value });
      $("pairing").value = "";
    }
  } catch (error) {
    notice(error.message, true);
  } finally {
    pending = false;
    render();
  }
});

$("port").addEventListener("input", render);

async function copy(value, label) {
  if (!value) return;
  try {
    await navigator.clipboard.writeText(value);
    notice(label + "已复制");
  } catch {
    const field = document.createElement("textarea");
    field.value = value;
    field.setAttribute("aria-label", label);
    $("notice").replaceChildren(field);
    $("notice").hidden = false;
    field.focus();
    field.select();
    if (document.execCommand("copy")) notice(label + "已复制");
  }
}
$("copy-address").addEventListener("click", () => copy(hostAddress(), "本机地址"));
$("copy-pairing").addEventListener("click", () => copy(state.pairing, "配对码"));

$("workspace-nav").addEventListener("click", () => {
  const workspace = $("workspace");
  workspace.focus({ preventScroll: true });
  workspace.scrollIntoView({ block: "nearest" });
});
$("open-help").addEventListener("click", () => $("help").showModal());
$("close-help").addEventListener("click", () => $("help").close());

async function refresh() {
  if (!pending) {
    try {
      const before = state;
      const next = await api("status");
      if (pending || state !== before) return;
      if (next.error && next.error !== state.error) notice(next.error, true);
      state = next;
      render();
    } catch {
      notice("本机服务暂时无法连接。", true);
    }
  }
}
render();
await refresh();
setInterval(refresh, 600);
