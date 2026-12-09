import React, { createContext, useCallback, useContext, useEffect, useRef, useState } from "react";
import { bootstrap, invoke, onEvent } from "./api.js";
import { LogoMark, RunIcon, HistoryIcon, SettingsIcon } from "./components/icons.jsx";
import { ToastHost, useToasts } from "./components/Toast.jsx";
import RunPage from "./pages/RunPage.jsx";
import HistoryPage from "./pages/HistoryPage.jsx";
import SettingsPage from "./pages/SettingsPage.jsx";

const AppContext = createContext(null);
export const useApp = () => useContext(AppContext);

const NAV = [
  { key: "run", label: "运行分析", Icon: RunIcon },
  { key: "history", label: "历史记录", Icon: HistoryIcon },
  { key: "settings", label: "设置", Icon: SettingsIcon },
];

export default function App() {
  const [boot, setBoot] = useState(null);
  const [fatal, setFatal] = useState("");
  const [page, setPage] = useState("run");
  const [prefs, setPrefs] = useState(null);
  const [keys, setKeys] = useState([]);
  const [chatgptUser, setChatgptUser] = useState("");
  const [settingsTab, setSettingsTab] = useState("paths");
  const [toasts, notify] = useToasts();

  const prefsRef = useRef(null);
  prefsRef.current = prefs;
  const saveTimer = useRef(null);

  // 表单与设置的改动去抖后整体落盘（等价 Qt 版的关闭时保存，但更稳）。
  const persistPrefs = useCallback(() => {
    clearTimeout(saveTimer.current);
    saveTimer.current = setTimeout(() => {
      if (prefsRef.current) {
        invoke("prefs.save", { prefs: prefsRef.current }).catch(() => {});
      }
    }, 600);
  }, []);

  const refreshKeys = useCallback(() => {
    invoke("keys.statuses").then(setKeys).catch(() => {});
    invoke("auth.chatgpt_status").then((r) => setChatgptUser(r.email || "")).catch(() => {});
  }, []);

  useEffect(() => {
    bootstrap()
      .then((data) => {
        setBoot(data);
        setPrefs(data.prefs);
        setChatgptUser(data.chatgpt_user || "");
        const pageIndex = data.prefs?.last_page ?? 0;
        setPage(NAV[pageIndex]?.key || "run");
      })
      .catch((error) => setFatal(`启动数据加载失败：${error.message}`));
    refreshKeys();
  }, [refreshKeys]);

  useEffect(
    () =>
      onEvent((message) => {
        if (message.event === "host" && message.kind === "dead") {
          setFatal(message.payload?.message || "Python 进程已退出");
        }
      }),
    []
  );

  const goPage = useCallback(
    (key) => {
      setPage(key);
      const index = NAV.findIndex((item) => item.key === key);
      setPrefs((current) => {
        const next = { ...current, last_page: index >= 0 ? index : 0 };
        prefsRef.current = next;
        persistPrefs();
        return next;
      });
    },
    [persistPrefs]
  );

  if (fatal && !boot) {
    return (
      <div className="loading-screen">
        <div className="fatal" style={{ margin: 0, maxWidth: 640 }}>{fatal}</div>
      </div>
    );
  }
  if (!boot || !prefs) {
    return <div className="loading-screen">正在连接分析内核…</div>;
  }

  const context = {
    boot,
    prefs,
    setPrefs,
    persistPrefs,
    notify,
    goPage,
    keys,
    refreshKeys,
    chatgptUser,
    setChatgptUser,
    settingsTab,
    openSettings: (tab) => {
      setSettingsTab(tab || "paths");
      goPage("settings");
    },
  };

  return (
    <AppContext.Provider value={context}>
      <div className="app">
        <aside className="sidebar">
          <div className="brand">
            <span className="brand-mark"><LogoMark size={19} /></span>
            <span>
              <div className="brand-name">TradingAgents</div>
              <div className="brand-sub">多智能体交易分析</div>
            </span>
          </div>
          <nav className="nav">
            {NAV.map(({ key, label, Icon }) => (
              <button
                key={key}
                className={`nav-item${page === key ? " active" : ""}`}
                onClick={() => goPage(key)}
              >
                <Icon size={16} />
                {label}
              </button>
            ))}
          </nav>
          <div className="sidebar-foot">
            v{boot.version} · 桌面端
            <br />
            Electron + React
          </div>
        </aside>
        <main className="main">
          {fatal && <div className="fatal">{fatal}</div>}
          {page === "run" && <RunPage />}
          {page === "history" && <HistoryPage />}
          {page === "settings" && <SettingsPage />}
        </main>
      </div>
      <ToastHost toasts={toasts} />
    </AppContext.Provider>
  );
}
