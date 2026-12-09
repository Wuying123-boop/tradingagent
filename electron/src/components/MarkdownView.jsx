import React, { useMemo } from "react";
import MarkdownIt from "markdown-it";

// 与 Python 侧一致：禁用原始 HTML，模型输出不会被当作标记渲染。
const md = new MarkdownIt("commonmark", { html: false, linkify: true }).enable("table");

export default function MarkdownView({ markdown }) {
  const html = useMemo(() => md.render(markdown || ""), [markdown]);
  if (!markdown) {
    return <div className="empty">暂无内容</div>;
  }
  return <div className="md" dangerouslySetInnerHTML={{ __html: html }} />;
}
