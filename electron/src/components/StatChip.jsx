import React from "react";

export default function StatChip({ label, value, sub }) {
  return (
    <div className="stat">
      <div className="stat-k">{label}</div>
      <div className="stat-v">
        {value}
        {sub != null && <small> {sub}</small>}
      </div>
    </div>
  );
}
