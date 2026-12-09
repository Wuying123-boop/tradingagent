import React from "react";
import { createRoot } from "react-dom/client";
import "./theme.css";
import App from "./App.jsx";

// 普通浏览器打开（没有 preload 注入 window.api）时装上预览桩，便于纯前端调样式。
// 用 Promise 而非顶层 await：生产构建的目标环境不支持顶层 await。
const ready = window.api
  ? Promise.resolve()
  : import("./dev-stub.js").then(({ installDevStub }) => installDevStub());

ready.then(() => {
  createRoot(document.getElementById("root")).render(<App />);
});
