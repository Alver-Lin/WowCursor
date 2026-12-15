import { createLayoutEditor } from "./layout.js";

const $ = (id) => document.getElementById(id);
const token = document.querySelector('meta[name="wowcursor-local"]').content;
const helpDialog = $("help");
const permissionLists = helpDialog.querySelectorAll("[data-os]");
const KEYMAP_PAGE_SIZE = 5;
const MOD_LABELS = { Control: "Ctrl", Meta: "⌘", Alt: "Alt", Shift: "Shift" };
let role = "host";
let page = "workspace";
let state = {
  mode: "idle", addresses: [], port: 24810, edge: "right",
  keymap: { mappings: [] },
};
let pending = false;
let keymapPending = false;
let keymapPage = 1;
let keymapRenderKey = "";
let captureSide = null;
let macCommandSelected = false;
let draftChords = { win: null, mac: null };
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
  if (!response.ok) {
    const detail = result.detail;
    const error = new Error(typeof detail === "string" ? detail : detail?.message || "请检查填写的连接信息。");
    error.code = detail?.code;
    throw error;
  }
  return result;
}

function showNotice(id, message = "", isError = false) {
  const element = $(id);
  element.textContent = message;
  element.hidden = !message;
  element.dataset.error = String(isError);
}

function hostAddress() {
  const port = state.mode === "host" ? state.port : $("port").value;
  return state.addresses.length ? `${state.addresses[0]}:${port}` : "";
}

function render() {
  const host = role === "host";
  $("brand-icon").dataset.role = host ? "host" : "client";
  const live = state.mode !== "idle";
  const label = pending ? "请稍候…" : live ? (state.mode === "host" ? "停止主控" : "断开连接") : host ? "启动主控" : "连接主控";
  const button = $("connect-button");
  $("connect-label").textContent = label;
  $("connect-icon").className = `button-icon ${live ? "stop-icon" : "start-icon"}`;
  button.dataset.live = String(live);
  button.disabled = pending;
  $("role-host").setAttribute("aria-pressed", host);
  $("role-client").setAttribute("aria-pressed", !host);
  $("role-host").disabled = $("role-client").disabled = pending || live;
  $("host-fields").hidden = !host;
  $("client-fields").hidden = host;
  $("address").disabled = $("pairing").disabled = live;
  $("address").required = $("pairing").required = !host && !live;
  $("host-address").value = hostAddress() || "未检测到局域网地址";
  $("copy-address").disabled = !hostAddress();
  const hostPairing = $("host-pairing");
  const hasPairing = Boolean(state.pairing);
  hostPairing.value = state.pairing || "";
  hostPairing.disabled = !hasPairing;
  $("copy-host-pairing").disabled = !hasPairing;
  $("connection-description").textContent = state.peer ? (state.clipboard_notice || "剪贴板双向同步已开启") : host ? "让另一台电脑连接到本机" : "输入主控端提供的地址和配对码";
  const clipboardAlert = $("clipboard-error");
  const clipboardError = state.peer ? state.clipboard_error || "" : "";
  clipboardAlert.hidden = !clipboardError;
  if (clipboardAlert.textContent !== clipboardError) clipboardAlert.textContent = clipboardError;
  $("local-os").textContent = state.os || "本机";
  for (const list of permissionLists) list.hidden = list.dataset.os !== state.os;
  $("local-name").textContent = state.name || "本机";
  $("local-name").title = state.name || "";
  $("edit-device-name").disabled = pending || !state.name;
  const peer = state.peer;
  layoutEditor.render(state);
  const status = state.active || peer ? "connected" : state.mode;
  const statusLabel = ({
    idle: "尚未连接", host: "等待受控端连接", connected: "已连接", joining: "正在连接", stopping: "正在断开",
  })[status] || "尚未连接";
  $("status").dataset.state = status;
  $("status-text").textContent = statusLabel;
  $("page-heading").textContent = page === "keymap" ? "键盘映射" : "选择本机角色";
  $("keymap-description").textContent = state.mode === "client"
    ? "当前由另一台电脑主控，请在主控端开启或修改快捷键映射"
    : "跨系统远控时，按主控端习惯使用下方已开启的快捷键";
  renderKeymap();
  $("workspace").hidden = page !== "workspace";
  $("keymap").hidden = page !== "keymap";
  $("workspace-nav").classList.toggle("selected", page === "workspace");
  $("keymap-nav").classList.toggle("selected", page === "keymap");
  if (page === "workspace") {
    $("workspace-nav").setAttribute("aria-current", "page");
    $("keymap-nav").removeAttribute("aria-current");
  } else {
    $("keymap-nav").setAttribute("aria-current", "page");
    $("workspace-nav").removeAttribute("aria-current");
  }
}

function keymapMappings() {
  return Array.isArray(state.keymap?.mappings) ? state.keymap.mappings : [];
}

function keyLetter(key) {
  return typeof key === "string" && /^Key[A-Z]$/.test(key) ? key.slice(-1) : "?";
}

function formatChord(chord) {
  if (!chord?.key || !Array.isArray(chord.mods)) return "";
  return [...chord.mods.map((mod) => MOD_LABELS[mod] || mod), keyLetter(chord.key)];
}

function fillCombo(element, chord) {
  element.replaceChildren();
  for (const part of formatChord(chord)) {
    const keycap = document.createElement("kbd");
    keycap.textContent = part;
    element.append(keycap);
  }
}

function chordEqual(left, right) {
  if (!left || !right) return false;
  if (left.key !== right.key) return false;
  const a = [...(left.mods || [])].sort().join(",");
  const b = [...(right.mods || [])].sort().join(",");
  return a === b;
}

function renderKeymap() {
  const mappings = keymapMappings();
  const pages = Math.max(1, Math.ceil(mappings.length / KEYMAP_PAGE_SIZE) || 1);
  if (keymapPage > pages) keymapPage = pages;
  const start = (keymapPage - 1) * KEYMAP_PAGE_SIZE;
  const visible = mappings.slice(start, start + KEYMAP_PAGE_SIZE);
  const renderKey = JSON.stringify({ mappings, keymapPage, keymapPending });
  const list = $("keymap-list");
  if (renderKey === keymapRenderKey && list.children.length) {
    $("keymap-prev").disabled = keymapPending || keymapPage <= 1;
    $("keymap-next").disabled = keymapPending || keymapPage >= pages;
    $("open-keymap-add").disabled = keymapPending || mappings.length >= 40;
    return;
  }
  keymapRenderKey = renderKey;
  list.replaceChildren();
  for (const mapping of visible) {
    const item = document.createElement("li");
    item.dataset.id = mapping.id;
    item.innerHTML = `
      <span class="keymap-action"></span>
      <span class="keymap-side" data-os="win">
        <i class="windows-symbol keymap-os-icon" title="Windows" aria-label="Windows"></i>
        <span class="keymap-combo" data-side="win"></span>
      </span>
      <span class="keymap-arrow" aria-hidden="true">↔</span>
      <span class="keymap-side" data-os="mac">
        <i class="mac-symbol keymap-os-icon" title="macOS" aria-label="macOS"></i>
        <span class="keymap-combo" data-side="mac"></span>
      </span>
      <label class="keymap-row-toggle">
        <input type="checkbox">
        <span class="switch" aria-hidden="true"></span>
      </label>
      <button type="button" class="keymap-remove" aria-label="删除映射">×</button>
    `;
    item.querySelector(".keymap-action").textContent = mapping.label;
    fillCombo(item.querySelector('[data-side="win"]'), mapping.win);
    fillCombo(item.querySelector('[data-side="mac"]'), mapping.mac);
    const toggle = item.querySelector("input");
    toggle.checked = mapping.enabled !== false;
    toggle.disabled = keymapPending;
    toggle.setAttribute("aria-label", `启用 ${mapping.label}`);
    toggle.addEventListener("change", () => saveKeymap(
      mappings.map((entry) => entry.id === mapping.id
        ? { ...entry, enabled: toggle.checked }
        : entry),
    ));
    item.querySelector(".keymap-remove").disabled = keymapPending || mappings.length <= 1;
    item.querySelector(".keymap-remove").addEventListener("click", () => {
      if (mappings.length <= 1) return;
      saveKeymap(mappings.filter((entry) => entry.id !== mapping.id));
    });
    list.append(item);
  }
  if (!visible.length) {
    const empty = document.createElement("li");
    empty.className = "keymap-empty";
    empty.textContent = "还没有映射，点击右上角新增。";
    list.append(empty);
  }
  $("keymap-page-label").textContent = `${keymapPage} / ${pages}`;
  $("keymap-prev").disabled = keymapPending || keymapPage <= 1;
  $("keymap-next").disabled = keymapPending || keymapPage >= pages;
  $("open-keymap-add").disabled = keymapPending || mappings.length >= 40;
}

async function saveKeymap(mappings) {
  if (keymapPending) return;
  keymapPending = true;
  render();
  try {
    state = await api("keymap", { mappings });
    showNotice("keymap-notice");
  } catch (error) {
    showNotice("keymap-notice", error.message, true);
  } finally {
    keymapPending = false;
    render();
  }
}

for (const type of ["host", "client"]) {
  $("role-" + type).addEventListener("click", () => {
    role = type;
    showNotice("connection-notice");
    render();
  });
}

const inputMonitoringDialog = $("input-monitoring-dialog");
$("open-input-monitoring").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  showNotice("input-monitoring-error");
  try {
    await api("permissions/input-monitoring", {});
    inputMonitoringDialog.close();
  } catch (error) {
    showNotice("input-monitoring-error", error.message, true);
  } finally {
    button.disabled = false;
  }
});

$("connection-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (pending) return;
  pending = true;
  showNotice("connection-notice");
  render();
  try {
    if (state.mode !== "idle") {
      state = await api("stop", {});
    } else if (role === "host") {
      state = await api("host", { port: Number($("port").value) });
    } else {
      state = await api("join", { address: $("address").value, pairing: $("pairing").value });
    }
  } catch (error) {
    if (error.code === "input_monitoring_required") {
      $("input-monitoring-reason").textContent = error.message;
      showNotice("input-monitoring-error");
      inputMonitoringDialog.showModal();
    } else {
      showNotice("connection-notice", error.message, true);
    }
  } finally {
    pending = false;
    render();
  }
});

async function copy(value) {
  if (!value) return;
  try {
    await navigator.clipboard.writeText(value);
  } catch {
    const field = document.createElement("textarea");
    field.value = value;
    document.body.append(field);
    field.select();
    document.execCommand("copy");
    field.remove();
  }
}
$("copy-address").addEventListener("click", () => copy(hostAddress()));
$("copy-host-pairing").addEventListener("click", () => copy(state.pairing));

function showPage(next) {
  page = next;
  render();
  $("shell").focus({ preventScroll: true });
}
$("workspace-nav").addEventListener("click", () => showPage("workspace"));
$("keymap-nav").addEventListener("click", () => showPage("keymap"));
$("open-help").addEventListener("click", () => {
  showNotice("help-permission-error");
  helpDialog.showModal();
});
$("close-help").addEventListener("click", () => helpDialog.close());

helpDialog.addEventListener("click", async (event) => {
  const button = event.target.closest("button[data-permission]");
  if (!button || button.disabled) return;
  button.disabled = true;
  showNotice("help-permission-error");
  try {
    await api("permissions/" + button.dataset.permission, {});
  } catch (error) {
    showNotice("help-permission-error", error.message, true);
  } finally {
    button.disabled = false;
  }
});

$("keymap-prev").addEventListener("click", () => {
  if (keymapPage <= 1) return;
  keymapPage -= 1;
  renderKeymap();
});
$("keymap-next").addEventListener("click", () => {
  const pages = Math.max(1, Math.ceil(keymapMappings().length / KEYMAP_PAGE_SIZE) || 1);
  if (keymapPage >= pages) return;
  keymapPage += 1;
  renderKeymap();
});

const keymapAddDialog = $("keymap-add-dialog");
const keymapLabelInput = $("keymap-label-input");
const keymapWinCapture = $("keymap-win-capture");
const keymapMacCapture = $("keymap-mac-capture");
const keymapMacCommand = $("keymap-mac-command");
const keymapAddError = $("keymap-add-error");
const captureButtons = { win: keymapWinCapture, mac: keymapMacCapture };

function showKeymapAddError(message = "") {
  keymapAddError.textContent = message;
  keymapAddError.hidden = !message;
}

function captureButtonLabel(side) {
  const chord = draftChords[side];
  if (!chord) return side === "mac" && macCommandSelected ? "⌘ + 录入字母键" : "点击后按下快捷键";
  return formatChord(chord).join(" + ");
}

function refreshCaptureButtons() {
  keymapMacCommand.setAttribute("aria-pressed", String(macCommandSelected));
  for (const side of ["win", "mac"]) {
    const button = captureButtons[side];
    const recording = captureSide === side;
    const prompt = side === "mac" && macCommandSelected ? "⌘ + 请按字母键…" : "请按下快捷键…";
    button.classList.toggle("recording", recording);
    button.textContent = recording ? prompt : captureButtonLabel(side);
  }
}

function stopCapture() {
  captureSide = null;
  refreshCaptureButtons();
}

function startCapture(side) {
  captureSide = side;
  showKeymapAddError();
  refreshCaptureButtons();
  captureButtons[side].focus();
}

function readChordFromEvent(event, side) {
  if (!/^Key[A-Z]$/.test(event.code)) return null;
  const mods = [];
  if (event.ctrlKey) mods.push("Control");
  if (event.metaKey || (side === "mac" && macCommandSelected)) mods.push("Meta");
  if (event.altKey) mods.push("Alt");
  if (event.shiftKey) mods.push("Shift");
  return { mods, key: event.code };
}

function resetKeymapDraft() {
  draftChords = { win: null, mac: null };
  macCommandSelected = false;
  captureSide = null;
  keymapLabelInput.value = "";
  refreshCaptureButtons();
  showKeymapAddError();
}

$("open-keymap-add").addEventListener("click", () => {
  resetKeymapDraft();
  keymapAddDialog.showModal();
  keymapLabelInput.focus();
});
for (const id of ["close-keymap-add", "cancel-keymap-add"]) {
  $(id).addEventListener("click", () => {
    stopCapture();
    keymapAddDialog.close();
  });
}
keymapAddDialog.addEventListener("close", () => {
  stopCapture();
});
keymapAddDialog.addEventListener("cancel", (event) => {
  if (keymapPending) event.preventDefault();
});
keymapWinCapture.addEventListener("click", () => startCapture("win"));
keymapMacCapture.addEventListener("click", () => startCapture("mac"));
keymapMacCommand.addEventListener("click", () => {
  macCommandSelected = !macCommandSelected;
  const chord = draftChords.mac;
  if (chord) {
    const mods = new Set(chord.mods);
    if (macCommandSelected) mods.add("Meta");
    else mods.delete("Meta");
    chord.mods = Object.keys(MOD_LABELS).filter((mod) => mods.has(mod));
    stopCapture();
    showKeymapAddError();
  } else if (macCommandSelected) {
    startCapture("mac");
  } else {
    stopCapture();
  }
});
keymapAddDialog.addEventListener("keydown", (event) => {
  if (!captureSide || event.target !== captureButtons[captureSide]) return;
  if (event.key === "Tab") {
    stopCapture();
    return;
  }
  if (event.key === "Escape") {
    event.preventDefault();
    stopCapture();
    return;
  }
  if (event.repeat) {
    event.preventDefault();
    return;
  }
  const isModifier = event.key === "Control" || event.key === "Meta" || event.key === "Alt"
    || event.key === "Shift" || event.code.startsWith("Control") || event.code.startsWith("Meta")
    || event.code.startsWith("Alt") || event.code.startsWith("Shift");
  if (isModifier) {
    event.preventDefault();
    return;
  }
  event.preventDefault();
  const chord = readChordFromEvent(event, captureSide);
  if (!chord) {
    showKeymapAddError("请按下 A–Z 字母键，可带 Ctrl / ⌘ / Alt / Shift。");
    return;
  }
  draftChords[captureSide] = chord;
  if (captureSide === "mac") macCommandSelected = chord.mods.includes("Meta");
  stopCapture();
  showKeymapAddError();
});
$("keymap-add-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (keymapPending) return;
  stopCapture();
  const label = keymapLabelInput.value.trim();
  const win = draftChords.win;
  const mac = draftChords.mac;
  if (!label || [...label].length > 20) {
    showKeymapAddError("请输入 1 至 20 个字符的名称。");
    keymapLabelInput.focus();
    return;
  }
  if (!win || !mac) {
    showKeymapAddError("请分别点击左右两侧并按下要映射的快捷键。");
    return;
  }
  if (keymapMappings().some((entry) => chordEqual(entry.win, win) || chordEqual(entry.mac, mac))) {
    showKeymapAddError("该快捷键已存在映射。");
    return;
  }
  const next = [
    ...keymapMappings(),
    { id: `map-${Date.now().toString(36)}`, label, win, mac, enabled: true },
  ];
  keymapPending = true;
  showKeymapAddError();
  try {
    state = await api("keymap", { mappings: next });
    keymapPage = Math.max(1, Math.ceil(next.length / KEYMAP_PAGE_SIZE));
    keymapAddDialog.close();
    showNotice("keymap-notice");
  } catch (error) {
    showKeymapAddError(error.message);
  } finally {
    keymapPending = false;
    render();
  }
});

const deviceNameDialog = $("device-name-dialog");
const deviceNameInput = $("device-name-input");
const deviceNameError = $("device-name-error");

function showNameError(message = "") {
  deviceNameError.textContent = message;
  deviceNameError.hidden = !message;
}

$("edit-device-name").addEventListener("click", () => {
  deviceNameInput.value = state.name;
  showNameError();
  deviceNameDialog.showModal();
  deviceNameInput.select();
});
for (const id of ["close-device-name", "cancel-device-name"]) {
  $(id).addEventListener("click", () => deviceNameDialog.close());
}
deviceNameDialog.addEventListener("cancel", (event) => {
  if (pending) event.preventDefault();
});
$("device-name-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (pending) return;
  const name = deviceNameInput.value.trim();
  if (!name || [...name].length > 80) {
    showNameError("请输入 1 至 80 个字符的设备名称。");
    deviceNameInput.focus();
    return;
  }
  const buttons = [$("save-device-name"), $("cancel-device-name"), $("close-device-name")];
  pending = deviceNameInput.readOnly = true;
  buttons.forEach((button) => { button.disabled = true; });
  showNameError();
  let saved = false;
  try {
    state = await api("device-name", { name });
    saved = true;
  } catch (error) {
    showNameError(error.message);
    deviceNameInput.focus();
  } finally {
    pending = deviceNameInput.readOnly = false;
    buttons.forEach((button) => { button.disabled = false; });
    render();
    if (saved) deviceNameDialog.close();
  }
});

async function refresh() {
  if (!pending) {
    try {
      const before = state;
      const next = await api("status");
      if (pending || state !== before) return;
      if (next.error && next.error !== state.error) showNotice("connection-notice", next.error, true);
      state = next;
      render();
    } catch {
      showNotice("connection-notice", "本机服务暂时无法连接。", true);
    }
  }
}
render();
await refresh();
setInterval(refresh, 600);
