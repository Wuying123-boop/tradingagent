import React from "react";

// 报告 HTML 放进 sandboxed iframe：页面自带的脚本与样式与外壳隔离。
export default function ReportView({ html }) {
  if (!html) {
    return <div className="empty">暂无内容</div>;
  }
  return (
    <iframe
      className="report-frame"
      sandbox="allow-same-origin"
      srcDoc={html}
      title="报告预览"
    />
  );
}
