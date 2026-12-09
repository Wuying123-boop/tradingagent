// TradingAgents 桌面端 · Electron 主进程
//
// 负责三件事：创建窗口、拉起 Python stdio host（`python -m desktop`，NDJSON
// 一行一报文）、把渲染进程的 invoke 调用桥接成 host 请求并把 host 事件广播
// 回渲染进程。协议见 desktop/host.py 的模块文档。

const { app, BrowserWindow, dialog, ipcMain, shell } = require("electron");
const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const PROJECT_ROOT = path.resolve(__dirname, "..");

function findPython() {
  // 优先级：显式环境变量 → 项目内 .venv → PATH 上的 python。
  if (process.env.TRADINGAGENTS_PYTHON) {
    return process.env.TRADINGAGENTS_PYTHON;
  }
  const venv =
    process.platform === "win32"
      ? path.join(PROJECT_ROOT, ".venv", "Scripts", "python.exe")
      : path.join(PROJECT_ROOT, ".venv", "bin", "python");
  if (fs.existsSync(venv)) {
    return venv;
  }
  return "python";
}

class PythonHost {
  constructor() {
    this.process = null;
    this.buffer = "";
    this.nextId = 1;
    this.pending = new Map(); // id -> {resolve, reject}
    this.listeners = new Set(); // 事件订阅者（webContents）
    this.stderrTail = [];
    this.dead = null; // 进程异常退出后的错误说明
  }

  start() {
    const python = findPython();
    let child;
    try {
      child = spawn(python, ["-X", "utf8", "-u", "-m", "desktop"], {
        cwd: PROJECT_ROOT,
        env: {
          ...process.env,
          PYTHONUNBUFFERED: "1",
          TRADINGAGENTS_PROJECT_ROOT: PROJECT_ROOT,
        },
        windowsHide: true,
      });
    } catch (error) {
      this._die(`无法启动 Python（${python}）：${error.message}`);
      return;
    }
    this.process = child;
    child.stdout.setEncoding("utf8");
    child.stdout.on("data", (chunk) => this._onData(chunk));
    child.stderr.setEncoding("utf8");
    child.stderr.on("data", (chunk) => {
      this.stderrTail.push(...chunk.split(/\r?\n/).filter(Boolean).slice(-40));
      this.stderrTail = this.stderrTail.slice(-40);
    });
    child.on("error", (error) => this._die(`无法启动 Python（${python}）：${error.message}`));
    child.on("exit", (code, signal) => {
      if (code !== 0 && code !== null) {
        const tail = this.stderrTail.slice(-6).join("\n");
        this._die(`Python 进程退出（code=${code}${tail ? `）：\n${tail}` : "）"}`);
      } else {
        this._die(signal ? `Python 进程被信号终止（${signal}）` : "Python 进程已退出");
      }
    });
  }

  _die(message) {
    if (!this.dead) {
      this.dead = message;
      this._broadcast({ event: "host", kind: "dead", payload: { message } });
    }
    for (const { reject } of this.pending.values()) {
      reject(new Error(message));
    }
    this.pending.clear();
  }

  _onData(chunk) {
    this.buffer += chunk;
    let index;
    while ((index = this.buffer.indexOf("\n")) >= 0) {
      const line = this.buffer.slice(0, index).trim();
      this.buffer = this.buffer.slice(index + 1);
      if (!line) continue;
      let message;
      try {
        message = JSON.parse(line);
      } catch {
        continue; // 非协议输出，忽略
      }
      if (message.id !== undefined) {
        const slot = this.pending.get(message.id);
        if (slot) {
          this.pending.delete(message.id);
          if (message.error !== undefined) {
            slot.reject(new Error(message.error));
          } else {
            slot.resolve(message.result);
          }
        }
      } else if (message.event) {
        this._broadcast(message);
      }
    }
  }

  _broadcast(message) {
    for (const wc of this.listeners) {
      if (!wc.isDestroyed()) {
        wc.send("host:event", message);
      }
    }
  }

  call(method, params) {
    if (this.dead) {
      return Promise.reject(new Error(this.dead));
    }
    const id = this.nextId++;
    return new Promise((resolve, reject) => {
      this.pending.set(id, { resolve, reject });
      this.process.stdin.write(JSON.stringify({ id, method, params: params || {} }) + "\n");
    });
  }

  stop() {
    if (this.process && !this.process.killed) {
      this.process.kill();
    }
  }
}

const host = new PythonHost();
let mainWindow = null;
let runBusy = false; // 渲染进程同步过来的运行状态
let forceClose = false;

function createWindow() {
  mainWindow = new BrowserWindow({
    width: 1400,
    height: 920,
    minWidth: 1180,
    minHeight: 760,
    backgroundColor: "#fbfbfa",
    title: "TradingAgents 桌面端 · 多智能体交易分析",
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
    },
  });
  host.listeners.add(mainWindow.webContents);
  mainWindow.on("closed", () => host.listeners.delete(mainWindow.webContents));

  // 运行中关闭窗口：先确认，再取消运行，等 host 收尾后退出。
  mainWindow.on("close", (event) => {
    if (!runBusy || forceClose) return;
    event.preventDefault();
    dialog
      .showMessageBox(mainWindow, {
        type: "question",
        buttons: ["停止并退出", "取消"],
        defaultId: 1,
        cancelId: 1,
        title: "分析仍在运行",
        message: "分析仍在运行。停止并退出？",
      })
      .then(({ response }) => {
        if (response !== 0) return;
        forceClose = true;
        host.call("run.cancel").catch(() => {});
        setTimeout(() => mainWindow && mainWindow.destroy(), 5000);
      });
  });

  const devUrl = process.env.ELECTRON_DEV_URL;
  if (devUrl) {
    mainWindow.loadURL(devUrl);
  } else {
    mainWindow.loadFile(path.join(__dirname, "dist", "index.html"));
  }

  // 自检钩子：设置 TRADINGAGENTS_SHOT=路径 时，加载完成 3 秒后截图退出。
  if (process.env.TRADINGAGENTS_SHOT) {
    const shotPath = process.env.TRADINGAGENTS_SHOT;
    mainWindow.webContents.on("did-finish-load", () => {
      setTimeout(async () => {
        try {
          const image = await mainWindow.webContents.capturePage();
          fs.writeFileSync(shotPath, image.toPNG());
        } finally {
          forceClose = true;
          mainWindow.destroy();
        }
      }, 3000);
    });
  }
}

// 运行结束（finished 事件）后允许窗口按退出流程关闭。
app.whenReady().then(() => {
  host.start();
  createWindow();

  ipcMain.handle("host:invoke", (_event, method, params) => host.call(method, params));

  ipcMain.on("run:state", (_event, busy) => {
    runBusy = Boolean(busy);
  });

  ipcMain.handle("dialog:openFile", async (_event, options) => {
    const result = await dialog.showOpenDialog(mainWindow, {
      properties: ["openFile"],
      ...options,
    });
    return result.canceled ? "" : result.filePaths[0];
  });

  ipcMain.handle("dialog:openDirectory", async (_event, options) => {
    const result = await dialog.showOpenDialog(mainWindow, {
      properties: ["openDirectory", "createDirectory"],
      ...options,
    });
    return result.canceled ? "" : result.filePaths[0];
  });

  ipcMain.handle("shell:showItem", (_event, target) => shell.showItemInFolder(target));
  ipcMain.handle("shell:openPath", (_event, target) => shell.openPath(target));
  ipcMain.handle("shell:openExternal", (_event, url) => shell.openExternal(url));

  app.on("activate", () => {
    if (BrowserWindow.getAllWindows().length === 0) createWindow();
  });
});

app.on("window-all-closed", () => {
  host.stop();
  app.quit();
});
