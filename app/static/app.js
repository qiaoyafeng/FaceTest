/* ============================================================
   人脸比对台 — 前端逻辑
   ============================================================ */

(() => {
  "use strict";

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

  // 子路径反代部署：从页面注入的 <meta name="app-root"> 读取对外前缀（如 /ipt/face-check）
  const APP_ROOT = ($('meta[name="app-root"]')?.content || "").replace(/\/+$/, "");

  // 根绝对路径补上部署前缀；其他形式原样返回
  const rooted = (path) =>
    typeof path === "string" && path.startsWith("/") ? APP_ROOT + path : path;

  const LIVENESS_TEXT = {
    1: "真人",
    0: "非真人（疑似照片）",
    "-1": "不确定",
    "-2": "多张人脸",
    "-3": "人脸过小",
    "-4": "角度过大",
    "-5": "超出边界",
  };

  const state = {
    health: null,
    users: [],
    selectedUserId: null,
    registerImage: null,
    onlySuccess: false,
    busy: false,
    scanning: false,
    scanToken: 0,
    engines: { register: "", verify: "" },
    generation: { register: 0, verify: 0 },
    sessionId: null,
    frameSeq: 0,
    liveAttempts: 0,
    cameras: {},
  };

  const LIVE_INTERVAL = 550; // 两次实时比对之间的间隔（毫秒）

  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

  const THEME_KEY = "arcface-theme";

  function applyTheme(theme) {
    const next = theme === "dark" ? "dark" : "light";
    document.documentElement.dataset.theme = next;

    const label = $("#theme-text");
    if (label) label.textContent = next === "light" ? "明亮" : "深色";

    const toggle = $("#theme-toggle");
    if (toggle) {
      toggle.title = next === "light" ? "当前明亮主题，点击切换深色" : "当前深色主题，点击切换明亮";
      toggle.setAttribute("aria-label", next === "light" ? "切换到深色主题" : "切换到明亮主题");
    }

    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", next === "light" ? "#f2f7fd" : "#0a1120");

    try {
      localStorage.setItem(THEME_KEY, next);
    } catch (error) {
      /* 隐私模式下 localStorage 可能不可用，忽略即可 */
    }
  }

  function bindTheme() {
    const toggle = $("#theme-toggle");
    if (toggle) {
      toggle.addEventListener("click", () => {
        applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
      });
    }
    applyTheme(document.documentElement.dataset.theme || "light");
  }

  // ---------------------------------------------------------------- 工具
  const esc = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (ch) => ({
      "&": "&amp;",
      "<": "&lt;",
      ">": "&gt;",
      '"': "&quot;",
      "'": "&#39;",
    }[ch]));

  const pct = (value) => Number(value).toFixed(4);
  const engineLabel = (name) => name === "insightface" ? "InsightFace" : name === "arcsoft" ? "ArcFace" : name;
  const recordEngineLabel = (name) => (state.health?.engines || {})[name] ? engineLabel(name) : "历史引擎";
  const selectedStatus = (tab = "verify") => (state.health?.engines || {})[state.engines[tab]] || {};
  const hasFeature = (user, engine) => (user.features || []).some((f) => {
    const status = state.health?.engines?.[engine] || {};
    return f.engine === engine && f.model_id === status.model_id && f.model_fingerprint === status.model_fingerprint && f.mode === (status.mode || "real");
  });

  function applyEngineOptions(health) {
    const names = Object.keys(health?.engines || {});
    const single = names.length < 2;
    for (const tab of ["register", "verify"]) {
      const select = $(`#${tab}-engine`);
      if (select) {
        select.innerHTML = names.map((name) => `<option value="${esc(name)}">${esc(engineLabel(name))}</option>`).join("");
        select.hidden = single;
      }
      const label = document.querySelector(`label[for="${tab}-engine"]`);
      if (label) label.hidden = single;
      const fallback = names.includes(health?.default_engine) ? health.default_engine : names[0];
      state.engines[tab] = names.includes(state.engines[tab]) ? state.engines[tab] : (fallback || "");
    }
  }

  function switchEngine(tab, name) {
    if (tab === "verify") stopLiveCompare("engine");
    state.engines[tab] = name;
    state.generation[tab] += 1;
    if (tab === "verify") {
      state.scanToken += 1;
      state.sessionId = null;
      state.frameSeq = 0;
      resetVerifyResult();
    }
    const cam = state.cameras[tab];
    if (cam) {
      cam.setFaces([], 0, 0);
      cam.failures = 0;
      if (cam.active) cam.startLoop();
    }
    renderHealth(state.health || {});
    renderUserLists();
  }

  function bindEngines() {
    for (const tab of ["register", "verify"]) {
      $(`#${tab}-engine`).addEventListener("change", (event) => switchEngine(tab, event.target.value));
    }
  }

  function toast(message, type = "info") {
    const container = $("#toasts");
    const item = document.createElement("div");
    item.className = `toast ${type}`;
    item.textContent = message;
    container.appendChild(item);
    setTimeout(() => {
      item.classList.add("out");
      setTimeout(() => item.remove(), 260);
    }, 3800);
  }

  async function api(path, options = {}) {
    const opts = {
      ...options,
      headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    };
    let response;
    try {
      response = await fetch(rooted(path), opts);
    } catch (error) {
      throw new Error("无法连接服务，请确认 uvicorn 已启动");
    }
    const isJson = (response.headers.get("content-type") || "").includes("application/json");
    const body = isJson ? await response.json().catch(() => null) : null;
    if (!response.ok) {
      const detail = body && body.detail;
      let message = `请求失败（HTTP ${response.status}）`;
      if (typeof detail === "string") message = detail;
      else if (detail && detail.message) message = detail.message;
      else if (Array.isArray(detail) && detail[0] && detail[0].msg) message = detail[0].msg;
      const error = new Error(message);
      error.status = response.status;
      error.code = detail && detail.code;
      throw error;
    }
    return body;
  }

  function setBusy(button, busy, label) {
    if (!button) return;
    if (busy) {
      button.dataset.original = button.textContent;
      button.disabled = true;
      if (label) button.textContent = label;
    } else {
      button.disabled = false;
      if (button.dataset.original) button.textContent = button.dataset.original;
    }
  }

  function splitTime(value) {
    const text = String(value || "");
    const [date, time] = text.split(" ");
    return { date: date || text, time: time || "" };
  }

  // ---------------------------------------------------------------- 摄像头
  class CameraController {
    constructor({ video, frame, overlay, empty, hint, onFaces }) {
      this.video = $(video);
      this.frame = $(frame);
      this.overlay = $(overlay);
      this.empty = $(empty);
      this.hint = $(hint);
      this.onFaces = onFaces || (() => {});
      this.tab = video === "#reg-video" ? "register" : "verify";
      this.detectToken = 0;
      this.stream = null;
      this.timer = null;
      this.failures = 0;
      this.lastFaces = [];
      this.lastWidth = 0;
      this.lastHeight = 0;
      this._onResize = () => this.redraw();
      window.addEventListener("resize", this._onResize);
    }

    get active() {
      return Boolean(this.stream);
    }

    setHint(text) {
      if (this.hint) this.hint.textContent = text;
    }

    showMessage(message) {
      this.frame.classList.remove("live");
      this.empty.classList.remove("hidden");
      this.empty.innerHTML = `<p>${esc(message)}</p>`;
    }

    explainError(error) {
      const name = error && error.name;
      if (name === "NotAllowedError" || name === "SecurityError") {
        return "摄像头权限被拒绝。请点击地址栏左侧的图标，允许本页面使用摄像头。";
      }
      if (name === "NotFoundError" || name === "OverconstrainedError") {
        return "未找到可用的摄像头，请检查设备连接。";
      }
      if (name === "NotReadableError") {
        return "摄像头被其他程序占用，请关闭占用程序后重试。";
      }
      return `无法打开摄像头：${(error && error.message) || error}`;
    }

    async open() {
      if (this.stream) return true;
      if (!window.isSecureContext) {
        this.showMessage("浏览器要求通过 localhost 或 HTTPS 访问才能使用摄像头。请使用 http://127.0.0.1:8000 打开本页面。");
        return false;
      }
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        this.showMessage("当前浏览器不支持摄像头采集，请使用 Chrome / Edge 最新版。");
        return false;
      }
      try {
        this.stream = await navigator.mediaDevices.getUserMedia({
          video: { width: { ideal: 1280 }, height: { ideal: 720 }, facingMode: "user" },
          audio: false,
        });
      } catch (error) {
        this.showMessage(this.explainError(error));
        return false;
      }

      this.video.srcObject = this.stream;
      try {
        await this.video.play();
      } catch (_) {
        /* 自动播放被阻止时忽略，用户交互后仍可播放 */
      }
      this.frame.classList.add("live");
      this.empty.classList.add("hidden");
      this.setHint("正在启动实时人脸检测…");
      this.failures = 0;
      this.startLoop();
      return true;
    }

    close() {
      this.stopLoop();
      if (this.stream) {
        this.stream.getTracks().forEach((track) => track.stop());
        this.stream = null;
      }
      this.video.srcObject = null;
      this.frame.classList.remove("live", "scanning");
      this.clearOverlay();
      this.lastFaces = [];
      this.onFaces(0, []);
    }

    capture(maxWidth = 960, quality = 0.92) {
      const video = this.video;
      const sourceWidth = video.videoWidth || 1280;
      const sourceHeight = video.videoHeight || 720;
      const scale = Math.min(1, maxWidth / sourceWidth);
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(sourceWidth * scale));
      canvas.height = Math.max(1, Math.round(sourceHeight * scale));
      const context = canvas.getContext("2d");
      context.drawImage(video, 0, 0, canvas.width, canvas.height);
      return canvas.toDataURL("image/jpeg", quality);
    }

    startLoop() {
      this.stopLoop();
      if (!this.active) return;
      this.timer = setInterval(() => this.detectOnce(), 850);
      this.detectOnce();
    }

    stopLoop() {
      this.detectToken += 1;
      if (this.timer) {
        clearInterval(this.timer);
        this.timer = null;
      }
    }

    async detectOnce() {
      if (!this.active || state.busy) return;
      if (!selectedStatus(this.tab).ready) {
        this.setHint(selectedStatus(this.tab).message || "当前引擎未就绪，暂无法检测");
        return;
      }
      const image = this.capture(560, 0.6);
      const engine = state.engines[this.tab];
      const generation = state.generation[this.tab];
      const token = this.detectToken;
      try {
        const result = await api("/api/detect", {
          method: "POST",
          body: JSON.stringify({ image, engine }),
        });
        if (!this.active || token !== this.detectToken || generation !== state.generation[this.tab]) return;
        this.failures = 0;
        this.lastFaces = result.faces || [];
        this.lastWidth = result.width;
        this.lastHeight = result.height;
        this.redraw();
        this.onFaces(this.lastFaces.length, this.lastFaces);
      } catch (error) {
        if (!this.active || token !== this.detectToken || generation !== state.generation[this.tab]) return;
        this.failures += 1;
        if (this.failures >= 3) {
          this.stopLoop();
          this.setHint(`实时检测已暂停：${error.message}`);
        }
      }
    }

    clearOverlay() {
      const canvas = this.overlay;
      const context = canvas.getContext("2d");
      context.setTransform(1, 0, 0, 1, 0, 0);
      context.clearRect(0, 0, canvas.width, canvas.height);
    }

    setFaces(faces, width, height) {
      this.lastFaces = faces || [];
      this.lastWidth = width || 0;
      this.lastHeight = height || 0;
      this.redraw();
    }

    redraw() {
      const canvas = this.overlay;
      if (!canvas) return;
      if (!this.lastFaces.length || !this.lastWidth || !this.lastHeight) {
        this.clearOverlay();
        return;
      }

      const rect = this.frame.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const cssWidth = Math.round(rect.width);
      const cssHeight = Math.round(rect.height);
      if (!cssWidth || !cssHeight) return;
      canvas.width = Math.round(cssWidth * dpr);
      canvas.height = Math.round(cssHeight * dpr);

      const context = canvas.getContext("2d");
      context.setTransform(dpr, 0, 0, dpr, 0, 0);
      context.clearRect(0, 0, cssWidth, cssHeight);

      const scale = Math.max(cssWidth / this.lastWidth, cssHeight / this.lastHeight);
      const drawnWidth = this.lastWidth * scale;
      const drawnHeight = this.lastHeight * scale;
      const offsetX = (cssWidth - drawnWidth) / 2;
      const offsetY = (cssHeight - drawnHeight) / 2;

      const accent =
        getComputedStyle(document.documentElement).getPropertyValue("--overlay-accent").trim() ||
        "#2563eb";

      context.lineWidth = 2;
      context.font = "600 12px 'Segoe UI', 'Microsoft YaHei', sans-serif";
      context.textBaseline = "bottom";

      this.lastFaces.forEach((face) => {
        const x = offsetX + face.left * scale;
        const y = offsetY + face.top * scale;
        const width = (face.right - face.left) * scale;
        const height = (face.bottom - face.top) * scale;
        const mirroredX = cssWidth - x - width; // 预览画面做了水平镜像

        context.strokeStyle = accent;
        context.fillStyle = accent;
        roundRect(context, mirroredX, y, width, height, 12);
        context.stroke();

        context.fillText("人脸", mirroredX + 2, Math.max(14, y - 6));
      });
    }
  }

  function roundRect(context, x, y, width, height, radius) {
    const r = Math.min(radius, width / 2, height / 2);
    context.beginPath();
    context.moveTo(x + r, y);
    context.arcTo(x + width, y, x + width, y + height, r);
    context.arcTo(x + width, y + height, x, y + height, r);
    context.arcTo(x, y + height, x, y, r);
    context.arcTo(x, y, x + width, y, r);
    context.closePath();
  }

  // ---------------------------------------------------------------- SDK 状态
  function showBanner(kind, title, text) {
    const banner = $("#banner");
    banner.classList.remove("hidden");
    banner.classList.toggle("error", kind === "error");
    $("#banner-title").textContent = title;
    $("#banner-text").textContent = text;
  }

  function hideBanner() {
    $("#banner").classList.add("hidden");
  }

  function renderHealth(health) {
    const sdk = selectedStatus();
    const pill = $("#sdk-pill");
    for (const tab of ["register", "verify"]) {
      const name = state.engines[tab];
      const status = selectedStatus(tab);
      const tasks = Object.entries(status.tasks || {}).map(([task, info]) => `${task}: ${info.device}`).join(" · ");
      const reasons = Object.values(status.fallback_reasons || {}).join("；");
      $(`#${tab}-engine`).value = name;
      $(`#${tab}-engine-status`).textContent = `${engineLabel(name)} ${status.ready ? "已就绪" : "不可用"} · ${status.model_id || "—"} · ${tasks} · 活体${status.liveness_supported ? "可用" : "不可用"}${status.mock ? "（模拟）" : ""}${reasons ? " · 回退：" + reasons : ""}${!status.ready ? " · " + (status.message || "未就绪") : ""}`;
    }

    if (sdk.mock) {
      pill.className = "pill mock";
      pill.textContent = "模拟模式";
    } else if (sdk.ready) {
      pill.className = "pill ok";
      pill.textContent = `${engineLabel(state.engines.verify)} 已就绪${sdk.version ? " · " + sdk.version : ""}`;
    } else {
      pill.className = "pill bad";
      pill.textContent = "引擎未就绪";
    }

    const threshold = health.thresholds?.[state.engines.verify] ?? health.threshold ?? 0;
    $("#threshold-pill").textContent = `阈值 ${Number(threshold).toFixed(2)} · 强制活体 · 连续 ${health.confirm_frames || 1} 帧`;

    if (sdk.mock) {
      showBanner(
        "warn",
        "当前为模拟模式",
        "当前引擎返回的检测、特征与比对结果均为模拟结果，仅用于界面联调。"
      );
    } else if (!sdk.ready) {
      const expiry = sdk.expires_to ? `（激活有效期至 ${sdk.expires_to}）` : "";
      showBanner(
        "error",
        "人脸引擎未就绪",
        `${sdk.message || "未知原因"}${expiry} 配置与模型准备步骤见 README.md 第 4 节。`
      );
    } else {
      hideBanner();
    }

    $("#verify-liveness").checked = true;
    $("#verify-liveness").disabled = true;
    updateStats(health.stats);
    updateVerifyTarget();
  }

  function updateStats(stats) {
    if (!stats) return;
    $("#stat-total").textContent = stats.total ?? 0;
    $("#stat-success").textContent = stats.success ?? 0;
    $("#stat-today").textContent = stats.today_success ?? 0;
    $("#stat-users").textContent = stats.users ?? 0;
  }

  async function loadHealth() {
    try {
      const health = await api("/api/health");
      state.health = health;
      applyEngineOptions(health);
      renderHealth(health);
    } catch (error) {
      $("#sdk-pill").className = "pill bad";
      $("#sdk-pill").textContent = "服务不可用";
      showBanner("error", "无法连接后端服务", error.message);
    }
  }

  // ---------------------------------------------------------------- 人员
  function avatarHtml(user, sizeClass = "") {
    const initial = esc((user.name || "?").slice(0, 1));
    const photo = user.photo_url
      ? `<img src="${esc(rooted(user.photo_url))}" alt="${esc(user.name)}" onerror="this.remove()">`
      : "";
    return `<div class="avatar ${sizeClass}"><span>${initial}</span>${photo}</div>`;
  }

  function userMeta(user) {
    const parts = [];
    if (user.employee_no) parts.push(`工号 ${user.employee_no}`);
    if (user.department) parts.push(user.department);
    if (!parts.length) parts.push(`注册于 ${String(user.created_at || "").slice(0, 10)}`);
    return parts.join(" · ");
  }

  function filteredUsers(keyword) {
    const query = String(keyword || "").trim().toLowerCase();
    if (!query) return state.users;
    return state.users.filter((user) =>
      [user.name, user.employee_no, user.department]
        .filter(Boolean)
        .some((value) => String(value).toLowerCase().includes(query))
    );
  }

  function renderUserLists() {
    $("#user-count").textContent = String(state.users.length);

    const keyword = $("#user-search").value;
    const registerList = $("#user-list");
    const registerItems = filteredUsers(keyword);
    if (!state.users.length) {
      registerList.innerHTML = `<div class="empty">还没有注册人员，请先采集人脸并注册。</div>`;
    } else if (!registerItems.length) {
      registerList.innerHTML = `<div class="empty">没有匹配的人员。</div>`;
    } else {
      registerList.innerHTML = registerItems
        .map(
          (user) => {
            const engineNames = Object.keys(state.health?.engines || {});
            const missingEngines = engineNames.filter((engine) => !hasFeature(user, engine));
            const faceEngines = missingEngines.length ? missingEngines : [state.engines.register];
            return `
          <div class="user-row" data-user-id="${user.id}">
            ${avatarHtml(user)}
            <div class="user-main">
              <div class="user-name">${esc(user.name)}${user.note ? `<span class="mini-tag">${esc(user.note)}</span>` : ""}</div>
              <div class="user-meta">${esc(userMeta(user))}</div>
              ${engineNames.length ? `<div class="user-meta">${engineNames.map((n) => `${engineLabel(n)}：${hasFeature(user, n) ? "就绪" : "待补录"}`).join(" · ")}</div>` : ""}
              ${engineNames.length ? faceEngines.map((engine) => `<button type="button" class="link" data-face="${user.id}" data-face-engine="${engine}">${missingEngines.length ? "补录" : "重录"} ${engineLabel(engine)}（采集 / 原照）</button>`).join(" ") : ""}
            </div>
            <button type="button" class="icon-del" data-delete="${user.id}" title="删除该人员">✕</button>
          </div>`;
          }
        )
        .join("");
    }

    const compareList = $("#compare-user-list");
    const compareKeyword = $("#compare-search").value;
    const compareItems = filteredUsers(compareKeyword);
    if (!state.users.length) {
      compareList.innerHTML = `<div class="empty">尚未注册人员，请先到「人脸注册」添加。</div>`;
    } else if (!compareItems.length) {
      compareList.innerHTML = `<div class="empty">没有匹配的人员。</div>`;
    } else {
      compareList.innerHTML = compareItems
        .map(
          (user) => `
          <div class="user-row selectable ${state.selectedUserId === user.id ? "selected" : ""}" data-select="${user.id}">
            ${avatarHtml(user)}
            <div class="user-main">
              <div class="user-name">${esc(user.name)}${state.selectedUserId === user.id ? '<span class="mini-tag">比对对象</span>' : ""}</div>
              <div class="user-meta">${esc(userMeta(user))}</div>
              <div class="user-meta">${hasFeature(user, state.engines.verify) ? "当前引擎特征就绪" : "当前引擎待补录"}</div>
            </div>
            <span class="muted">${esc((user.employee_no || "").slice(0, 12))}</span>
          </div>`
        )
        .join("");
    }

    updateVerifyTarget();
  }

  function updateVerifyTarget() {
    const user = state.users.find((item) => item.id === state.selectedUserId);
    const ready = Boolean(selectedStatus().ready);
    $("#verify-target").textContent = user ? `比对对象：${user.name}` : "未选择人员";
    $("#verify-run").disabled = !user || !ready || state.busy;
  }

  async function loadUsers() {
    try {
      const data = await api("/api/users");
      state.users = data.items || [];
      if (state.selectedUserId && !state.users.some((u) => u.id === state.selectedUserId)) {
        state.selectedUserId = null;
      }
      renderUserLists();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  function selectUser(userId) {
    if (state.scanning) stopLiveCompare("select");
    state.selectedUserId = userId;
    renderUserLists();
    resetVerifyResult();
  }

  async function deleteUser(userId) {
    const user = state.users.find((item) => item.id === userId);
    if (!user) return;
    if (!window.confirm(`确定删除「${user.name}」吗？其历史比对记录会保留。`)) return;
    try {
      await api(`/api/users/${userId}`, { method: "DELETE" });
      toast(`已删除 ${user.name}`, "success");
      if (state.selectedUserId === userId) state.selectedUserId = null;
      await loadUsers();
      await loadHealth();
    } catch (error) {
      toast(error.message, "error");
    }
  }

  // ---------------------------------------------------------------- 注册
  function setRegisterPreview(image) {
    state.registerImage = image;
    const wrap = $("#reg-preview-wrap");
    if (image) {
      $("#reg-preview").src = image;
      wrap.classList.remove("hidden");
    } else {
      wrap.classList.add("hidden");
      $("#reg-preview").removeAttribute("src");
    }
  }

  function resetRegisterForm() {
    $("#register-form").reset();
    setRegisterPreview(null);
    $("#reg-hint").textContent = "请将人脸置于取景框中央";
  }

  async function submitRegister(event) {
    event.preventDefault();
    const name = $("#reg-name").value.trim();
    if (!name) {
      toast("请填写姓名", "warn");
      $("#reg-name").focus();
      return;
    }
    if (!state.registerImage) {
      toast("请先拍照采集或上传一张人脸照片", "warn");
      return;
    }
    if (!Object.values(state.health?.engines || {}).some((s) => s.ready)) {
      toast("人脸引擎未就绪，请检查运行状态", "error");
      return;
    }

    const button = $("#reg-submit");
    setBusy(button, true, "注册中…");
    try {
      const result = await api("/api/users", {
        method: "POST",
        body: JSON.stringify({
          name,
          employee_no: $("#reg-employee").value.trim() || null,
          department: $("#reg-department").value.trim() || null,
          note: $("#reg-note").value.trim() || null,
          image: state.registerImage,
        }),
      });
      const summary = Object.entries(result.engines || {}).map(([n, s]) => `${engineLabel(n)} ${s.ready ? "就绪" : "待补录：" + s.message}`).join("；");
      toast(`注册成功：${result.name}；${summary}`, "success");
      $("#registration-status").textContent = summary;
      resetRegisterForm();
      await loadUsers();
      await loadHealth();
    } catch (error) {
      toast(error.message, "error");
    } finally {
      setBusy(button, false);
      updateVerifyTarget();
    }
  }

  async function supplementUser(userId, button) {
    const engine = button.dataset.faceEngine;
    setBusy(button, true, "补录中…");
    try {
      await api(`/api/users/${userId}/faces`, {method: "POST", body: JSON.stringify({engine, image: state.registerImage})});
      toast(`${engineLabel(engine)} 补录成功，人员未重复创建`, "success");
      await loadUsers();
    } catch (error) {
      toast(`补录失败：${error.message}；原有特征保持不变`, "error");
    } finally {
      setBusy(button, false);
    }
  }

  // ---------------------------------------------------------------- 实时比对
  function resetVerifyResult() {
    const card = $("#verify-result");
    card.classList.remove("hidden");
    card.className = "result-card idle";
    card.innerHTML = `
      <div class="result-icon">?</div>
      <div class="result-body">
        <h3>等待比对</h3>
        <p>选择人员并开启摄像头后，点击“开始比对”进入实时比对。</p>
      </div>`;
    $("#live-panel").classList.add("hidden");
    $("#live-stages").textContent = "";
  }

  function renderStopped(title, message) {
    const card = $("#verify-result");
    card.classList.remove("hidden");
    card.className = "result-card idle";
    card.innerHTML = `
      <div class="result-icon">■</div>
      <div class="result-body">
        <h3>${esc(title)}</h3>
        <p>${esc(message)}</p>
      </div>`;
  }

  function setScanButton(scanning) {
    const button = $("#verify-run");
    if (scanning) {
      button.className = "btn stop";
      button.textContent = "停止比对";
      button.disabled = false;
    } else {
      button.className = "btn primary";
      button.textContent = "开始比对";
      updateVerifyTarget();
    }
  }

  function setLivePanel(kind, title, sub, similarity) {
    const panel = $("#live-panel");
    panel.classList.remove("hidden", "no-face", "multi-face", "fail");
    if (kind) panel.classList.add(kind);
    $("#live-title").textContent = title;
    $("#live-sub").textContent = sub;
    $("#live-count").textContent = state.liveAttempts
      ? `已比对 ${state.liveAttempts} 次`
      : "自动连续比对";
    const value = similarity === null || similarity === undefined ? null : Number(similarity);
    $("#live-fill").style.width =
      value === null ? "0%" : `${Math.min(100, Math.max(0, value * 100)).toFixed(1)}%`;
    $("#live-score").textContent = value === null ? "--" : pct(value);
  }

  function updateLivePanel(result) {
    $("#live-stages").textContent = `${Object.entries(result.stages || {}).map(([k, v]) => `${k}: ${v}`).join(" · ")} · 质量 ${JSON.stringify(result.metrics || {})} / 阈值 ${JSON.stringify(result.quality_thresholds || {})} · 活体 ${result.liveness_score ?? result.liveness ?? "—"} / 阈值 ${result.liveness_threshold ?? "—"} · ${result.elapsed_ms || 0} ms`;
    if (state.health?.engines?.[result.engine]) {
      Object.assign(state.health.engines[result.engine], {tasks: result.devices, fallback_reasons: result.fallback_reasons});
      renderHealth(state.health);
    }
    if (result.status === "no_face") {
      setLivePanel("no-face", "未检测到人脸", "请正对摄像头并靠近一些，系统会自动继续检测。", null);
      state.cameras.verify.setHint("未检测到人脸");
      return;
    }
    if (result.status === "multi_face") {
      setLivePanel(
        "multi-face",
        `检测到 ${result.faces} 张人脸`,
        "请确保画面中只有您一人，系统会自动继续。",
        result.similarity
      );
      state.cameras.verify.setHint("画面中有多张人脸");
      return;
    }
    if (result.status === "liveness_failed") {
      setLivePanel("fail", "活体检测未通过", "请使用真人实时拍摄，勿使用照片或翻拍屏幕。", result.similarity);
      state.cameras.verify.setHint("活体检测未通过");
      return;
    }
    if (result.status === "low_similarity") {
      setLivePanel(
        "fail",
        "比对未通过",
        `相似度 ${pct(result.similarity)}，低于阈值 ${Number(result.threshold).toFixed(2)}；请调整角度/光线，系统会自动继续。`,
        result.similarity
      );
      state.cameras.verify.setHint("未匹配，请调整后继续");
      return;
    }
    const stages = Object.entries(result.stages || {}).map(([k, v]) => `${k}: ${v}`).join(" · ");
    setLivePanel(result.status === "confirming" ? "" : "fail", result.message || "正在扫描比对…", `${stages} · ${result.elapsed_ms || 0} ms`, result.similarity);
    $("#live-count").textContent = `连续确认 ${result.confirm_count || 0}/${result.confirm_frames || 1} · 第 ${state.liveAttempts} 帧`;
  }

  function isEngineReady() {
    return Boolean(selectedStatus().ready);
  }

  async function startLiveCompare() {
    if (state.scanning) return;
    const user = state.users.find((item) => item.id === state.selectedUserId);
    if (!user) {
      toast("请先在左侧选择比对人员", "warn");
      return;
    }
    if (!isEngineReady()) {
      toast(selectedStatus().message || "当前引擎未就绪", "error");
      return;
    }

    const cam = state.cameras.verify;
    const generation = state.generation.verify;
    if (!cam.active) {
      const opened = await cam.open();
      if (!opened) {
        toast("请先允许摄像头权限", "error");
        return;
      }
      await sleep(350);
    }

    if (generation !== state.generation.verify || user.id !== state.selectedUserId || state.scanning) return;
    cam.stopLoop();
    cam.frame.classList.add("scanning");
    state.scanning = true;
    state.scanToken += 1;
    state.liveAttempts = 0;
    const token = state.scanToken;
    const engine = state.engines.verify;
    state.sessionId = null;
    state.frameSeq = 0;

    $("#verify-liveness").disabled = true;
    $("#verify-result").classList.add("hidden");
    setLivePanel("", "正在扫描比对…", "请正对摄像头，系统会自动抓拍并比对。", null);
    setScanButton(true);
    cam.setHint("正在实时比对，请保持正脸");
    toast("已开始实时比对，匹配成功会自动停止", "info");

    while (state.scanning && state.scanToken === token) {
      let result;
      try {
        const image = cam.capture(640, 0.78);
        result = await api("/api/compare/live", {
          method: "POST",
          body: JSON.stringify({
            user_id: user.id,
            image,
            check_liveness: true,
            engine,
            session_id: state.sessionId,
            frame_seq: ++state.frameSeq,
          }),
        });
      } catch (error) {
        if (!state.scanning || state.scanToken !== token) return;
        if (error.status) {
          // 4xx/5xx（SDK 未就绪、人员被删除、算法错误等）重试也无意义，直接停止
          stopLiveCompare("error", error.message);
          toast(error.message, "error");
          return;
        }
        setLivePanel("fail", "网络异常", `${error.message}，正在重试…`, null);
        await sleep(900);
        continue;
      }

      if (!state.scanning || state.scanToken !== token || generation !== state.generation.verify) return;
      state.sessionId = result.session_id;
      if (result.success) {
        await finishLiveSuccess(result);
        return;
      }
      if (["feature_missing", "feature_mismatch", "engine_error", "engine_unavailable", "liveness_unsupported"].includes(result.reason)) {
        stopLiveCompare("error", result.message);
        return;
      }

      state.liveAttempts += 1;
      if (result.box && result.width) {
        cam.setFaces([result.box], result.width, result.height);
      } else {
        cam.setFaces([], 0, 0);
      }
      updateLivePanel(result);
      await sleep(LIVE_INTERVAL);
    }
  }

  async function finishLiveSuccess(result) {
    state.scanning = false;
    state.scanToken += 1;
    state.sessionId = null;
    const cam = state.cameras.verify;

    cam.frame.classList.remove("scanning");
    cam.setFaces([], 0, 0);
    cam.setHint("比对成功");
    $("#live-panel").classList.add("hidden");
    $("#verify-result").classList.remove("hidden");
    $("#verify-liveness").disabled = true;
    setScanButton(false);
    renderCompareResult(result);
    toast(`比对成功：${result.user.name}`, "success");

    if (cam.active) cam.startLoop();
    await loadRecords();
  }

  function stopLiveCompare(reason = "user", message = "") {
    if (!state.scanning) return;

    state.scanning = false;
    state.scanToken += 1;
    state.sessionId = null;
    const cam = state.cameras.verify;

    cam.frame.classList.remove("scanning");
    cam.setFaces([], 0, 0);
    $("#live-panel").classList.add("hidden");
    $("#verify-result").classList.remove("hidden");
    $("#verify-liveness").disabled = true;
    setScanButton(false);

    if (reason === "user") {
      renderStopped("已停止比对", "本次未匹配成功，未生成记录。可重新点击“开始比对”。");
      toast("已停止实时比对", "info");
    } else if (reason === "error") {
      renderStopped("比对已中断", message || "人脸引擎不可用，请检查 SDK 状态后重试。");
    } else {
      resetVerifyResult();
    }

    if (cam.active) {
      cam.setHint("请将人脸置于取景框中央");
      cam.startLoop();
    }
  }

  function renderCompareResult(result) {
    const card = $("#verify-result");
    const success = Boolean(result.success);
    const matched = Boolean(result.matched);
    card.className = `result-card ${success ? "success" : "fail"}`;

    const title = success ? "比对成功" : matched ? "活体检测未通过" : "比对未通过";
    const confidence = Number(result.similarity || 0);
    const threshold = Number(result.threshold || 0);
    const liveness = result.liveness === null || result.liveness === undefined
      ? "未检测"
      : LIVENESS_TEXT[String(result.liveness)] || `状态 ${result.liveness}`;
    const attributes = [result.gender, result.age ? `${result.age} 岁` : null]
      .filter(Boolean)
      .join(" · ") || "—";

    card.innerHTML = `
      <div class="result-icon">${success ? "✓" : "✕"}</div>
      <div class="result-body">
        <h3>${title} · ${esc(result.user.name)} · ${engineLabel(result.engine)}</h3>
        <p>${esc(result.created_at)}　记录号 #${result.record_id}${result.mode === "mock" ? "（模拟模式）" : ""}</p>
        <div class="confidence">
          <div class="track"><div class="fill" style="width:${Math.min(100, Math.max(0, confidence * 100)).toFixed(1)}%"></div></div>
          <span class="value">${pct(confidence)}</span>
        </div>
        <div class="result-detail">
          <div class="result-metric"><span>判定阈值</span><strong>${threshold.toFixed(2)}</strong></div>
          <div class="result-metric"><span>活体</span><strong>${esc(liveness)}</strong></div>
          <div class="result-metric"><span>属性</span><strong>${esc(attributes)}</strong></div>
          <div class="result-metric"><span>画面人脸数</span><strong>${result.faces ?? "—"}</strong></div>
        </div>
        <p>${esc(result.message)} · ${result.elapsed_ms || 0} ms · ${esc(JSON.stringify(result.stages || {}))}</p>
        <p>质量：${esc(JSON.stringify(result.metrics || {}))} · 活体分数：${result.liveness_score ?? "—"}</p>
        ${result.snapshot_url ? `<button type="button" class="snapshot-link" data-full="${esc(rooted(result.snapshot_url))}">查看比对抓拍图 →</button>` : ""}
      </div>`;
  }

  // ---------------------------------------------------------------- 记录
  function renderRecords(records) {
    const body = $("#records-body");
    const empty = $("#records-empty");
    if (!records.length) {
      body.innerHTML = "";
      empty.classList.remove("hidden");
      return;
    }
    empty.classList.add("hidden");

    body.innerHTML = records
      .map((record) => {
        const time = splitTime(record.created_at);
        const confidence = Number(record.confidence || 0);
        const liveness = record.liveness === null || record.liveness === undefined
          ? "未检测"
          : LIVENESS_TEXT[String(record.liveness)] || `状态 ${record.liveness}`;
        const attributes = [record.gender, record.age ? `${record.age} 岁` : null]
          .filter(Boolean)
          .join(" · ");
        return `
          <tr>
            <td class="cell-time"><div>${esc(time.date)}</div><div class="muted">${esc(time.time)}</div></td>
            <td>
              <div class="cell-user">
                ${avatarHtml({ name: record.user_name })}
                <div>
                  <span class="name">${esc(record.user_name || "—")}</span>
                  <span class="sub">#${record.user_id ?? "—"}</span>
                </div>
              </div>
            </td>
            <td>
              <span class="badge ${record.success ? "success" : "fail"}">${record.success == null ? "未知（历史）" : record.success ? "成功" : "失败"}</span>
                            <div class="muted">${esc(recordEngineLabel(record.engine))} · ${esc(record.reason || "")}</div>
              ${record.mode === "mock" ? '<span class="badge mock">模拟</span>' : ""}
            </td>
            <td>
              <div class="score">
                <div class="track"><div class="fill ${record.matched ? "ok" : "no"}" style="width:${Math.min(100, Math.max(0, confidence * 100)).toFixed(1)}%"></div></div>
                <span>${pct(confidence)}</span>
              </div>
              <div class="muted">阈值 ${Number(record.threshold || 0).toFixed(2)}</div>
            </td>
            <td>
              <div>${esc(liveness)}</div>
              <div class="muted">${esc(attributes || "—")}</div>
            </td>
            <td>
              ${record.snapshot_url
                ? `<img class="thumb" src="${esc(rooted(record.snapshot_url))}" alt="抓拍" data-full="${esc(rooted(record.snapshot_url))}">`
                : '<span class="muted">无</span>'}
            </td>
          </tr>`;
      })
      .join("");
  }

  async function loadRecords() {
    try {
      const data = await api(`/api/records?limit=200&only_success=${state.onlySuccess}`);
      renderRecords(data.items || []);
      updateStats(data.stats);
    } catch (error) {
      toast(error.message, "error");
    }
  }

  // ---------------------------------------------------------------- 交互绑定
  function setupCameras() {
    state.cameras.register = new CameraController({
      video: "#reg-video",
      frame: "#reg-camera-frame",
      overlay: "#reg-overlay",
      empty: "#reg-camera-empty",
      hint: "#reg-hint",
      onFaces: (count) => {
        if (!state.cameras.register.active) return;
        if (count === 0) $("#reg-hint").textContent = "未检测到人脸，请正对镜头并靠近一些";
        else if (count === 1) $("#reg-hint").textContent = "已检测到人脸，可以点击“拍照采集”";
        else $("#reg-hint").textContent = `检测到 ${count} 张人脸，注册时画面中只能有一人`;
        $("#reg-capture").disabled = !state.cameras.register.active;
      },
    });

    state.cameras.verify = new CameraController({
      video: "#verify-video",
      frame: "#verify-camera-frame",
      overlay: "#verify-overlay",
      empty: "#verify-camera-empty",
      hint: "#verify-hint",
      onFaces: (count) => {
        if (!state.cameras.verify.active) return;
        if (count === 0) $("#verify-hint").textContent = "未检测到人脸，请正对镜头";
        else if (count === 1) $("#verify-hint").textContent = "已检测到人脸，可以点击“开始比对”";
        else $("#verify-hint").textContent = `检测到 ${count} 张人脸，比对要求画面中只有一人`;
      },
    });
  }

  function bindTabs() {
    $$(".tab").forEach((tab) => {
      tab.addEventListener("click", () => {
        const name = tab.dataset.tab;
        $$(".tab").forEach((item) => item.classList.toggle("active", item === tab));
        $$(".panel").forEach((panel) => panel.classList.toggle("active", panel.id === `panel-${name}`));

        if (name !== "verify" && state.scanning) stopLiveCompare("tab");
        if (name !== "register") state.cameras.register.close();
        if (name !== "verify") state.cameras.verify.close();

        if (name === "register") {
          state.cameras.register.open().then((opened) => {
            $("#reg-capture").disabled = !opened;
          });
        } else if (name === "verify") {
          state.cameras.verify.open();
        } else if (name === "records") {
          loadRecords();
        }
      });
    });
  }

  function bindRegister() {
    $("#reg-open").addEventListener("click", async () => {
      const opened = await state.cameras.register.open();
      $("#reg-capture").disabled = !opened;
      if (!opened) toast("摄像头未能打开，请查看画面中的提示", "error");
    });

    $("#reg-capture").addEventListener("click", () => {
      if (!state.cameras.register.active) {
        toast("请先打开摄像头", "warn");
        return;
      }
      const image = state.cameras.register.capture(960, 0.92);
      setRegisterPreview(image);
      $("#reg-hint").textContent = "已采集，确认清晰后点击下方“注册人员”";
      toast("人脸已采集，可以提交注册", "success");
    });

    $("#reg-clear").addEventListener("click", () => {
      setRegisterPreview(null);
      $("#reg-hint").textContent = "请将人脸置于取景框中央";
    });

    $("#reg-file").addEventListener("change", (event) => {
      const file = event.target.files && event.target.files[0];
      if (!file) return;
      if (!file.type.startsWith("image/")) {
        toast("请选择图片文件", "error");
        return;
      }
      if (file.size > 10 * 1024 * 1024) {
        toast("图片不能超过 10MB", "error");
        return;
      }
      const reader = new FileReader();
      reader.onload = () => {
        setRegisterPreview(String(reader.result));
        toast("照片已载入，可以提交注册", "success");
      };
      reader.readAsDataURL(file);
      event.target.value = "";
    });

    $("#register-form").addEventListener("submit", submitRegister);

    $("#user-search").addEventListener("input", renderUserLists);

    $("#user-list").addEventListener("click", (event) => {
      const faceButton = event.target.closest("[data-face]");
      if (faceButton) {
        event.stopPropagation();
        supplementUser(Number(faceButton.dataset.face), faceButton);
        return;
      }
      const deleteButton = event.target.closest("[data-delete]");
      if (deleteButton) {
        event.stopPropagation();
        deleteUser(Number(deleteButton.dataset.delete));
        return;
      }
      const row = event.target.closest("[data-user-id]");
      if (row) {
        selectUser(Number(row.dataset.userId));
        $$(".tab").forEach((tab) => tab.classList.toggle("active", tab.dataset.tab === "verify"));
        $$(".panel").forEach((panel) => panel.classList.toggle("active", panel.id === "panel-verify"));
        state.cameras.register.close();
        state.cameras.verify.open();
        window.scrollTo({ top: 0, behavior: "smooth" });
      }
    });
  }

  function bindVerify() {
    $("#verify-open").addEventListener("click", async () => {
      const opened = await state.cameras.verify.open();
      if (!opened) toast("摄像头未能打开，请查看画面中的提示", "error");
    });

    $("#verify-run").addEventListener("click", () => {
      if (state.scanning) {
        stopLiveCompare("user");
        return;
      }
      startLiveCompare().catch((error) => {
        stopLiveCompare("error", error.message);
        toast(error.message, "error");
      });
    });

    $("#compare-search").addEventListener("input", renderUserLists);

    $("#compare-user-list").addEventListener("click", (event) => {
      const row = event.target.closest("[data-select]");
      if (row) selectUser(Number(row.dataset.select));
    });
  }

  function bindRecords() {
    $("#record-filter").addEventListener("click", (event) => {
      const button = event.target.closest("button[data-only]");
      if (!button) return;
      state.onlySuccess = button.dataset.only === "true";
      $$("#record-filter button").forEach((item) => item.classList.toggle("active", item === button));
      loadRecords();
    });

    $("#records-refresh").addEventListener("click", () => {
      loadRecords();
      loadHealth();
    });
  }

  function bindLightbox() {
    document.addEventListener("click", (event) => {
      const trigger = event.target.closest("[data-full]");
      if (trigger) {
        $("#lightbox-img").src = trigger.dataset.full;
        $("#lightbox").classList.remove("hidden");
      }
    });
    $("#lightbox").addEventListener("click", () => {
      $("#lightbox").classList.add("hidden");
      $("#lightbox-img").removeAttribute("src");
    });
  }

  // ---------------------------------------------------------------- 启动
  async function init() {
    bindTheme();
    setupCameras();
    bindEngines();
    bindTabs();
    bindRegister();
    bindVerify();
    bindRecords();
    bindLightbox();

    $("#refresh-health").addEventListener("click", async () => {
      await loadHealth();
      toast("引擎状态已刷新", "info");
    });

    await loadHealth();
    await loadUsers();
    await loadRecords();

    const opened = await state.cameras.register.open();
    $("#reg-capture").disabled = !opened;
  }

  document.addEventListener("DOMContentLoaded", init);
})();
