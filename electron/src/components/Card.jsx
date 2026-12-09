import React from "react";

export default function Card({ title, hint, actions, children, pad = true, style }) {
  return (
    <section className="card" style={style}>
      {(title || actions) && (
        <div className="card-head">
          <div>
            <div className="card-title">{title}</div>
            {hint && <div className="card-hint" style={{ marginTop: 3 }}>{hint}</div>}
          </div>
          {actions && <div className="row">{actions}</div>}
        </div>
      )}
      {pad ? children : <div style={{ margin: "-20px -22px" }}>{children}</div>}
    </section>
  );
}
