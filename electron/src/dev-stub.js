// 浏览器预览桩：没有 window.api（即页面开在普通浏览器而非 Electron）时，
// 提供一份逼真的启动数据，让 `npm run dev:vite` 可以单独调样式。
// 生产窗口里 preload 总是注入 window.api，这段永远不会生效。

const MOCK_BOOT = {
  version: "0.7.1",
  project_root: "D:\\pyfile\\TradingAgents",
  env_path: "D:\\pyfile\\TradingAgents\\.env",
  prefs_path: "C:\\Users\\ASUS\\.tradingagents\\desktop_prefs.json",
  log_path: "C:\\Users\\ASUS\\.tradingagents\\desktop.log",
  providers: [
    { label: "OpenAI", value: "openai" },
    { label: "Google", value: "google" },
    { label: "Anthropic", value: "anthropic" },
    { label: "xAI", value: "xai" },
    { label: "阿里百炼", value: "qwen" },
    { label: "智谱", value: "glm" },
    { label: "MiniMax", value: "minimax" },
    { label: "OpenRouter", value: "openrouter" },
    { label: "ChatGPT（账号）", value: "chatgpt" },
    { label: "Ollama（本地）", value: "ollama" },
  ],
  regions: {
    qwen: [["国际", "qwen"], ["中国", "qwen-cn"]],
    glm: [["国际", "glm"], ["中国", "glm-cn"]],
    minimax: [["国际", "minimax"], ["中国", "minimax-cn"]],
  },
  live_providers: ["chatgpt", "openrouter"],
  analyst_keys: ["market", "social", "news", "fundamentals", "quant"],
  analyst_labels: {
    market: "技术面分析师",
    social: "情绪分析师",
    news: "新闻分析师",
    fundamentals: "基本面分析师",
    quant: "量化分析师",
  },
  languages: ["Chinese", "English", "Japanese"],
  depths: [
    { value: 1, label: "浅 · 1 轮辩论" },
    { value: 3, label: "中 · 3 轮辩论" },
    { value: 5, label: "深 · 5 轮辩论" },
  ],
  vendor_categories: {
    core_stock_apis: "行情价格",
    technical_indicators: "技术指标",
    fundamental_data: "财务数据",
    news_data: "新闻数据",
    macro_data: "宏观数据",
    prediction_markets: "预测市场",
  },
  vendor_choices: ["default", "yfinance", "alpha_vantage", "sec_edgar", "fred", "polymarket"],
  thinking_choices: {
    openai: [["推理强度：中（默认）", "medium"], ["推理强度：高", "high"], ["推理强度：低", "low"]],
  },
  thinking_keys: { openai: "openai_reasoning_effort" },
  key_requirements: {
    openai: { var: "OPENAI_API_KEY", optional: false, requires: true },
    google: { var: "GOOGLE_API_KEY", optional: false, requires: true },
    anthropic: { var: "ANTHROPIC_API_KEY", optional: false, requires: true },
    qwen: { var: "DASHSCOPE_API_KEY", optional: false, requires: true },
    ollama: { var: null, optional: true, requires: false },
  },
  chatgpt_user: "",
  prefs: {
    last_page: 0,
    form: {
      ticker: "AAPL",
      output_language: "Chinese",
      research_depth: 1,
      analysts: ["market", "social", "news", "fundamentals"],
      llm_provider: "openai",
      quick_think_llm: "gpt-6-luna",
      deep_think_llm: "gpt-6-sol",
      backend_url: "",
      region: "",
      google_thinking_level: "",
      openai_reasoning_effort: "",
      anthropic_effort: "",
      checkpoint: false,
      save_report: true,
      html_report: true,
      portfolio_path: "",
    },
    config: {
      results_dir: "",
      data_cache_dir: "",
      memory_log_path: "",
      temperature: null,
      max_tokens: null,
      llm_max_retries: null,
      max_tool_rounds: null,
      holding_period_days: null,
      benchmark_ticker: "",
      checkpoint_enabled: false,
      data_vendors: {},
    },
  },
};

const MOCK_MODELS = [
  { label: "GPT-6 Luna（默认）", value: "gpt-6-luna" },
  { label: "GPT-6 Sol", value: "gpt-6-sol" },
  { label: "自定义模型 ID", value: "custom" },
];

const MOCK_KEYS = [
  { provider: "openai", var: "OPENAI_API_KEY", present: true, source: ".env", masked: "sk-…3f2a" },
  { provider: "google", var: "GOOGLE_API_KEY", present: false, source: "", masked: "" },
  { provider: "anthropic", var: "ANTHROPIC_API_KEY", present: false, source: "", masked: "" },
  { provider: "qwen", var: "DASHSCOPE_API_KEY", present: true, source: "env", masked: "sk-…9c01" },
];

const MOCK_HISTORY = {
  results_dir: "C:\\Users\\ASUS\\.tradingagents\\logs",
  entries: [
    {
      kind: "report",
      path: "C:\\Users\\ASUS\\.tradingagents\\logs\\NVDA\\2026-11-03\\reports",
      ticker: "NVDA",
      trade_date: "2026-11-03",
      rating: "Buy",
      modified: "2026-11-03 21:42",
      title: "NVDA · 2026-11-03",
      subtitle: "报告 · 2026-11-03 21:42",
    },
    {
      kind: "report",
      path: "C:\\Users\\ASUS\\.tradingagents\\logs\\600519.SS\\2026-10-30\\reports",
      ticker: "600519.SS",
      trade_date: "2026-10-30",
      rating: "Hold",
      modified: "2026-10-30 18:05",
      title: "600519.SS · 2026-10-30",
      subtitle: "报告 · 2026-10-30 18:05",
    },
  ],
};

export function installDevStub() {
  window.api = {
    invoke: async (method) => {
      switch (method) {
        case "meta.bootstrap":
          return MOCK_BOOT;
        case "meta.models":
          return MOCK_MODELS;
        case "meta.default_url":
          return "https://api.openai.com/v1";
        case "run.validate":
          return [];
        case "run.canonicalize":
          return { ticker: "AAPL", asset_type: "stock" };
        case "keys.statuses":
          return MOCK_KEYS;
        case "auth.chatgpt_status":
          return { email: "" };
        case "history.scan":
          return MOCK_HISTORY;
        case "history.read":
          return { html: "<!doctype html><html><body style='font-family:sans-serif;padding:2rem'><h1>NVDA 示例报告</h1><p>浏览器预览桩数据。</p></body></html>" };
        case "history.memory_log":
          return { markdown: "# 记忆日志\n\n- 2026-11-03 NVDA：突破后回踩确认\n- 2026-10-30 600519.SS：缩量整理" };
        case "prefs.save":
          return { saved: true };
        default:
          return {};
      }
    },
    onEvent: () => () => {},
    setRunState: () => {},
    chooseFile: async () => "",
    chooseDirectory: async () => "",
    showItemInFolder: () => {},
    openPath: () => {},
    openExternal: () => {},
  };
}
