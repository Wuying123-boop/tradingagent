import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useApp } from "../App.jsx";
import {
  baseProvider,
  formatElapsed,
  formatTokens,
  invoke,
  onEvent,
  ratingTone,
  today,
} from "../api.js";
import Card from "../components/Card.jsx";
import Badge from "../components/Badge.jsx";
import StatChip from "../components/StatChip.jsx";
import Field from "../components/Field.jsx";
import Modal from "../components/Modal.jsx";
import AgentTree from "../components/AgentTree.jsx";
import MessageLog from "../components/MessageLog.jsx";
import MarkdownView from "../components/MarkdownView.jsx";
import ReportView from "../components/ReportView.jsx";
import {
  CalendarIcon,
  FolderIcon,
  KeyIcon,
  TickerIcon,
  ExternalIcon,
} from "../components/icons.jsx";

const CUSTOM_MODEL = "custom";

// 模型下拉：目录选项 + “自定义模型 ID”；选中自定义时展开输入框。
function ModelSelect({ value, options, onChange, disabled }) {
  const [custom, setCustom] = useState(false);
  const known = options.some((option) => option.value === value && option.value !== CUSTOM_MODEL);
  const isCustom = custom || (value !== "" && !known);

  // 换服务商（options 整体更换）后回到目录模式。
  const optionsRef = useRef(options);
  if (optionsRef.current !== options) {
    optionsRef.current = options;
    if (custom && known) setCustom(false);
  }

  return (
    <div className="row" style={{ alignItems: "flex-start" }}>
      <div className="grow">
        <select
          className="select"
          disabled={disabled}
          value={isCustom ? CUSTOM_MODEL : value}
          onChange={(event) => {
            const next = event.target.value;
            if (next === CUSTOM_MODEL) {
              setCustom(true);
              onChange("");
            } else {
              setCustom(false);
              onChange(next);
            }
          }}
        >
          {options.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </div>
      {isCustom && (
        <div className="grow">
          <input
            className="input"
            placeholder="输入模型 ID"
            value={value}
            disabled={disabled}
            onChange={(event) => onChange(event.target.value)}
          />
        </div>
      )}
    </div>
  );
}

function keyBadgeFor(provider, requirements, keys, chatgptUser) {
  const base = baseProvider(provider);
  if (base === "chatgpt") {
    return chatgptUser
      ? { tone: "good", text: `已登录 ${chatgptUser}` }
      : { tone: "warn", text: "需要登录 ChatGPT" };
  }
  const req = requirements[provider] || requirements[base];
  if (!req || !req.var) {
    return { tone: "neutral", text: "无需密钥" };
  }
  const status = keys.find((item) => item.var === req.var);
  if (status?.present) {
    return { tone: "good", text: `已设置 ${status.masked || req.var}` };
  }
  return { tone: "bad", text: `未设置 ${req.var}` };
}

export default function RunPage() {
  const {
    boot, prefs, setPrefs, persistPrefs, notify, openSettings, keys, chatgptUser,
  } = useApp();

  const form = prefs.form;
  const [tradeDate, setTradeDate] = useState(today());
  const [assetBadge, setAssetBadge] = useState(null); // {tone, text}
  const [problems, setProblems] = useState([]);

  // 模型目录（按服务商切换重新拉取）
  const [quickOptions, setQuickOptions] = useState([]);
  const [deepOptions, setDeepOptions] = useState([]);
  const [defaultUrl, setDefaultUrl] = useState("");
  const [liveLoading, setLiveLoading] = useState(false);

  // 运行状态
  const [running, setRunning] = useState(false);
  const [runTitle, setRunTitle] = useState(null); // {ticker, date, providerLabel}
  const [teams, setTeams] = useState([]);
  const [sectionTitles, setSectionTitles] = useState({});
  const [agentStatus, setAgentStatus] = useState({});
  const [logLines, setLogLines] = useState([]);
  const [sections, setSections] = useState({});
  const [stats, setStats] = useState(null);
  const [phase, setPhase] = useState("");
  const [report, setReport] = useState(null); // {html, rating, review}
  const [outcome, setOutcome] = useState(null);
  const [errorInfo, setErrorInfo] = useState(null);
  const [dashTab, setDashTab] = useState("messages");
  const [clock, setClock] = useState(Date.now());
  const startedRef = useRef(0);

  const provider = form.llm_provider || "openai";
  const base = baseProvider(provider);
  const regions = boot.regions[base] || null;
  const isCrypto = assetBadge?.tone === "crypto";

  // -- 表单持久化 -------------------------------------------------------------

  const updateForm = useCallback(
    (patch) => {
      setPrefs((current) => {
        const next = { ...current, form: { ...current.form, ...patch } };
        return next;
      });
      persistPrefs();
    },
    [setPrefs, persistPrefs]
  );

  // -- 服务商联动：模型目录、区域、默认接口地址 --------------------------------

  const providerLabel = useMemo(() => {
    const entry = boot.providers.find((item) => item.value === base);
    if (!entry) return provider;
    return provider.endsWith("-cn") ? `${entry.label} · 中国` : entry.label;
  }, [boot, base, provider]);

  const firstProviderLoad = useRef(true);
  useEffect(() => {
    let cancelled = false;
    Promise.all([
      invoke("meta.models", { provider, mode: "quick" }),
      invoke("meta.models", { provider, mode: "deep" }),
      invoke("meta.default_url", { provider }),
    ]).then(([quick, deep, url]) => {
      if (cancelled) return;
      setQuickOptions(quick);
      setDeepOptions(deep);
      setDefaultUrl(url || "");
      if (firstProviderLoad.current) {
        firstProviderLoad.current = false;
        return;
      }
      // 用户切换服务商：模型换成新目录的第一个真实模型，避免残留上一家的 ID。
      const patch = {};
      const firstQuick = quick.find((option) => option.value !== CUSTOM_MODEL);
      const firstDeep = deep.find((option) => option.value !== CUSTOM_MODEL);
      patch.quick_think_llm = firstQuick?.value || "";
      patch.deep_think_llm = firstDeep?.value || "";
      patch.backend_url = "";
      updateForm(patch);
    }).catch(() => {});
    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [provider]);

  // -- 标的失焦规范化 + 资产徽章 ------------------------------------------------

  const canonicalizeTicker = useCallback(async () => {
    const raw = (form.ticker || "").trim();
    if (!raw) {
      setAssetBadge(null);
      return;
    }
    try {
      const result = await invoke("run.canonicalize", { ticker: raw });
      setAssetBadge(
        result.asset_type === "crypto"
          ? { tone: "crypto", text: "加密货币" }
          : { tone: "stock", text: "股票" }
      );
      const patch = { ticker: result.ticker };
      if (result.asset_type === "crypto") {
        patch.analysts = (form.analysts || []).filter((key) => key !== "fundamentals");
      }
      updateForm(patch);
    } catch {
      setAssetBadge({ tone: "invalid", text: "格式无效" });
    }
  }, [form.ticker, form.analysts, updateForm]);

  useEffect(() => {
    // 启动时若已有标的，补一次规范化（不阻塞渲染）。
    if (form.ticker) canonicalizeTicker();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  // -- 设置组装 -----------------------------------------------------------------

  const buildSettings = useCallback(
    () => ({
      ticker: form.ticker || "",
      trade_date: tradeDate,
      analysts: form.analysts || [],
      llm_provider: provider,
      quick_think_llm: form.quick_think_llm || "",
      deep_think_llm: form.deep_think_llm || "",
      backend_url: form.backend_url || "",
      output_language: form.output_language || "Chinese",
      research_depth: form.research_depth ?? 1,
      google_thinking_level: form.google_thinking_level || "",
      openai_reasoning_effort: form.openai_reasoning_effort || "",
      anthropic_effort: form.anthropic_effort || "",
      checkpoint: Boolean(form.checkpoint),
      save_report: form.save_report !== false,
      html_report: form.html_report !== false,
      portfolio_path: form.portfolio_path || "",
      advanced: prefs.config || {},
    }),
    [form, tradeDate, provider, prefs.config]
  );

  // -- 校验 ---------------------------------------------------------------------

  const validate = useCallback(async () => {
    try {
      const list = await invoke("run.validate", { settings: buildSettings() });
      setProblems(list);
      return list;
    } catch (error) {
      setProblems([error.message]);
      return [error.message];
    }
  }, [buildSettings]);

  // -- 运行事件 -------------------------------------------------------------------

  const appendLog = useCallback((line) => {
    setLogLines((lines) => [...lines.slice(-999), line]);
  }, []);

  useEffect(
    () =>
      onEvent((message) => {
        if (message.event !== "run") return;
        const { kind, payload } = message;
        if (kind === "plan") {
          setTeams(payload.teams || []);
          setSectionTitles(payload.sections || {});
          const initial = {};
          for (const [, agents] of payload.teams || []) {
            for (const agent of agents) initial[agent] = "pending";
          }
          setAgentStatus(initial);
        } else if (kind === "message") {
          appendLog({ time: payload.time, kind: "message", label: payload.type, content: payload.content });
        } else if (kind === "tool") {
          const args = Object.entries(payload.args || {})
            .map(([key, value]) => `${key}=${value}`)
            .join(", ");
          appendLog({ time: payload.time, kind: "tool", label: payload.name, content: args });
        } else if (kind === "agent") {
          setAgentStatus((current) => ({ ...current, [payload.agent]: payload.status }));
        } else if (kind === "section") {
          setSections((current) => ({ ...current, [payload.section]: payload.content }));
        } else if (kind === "stats") {
          setStats(payload);
        } else if (kind === "phase") {
          setPhase(String(payload || ""));
        } else if (kind === "warning") {
          appendLog({ time: "", kind: "warning", label: "警告", content: String(payload) });
        } else if (kind === "error") {
          setErrorInfo(payload);
          appendLog({ time: "", kind: "error", label: "错误", content: payload.message });
        } else if (kind === "report") {
          setReport(payload);
          setDashTab("final");
        } else if (kind === "finished") {
          setOutcome(payload);
          setRunning(false);
          window.api.setRunState(false);
          if (payload.ok) {
            notify("分析完成", "good");
          } else if (payload.cancelled) {
            notify("已停止");
          } else if (payload.error) {
            notify(`运行失败：${payload.error}`, "bad");
          }
        }
      }),
    [appendLog, notify]
  );

  // 运行时每秒走表。
  useEffect(() => {
    if (!running) return undefined;
    const timer = setInterval(() => setClock(Date.now()), 1000);
    return () => clearInterval(timer);
  }, [running]);

  const elapsed = running
    ? (clock - startedRef.current) / 1000
    : outcome?.elapsed ?? stats?.elapsed ?? 0;

  // -- 启动 / 停止 -----------------------------------------------------------------

  const start = async () => {
    const list = await validate();
    if (list.length) return;
    setTeams([]);
    setSectionTitles({});
    setAgentStatus({});
    setLogLines([]);
    setSections({});
    setStats(null);
    setReport(null);
    setOutcome(null);
    setErrorInfo(null);
    setPhase("正在启动…");
    setDashTab("messages");
    setRunTitle({ ticker: form.ticker, date: tradeDate, providerLabel });
    try {
      await invoke("run.start", { settings: buildSettings() });
      startedRef.current = Date.now();
      setRunning(true);
      window.api.setRunState(true);
    } catch (error) {
      setPhase("");
      notify(error.message, "bad");
    }
  };

  const stop = () => {
    invoke("run.cancel").catch(() => {});
    setPhase("正在停止…");
  };

  // -- 密钥徽章与摘要 ----------------------------------------------------------------

  const keyBadge = keyBadgeFor(provider, boot.key_requirements || {}, keys, chatgptUser);

  const summary = useMemo(() => {
    const depth = boot.depths.find((item) => item.value === Number(form.research_depth));
    const labels = boot.analyst_labels;
    const analystText = (form.analysts || [])
      .map((key) => labels[key] || key)
      .join("、");
    return [
      ["服务商", providerLabel],
      ["快速模型", form.quick_think_llm || "—"],
      ["深度模型", form.deep_think_llm || "—"],
      ["接口地址", (form.backend_url || "").trim() || defaultUrl || "服务商默认"],
      ["分析师", analystText || "—"],
      ["研究深度", depth?.label || String(form.research_depth)],
      ["输出语言", form.output_language || "—"],
      ["检查点续跑", form.checkpoint || prefs.config?.checkpoint_enabled ? "开启" : "关闭"],
      ["保存报告", form.save_report === false ? "否" : "是"],
    ];
  }, [boot, form, defaultUrl, providerLabel, prefs.config]);

  const thinkingChoices = boot.thinking_choices[base] || null;
  const thinkingKey = boot.thinking_keys[base] || null;
  const liveProvider = boot.live_providers.includes(base);

  const rating = report?.rating || outcome?.rating || "";
  const tone = ratingTone(rating);
  const agentsDone = stats?.agents_done ?? 0;
  const agentsTotal = stats?.agents_total ?? 0;

  // -- 渲染 ---------------------------------------------------------------------------

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <div className="page-title">运行分析</div>
          <div className="page-sub">配置一次多智能体分析：分析师团队 → 研究辩论 → 交易决策。</div>
        </div>
        <div className="row">
          {running ? (
            <button className="btn btn-danger" onClick={stop}>停止</button>
          ) : (
            <button className="btn btn-primary" onClick={start}>
              <RunIconInline /> 开始分析
            </button>
          )}
        </div>
      </div>

      <div className="split">
        <div>
          <Card title="表单" hint="标的与日期" actions={
            assetBadge && (
              <Badge tone={assetBadge.tone === "invalid" ? "warn" : assetBadge.tone === "crypto" ? "good" : "neutral"}>
                {assetBadge.text}
              </Badge>
            )
          }>
            <div className="form-grid">
              <Field label="标的代码">
                <div className="input-wrap">
                  <TickerIcon size={15} />
                  <input
                    className="input"
                    placeholder="如 AAPL、600519.SS、BTCUSD"
                    value={form.ticker || ""}
                    disabled={running}
                    onChange={(event) => updateForm({ ticker: event.target.value })}
                    onBlur={canonicalizeTicker}
                  />
                </div>
              </Field>
              <Field label="分析日期">
                <div className="input-wrap">
                  <CalendarIcon size={15} />
                  <input
                    className="input"
                    type="date"
                    max={today()}
                    value={tradeDate}
                    disabled={running}
                    onChange={(event) => setTradeDate(event.target.value)}
                  />
                </div>
              </Field>
            </div>
          </Card>

          <Card title="分析设置">
            <div className="field" style={{ marginBottom: 14 }}>
              <span className="field-label">分析师团队</span>
              <div className="row" style={{ flexWrap: "wrap", gap: "8px 16px" }}>
                {boot.analyst_keys.map((key) => {
                  const disabled = running || (isCrypto && key === "fundamentals");
                  return (
                    <label className={`check${disabled ? " disabled" : ""}`} key={key}>
                      <input
                        type="checkbox"
                        disabled={disabled}
                        checked={(form.analysts || []).includes(key)}
                        onChange={(event) => {
                          const set = new Set(form.analysts || []);
                          if (event.target.checked) set.add(key);
                          else set.delete(key);
                          updateForm({
                            analysts: boot.analyst_keys.filter((item) => set.has(item)),
                          });
                        }}
                      />
                      {boot.analyst_labels[key] || key}
                    </label>
                  );
                })}
              </div>
            </div>
            <div className="form-grid">
              <Field label="报告语言">
                <input
                  className="input"
                  list="languages"
                  value={form.output_language || ""}
                  disabled={running}
                  onChange={(event) => updateForm({ output_language: event.target.value })}
                />
                <datalist id="languages">
                  {boot.languages.map((language) => (
                    <option key={language} value={language} />
                  ))}
                </datalist>
              </Field>
              <Field label="研究深度">
                <select
                  className="select"
                  value={form.research_depth ?? 1}
                  disabled={running}
                  onChange={(event) => updateForm({ research_depth: Number(event.target.value) })}
                >
                  {boot.depths.map((depth) => (
                    <option key={depth.value} value={depth.value}>{depth.label}</option>
                  ))}
                </select>
              </Field>
            </div>
            <div className="row" style={{ flexWrap: "wrap", gap: "8px 18px", marginTop: 14 }}>
              <label className="check">
                <input
                  type="checkbox"
                  checked={Boolean(form.checkpoint)}
                  disabled={running}
                  onChange={(event) => updateForm({ checkpoint: event.target.checked })}
                />
                检查点续跑
              </label>
              <label className="check">
                <input
                  type="checkbox"
                  checked={form.save_report !== false}
                  disabled={running}
                  onChange={(event) => updateForm({ save_report: event.target.checked })}
                />
                保存报告
              </label>
              <label className="check">
                <input
                  type="checkbox"
                  checked={form.html_report !== false}
                  disabled={running}
                  onChange={(event) => updateForm({ html_report: event.target.checked })}
                />
                HTML 报告
              </label>
            </div>
          </Card>

          <Card title="持仓" hint="可选：JSON 文件，分析时纳入当前持仓">
            <div className="row">
              <div className="input-wrap grow">
                <FolderIcon size={15} />
                <input
                  className="input"
                  placeholder="留空表示不持仓"
                  value={form.portfolio_path || ""}
                  disabled={running}
                  onChange={(event) => updateForm({ portfolio_path: event.target.value })}
                />
              </div>
              <button
                className="btn btn-sm"
                disabled={running}
                onClick={async () => {
                  const path = await window.api.chooseFile({
                    title: "选择持仓 JSON",
                    filters: [{ name: "JSON", extensions: ["json"] }],
                  });
                  if (path) updateForm({ portfolio_path: path });
                }}
              >
                浏览
              </button>
              {form.portfolio_path && (
                <button className="btn btn-sm" disabled={running} onClick={() => updateForm({ portfolio_path: "" })}>
                  清除
                </button>
              )}
            </div>
          </Card>

          <Card
            title="模型服务"
            hint={<Badge tone={keyBadge.tone} dot>{keyBadge.text}</Badge>}
            actions={
              <button className="btn btn-sm" onClick={() => openSettings("keys")}>
                <KeyIcon size={13} /> 设置密钥
              </button>
            }
          >
            <div className="form-grid">
              <Field label="服务商">
                <select
                  className="select"
                  value={base}
                  disabled={running}
                  onChange={(event) => {
                    const nextBase = event.target.value;
                    const regionList = boot.regions[nextBase];
                    updateForm({
                      llm_provider: regionList ? regionList[0][1] : nextBase,
                      region: regionList ? regionList[0][1] : "",
                    });
                  }}
                >
                  {boot.providers.map((item) => (
                    <option key={item.value} value={item.value}>{item.label}</option>
                  ))}
                </select>
              </Field>
              {regions && (
                <Field label="区域">
                  <select
                    className="select"
                    value={provider}
                    disabled={running}
                    onChange={(event) =>
                      updateForm({ llm_provider: event.target.value, region: event.target.value })
                    }
                  >
                    {regions.map(([label, value]) => (
                      <option key={value} value={value}>{label}</option>
                    ))}
                  </select>
                </Field>
              )}
              <Field label="接口地址" span2 note={defaultUrl ? `留空使用默认：${defaultUrl}` : undefined}>
                <div className="row">
                  <div className="grow">
                    <input
                      className="input"
                      placeholder={defaultUrl || "https://…"}
                      value={form.backend_url || ""}
                      disabled={running}
                      onChange={(event) => updateForm({ backend_url: event.target.value })}
                    />
                  </div>
                  <button
                    className="btn btn-sm"
                    disabled={running || !defaultUrl}
                    onClick={() => updateForm({ backend_url: defaultUrl })}
                  >
                    默认
                  </button>
                </div>
              </Field>
              <Field label="快速模型">
                <ModelSelect
                  value={form.quick_think_llm || ""}
                  options={quickOptions}
                  disabled={running}
                  onChange={(value) => updateForm({ quick_think_llm: value === CUSTOM_MODEL ? "" : value })}
                />
              </Field>
              <Field label="深度模型">
                <ModelSelect
                  value={form.deep_think_llm || ""}
                  options={deepOptions}
                  disabled={running}
                  onChange={(value) => updateForm({ deep_think_llm: value === CUSTOM_MODEL ? "" : value })}
                />
              </Field>
              {thinkingChoices && thinkingKey && (
                <Field label="推理设置" span2>
                  <select
                    className="select"
                    value={form[thinkingKey] || ""}
                    disabled={running}
                    onChange={(event) => updateForm({ [thinkingKey]: event.target.value })}
                  >
                    <option value="">默认</option>
                    {thinkingChoices.map(([label, value]) => (
                      <option key={value} value={value}>{label}</option>
                    ))}
                  </select>
                </Field>
              )}
            </div>
            {liveProvider && (
              <>
                <hr className="divider" />
                <div className="row">
                  <button
                    className="btn btn-sm"
                    disabled={running || liveLoading}
                    onClick={async () => {
                      setLiveLoading(true);
                      try {
                        const models = await invoke("meta.live_models", { provider });
                        if (models.length) {
                          const merged = [...models, { label: "自定义模型 ID", value: CUSTOM_MODEL }];
                          setQuickOptions(merged);
                          setDeepOptions(merged);
                          notify(`已获取 ${models.length} 个可用模型`, "good");
                        } else {
                          notify("账号未返回可用模型");
                        }
                      } catch (error) {
                        notify(`获取失败：${error.message}`, "bad");
                      } finally {
                        setLiveLoading(false);
                      }
                    }}
                  >
                    {liveLoading ? "获取中…" : "获取账号可用模型"}
                  </button>
                  <span className="small muted">OpenRouter / ChatGPT 按账号列出</span>
                </div>
              </>
            )}
          </Card>

          <Card title="本次运行">
            <table className="kv-table">
              <tbody>
                {summary.map(([label, value]) => (
                  <tr key={label}>
                    <td className="muted" style={{ width: 88 }}>{label}</td>
                    <td style={{ overflowWrap: "anywhere" }}>{value}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            {problems.length > 0 && (
              <div style={{ marginTop: 12 }}>
                {problems.map((problem, index) => (
                  <div className="error-text" key={index}>· {problem}</div>
                ))}
              </div>
            )}
          </Card>
        </div>

        <div>
          <Card
            pad={false}
            title={
              <span className="row">
                {runTitle ? `${runTitle.ticker} · ${runTitle.date}` : "仪表盘"}
                {rating && (
                  <Badge tone={tone === "review" ? "neutral" : tone}>{rating}</Badge>
                )}
                {report?.review && <Badge tone="warn">REVIEW</Badge>}
              </span>
            }
            hint={runTitle ? runTitle.providerLabel : "开始一次分析后，这里实时展示进度与结果"}
            actions={
              <div className="row">
                {running && <Badge tone="good" pulse>运行中</Badge>}
                {!running && outcome?.ok && <Badge tone="good" dot>已完成</Badge>}
                {!running && outcome?.cancelled && <Badge tone="warn" dot>已停止</Badge>}
                {!running && outcome && !outcome.ok && !outcome.cancelled && (
                  <Badge tone="bad" dot>失败</Badge>
                )}
                <span className="mono muted">{formatElapsed(elapsed)}</span>
              </div>
            }
          >
            <div className="progress" style={{ marginBottom: 14 }}>
              <i style={{ width: agentsTotal ? `${(agentsDone / agentsTotal) * 100}%` : "0%" }} />
            </div>
            <div className="stats-row">
              <StatChip label="智能体" value={`${agentsDone}/${agentsTotal}`} />
              <StatChip label="报告" value={`${stats?.reports_done ?? 0}/${stats?.reports_total ?? 0}`} />
              <StatChip label="LLM 调用" value={stats?.llm_calls ?? 0} />
              <StatChip label="工具调用" value={stats?.tool_calls ?? 0} />
              <StatChip label="Tokens" value={formatTokens(stats)} />
            </div>
            <div style={{ marginTop: 14 }}>
              <AgentTree teams={teams} statuses={agentStatus} />
            </div>
            {phase && <div className="small muted" style={{ marginTop: 12 }}>{phase}</div>}
          </Card>

          <Card pad={false} style={{ marginTop: 16 }}>
            <div style={{ padding: "10px 16px 0" }}>
              <div className="tabs">
                <button className={`tab${dashTab === "messages" ? " active" : ""}`} onClick={() => setDashTab("messages")}>消息</button>
                <button className={`tab${dashTab === "live" ? " active" : ""}`} onClick={() => setDashTab("live")}>实时报告</button>
                <button className={`tab${dashTab === "final" ? " active" : ""}`} onClick={() => setDashTab("final")}>最终报告</button>
              </div>
            </div>
            <div style={{ height: 480, padding: 16 }}>
              {dashTab === "messages" && <MessageLog lines={logLines} />}
              {dashTab === "live" && (
                <div className="log-view" style={{ font: "inherit" }}>
                  {Object.keys(sectionTitles).length === 0 && (
                    <div className="empty">各报告分节在写入时实时显示在这里。</div>
                  )}
                  {Object.entries(sectionTitles).map(([key, title]) => (
                    <div key={key} style={{ marginBottom: 20 }}>
                      <div className="row" style={{ marginBottom: 6 }}>
                        <span className="field-label">{title}</span>
                        {!sections[key] && <span className="small faint">等待</span>}
                      </div>
                      {sections[key] && <MarkdownView markdown={sections[key]} />}
                    </div>
                  ))}
                </div>
              )}
              {dashTab === "final" && (
                <div style={{ display: "flex", flexDirection: "column", height: "100%", gap: 10 }}>
                  <div className="row">
                    <span className="small muted grow">完整报告（与保存的 HTML 一致）</span>
                    {outcome?.report_dir && (
                      <button className="btn btn-sm" onClick={() => window.api.openPath(outcome.report_dir)}>
                        <FolderIcon size={13} /> 打开报告文件夹
                      </button>
                    )}
                    {outcome?.html_path && (
                      <button className="btn btn-sm" onClick={() => window.api.openPath(outcome.html_path)}>
                        <ExternalIcon size={13} /> 在浏览器打开
                      </button>
                    )}
                  </div>
                  <div className="grow">
                    <ReportView html={report?.html} />
                  </div>
                </div>
              )}
            </div>
          </Card>
        </div>
      </div>

      {errorInfo && (
        <Modal title="运行出错" onClose={() => setErrorInfo(null)}>
          <div className="error-text" style={{ marginBottom: 10 }}>{errorInfo.message}</div>
          {errorInfo.traceback && (
            <pre className="mono" style={{
              background: "var(--wash)", padding: 12, borderRadius: 10,
              overflowX: "auto", fontSize: 12, lineHeight: 1.6, whiteSpace: "pre-wrap",
            }}>
              {errorInfo.traceback}
            </pre>
          )}
        </Modal>
      )}
    </div>
  );
}

function RunIconInline() {
  return (
    <svg width="13" height="13" viewBox="0 0 18 18" fill="currentColor" aria-hidden="true">
      <path d="M5.5 4.5v9l8-4.5z" />
    </svg>
  );
}
