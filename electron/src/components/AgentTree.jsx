import React from "react";
import { ChevronIcon } from "./icons.jsx";

const STATUS_LABELS = {
  pending: "等待",
  in_progress: "进行中",
  completed: "完成",
  error: "失败",
};

function agentClass(status) {
  if (status === "completed") return "is-done";
  if (status === "in_progress") return "is-live";
  if (status === "error") return "is-error";
  return "";
}

// 团队 → 智能体两级树：plan 事件给出结构，agent 事件更新状态。
export default function AgentTree({ teams, statuses }) {
  if (!teams?.length) {
    return <div className="empty">开始分析后，这里会显示各团队的智能体进度。</div>;
  }
  return (
    <div className="tree">
      {teams.map(([team, agents]) => (
        <div className="tree-team" key={team}>
          <div className="tree-team-head">
            <ChevronIcon size={12} strokeWidth={2} />
            {team}
          </div>
          {agents.map((agent) => {
            const status = statuses[agent] || "pending";
            return (
              <div className={`tree-agent ${agentClass(status)}`} key={agent}>
                <span className="name">
                  <span
                    className={`dot${status === "in_progress" ? " pulse" : ""}`}
                    style={{
                      color:
                        status === "in_progress"
                          ? "var(--accent)"
                          : status === "completed"
                            ? "var(--muted)"
                            : status === "error"
                              ? "var(--danger)"
                              : "var(--rule-strong)",
                    }}
                  />
                  {agent}
                </span>
                <span className="status">{STATUS_LABELS[status] || status}</span>
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
}
