/**
 * 浏览器端到端冒烟测试（开发辅助，使用 Chrome DevTools Protocol）。
 *
 * 前置：已启动后端（建议 ARCFACE_MOCK=1、ARCFACE_THRESHOLD=0.05，保证假摄像头能快速匹配）。
 * 用法：node tools/ui_smoke_test.mjs [http://127.0.0.1:8123]
 *
 * 会以假摄像头启动无头 Chrome，自动完成：打开摄像头 → 拍照 → 注册 →
 * 选择人员 → 开始实时比对 → 等待匹配成功 → 查看记录，并把截图保存到 .tmp/ui-*.png。
 */
import { spawn } from "node:child_process";
import fs from "node:fs";
import path from "node:path";
import process from "node:process";

const APP_URL = process.argv[2] || "http://127.0.0.1:8123/";
const CHROME =
  process.env.CHROME_PATH || "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const PORT = 9333;
const OUT_DIR = path.resolve(".tmp");

const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

function launchChrome() {
  const args = [
    "--headless=new",
    "--disable-gpu",
    "--no-first-run",
    "--no-default-browser-check",
    "--hide-scrollbars",
    `--remote-debugging-port=${PORT}`,
    "--use-fake-ui-for-media-stream",
    "--use-fake-device-for-media-stream",
    "--window-size=1440,1200",
    "--force-device-scale-factor=1",
    `--user-data-dir=${path.join(OUT_DIR, "chrome-ui-profile")}`,
    "about:blank",
  ];
  const child = spawn(CHROME, args, { stdio: "ignore" });
  return child;
}

async function getTarget() {
  for (let i = 0; i < 60; i += 1) {
    try {
      const res = await fetch(`http://127.0.0.1:${PORT}/json/list`);
      const targets = await res.json();
      const page = targets.find((item) => item.type === "page");
      if (page && page.webSocketDebuggerUrl) return page;
    } catch (_) {
      /* retry */
    }
    await sleep(250);
  }
  throw new Error("无法连接 Chrome DevTools");
}

class CDP {
  constructor(url) {
    this.ws = new WebSocket(url);
    this.nextId = 1;
    this.pending = new Map();
    this.events = [];
    this.ready = new Promise((resolve) => {
      this.ws.onopen = () => resolve();
    });
    this.ws.onmessage = (event) => {
      const message = JSON.parse(event.data);
      if (message.id && this.pending.has(message.id)) {
        const { resolve, reject } = this.pending.get(message.id);
        this.pending.delete(message.id);
        if (message.error) reject(new Error(JSON.stringify(message.error)));
        else resolve(message.result);
      } else if (message.method) {
        this.events.push(message);
      }
    };
  }

  async send(method, params = {}) {
    await this.ready;
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.ws.send(JSON.stringify({ id, method, params }));
    });
  }

  async evaluate(expression) {
    const result = await this.send("Runtime.evaluate", {
      expression,
      awaitPromise: true,
      returnByValue: true,
    });
    if (result.exceptionDetails) {
      throw new Error(result.exceptionDetails.exception?.description || "JS 执行异常");
    }
    return result.result.value;
  }

  async screenshot(name) {
    fs.mkdirSync(OUT_DIR, { recursive: true });
    const { data } = await this.send("Page.captureScreenshot", { format: "png" });
    const file = path.join(OUT_DIR, name);
    fs.writeFileSync(file, Buffer.from(data, "base64"));
    return file;
  }
}

const failures = [];
function check(condition, label, detail = "") {
  console.log(`${condition ? "[PASS]" : "[FAIL]"} ${label}${detail ? "  " + detail : ""}`);
  if (!condition) failures.push(label);
}

async function waitFor(cdp, expression, timeout = 15000, interval = 300) {
  const started = Date.now();
  while (Date.now() - started < timeout) {
    if (await cdp.evaluate(expression)) return true;
    await sleep(interval);
  }
  return false;
}

async function main() {
  fs.mkdirSync(OUT_DIR, { recursive: true });
  const chrome = launchChrome();
  try {
    const target = await getTarget();
    const cdp = new CDP(target.webSocketDebuggerUrl);
    await cdp.send("Page.enable");
    await cdp.send("Runtime.enable");
    await cdp.send("Emulation.setDeviceMetricsOverride", {
      width: 1440,
      height: 1150,
      deviceScaleFactor: 1,
      mobile: false,
    });

    await cdp.send("Page.navigate", { url: APP_URL });
    await sleep(3500);

    const title = await cdp.evaluate("document.title");
    check(title.includes("ArcFace"), "页面加载成功", title);

    const sdkState = await cdp.evaluate(`(() => {
      const pill = document.querySelector('#sdk-pill');
      return { text: pill.textContent, cls: pill.className, ready: !!(window.__state && window.__state.health) };
    })()`);
    check(sdkState.text.length > 0, "SDK 状态已渲染", sdkState.text);

    // 打开摄像头（首次进入已自动尝试，失败则点按钮）
    let live = await cdp.evaluate(
      `document.querySelector('#reg-camera-frame').classList.contains('live')`
    );
    if (!live) {
      await cdp.evaluate(`document.querySelector('#reg-open').click()`);
      await sleep(2000);
      live = await cdp.evaluate(
        `document.querySelector('#reg-camera-frame').classList.contains('live')`
      );
    }
    check(live, "摄像头已打开（假摄像头）");
    await cdp.screenshot("ui-1-register-camera.png");

    if (live) {
      const name = `UI测试${Date.now().toString().slice(-6)}`;
      await cdp.evaluate(`(() => {
        document.querySelector('#reg-name').value = ${JSON.stringify(name)};
        document.querySelector('#reg-employee').value = 'UI-' + Date.now();
        document.querySelector('#reg-department').value = '自动化测试';
        document.querySelector('#reg-capture').click();
      })()`);
      await sleep(1200);
      const previewVisible = await cdp.evaluate(
        `!document.querySelector('#reg-preview-wrap').classList.contains('hidden')`
      );
      check(previewVisible, "拍照采集成功");
      await cdp.screenshot("ui-2-register-preview.png");

      await cdp.evaluate(`document.querySelector('#reg-submit').click()`);
      await sleep(2500);
      const userCount = await cdp.evaluate(
        `document.querySelectorAll('#user-list .user-row').length`
      );
      check(userCount > 0, "注册成功并出现在人员列表", `count=${userCount}`);
      await cdp.screenshot("ui-3-register-done.png");

      // 进入比对页，选择第一个人员
      await cdp.evaluate(`document.querySelector('.tab[data-tab="verify"]').click()`);
      await sleep(2200);
      const liveVerify = await cdp.evaluate(
        `document.querySelector('#verify-camera-frame').classList.contains('live')`
      );
      check(liveVerify, "比对页摄像头已打开");
      await cdp.evaluate(`(() => {
        const row = document.querySelector('#compare-user-list .user-row');
        if (row) row.click();
      })()`);
      await sleep(500);
      const targetText = await cdp.evaluate(
        `document.querySelector('#verify-target').textContent`
      );
      check(targetText.includes("比对对象"), "已选中比对人员", targetText);
      await cdp.screenshot("ui-4-verify-selected.png");

      const rowsBefore = await cdp.evaluate(
        `document.querySelectorAll('#records-body tr').length`
      );

      const immediate = await cdp.evaluate(`(() => {
        document.querySelector('#verify-run').click();
        return {
          live: !document.querySelector('#live-panel').classList.contains('hidden'),
          label: document.querySelector('#verify-run').textContent,
        };
      })()`);
      check(immediate.live, "进入实时比对状态");
      check(immediate.label.includes("停止"), "按钮切换为“停止比对”", immediate.label);
      await cdp.screenshot("ui-5-verify-live.png");

      const success = await waitFor(
        cdp,
        `document.querySelector('#verify-result').classList.contains('success')`,
        20000
      );
      check(success, "实时比对成功并自动停止");
      const panelHidden = await cdp.evaluate(
        `document.querySelector('#live-panel').classList.contains('hidden')`
      );
      check(panelHidden, "成功后收起实时状态面板");
      const resetLabel = await cdp.evaluate(
        `document.querySelector('#verify-run').textContent`
      );
      check(resetLabel.includes("开始"), "按钮恢复为“开始比对”", resetLabel);
      await cdp.screenshot("ui-5-verify-result.png");

      // 记录页
      await cdp.evaluate(`document.querySelector('.tab[data-tab="records"]').click()`);
      await sleep(1800);
      const rows = await cdp.evaluate(`document.querySelectorAll('#records-body tr').length`);
      check(rows > rowsBefore, "成功比对生成一条记录", `${rowsBefore} -> ${rows}`);
      const total = await cdp.evaluate(
        `document.querySelector('#stat-total').textContent`
      );
      check(Number(total) > 0, "统计数字已更新", `total=${total}`);
      await cdp.screenshot("ui-6-records.png");
    }
  } finally {
    chrome.kill("SIGKILL");
  }

  console.log("");
  if (failures.length) {
    console.log(`失败 ${failures.length} 项：${failures.join("、")}`);
    process.exitCode = 1;
  } else {
    console.log("全部通过");
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
