import React from "react";

// 表单字段：标签 + 控件（+ 可选说明）。
export default function Field({ label, note, children, span2 = false }) {
  return (
    <div className={`field${span2 ? " span2" : ""}`}>
      <span className="field-label">{label}</span>
      {children}
      {note && <span className="field-note">{note}</span>}
    </div>
  );
}
