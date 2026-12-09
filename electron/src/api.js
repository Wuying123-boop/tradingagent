// host 方法的薄封装 + 启动数据缓存 + 页面间的本地事件。

let bootPromise = null;

export function bootstrap(force = false) {
  if (!bootPromise || force) {
    bootPromise = window.api.invoke("meta.bootstrap");
  }
  return bootPromise;
}

export const invoke = (method, params) => window.api.invoke(method, params);

export const onEvent = (callback) => window.api.onEvent(callback);

// 页面间通知（如设置页保存密钥后，运行页刷新密钥徽章）。
const localListeners = new Map();
export function emitLocal(topic) {
  for (const cb of localListeners.get(topic) || []) cb();
}
export function onLocal(topic, cb) {
  if (!localListeners.has(topic)) localListeners.set(topic, new Set());
  const set = localListeners.get(topic);
  set.add(cb);
  return () => set.delete(cb);
}

export const baseProvider = (provider) => (provider || "").toLowerCase().split("-cn")[0];

export function formatElapsed(seconds) {
  const total = Math.max(0, Math.floor(seconds || 0));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const secs = total % 60;
  const pad = (n) => String(n).padStart(2, "0");
  return hours ? `${hours}:${pad(minutes)}:${pad(secs)}` : `${pad(minutes)}:${pad(secs)}`;
}

// 评级 → 徽章色调，与 desktop.report_render.rating_tone 一致。
export function ratingTone(rating) {
  if (rating === "Buy" || rating === "Overweight") return "good";
  if (rating === "Underweight" || rating === "Sell") return "bad";
  if (rating === "Hold") return "neutral";
  return "review";
}

export function formatTokens(stats) {
  const up = stats?.tokens_in ?? 0;
  const down = stats?.tokens_out ?? 0;
  return `↑${up.toLocaleString()} ↓${down.toLocaleString()}`;
}

export function today() {
  const now = new Date();
  const pad = (n) => String(n).padStart(2, "0");
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`;
}
