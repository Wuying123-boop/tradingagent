import React from "react";

// 胶囊徽章：tone = neutral | good | bad | warn | ink；pulse 时圆点呼吸。
export default function Badge({ tone = "neutral", pulse = false, dot = false, children }) {
  return (
    <span className={`pill pill-${tone}`}>
      {(dot || pulse) && <span className={`dot${pulse ? " pulse" : ""}`} />}
      {children}
    </span>
  );
}
