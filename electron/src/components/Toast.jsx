import React, { useCallback, useEffect, useRef, useState } from "react";

// 悬浮提示条：居中顶部、胶囊形、3.2 秒自动消失。
export function useToasts() {
  const [toasts, setToasts] = useState([]);
  const nextId = useRef(1);
  const notify = useCallback((text, tone = "") => {
    const id = nextId.current++;
    setToasts((list) => [...list, { id, text, tone }]);
    setTimeout(() => setToasts((list) => list.filter((t) => t.id !== id)), 3200);
  }, []);
  return [toasts, notify];
}

export function ToastHost({ toasts }) {
  if (!toasts.length) return null;
  return (
    <div className="toast-wrap">
      {toasts.map((toast) => (
        <div key={toast.id} className={`toast ${toast.tone}`}>
          {toast.text}
        </div>
      ))}
    </div>
  );
}
