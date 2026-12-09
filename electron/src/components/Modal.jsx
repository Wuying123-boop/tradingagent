import React, { useEffect } from "react";
import { XIcon } from "./icons.jsx";

// 通用弹窗：遮罩点击与 Esc 均可关闭（closable 时）。
export default function Modal({ title, onClose, children, footer, closable = true, width }) {
  useEffect(() => {
    if (!closable) return undefined;
    const onKey = (event) => event.key === "Escape" && onClose?.();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [closable, onClose]);

  return (
    <div
      className="modal-mask"
      onMouseDown={(event) => {
        if (closable && event.target === event.currentTarget) onClose?.();
      }}
    >
      <div className="modal" style={width ? { width } : undefined}>
        <div className="modal-head">
          <div className="modal-title">{title}</div>
          {closable && (
            <button className="btn btn-sm btn-icon" onClick={onClose} aria-label="关闭">
              <XIcon size={14} />
            </button>
          )}
        </div>
        <div className="modal-body">{children}</div>
        {footer && <div className="modal-foot">{footer}</div>}
      </div>
    </div>
  );
}
