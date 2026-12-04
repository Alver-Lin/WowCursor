const directions = ["right", "left", "up", "down"];
const arrowEdges = { ArrowRight: "right", ArrowLeft: "left", ArrowUp: "up", ArrowDown: "down" };
const horizontal = (edge) => edge === "left" || edge === "right";
const breadth = (display, edge) => horizontal(edge) ? display.height : display.width;
const clampOffset = (host, client, edge, offset) =>
  Math.min(breadth(host, edge) - 1, Math.max(1 - breadth(client, edge), Math.round(offset)));

function peerPosition(host, client, { edge, offset }) {
  switch (edge) {
    case "left": return { x: -client.width, y: offset };
    case "up": return { x: offset, y: -client.height };
    case "down": return { x: offset, y: host.height };
    default: return { x: host.width, y: offset };
  }
}

function nearestLayout(host, client, point) {
  let closest;
  let minDistance = Infinity;
  for (const edge of directions) {
    const offset = clampOffset(host, client, edge, horizontal(edge) ? point.y : point.x);
    const layout = { edge, offset };
    const position = peerPosition(host, client, layout);
    const distance = (point.x - position.x) ** 2 + (point.y - position.y) ** 2;
    if (distance < minDistance) {
      closest = layout;
      minDistance = distance;
    }
  }
  return closest;
}

function createBoard(stage, interactive) {
  const template = document.getElementById("screen-tile");
  const makeTile = (tag, side) => {
    const tile = document.createElement(tag);
    tile.className = `screen-tile screen-tile-${side}`;
    if (tag === "button") tile.type = "button";
    tile.append(template.content.cloneNode(true));
    stage.append(tile);
    return tile;
  };
  const hostTile = makeTile("span", "host");
  const clientTile = makeTile(interactive ? "button" : "span", "client");
  const seam = document.createElement("span");
  seam.className = "layout-seam";
  seam.setAttribute("aria-hidden", "true");
  stage.append(seam);

  function label(tile, display, role) {
    const deviceName = display.name || display.os || "本机";
    const description = display.local && role ? `本机 · ${role}` : role || "本机";
    const title = `${deviceName} · ${display.os || "本机"} · ${description}`;
    if (tile.title === title) return;
    tile.querySelector("strong").textContent = deviceName;
    tile.querySelector("small").textContent = description;
    tile.querySelector("i").className = display.os === "Windows" ? "windows-symbol" : "mac-symbol";
    tile.title = title;
    if (tile === clientTile && interactive) tile.setAttribute("aria-label", `移动 ${deviceName} 的屏幕`);
  }

  function paint(scene, arrangement, editable, moving) {
    const { host, client } = scene;
    const width = stage.clientWidth;
    const height = stage.clientHeight;
    if (!width || !height) return 0;

    clientTile.hidden = seam.hidden = !client;
    clientTile.disabled = !editable;
    label(hostTile, host, client ? "主控端" : "");
    const snapped = client ? peerPosition(host, client, arrangement) : { x: 0, y: 0 };
    let left = 0, top = 0, right = host.width, bottom = host.height;
    if (client && interactive) {
      left = -client.width;
      top = -client.height;
      right += client.width;
      bottom += client.height;
    } else if (client) {
      left = Math.min(0, snapped.x);
      top = Math.min(0, snapped.y);
      right = Math.max(right, snapped.x + client.width);
      bottom = Math.max(bottom, snapped.y + client.height);
    }

    const pad = client ? 40 : 88;
    const scale = Math.min((width - pad) / (right - left), (height - pad) / (bottom - top));
    const originX = (width - (right + left) * scale) / 2;
    const originY = (height - (bottom + top) * scale) / 2;
    const place = (element, x, y, w, h) => {
      element.style.left = `${originX + x * scale}px`;
      element.style.top = `${originY + y * scale}px`;
      element.style.width = `${w * scale}px`;
      element.style.height = `${h * scale}px`;
    };
    place(hostTile, 0, 0, host.width, host.height);
    if (!client) return scale;

    const point = moving || snapped;
    label(clientTile, client, "被控端");
    clientTile.classList.toggle("dragging", Boolean(moving));
    place(clientTile, point.x, point.y, client.width, client.height);
    const { edge, offset } = arrangement;
    const start = Math.max(0, offset);
    const length = Math.min(breadth(host, edge), offset + breadth(client, edge)) - start;
    if (horizontal(edge)) {
      place(seam, (edge === "right" ? host.width : 0) - 2 / scale, start, 4 / scale, length);
    } else {
      place(seam, start, (edge === "down" ? host.height : 0) - 2 / scale, length, 4 / scale);
    }
    return scale;
  }

  return { paint, clientTile };
}

export function createLayoutEditor(apply) {
  const $ = (id) => document.getElementById(id);
  const dialog = $("layout-editor");
  const previewStage = $("topology");
  const editorStage = $("editor-topology");
  const preview = createBoard(previewStage, false);
  const editor = createBoard(editorStage, true);
  const applyButton = $("apply-layout");
  const errorMessage = $("layout-error");
  let scene;
  let draft;
  let drag;
  let editorScale;
  let applying = false;

  const current = () => draft || scene.arrangement;
  const canEdit = () => scene.editable && !scene.active && !applying;

  function showError(message = "") {
    errorMessage.textContent = message;
    errorMessage.hidden = !message;
  }

  function drawEditor() {
    if (!dialog.open || !scene) return;
    const layout = current();
    const instruction = !scene.client ? "连接另一台电脑后即可调整布局。"
      : !scene.editable ? "请在主控端调整布局。"
      : scene.active ? "将光标移回主控端后即可调整布局。"
      : "拖动被控屏幕，松开后自动贴边。方向键可换边，Shift 加方向键可微调。";
    $("layout-instructions").textContent = instruction;
    $("cancel-layout").textContent = scene.editable ? "取消" : "关闭";
    applyButton.hidden = !scene.editable;
    applyButton.disabled = !canEdit() || !!drag || (layout.edge === scene.arrangement.edge && layout.offset === scene.arrangement.offset);
    const snapped = drag ? nearestLayout(scene.host, scene.client, drag.point) : layout;
    editorScale = editor.paint(scene, snapped, canEdit(), drag?.point);
  }

  function drawPreview() {
    if (scene) preview.paint(scene, scene.arrangement, false);
  }

  function render(state) {
    const local = { ...state.screen, os: state.os, name: state.name, local: true };
    local.width ||= window.screen.width || 1920;
    local.height ||= window.screen.height || 1080;
    const connected = Boolean(state.peer && state.layout_session && state.layout);
    const remoteHost = connected && state.mode === "client";
    if (scene?.session !== state.layout_session) {
      draft = drag = null;
      showError();
    }
    scene = {
      host: remoteHost ? state.peer : local,
      client: connected ? (remoteHost ? local : state.peer) : null,
      arrangement: state.layout,
      session: state.layout_session,
      editable: connected && state.layout_editable,
      active: state.active,
    };
    if (!canEdit()) drag = null;
    drawPreview();
    drawEditor();
  }

  $("open-layout").addEventListener("click", () => {
    draft = drag = null;
    showError();
    dialog.showModal();
    drawEditor();
  });
  $("close-layout").addEventListener("click", () => dialog.close());
  $("cancel-layout").addEventListener("click", () => dialog.close());
  dialog.addEventListener("close", () => { draft = drag = null; });
  applyButton.addEventListener("click", async () => {
    if (!canEdit() || applyButton.disabled) return;
    const session = scene.session;
    applying = true;
    showError();
    drawEditor();
    try {
      await apply({ ...draft, session });
      dialog.close();
    } catch (error) {
      showError(error.message);
    } finally {
      applying = false;
      drawEditor();
    }
  });

  const tile = editor.clientTile;
  tile.addEventListener("pointerdown", (event) => {
    if (!canEdit() || !editorScale || drag || event.button !== 0) return;
    const origin = peerPosition(scene.host, scene.client, current());
    tile.focus({ preventScroll: true });
    tile.setPointerCapture(event.pointerId);
    drag = { id: event.pointerId, x: event.clientX, y: event.clientY, origin, point: origin, scale: editorScale };
    drawEditor();
  });
  tile.addEventListener("pointermove", (event) => {
    if (drag?.id !== event.pointerId) return;
    drag.point = {
      x: drag.origin.x + (event.clientX - drag.x) / drag.scale,
      y: drag.origin.y + (event.clientY - drag.y) / drag.scale,
    };
    drawEditor();
  });
  tile.addEventListener("pointerup", (event) => {
    if (drag?.id !== event.pointerId) return;
    draft = nearestLayout(scene.host, scene.client, drag.point);
    drag = null;
    showError();
    drawEditor();
  });
  tile.addEventListener("lostpointercapture", (event) => {
    if (drag?.id !== event.pointerId) return;
    drag = null;
    drawEditor();
  });
  tile.addEventListener("keydown", (event) => {
    const direction = arrowEdges[event.key];
    if (!canEdit() || drag || !direction) return;
    event.preventDefault();
    const { host, client } = scene;
    const layout = current();
    const edge = event.shiftKey ? layout.edge : direction;
    let offset = Math.floor((breadth(host, edge) - breadth(client, edge)) / 2);
    if (event.shiftKey) {
      if (horizontal(edge) === horizontal(direction)) return;
      offset = layout.offset + (["up", "left"].includes(direction) ? -1 : 1) * Math.ceil(4 / editorScale);
    }
    draft = { edge, offset: clampOffset(host, client, edge, offset) };
    showError();
    drawEditor();
  });
  new ResizeObserver(drawPreview).observe(previewStage);
  new ResizeObserver(drawEditor).observe(editorStage);
  return { render };
}
