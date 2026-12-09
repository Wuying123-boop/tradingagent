import React, { useEffect, useRef, useState } from "react";
import { useApp } from "../App.jsx";
import { invoke, onEvent } from "../api.js";
import Card from "../components/Card.jsx";
import Badge from "../components/Badge.jsx";
import Field from "../components/Field.jsx";
import Modal from "../components/Modal.jsx";
import { EyeIcon, EyeOffIcon, FolderIcon, KeyIcon, LoginIcon } from "../components/icons.jsx";

const TABS = [
  { key: "paths", label: "路径" },
  { key: "run", label: "运行参数" },
  { key: "keys", label: "API 密钥" },
  { key: "about", label: "关于" },
];

const NUMBER_FIELDS = [
  { key: "temperature", label: "Temperature", note: "采样温度，如 0.2", step: "0.1" },
  { key: "max_tokens", label: "最大 Tokens", note: "单次回复上限，留空用默认", step: "1" },
  { key: "llm_max_retries", label: "LLM 重试次数", step: "1" },
  { key: "max_tool_rounds", label: "工具调用轮数上限", note: "不超过 (研究深度×100−3)/2", step: "1" },
  { key: "holding_period_days", label: "持仓周期（天）", step: "1" },
];

const PATH_FIELDS = [
  { key: "results_dir", label: "报告目录", note: "留空使用默认 results/" },
  { key: "data_cache_dir", label: "数据缓存目录", note: "留空使用默认 data_cache/" },
  { key: "memory_log_path", label: "记忆日志文件", note: "留空使用默认记忆日志路径" },
];

// 密钥设置弹窗：密码输入 + 明文切换。
function KeyDialog({ provider, onClose }) {
  const { notify, refreshKeys } = useApp();
  const [value, setValue] = useState("");
  const [show, setShow] = useState(false);
  const [saving, setSaving] = useState(false);

  const save = async () => {
    if (!value.trim()) return;
    setSaving(true);
    try {
      await invoke("keys.save", { provider, value: value.trim() });
      refreshKeys();
      notify("密钥已保存", "good");
      onClose();
    } catch (error) {
      notify(`保存失败：${error.message}`, "bad");
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      title={`设置密钥 · ${provider}`}
      onClose={onClose}
      footer={
        <>
          <button className="btn" onClick={onClose}>取消</button>
          <button className="btn btn-primary" disabled={!value.trim() || saving} onClick={save}>
            {saving ? "保存中…" : "保存"}
          </button>
        </>
      }
    >
      <Field label="API 密钥" note="写入项目根目录的 .env，权限 0600；不会离开本机。">
        <div className="row">
          <div className="input-wrap grow">
            <KeyIcon size={15} />
            <input
              className="input"
              type={show ? "text" : "password"}
              placeholder="粘贴密钥"
              value={value}
              autoFocus
              onChange={(event) => setValue(event.target.value)}
              onKeyDown={(event) => event.key === "Enter" && save()}
            />
          </div>
          <button className="btn btn-sm btn-icon" onClick={() => setShow(!show)} aria-label="显示/隐藏">
            {show ? <EyeOffIcon size={15} /> : <EyeIcon size={15} />}
          </button>
        </div>
      </Field>
    </Modal>
  );
}

// ChatGPT 登录弹窗：展示登录链接，粘贴回调地址，事件流驱动状态。
function ChatGptLoginDialog({ onClose }) {
  const { notify, setChatgptUser, refreshKeys } = useApp();
  const [prompts, setPrompts] = useState([]);
  const [answer, setAnswer] = useState("");
  const [state, setState] = useState("waiting"); // waiting | done | failed
  const [message, setMessage] = useState("");
  const answerRef = useRef(null);

  useEffect(
    () =>
      onEvent((event) => {
        if (event.event !== "auth") return;
        if (event.kind === "prompt") {
          const text = event.payload?.text || "";
          setPrompts((list) => [...list, text]);
          const url = text.match(/https:\/\/[^\s]+/)?.[0];
          if (url) window.api.openExternal(url);
        } else if (event.kind === "done") {
          setState("done");
          setMessage(event.payload?.email || "");
          setChatgptUser(event.payload?.email || "");
          refreshKeys();
        } else if (event.kind === "failed") {
          setState("failed");
          setMessage(event.payload?.message || "登录失败");
        }
      }),
    [setChatgptUser]
  );

  useEffect(() => {
    invoke("auth.chatgpt_start").catch((error) => {
      setState("failed");
      setMessage(error.message);
    });
  }, []);

  const respond = () => {
    const text = answer.trim();
    if (!text) return;
    invoke("auth.chatgpt_respond", { text }).catch(() => {});
    setAnswer("");
    answerRef.current?.focus();
  };

  return (
    <Modal
      title="登录 ChatGPT 账号"
      onClose={onClose}
      closable={state !== "waiting" || true}
      footer={
        state !== "waiting" ? (
          <button className="btn btn-primary" onClick={onClose}>完成</button>
        ) : (
          <>
            <button className="btn" onClick={onClose}>取消</button>
            <button className="btn btn-primary" disabled={!answer.trim()} onClick={respond}>
              提交回调地址
            </button>
          </>
        )
      }
    >
      <div className="log-view" style={{ height: 180, marginBottom: 12 }}>
        {prompts.map((text, index) => (
          <div className="log-line" key={index}>
            <span className="log-content" style={{ overflowWrap: "anywhere" }}>{text}</span>
          </div>
        ))}
        {state === "done" && (
          <div className="log-line"><span className="log-content" style={{ color: "var(--accent-ink)" }}>登录成功：{message}</span></div>
        )}
        {state === "failed" && (
          <div className="log-line error"><span className="log-content">{message}</span></div>
        )}
      </div>
      {state === "waiting" && (
        <Field label="回调地址" note="浏览器完成授权后，把地址栏里的完整 URL 粘贴到这里。">
          <input
            ref={answerRef}
            className="input"
            placeholder="http://localhost:1455/auth/callback?…"
            value={answer}
            onChange={(event) => setAnswer(event.target.value)}
            onKeyDown={(event) => event.key === "Enter" && respond()}
          />
        </Field>
      )}
    </Modal>
  );
}

export default function SettingsPage() {
  const { boot, prefs, setPrefs, persistPrefs, notify, keys, refreshKeys, chatgptUser, settingsTab } = useApp();
  const [tab, setTab] = useState(settingsTab || "paths");
  const [keyDialogFor, setKeyDialogFor] = useState(null);
  const [showLogin, setShowLogin] = useState(false);

  useEffect(() => {
    if (settingsTab) setTab(settingsTab);
  }, [settingsTab]);

  const config = prefs.config || {};

  const updateConfig = (patch) => {
    setPrefs((current) => ({ ...current, config: { ...current.config, ...patch } }));
    persistPrefs();
  };

  const clearableRow = (entry) => {
    const optional = Boolean(boot.key_requirements?.[entry.provider]?.optional);
    return (
    <tr key={entry.provider}>
      <td style={{ fontWeight: 600 }}>{entry.provider}</td>
      <td className="mono muted">{entry.var}</td>
      <td>
        {entry.present ? (
          <Badge tone="good" dot>{entry.masked || "已设置"}</Badge>
        ) : optional ? (
          <Badge tone="neutral">可选</Badge>
        ) : (
          <Badge tone="warn">未设置</Badge>
        )}
      </td>
      <td className="small faint">{entry.source || ""}</td>
      <td style={{ textAlign: "right" }}>
        <div className="row" style={{ justifyContent: "flex-end" }}>
          <button className="btn btn-sm" onClick={() => setKeyDialogFor(entry.provider)}>设置</button>
          {entry.present && (
            <button
              className="btn btn-sm btn-danger"
              onClick={async () => {
                await invoke("keys.clear", { provider: entry.provider }).catch(() => {});
                refreshKeys();
                notify(`已清除 ${entry.var}`);
              }}
            >
              清除
            </button>
          )}
        </div>
      </td>
    </tr>
    );
  };

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <div className="page-title">设置</div>
          <div className="page-sub">路径、运行参数与服务商密钥；改动会自动保存。</div>
        </div>
      </div>

      <div className="tabs" style={{ marginBottom: 18 }}>
        {TABS.map((item) => (
          <button
            key={item.key}
            className={`tab${tab === item.key ? " active" : ""}`}
            onClick={() => setTab(item.key)}
          >
            {item.label}
          </button>
        ))}
      </div>

      {tab === "paths" && (
        <Card title="路径">
          <div className="form-grid" style={{ gridTemplateColumns: "1fr" }}>
            {PATH_FIELDS.map(({ key, label, note }) => (
              <Field key={key} label={label} note={note}>
                <div className="row">
                  <div className="input-wrap grow">
                    <FolderIcon size={15} />
                    <input
                      className="input"
                      value={config[key] || ""}
                      onChange={(event) => updateConfig({ [key]: event.target.value })}
                    />
                  </div>
                  <button
                    className="btn btn-sm"
                    onClick={async () => {
                      const path = await window.api.chooseDirectory({ title: `选择${label}` });
                      if (path) updateConfig({ [key]: path });
                    }}
                  >
                    浏览
                  </button>
                  {config[key] && (
                    <button className="btn btn-sm" onClick={() => updateConfig({ [key]: "" })}>清除</button>
                  )}
                </div>
              </Field>
            ))}
          </div>
        </Card>
      )}

      {tab === "run" && (
        <>
          <Card title="运行参数">
            <div className="form-grid">
              {NUMBER_FIELDS.map(({ key, label, note, step }) => (
                <Field key={key} label={label} note={note}>
                  <input
                    className="input"
                    type="number"
                    step={step}
                    value={config[key] ?? ""}
                    onChange={(event) => {
                      const raw = event.target.value;
                      updateConfig({ [key]: raw === "" ? null : Number(raw) });
                    }}
                  />
                </Field>
              ))}
              <Field label="基准指数代码" note="用于报告对比，如 SPX / 000300.SS">
                <input
                  className="input"
                  value={config.benchmark_ticker || ""}
                  onChange={(event) => updateConfig({ benchmark_ticker: event.target.value })}
                />
              </Field>
              <Field label="检查点">
                <label className="check" style={{ height: 38 }}>
                  <input
                    type="checkbox"
                    checked={Boolean(config.checkpoint_enabled)}
                    onChange={(event) => updateConfig({ checkpoint_enabled: event.target.checked })}
                  />
                  默认开启检查点续跑
                </label>
              </Field>
            </div>
          </Card>
          <Card title="数据供应商" hint="留 default 表示使用内置默认源">
            <div className="form-grid">
              <Field
                label="数据源预设"
                note="中国大陆预设：行情/指标用东方财富，A股/港股新闻用新浪，全球快讯用东方财富；美股新闻回退 Yahoo / Alpha Vantage。下面分类可单独覆盖预设。"
                span2
              >
                <select
                  className="select"
                  value={config.data_preset || ""}
                  onChange={(event) => updateConfig({ data_preset: event.target.value })}
                >
                  {boot.data_presets.map((option) => (
                    <option key={option.value} value={option.value}>{option.label}</option>
                  ))}
                </select>
              </Field>
              {Object.entries(boot.vendor_categories).map(([key, label]) => (
                <Field key={key} label={label}>
                  <select
                    className="select"
                    value={(config.data_vendors || {})[key] || "default"}
                    onChange={(event) =>
                      updateConfig({ data_vendors: { ...(config.data_vendors || {}), [key]: event.target.value } })
                    }
                  >
                    {boot.vendor_choices.map((choice) => (
                      <option key={choice} value={choice}>{choice}</option>
                    ))}
                  </select>
                </Field>
              ))}
            </div>
          </Card>
        </>
      )}

      {tab === "keys" && (
        <Card
          title="API 密钥"
          hint={`保存在 ${boot.env_path}（权限 0600）`}
          actions={
            <button className="btn" onClick={() => setShowLogin(true)}>
              <LoginIcon size={14} /> 登录 ChatGPT
            </button>
          }
        >
          <div className="row" style={{ marginBottom: 12 }}>
            <span className="small muted">ChatGPT 账号：</span>
            {chatgptUser ? (
              <Badge tone="good" dot>已登录 {chatgptUser}</Badge>
            ) : (
              <Badge tone="warn">未登录</Badge>
            )}
          </div>
          <table className="kv-table">
            <thead>
              <tr>
                <th>服务商</th><th>变量</th><th>状态</th><th>来源</th><th style={{ textAlign: "right" }}>操作</th>
              </tr>
            </thead>
            <tbody>{keys.map(clearableRow)}</tbody>
          </table>
        </Card>
      )}

      {tab === "about" && (
        <Card title="关于">
          <table className="kv-table">
            <tbody>
              <tr><td className="muted" style={{ width: 110 }}>版本</td><td>v{boot.version}</td></tr>
              <tr><td className="muted">项目路径</td><td className="mono">{boot.project_root}</td></tr>
              <tr><td className="muted">偏好文件</td><td className="mono">{boot.prefs_path}</td></tr>
              <tr><td className="muted">密钥文件</td><td className="mono">{boot.env_path}</td></tr>
              <tr>
                <td className="muted">日志文件</td>
                <td className="mono">
                  <div className="row">
                    <span className="grow" style={{ overflowWrap: "anywhere" }}>{boot.log_path}</span>
                    <button className="btn btn-sm" onClick={() => window.api.showItemInFolder(boot.log_path)}>
                      打开日志
                    </button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </Card>
      )}

      {keyDialogFor && <KeyDialog provider={keyDialogFor} onClose={() => setKeyDialogFor(null)} />}
      {showLogin && <ChatGptLoginDialog onClose={() => setShowLogin(false)} />}
    </div>
  );
}
