import React, { useEffect, useRef } from "react";

// 等宽滚动日志：消息、工具调用、警告与错误共用一个时间线，跟随最新行。
export default function MessageLog({ lines }) {
  const ref = useRef(null);

  useEffect(() => {
    const el = ref.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [lines]);

  if (!lines.length) {
    return <div className="empty">运行中的消息与工具调用会实时列在这里。</div>;
  }
  return (
    <div className="log-view" ref={ref}>
      {lines.map((line, index) => (
        <div className={`log-line ${line.kind}`} key={index}>
          <span className="log-time">{line.time}</span>
          <span className="log-kind">{line.label}</span>
          <span className="log-content">{line.content}</span>
        </div>
      ))}
    </div>
  );
}
