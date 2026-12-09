import React, { useCallback, useEffect, useState } from "react";
import { useApp } from "../App.jsx";
import { invoke, ratingTone } from "../api.js";
import Badge from "../components/Badge.jsx";
import Card from "../components/Card.jsx";
import MarkdownView from "../components/MarkdownView.jsx";
import ReportView from "../components/ReportView.jsx";
import { ExternalIcon, FolderIcon, RefreshIcon } from "../components/icons.jsx";

export default function HistoryPage() {
  const { notify } = useApp();
  const [resultsDir, setResultsDir] = useState("");
  const [entries, setEntries] = useState(null);
  const [selected, setSelected] = useState(null); // entry
  const [tab, setTab] = useState("report");
  const [reportHtml, setReportHtml] = useState("");
  const [memoryMarkdown, setMemoryMarkdown] = useState(null);

  const refresh = useCallback(() => {
    invoke("history.scan")
      .then((data) => {
        setResultsDir(data.results_dir || "");
        setEntries(data.entries || []);
      })
      .catch((error) => notify(`历史记录读取失败：${error.message}`, "bad"));
  }, [notify]);

  useEffect(refresh, [refresh]);

  useEffect(() => {
    if (!selected) {
      setReportHtml("");
      return;
    }
    setReportHtml("");
    invoke("history.read", { path: selected.path })
      .then((data) => setReportHtml(data.html || ""))
      .catch((error) => notify(`报告读取失败：${error.message}`, "bad"));
  }, [selected, notify]);

  const loadMemory = () => {
    if (memoryMarkdown !== null) return;
    invoke("history.memory_log")
      .then((data) => setMemoryMarkdown(data.markdown || ""))
      .catch((error) => notify(`记忆日志读取失败：${error.message}`, "bad"));
  };

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <div className="page-title">历史记录</div>
          <div className="page-sub">{resultsDir || "…"}</div>
        </div>
        <button className="btn" onClick={refresh}>
          <RefreshIcon size={14} /> 刷新
        </button>
      </div>

      <div className="split" style={{ gridTemplateColumns: "320px minmax(0, 1fr)" }}>
        <Card title={`记录 ${entries ? `（${entries.length}）` : ""}`} pad={false}>
          <div style={{ maxHeight: 640, overflowY: "auto" }}>
            {entries === null && <div className="empty">读取中…</div>}
            {entries?.length === 0 && <div className="empty">暂无历史记录</div>}
            {entries?.map((entry) => {
              const active = selected?.path === entry.path && selected?.kind === entry.kind;
              return (
                <button
                  key={`${entry.kind}:${entry.path}`}
                  onClick={() => setSelected(entry)}
                  style={{
                    display: "block", width: "100%", textAlign: "left",
                    padding: "12px 18px", border: 0, cursor: "pointer",
                    borderBottom: "1px solid var(--rule)",
                    background: active ? "var(--accent-soft)" : "transparent",
                  }}
                >
                  <div className="row" style={{ justifyContent: "space-between" }}>
                    <span style={{ fontWeight: 650, fontSize: 13.5, color: "var(--ink)" }}>
                      {entry.title}
                    </span>
                    {entry.rating && (
                      <Badge tone={ratingTone(entry.rating) === "review" ? "neutral" : ratingTone(entry.rating)}>
                        {entry.rating}
                      </Badge>
                    )}
                  </div>
                  <div className="small muted" style={{ marginTop: 3 }}>{entry.subtitle}</div>
                </button>
              );
            })}
          </div>
        </Card>

        <Card pad={false}>
          <div style={{ padding: "10px 16px 0" }}>
            <div className="tabs">
              <button className={`tab${tab === "report" ? " active" : ""}`} onClick={() => setTab("report")}>报告预览</button>
              <button
                className={`tab${tab === "memory" ? " active" : ""}`}
                onClick={() => { setTab("memory"); loadMemory(); }}
              >
                记忆日志
              </button>
            </div>
          </div>
          <div style={{ height: 560, padding: 16 }}>
            {tab === "report" ? (
              selected ? (
                <ReportView html={reportHtml} />
              ) : (
                <div className="empty">从左侧选择一条记录。</div>
              )
            ) : memoryMarkdown === null ? (
              <div className="empty">读取中…</div>
            ) : (
              <div className="log-view" style={{ font: "inherit" }}>
                <MarkdownView markdown={memoryMarkdown} />
              </div>
            )}
          </div>
          {selected && (
            <div className="row" style={{ padding: "0 16px 14px" }}>
              <span className="small faint grow mono" style={{ overflowWrap: "anywhere" }}>
                {selected.path}
              </span>
              <button className="btn btn-sm" onClick={() => window.api.showItemInFolder(selected.path)}>
                <FolderIcon size={13} /> 打开所在文件夹
              </button>
              {selected.path.toLowerCase().endsWith(".html") && (
                <button className="btn btn-sm" onClick={() => window.api.openPath(selected.path)}>
                  <ExternalIcon size={13} /> 在浏览器打开
                </button>
              )}
            </div>
          )}
        </Card>
      </div>
    </div>
  );
}
