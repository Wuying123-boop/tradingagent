// 渲染进程能看到的全部能力：invoke 调用 host 方法、订阅 host 事件，
// 以及文件对话框与 shell 操作。contextIsolation 下只暴露这一层。
const { contextBridge, ipcRenderer } = require("electron");

contextBridge.exposeInMainWorld("api", {
  invoke: (method, params) => ipcRenderer.invoke("host:invoke", method, params),
  onEvent: (callback) => {
    const listener = (_event, message) => callback(message);
    ipcRenderer.on("host:event", listener);
    return () => ipcRenderer.removeListener("host:event", listener);
  },
  setRunState: (busy) => ipcRenderer.send("run:state", busy),
  chooseFile: (options) => ipcRenderer.invoke("dialog:openFile", options),
  chooseDirectory: (options) => ipcRenderer.invoke("dialog:openDirectory", options),
  showItemInFolder: (target) => ipcRenderer.invoke("shell:showItem", target),
  openPath: (target) => ipcRenderer.invoke("shell:openPath", target),
  openExternal: (url) => ipcRenderer.invoke("shell:openExternal", url),
});
