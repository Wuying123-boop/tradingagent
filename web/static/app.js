/* TradingAgents Web — chat page logic. */
(() => {
  'use strict';

  const LS_KEY = 'tradingagents.web.options.v1';
  const CONV_KEY = 'tradingagents.web.conversation.v1';

  const AGENT_LABELS = {
    'System': '系统',
    'Market Analyst': '技术面',
    'Sentiment Analyst': '情绪面',
    'News Analyst': '新闻',
    'Fundamentals Analyst': '基本面',
    'Quant Factor Analyst': '量化因子',
    'Bull Researcher': '多头研究员',
    'Bear Researcher': '空头研究员',
    'Research Manager': '研究经理',
    'Trader': '交易员',
    'Aggressive Analyst': '激进风控',
    'Neutral Analyst': '中性风控',
    'Conservative Analyst': '保守风控',
    'Portfolio Manager': '组合经理',
  };

  const RATING_CLASS = {
    Buy: 'rating-buy',
    Overweight: 'rating-buy',
    Hold: 'rating-hold',
    Underweight: 'rating-sell',
    Sell: 'rating-sell',
    REVIEW: 'rating-review',
  };

  const RATING_LABELS = {
    Buy: '买入',
    Overweight: '增持',
    Hold: '持有',
    Underweight: '减持',
    Sell: '卖出',
    REVIEW: '复核',
  };

  const FACTOR_ICONS = {
    market: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M4 19V5M4 19h16"/><path d="M7 15l4-4 3 2.6L19 8"/></svg>',
    social: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M20 12a7.5 7.5 0 0 1-11.2 6.6L4 20l1.4-4.4A7.5 7.5 0 1 1 20 12z"/><path d="M8.5 11h7M8.5 14h4"/></svg>',
    news: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M5 5h14v14H5z"/><path d="M8 9h8M8 12h8M8 15h5"/></svg>',
    fundamentals: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M4 20h16M6 20V9l6-4 6 4v11"/><path d="M10 20v-5h4v5"/></svg>',
    quant: '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12h14"/><path d="M8 7l-4 5 4 5M16 7l4 5-4 5"/></svg>',
  };

  const state = {
    meta: null,
    options: null,
    sending: false,
    stick: true,
    active: null,
    currentRun: null,
    viewMode: 'chat',
    runs: new Map(),
    conversationId: '',
    conversations: [],
    hasMessages: false,
    user: null,
  };

  const $ = (sel, root = document) => root.querySelector(sel);
  const el = (tag, className, text) => {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };

  let messagesEl;
  let inputEl;
  let sendBtn;
  let chatStatusEl;
  let liveDotEl;
  let newChatBtn;
  let traceToggleEl;
  let stopRunBtnEl;
  let traceViewEl;

  init();

  async function init() {
    messagesEl = $('#messages');
    inputEl = $('#messageInput');
    sendBtn = $('#sendBtn');
    chatStatusEl = $('#chatStatus');
    liveDotEl = $('#liveDot');
    newChatBtn = $('#newChatBtn');
    traceToggleEl = $('#traceToggle');
    stopRunBtnEl = $('#stopRunBtn');
    traceViewEl = $('#traceView');

    bindChrome();
    bindSettings();
    bindComposer();
    bindRunTools();

    if (!(await loadSession())) return;
    bindProfile();

    try {
      state.meta = await fetchJson('/api/meta');
    } catch (err) {
      setChatStatus('配置加载失败', 'failed');
      renderWelcome('无法从服务端加载配置：' + err.message);
      return;
    }
    state.options = loadOptions();
    buildSettings();
    bindKeyForm();
    bindModelTest();
    await startFromHistory();
    inputEl.focus();
  }

  /* ---------- http ---------- */

  async function fetchJson(url, options = {}) {
    const response = await fetch(url, options);
    if (response.status === 401) {
      window.location.href = '/login';
      throw new Error('未登录');
    }
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    return response.json();
  }

  function postJson(url, body) {
    return fetchJson(url, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    });
  }

  /* ---------- account ---------- */

  async function loadSession() {
    try {
      const data = await fetchJson('/api/me');
      state.user = data.user || null;
    } catch {
      return false;
    }
    renderUser();
    return true;
  }

  function renderUser() {
    const user = state.user;
    if (!user) return;
    const profile = user.profile || {};
    const name = String(profile.display_name || user.username || '').trim();
    $('#userName').textContent = name || '未命名用户';
    $('#userAvatar').textContent = (name || user.username || '?').slice(0, 1).toUpperCase();
    $('#userHint').textContent = `用户 ID ${user.id}`;
    $('#profileName').value = profile.display_name || '';
    $('#profileRisk').value = profile.risk_level || '';
    $('#profileHorizon').value = profile.horizon || '';
    $('#profileFocus').value = profile.focus || '';
  }

  function bindProfile() {
    const button = $('#profileSaveBtn');
    const note = $('#profileNote');
    if (!button || !note) return;
    button.addEventListener('click', async () => {
      if (button.disabled) return;
      button.disabled = true;
      note.className = 'test-note';
      note.textContent = '正在保存…';
      const profile = {
        ...((state.user && state.user.profile) || {}),
        display_name: $('#profileName').value.trim(),
        risk_level: $('#profileRisk').value,
        horizon: $('#profileHorizon').value,
        focus: $('#profileFocus').value.trim(),
      };
      try {
        const data = await postJson('/api/profile', { profile });
        if (!data.ok) {
          note.className = 'test-note bad';
          note.textContent = data.error || '保存失败';
          return;
        }
        state.user = data.user;
        renderUser();
        note.className = 'test-note ok';
        note.textContent = '已保存到本机数据库。';
      } catch (err) {
        note.className = 'test-note bad';
        note.textContent = '保存失败：' + err.message;
      } finally {
        button.disabled = false;
      }
    });
  }

  /* ---------- options ---------- */

  function loadOptions() {
    const defaults = state.meta.defaults;
    let saved = {};
    try {
      saved = JSON.parse(localStorage.getItem(LS_KEY) || '{}') || {};
    } catch {
      saved = {};
    }
    const knownFactors = new Set(state.meta.factors.map((f) => f.key));
    const providers = new Set(state.meta.providers.map((p) => p.key));
    const analysts = Array.isArray(saved.analysts)
      ? saved.analysts.filter((key) => knownFactors.has(key))
      : [];
    const depth = [1, 3, 5].includes(Number(saved.depth)) ? Number(saved.depth) : defaults.depth;
    return {
      analysts: analysts.length ? analysts : defaults.analysts.slice(),
      date: typeof saved.date === 'string' && saved.date ? saved.date : defaults.date,
      depth,
      language: saved.language || defaults.language,
      preset: typeof saved.preset === 'string' ? saved.preset : (defaults.preset || ''),
      provider: providers.has(saved.provider) ? saved.provider : defaults.provider,
      quick_model: saved.quick_model || defaults.quick_model,
      deep_model: saved.deep_model || defaults.deep_model,
      backend_url: saved.backend_url || defaults.backend_url || '',
    };
  }

  function persist() {
    try {
      localStorage.setItem(LS_KEY, JSON.stringify(state.options));
    } catch {
      /* private mode — settings just won't stick */
    }
  }

  function providerByKey(key) {
    return state.meta.providers.find((p) => p.key === key);
  }

  /* ---------- conversations ---------- */

  async function createConversation() {
    try {
      const data = await postJson('/api/conversations', {});
      return data.conversation || null;
    } catch {
      return null;
    }
  }

  async function startFromHistory() {
    let savedId = '';
    try {
      savedId = localStorage.getItem(CONV_KEY) || '';
    } catch {
      savedId = '';
    }
    let list = [];
    try {
      list = (await fetchJson('/api/conversations')).conversations || [];
    } catch {
      list = [];
    }
    state.conversations = list;
    let target = list.find((item) => item.id === savedId) || list[0] || null;
    if (!target) {
      target = await createConversation();
      if (target) state.conversations = [target, ...list];
    }
    if (!target) {
      renderHistoryList();
      renderWelcome('无法加载历史对话。');
      return;
    }
    await openConversationById(target.id);
  }

  function closeRunStreams() {
    for (const controller of state.runs.values()) {
      if (controller.source) controller.source.close();
    }
    state.runs.clear();
    state.active = null;
    state.currentRun = null;
    state.viewMode = 'chat';
    newChatBtn.disabled = false;
    messagesEl.hidden = false;
    traceViewEl.hidden = true;
    updateRunTools();
  }

  async function openConversationById(id) {
    if (state.active) {
      if (id === state.conversationId) return;
      setChatStatus('分析进行中，完成或停止后再切换对话', 'busy');
      return;
    }
    let data = null;
    try {
      data = await fetchJson(`/api/conversations/${id}`);
    } catch {
      data = null;
    }
    if (!data || !Array.isArray(data.messages)) {
      const conversation = await createConversation();
      if (!conversation) {
        renderHistoryList();
        renderWelcome('无法加载对话记录。');
        return;
      }
      state.conversations = [conversation, ...state.conversations];
      data = { id: conversation.id, title: conversation.title, messages: [] };
    }
    closeRunStreams();
    state.conversationId = data.id;
    try {
      localStorage.setItem(CONV_KEY, data.id);
    } catch {
      /* private mode — reload just won't reopen this conversation */
    }
    setChatStatus('就绪', '');
    messagesEl.replaceChildren();
    state.stick = true;
    let rendered = 0;
    for (const message of data.messages) {
      if (!message || typeof message !== 'object') continue;
      if (message.role === 'user') {
        addUserMessage(message.text || '');
        rendered += 1;
      } else if (message.role === 'assistant') {
        const row = addAssistantMessage(message.text || '', message.html || '');
        if (message.run && message.run.id) renderRunMessage(row, message.run);
        rendered += 1;
      }
    }
    if (!rendered) renderWelcome();
    state.hasMessages = rendered > 0;
    updateRunTools();
    renderHistoryList();
    maybeScroll(true);
    inputEl.focus();
  }

  async function startNewConversation() {
    if (state.active) {
      setChatStatus('分析进行中，完成或停止后再开始新对话', 'busy');
      return;
    }
    document.body.classList.remove('sidebar-open');
    if (state.conversationId && !state.hasMessages) {
      inputEl.focus();
      return;
    }
    const conversation = await createConversation();
    if (!conversation) {
      setChatStatus('创建对话失败', 'failed');
      return;
    }
    state.conversations = [conversation, ...state.conversations];
    await openConversationById(conversation.id);
  }

  async function refreshConversations() {
    try {
      const data = await fetchJson('/api/conversations');
      state.conversations = data.conversations || [];
      renderHistoryList();
    } catch {
      /* keep the stale rail rather than lose it */
    }
  }

  async function deleteConversation(conversation) {
    if (state.active && conversation.id === state.conversationId) {
      setChatStatus('分析进行中，完成或停止后再删除对话', 'busy');
      return;
    }
    const label = conversation.title || '新对话';
    if (!window.confirm(`删除对话「${label}」？此操作不可恢复。`)) return;
    try {
      await fetch(`/api/conversations/${conversation.id}`, { method: 'DELETE' });
    } catch {
      return;
    }
    state.conversations = state.conversations.filter((item) => item.id !== conversation.id);
    if (conversation.id !== state.conversationId) {
      renderHistoryList();
      return;
    }
    const next = state.conversations[0];
    if (next) {
      state.conversationId = '';
      await openConversationById(next.id);
    } else {
      const created = await createConversation();
      if (created) {
        state.conversations = [created];
        state.conversationId = '';
        await openConversationById(created.id);
      } else {
        renderHistoryList();
      }
    }
  }

  function renderHistoryList() {
    const list = $('#historyList');
    list.replaceChildren();
    if (!state.conversations.length) {
      list.append(el('div', 'history-empty', '还没有历史对话'));
      return;
    }
    for (const conversation of state.conversations) {
      const active = conversation.id === state.conversationId;
      const item = el('div', 'history-item' + (active ? ' active' : ''));

      const body = el('button', 'history-body');
      body.type = 'button';
      body.append(el('span', 'history-title', conversation.title || '新对话'));
      const meta = [conversation.ticker || '', fmtWhen(conversation.updated)]
        .filter(Boolean)
        .join(' · ');
      body.append(el('span', 'history-meta', meta || ''));
      body.addEventListener('click', () => {
        document.body.classList.remove('sidebar-open');
        if (conversation.id === state.conversationId) return;
        openConversationById(conversation.id);
      });

      const del = el('button', 'history-del', '×');
      del.type = 'button';
      del.title = '删除对话';
      del.setAttribute('aria-label', `删除对话 ${conversation.title || ''}`);
      del.addEventListener('click', (event) => {
        event.stopPropagation();
        deleteConversation(conversation);
      });

      item.append(body, del);
      list.append(item);
    }
  }

  function fmtWhen(iso) {
    if (!iso) return '';
    const when = new Date(iso);
    if (Number.isNaN(when.getTime())) return '';
    const now = new Date();
    if (when.toDateString() === now.toDateString()) {
      const hours = String(when.getHours()).padStart(2, '0');
      const minutes = String(when.getMinutes()).padStart(2, '0');
      return `${hours}:${minutes}`;
    }
    const yesterday = new Date(now);
    yesterday.setDate(now.getDate() - 1);
    if (when.toDateString() === yesterday.toDateString()) return '昨天';
    if (when.getFullYear() === now.getFullYear()) {
      return `${when.getMonth() + 1}月${when.getDate()}日`;
    }
    return `${when.getFullYear()}-${String(when.getMonth() + 1).padStart(2, '0')}-` +
      String(when.getDate()).padStart(2, '0');
  }

  /* ---------- settings ---------- */

  function buildSettings() {
    buildFactors();
    buildPresets();
    buildDateAndDepth();
    buildLanguages();
    buildProviders();
  }

  function buildFactors() {
    const list = $('#factorList');
    list.replaceChildren();
    for (const factor of state.meta.factors) {
      const card = el('label', 'factor');
      card.dataset.key = factor.key;
      if (state.options.analysts.includes(factor.key)) card.classList.add('checked');

      const icon = el('span', 'factor-icon');
      icon.innerHTML = FACTOR_ICONS[factor.key] || FACTOR_ICONS.news;

      const body = el('span', 'factor-body');
      body.append(el('span', 'factor-name', factor.label), el('span', 'factor-desc', factor.desc));

      const toggle = el('span', 'switch');
      const checkbox = document.createElement('input');
      checkbox.type = 'checkbox';
      checkbox.checked = state.options.analysts.includes(factor.key);
      checkbox.addEventListener('change', () => {
        const chosen = new Set(state.options.analysts);
        if (checkbox.checked) chosen.add(factor.key);
        else chosen.delete(factor.key);
        state.options.analysts = state.meta.factors
          .map((f) => f.key)
          .filter((key) => chosen.has(key));
        card.classList.toggle('checked', checkbox.checked);
        persist();
      });
      toggle.append(checkbox, el('span', 'switch-track'));

      card.append(icon, body, toggle);
      list.append(card);
    }
  }

  function buildPresets() {
    const select = $('#presetSelect');
    select.replaceChildren();
    for (const preset of state.meta.presets) {
      const option = el('option', '', preset.label);
      option.value = preset.value;
      select.append(option);
    }
    if (!state.meta.presets.some((p) => p.value === state.options.preset)) {
      state.options.preset = '';
    }
    select.value = state.options.preset;
    select.addEventListener('change', () => {
      state.options.preset = select.value;
      persist();
    });
  }

  function buildDateAndDepth() {
    const dateInput = $('#dateInput');
    dateInput.max = state.meta.max_date;
    dateInput.value = state.options.date;
    dateInput.addEventListener('change', () => {
      state.options.date = dateInput.value || state.meta.max_date;
      persist();
    });

    const segment = $('#depthSegment');
    segment.replaceChildren();
    for (const depth of state.meta.depths) {
      const button = el('button', '', depth.label.split('·')[0].trim());
      button.type = 'button';
      button.title = depth.label;
      if (Number(depth.value) === state.options.depth) button.classList.add('active');
      button.addEventListener('click', () => {
        state.options.depth = Number(depth.value);
        persist();
        for (const other of segment.children) other.classList.remove('active');
        button.classList.add('active');
      });
      segment.append(button);
    }
  }

  function buildLanguages() {
    const select = $('#languageSelect');
    select.replaceChildren();
    for (const language of state.meta.languages) {
      const option = el('option', '', language);
      option.value = language;
      select.append(option);
    }
    if (!state.meta.languages.includes(state.options.language)) {
      state.options.language = 'Chinese';
    }
    select.value = state.options.language;
    select.addEventListener('change', () => {
      state.options.language = select.value;
      persist();
    });
  }

  function buildProviders() {
    const select = $('#providerSelect');
    select.replaceChildren();
    for (const provider of state.meta.providers) {
      const option = el('option', '', provider.label);
      option.value = provider.key;
      select.append(option);
    }
    select.value = state.options.provider;

    const quickInput = $('#quickModel');
    const deepInput = $('#deepModel');
    const urlInput = $('#backendUrl');
    quickInput.value = state.options.quick_model;
    deepInput.value = state.options.deep_model;
    urlInput.value = state.options.backend_url;

    const syncModelsForProvider = () => {
      const provider = providerByKey(state.options.provider);
      if (!provider) return;
      if (!quickInput.value.trim()) quickInput.value = provider.models.quick[0]?.value || '';
      if (!deepInput.value.trim()) deepInput.value = provider.models.deep[0]?.value || '';
      state.options.quick_model = quickInput.value;
      state.options.deep_model = deepInput.value;
    };

    select.addEventListener('change', () => {
      state.options.provider = select.value;
      const provider = providerByKey(select.value);
      if (provider) {
        quickInput.value = provider.models.quick[0]?.value || '';
        deepInput.value = provider.models.deep[0]?.value || '';
        urlInput.placeholder = provider.default_url || '默认使用服务商地址';
        state.options.quick_model = quickInput.value;
        state.options.deep_model = deepInput.value;
      }
      $('#keyForm').hidden = true;
      setKeyNote('');
      resetModelTest();
      updateModelPanel();
      persist();
    });

    quickInput.addEventListener('input', () => {
      state.options.quick_model = quickInput.value.trim();
      resetModelTest();
      persist();
      updateModelSummary();
    });
    deepInput.addEventListener('input', () => {
      state.options.deep_model = deepInput.value.trim();
      resetModelTest();
      persist();
      updateModelSummary();
    });
    urlInput.addEventListener('input', () => {
      state.options.backend_url = urlInput.value.trim();
      resetModelTest();
      persist();
    });

    syncModelsForProvider();
    updateModelPanel();
  }

  function updateModelPanel() {
    updateModelSummary();
    updateKeyLine();
  }

  function updateModelSummary() {
    const hint = $('#modelSummary');
    const provider = providerByKey(state.options.provider);
    if (!provider) {
      hint.textContent = '—';
      return;
    }
    const model = state.options.quick_model || provider.models.quick[0]?.value || '自定义';
    hint.textContent = `${provider.label} · ${model}`;
  }

  function updateKeyLine() {
    const line = $('#keyLine');
    line.replaceChildren();
    const provider = providerByKey(state.options.provider);
    if (!provider) return;
    const dot = el('span', 'dot');
    if (provider.key_var) {
      dot.classList.add(provider.key_present ? 'ok' : 'bad');
      line.append(dot, el('span', 'key-text',
        `${provider.key_var} ${provider.key_present ? '已配置' : '未配置'}`));
      const action = el('button', 'key-action', provider.key_present ? '更新密钥' : '配置密钥');
      action.type = 'button';
      action.addEventListener('click', toggleKeyForm);
      line.append(action);
    } else if (provider.key === 'ollama' || provider.key === 'openai_compatible') {
      dot.classList.add('none');
      line.append(dot, el('span', '', '本地 / 自定义端点，无需 API Key'));
    } else {
      dot.classList.add('none');
      line.append(dot, el('span', '', '该服务使用账号登录或云凭证'));
    }
  }

  function toggleKeyForm() {
    const form = $('#keyForm');
    form.hidden = !form.hidden;
    setKeyNote('');
    if (!form.hidden) $('#keyInput').focus();
  }

  function setKeyNote(text, cls) {
    const note = $('#keyNote');
    note.textContent = text || '';
    note.className = 'key-note' + (cls ? ' ' + cls : '');
  }

  function bindKeyForm() {
    const form = $('#keyForm');
    const input = $('#keyInput');
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const provider = providerByKey(state.options.provider);
      if (!provider) return;
      const key = input.value.trim();
      if (!key) {
        setKeyNote('请先粘贴 API Key', 'bad');
        return;
      }
      const button = form.querySelector('button');
      button.disabled = true;
      try {
        const data = await postJson('/api/settings/key', { provider: provider.key, key });
        if (!data.ok) {
          setKeyNote(data.error || '保存失败', 'bad');
          return;
        }
        input.value = '';
        form.hidden = true;
        provider.key_present = true;
        updateKeyLine();
        setKeyNote(`已写入 .env（${data.var}），立即生效。`, 'ok');
      } catch (err) {
        setKeyNote('保存失败：' + err.message, 'bad');
      } finally {
        button.disabled = false;
      }
    });
  }

  function resetModelTest() {
    const note = $('#testModelNote');
    if (!note) return;
    note.textContent = '';
    note.className = 'test-note';
  }

  function bindModelTest() {
    const button = $('#testModelBtn');
    const note = $('#testModelNote');
    if (!button || !note) return;
    button.addEventListener('click', async () => {
      if (button.disabled) return;
      button.disabled = true;
      note.className = 'test-note';
      note.textContent = '正在向快速与深度模型各发送一条测试消息…';
      try {
        const data = await postJson('/api/settings/test', {
          provider: state.options.provider,
          quick_model: state.options.quick_model,
          deep_model: state.options.deep_model,
          backend_url: state.options.backend_url,
        });
        if (data.error) {
          note.className = 'test-note bad';
          note.textContent = data.error;
          return;
        }
        const lines = (data.models || []).map((item) => {
          const tier = item.tier === 'deep' ? '深度' : '快速';
          if (item.ok) {
            const seconds = item.latency_ms != null
              ? `（${(item.latency_ms / 1000).toFixed(1)} 秒）` : '';
            return `${tier}模型 ${item.model}：可用${seconds}`;
          }
          return `${tier}模型 ${item.model}：失败 — ${item.error || '未知错误'}`;
        });
        note.className = 'test-note ' + (data.ok ? 'ok' : 'bad');
        note.textContent = lines.join('\n');
      } catch (err) {
        note.className = 'test-note bad';
        note.textContent = '测试请求失败：' + err.message;
      } finally {
        button.disabled = false;
      }
    });
  }

  /* ---------- chrome ---------- */

  function bindChrome() {
    const menuBtn = $('#menuBtn');
    const mask = $('#sidebarMask');
    menuBtn.addEventListener('click', () => {
      const open = document.body.classList.toggle('sidebar-open');
      if (open) document.body.classList.remove('settings-open');
    });
    mask.addEventListener('click', () => document.body.classList.remove('sidebar-open'));

    newChatBtn.addEventListener('click', () => startNewConversation());

    $('#userBar').addEventListener('click', () => {
      document.body.classList.remove('sidebar-open');
      document.body.classList.add('settings-open');
    });

    $('#logoutBtn').addEventListener('click', async (event) => {
      event.stopPropagation();
      try {
        await fetch('/api/auth/logout', { method: 'POST' });
      } catch {
        /* the redirect below ends the session view either way */
      }
      window.location.href = '/login';
    });

    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      document.body.classList.remove('sidebar-open', 'settings-open');
      if (state.viewMode === 'trace') setViewMode('chat');
    });

    messagesEl.addEventListener('scroll', () => {
      state.stick = nearBottom();
    });
  }

  function bindSettings() {
    const settingsBtn = $('#settingsBtn');
    settingsBtn.addEventListener('click', () => {
      const open = document.body.classList.toggle('settings-open');
      if (open) document.body.classList.remove('sidebar-open');
    });
    $('#settingsMask').addEventListener('click', () => {
      document.body.classList.remove('settings-open');
    });
    $('#settingsClose').addEventListener('click', () => {
      document.body.classList.remove('settings-open');
    });
  }

  function bindComposer() {
    sendBtn.addEventListener('click', () => sendCurrent());
    inputEl.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        sendCurrent();
      }
    });
    inputEl.addEventListener('input', autoResize);
  }

  function sendCurrent() {
    const text = inputEl.value.trim();
    if (!text || state.sending || !state.meta || !state.options) return;
    inputEl.value = '';
    autoResize();
    sendMessage(text);
  }

  function autoResize() {
    inputEl.style.height = 'auto';
    inputEl.style.height = Math.min(inputEl.scrollHeight, 150) + 'px';
  }

  /* ---------- messages ---------- */

  function maybeScroll(force = false) {
    if (force || state.stick) {
      messagesEl.scrollTop = messagesEl.scrollHeight;
    }
  }

  function nearBottom() {
    return messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight < 140;
  }

  function addUserMessage(text) {
    const row = el('div', 'msg-row user');
    const bubble = el('div', 'user-bubble', text);
    row.append(bubble);
    messagesEl.append(row);
    maybeScroll(true);
  }

  function assistantRow() {
    const row = el('div', 'msg-row assistant-msg');
    const avatar = el('div', 'avatar', 'TA');
    const body = el('div', 'msg-body');
    const bubble = el('div', 'assistant-bubble');
    const role = el('div', 'role');
    role.append(el('span', 'role-name', 'TradingAgents'), el('span', 'role-tag', '研究助手'));
    const content = el('div', 'md');
    bubble.append(role, content);
    body.append(bubble);
    row.append(avatar, body);
    return { row, body, content };
  }

  function addAssistantMessage(text, html, afterRow) {
    const { row, content } = assistantRow();
    if (html) content.innerHTML = html;
    else {
      content.textContent = text || '';
      content.style.whiteSpace = 'pre-wrap';
    }
    if (afterRow && afterRow.parentNode) afterRow.insertAdjacentElement('afterend', row);
    else messagesEl.append(row);
    maybeScroll();
    return row;
  }

  function addPendingMessage() {
    const { row, content } = assistantRow();
    const dots = el('span', 'pending');
    dots.append(el('i'), el('i'), el('i'));
    content.append(dots);
    messagesEl.append(row);
    maybeScroll(true);
    return row;
  }

  function renderWelcome(extraNote) {
    const { row, content } = assistantRow();
    content.innerHTML =
      '<p>你好，我是 <strong>TradingAgents</strong> 多智能体分析助手。告诉我标的代码，' +
      '我会召集分析师团队 —— 技术面、情绪面、新闻、基本面与量化因子 —— 收集数据并展开研究，' +
      '再由研究团队辩论、风控团队推演，最后给出组合经理评级。</p>' +
      '<p class="muted">点击右上角的「设置」，可以调整 Agent 收集的信息因子、数据来源、' +
      '运行参数与模型服务；分析进行时，右上角的「轨迹」可以在对话与执行轨迹之间切换；' +
      '左侧可以随时回到历史对话。</p>';
    if (extraNote) {
      const note = el('p', 'muted', extraNote);
      content.append(note);
    }
    const chips = el('div', 'chips');
    for (const example of ['分析 NVDA', '分析 AAPL', '分析 0700.HK', '看看 BTC-USD']) {
      const chip = el('button', 'chip', example);
      chip.type = 'button';
      chip.addEventListener('click', () => {
        inputEl.value = example;
        autoResize();
        sendCurrent();
      });
      chips.append(chip);
    }
    content.append(chips);
    messagesEl.append(row);
    maybeScroll();
  }

  /* ---------- sending ---------- */

  async function sendMessage(text) {
    if (!state.conversationId) {
      const conversation = await createConversation();
      if (!conversation) {
        addAssistantMessage('无法创建新对话，请稍后重试。');
        return;
      }
      state.conversationId = conversation.id;
    }
    state.sending = true;
    sendBtn.disabled = true;
    addUserMessage(text);
    state.hasMessages = true;
    // The first request may spend up to a minute probing data sources.
    setChatStatus('准备中…', 'busy');
    const pending = addPendingMessage();
    try {
      const data = await postJson('/api/chat', {
        message: text,
        options: state.options,
        conversation_id: state.conversationId,
      });
      pending.remove();
      if (data.conversation && data.conversation.id) {
        state.conversationId = data.conversation.id;
        try {
          localStorage.setItem(CONV_KEY, data.conversation.id);
        } catch {
          /* private mode */
        }
      }
      const replyRow = addAssistantMessage(data.reply || '', data.reply_html || '');
      if (data.run_id && data.run) {
        attachRun(replyRow, data.run_id, data.run);
      }
      refreshConversations();
    } catch (err) {
      pending.remove();
      addAssistantMessage('请求失败：' + err.message);
    } finally {
      state.sending = false;
      sendBtn.disabled = false;
      if (!state.active) setChatStatus('就绪', '');
      inputEl.focus();
    }
  }

  /* ---------- run stream ---------- */

  function renderRunMessage(row, run) {
    if (run.live) {
      const info = { ticker: run.ticker || '', trade_date: run.trade_date || '' };
      attachRun(row, run.id, info, { restored: true, status: run.status || 'running' });
    } else {
      // Every archived run gets a trace control; older runs without a saved
      // trail show an explanation instead of pretending nothing happened.
      attachArchivedRun(row, run);
    }
  }

  function attachArchivedRun(row, run) {
    const content = row.querySelector('.assistant-bubble .md');
    if (!content) {
      renderArchivedResult(row, run);
      return;
    }
    const controller = buildStaticController(run);
    controller.row = row;
    state.runs.set(run.id, controller);
    state.currentRun = controller;
    updateRunTools();
    renderArchivedResult(row, run);
  }

  function buildStaticController(run) {
    const outcome = run.status === 'done' ? 'done'
      : run.status === 'cancelled' ? 'cancelled' : 'failed';
    const controller = {
      id: run.id,
      ticker: run.ticker || '',
      tradeDate: run.trade_date || '',
      lastSeq: -1,
      finished: false,
      outcome,
      restored: true,
      static: true,
      loaded: false,
      loading: false,
      unavailable: !run.trace,
      rating: run.rating || '',
      reportUrl: run.report_url || '',
      finalHtml: run.final_html || '',
      elapsed: run.elapsed !== undefined && run.elapsed !== null ? run.elapsed : null,
      phaseText: run.trace
        ? archivedPhaseText(run, outcome)
        : '这次运行没有留下执行轨迹。',
      statsText: '',
      planSections: {},
      lastStats: null,
      source: null,
      stopSignalled: false,
      thinkingSettled: true,
      row: null,
      tracePillEl: null,
      tracePhaseEl: null,
      traceStatsEl: null,
      statusLine: el('div'),
      stepsEl: el('div'),
      streamEl: el('div'),
      phaseEl: el('span'),
    };
    controller.traceList = el('div', 'trace-list');
    controller.traceHome = el('div');
    controller.traceHome.append(controller.traceList);
    return controller;
  }

  function archivedPhaseText(run, outcome) {
    if (outcome === 'done') return '分析完成。';
    if (outcome === 'cancelled') return '运行已停止：本次运行未记录决策。';
    return '运行失败：' + (run.error || '未知错误');
  }

  function replayTrace(controller, data) {
    const record = data || {};
    const events = Array.isArray(record.events) ? record.events : [];
    for (const event of events) {
      if (!event || typeof event !== 'object') continue;
      handleEvent(controller, event);
    }
    if (!controller.finished) {
      controller.finished = true;
      controller.outcome = record.status === 'done' ? 'done'
        : record.status === 'cancelled' ? 'cancelled' : 'failed';
      if (record.rating) controller.rating = record.rating;
      if (record.report_url) controller.reportUrl = record.report_url;
      if (record.elapsed !== undefined && record.elapsed !== null) controller.elapsed = record.elapsed;
    }
    if (!events.length) {
      controller.traceList.append(el('div', 'trace-empty', '这次运行没有留下可回看的事件记录。'));
    }
  }

  async function loadStaticTrace(controller) {
    if (controller.loaded || controller.loading) return;
    controller.loading = true;
    controller.traceList.replaceChildren(el('div', 'trace-empty', '正在加载轨迹…'));
    try {
      const data = await fetchJson(`/api/runs/${controller.id}/trace`);
      controller.traceList.replaceChildren();
      replayTrace(controller, data);
      controller.loaded = true;
    } catch {
      controller.finished = true;
      controller.traceList.replaceChildren(
        el('div', 'trace-empty', '无法加载这次的执行轨迹：记录可能已被清理。')
      );
    } finally {
      controller.loading = false;
      refreshTraceHeader(controller);
    }
  }

  function renderArchivedResult(row, run) {
    const content = row.querySelector('.assistant-bubble .md');
    if (!content || !run) return;
    const statusLabels = { done: '完成', failed: '失败', cancelled: '已停止' };
    const statusText = statusLabels[run.status] || '中断';
    if (!run.final_html && run.status === 'cancelled') {
      content.append(el('p', 'muted', '运行已停止，本次未记录决策。'));
      const cards = el('div', 'result-cards');
      appendTraceCard(cards, run);
      if (cards.children.length) content.append(cards);
      maybeScroll();
      return;
    }
    if (!run.final_html && run.status === 'failed') {
      const cards = el('div', 'result-cards');
      const meta = el('div', 'result-card result-stats', `状态 ${statusText}`);
      cards.append(meta);
      appendTraceCard(cards, run);
      content.append(cards);
      maybeScroll();
      return;
    }

    const block = el('div', 'result-block');
    block.append(el('div', 'result-head', '研究结果'));
    if (run.final_html) {
      const md = el('div', 'md');
      md.innerHTML = run.final_html;
      block.append(md);
    } else {
      block.append(el('p', 'muted', '这次分析已完成，结论未保留在历史记录中。'));
    }
    const cards = el('div', 'result-cards');
    if (run.rating || run.report_url) {
      cards.append(buildRatingCard(run.rating || '', run.report_url || ''));
    }
    const meta = el('div', 'result-card result-stats');
    const parts = [`状态 ${statusText}`];
    if (run.elapsed !== undefined && run.elapsed !== null) {
      parts.push(`用时 ${fmtElapsed(run.elapsed)}`);
    }
    meta.textContent = parts.join(' · ');
    cards.append(meta);
    appendTraceCard(cards, run);
    block.append(cards);
    content.append(block);
    maybeScroll();
  }

  function appendTraceCard(cards, run) {
    const controller = state.runs.get(run.id);
    if (!controller) return;
    const card = el('div', 'result-card');
    const btn = el('button', 'trace-link', '查看轨迹');
    btn.type = 'button';
    btn.addEventListener('click', () => {
      state.currentRun = controller;
      setViewMode('trace');
    });
    card.append(btn);
    cards.append(card);
  }

  function attachRun(replyRow, runId, info, opts = {}) {
    const content = replyRow.querySelector('.assistant-bubble .md');
    const controller = buildRunStream(content, runId, info);
    controller.row = replyRow;
    controller.restored = !!opts.restored;
    state.runs.set(runId, controller);
    state.currentRun = controller;
    const running = !opts.status || opts.status === 'running';
    if (running) {
      state.active = controller;
      newChatBtn.disabled = true;
      setChatStatus(`分析中 · ${info.ticker}`, 'busy');
    } else {
      controller.phaseEl.textContent = '正在恢复记录…';
    }
    updateRunTools();
    openStream(controller);
    return controller;
  }

  function buildRunStream(parent, runId, info) {
    const controller = {
      id: runId,
      ticker: info.ticker,
      tradeDate: info.trade_date,
      lastSeq: -1,
      finished: false,
      outcome: '',
      restored: false,
      rating: '',
      reportUrl: '',
      finalHtml: '',
      elapsed: null,
      phaseText: '正在准备…',
      statsText: '',
      planSections: {},
      lastStats: null,
      source: null,
      stopSignalled: false,
      thinkingSettled: false,
      row: null,
      tracePillEl: null,
      tracePhaseEl: null,
      traceStatsEl: null,
    };

    const stream = el('div', 'run-stream');
    const statusLine = el('div', 'think-status');
    const dot = el('span', 'think-dot');
    const phase = el('span', 'think-phase', controller.phaseText);
    statusLine.append(dot, phase);
    const steps = el('div', 'think-steps');
    stream.append(statusLine, steps);

    const traceList = el('div', 'trace-list');
    const traceHome = el('div');
    traceHome.append(traceList);

    parent.append(stream);
    Object.assign(controller, {
      streamEl: stream,
      statusLine,
      phaseEl: phase,
      stepsEl: steps,
      traceList,
      traceHome,
    });
    maybeScroll();
    return controller;
  }

  function updateRunTools() {
    const controller = state.currentRun;
    traceToggleEl.hidden = !controller;
    traceToggleEl.textContent = state.viewMode === 'trace' ? '对话' : '轨迹';
    const running = !!state.active && !state.active.finished;
    stopRunBtnEl.hidden = !running;
    if (!running) {
      stopRunBtnEl.disabled = false;
      stopRunBtnEl.textContent = '停止';
    }
  }

  function bindRunTools() {
    traceToggleEl.addEventListener('click', () => {
      if (!state.currentRun) return;
      setViewMode(state.viewMode === 'trace' ? 'chat' : 'trace');
    });
    stopRunBtnEl.addEventListener('click', async () => {
      const controller = state.active;
      if (!controller || controller.stopSignalled) return;
      controller.stopSignalled = true;
      stopRunBtnEl.disabled = true;
      stopRunBtnEl.textContent = '停止中…';
      try {
        await postJson(`/api/runs/${controller.id}/stop`, {});
      } catch {
        controller.stopSignalled = false;
        stopRunBtnEl.disabled = false;
        stopRunBtnEl.textContent = '停止';
      }
    });
  }

  function setViewMode(mode) {
    state.viewMode = mode;
    const trace = mode === 'trace';
    messagesEl.hidden = trace;
    traceViewEl.hidden = !trace;
    if (trace) renderTraceView();
    else if (state.currentRun) state.currentRun.traceHome.append(state.currentRun.traceList);
    updateRunTools();
  }

  function renderTraceView() {
    traceViewEl.replaceChildren();
    const controller = state.currentRun;
    if (!controller) {
      traceViewEl.append(el('div', 'trace-empty', '这次对话还没有可回看的执行轨迹。'));
      return;
    }
    if (controller.static && controller.unavailable) controller.finished = true;
    const head = el('div', 'trace-head');
    const idBlock = el('div', 'trace-id');
    idBlock.append(
      el('span', 'run-ticker', controller.ticker || '—'),
      el('span', 'run-date', controller.tradeDate || '')
    );
    const pill = el('span', 'status-pill ' + runStatusClass(controller), runStatusLabel(controller));
    head.append(idBlock, pill);

    const meta = el('div', 'trace-meta', controller.phaseText || '');
    const stats = el('div', 'trace-stats', controller.statsText || '');
    controller.tracePillEl = pill;
    controller.tracePhaseEl = meta;
    controller.traceStatsEl = stats;

    traceViewEl.append(head, meta, stats, controller.traceList);
    traceViewEl.scrollTop = traceViewEl.scrollHeight;
    if (controller.static && !controller.loaded) {
      if (controller.unavailable) {
        controller.traceList.replaceChildren(el('div', 'trace-empty',
          '无法回放这次运行：服务器没有保存它的执行轨迹（轨迹保存在之后的版本中才加入，' +
          '旧运行不会留下记录）。此后完成的分析都会自动保存轨迹。'));
        controller.loaded = true;
      } else {
        loadStaticTrace(controller);
      }
    }
  }

  function runStatusClass(controller) {
    if (!controller.finished) return 'running';
    if (controller.outcome === 'done') return 'done';
    if (controller.outcome === 'cancelled') return 'cancelled';
    return 'failed';
  }

  function runStatusLabel(controller) {
    if (!controller.finished) return '分析中';
    if (controller.outcome === 'done') return '完成';
    if (controller.outcome === 'cancelled') return '已停止';
    return '失败';
  }

  function openStream(controller) {
    const source = new EventSource(`/api/runs/${controller.id}/events`);
    controller.source = source;
    source.onmessage = (event) => {
      let payload;
      try {
        payload = JSON.parse(event.data);
      } catch {
        return;
      }
      if (typeof payload.seq === 'number' && payload.seq <= controller.lastSeq) return;
      if (typeof payload.seq === 'number') controller.lastSeq = payload.seq;
      handleEvent(controller, payload);
    };
    source.onerror = async () => {
      if (controller.finished) return;
      try {
        const info = await fetchJson(`/api/runs/${controller.id}`);
        if (info.status === 'running') return; // a hiccup; EventSource retries
        finishFromStatus(controller, info);
      } catch {
        source.close();
        failRun(controller, '与服务器的连接中断，未收到运行结果。');
      }
    };
  }

  function handleEvent(controller, event) {
    const data = event.data || {};
    switch (event.kind) {
      case 'plan':
        renderPlan(controller, data);
        break;
      case 'message': {
        const label = AGENT_LABELS[data.type] || data.type || 'Agent';
        appendTrace(controller, event.time, label, data.text || '', data.html || '',
          traceKindFor(data.type));
        appendThink(controller, label, data.text || '', traceKindFor(data.type));
        break;
      }
      case 'tool':
        appendTrace(controller, event.time, '工具', toolText(data), '', 'kind-tool');
        appendThink(controller, '工具', toolText(data), 'kind-tool');
        break;
      case 'agent':
        break;
      case 'section':
        upsertSection(controller, event.time, data.section, data.html || '');
        break;
      case 'stats':
        applyStats(controller, data);
        break;
      case 'phase':
        setPhase(controller, data.text || '', '');
        break;
      case 'warning':
        appendTrace(controller, event.time, '提示', data.text || '', '', 'kind-system');
        appendThink(controller, '提示', data.text || '', 'kind-warn');
        setPhase(controller, data.text || '', 'warn');
        break;
      case 'error':
        appendTrace(controller, event.time, '错误', data.message || '', '', 'kind-error');
        appendThink(controller, '错误', data.message || '未知错误', 'kind-error');
        setPhase(controller, '运行失败：' + (data.message || '未知错误'), 'error');
        break;
      case 'report':
        if (data.rating) controller.rating = data.rating;
        break;
      case 'done':
        finishRun(controller, data);
        break;
      default:
        break;
    }
    maybeScroll();
  }

  function traceKindFor(type) {
    if (type === 'Agent') return 'kind-agent';
    if (type === 'Tool') return 'kind-tool';
    if (type === 'Data') return 'kind-data';
    return 'kind-system';
  }

  function toolText(data) {
    let args = '';
    try {
      args = JSON.stringify(data.args ?? '');
    } catch {
      args = String(data.args ?? '');
    }
    if (args.length > 160) args = args.slice(0, 157) + '...';
    return `${data.name}(${args})`;
  }

  function setPhase(controller, text, cls) {
    controller.phaseText = text;
    controller.phaseEl.textContent = text;
    controller.statusLine.className = 'think-status' + (cls ? ' ' + cls : '');
    if (controller.tracePhaseEl) {
      controller.tracePhaseEl.textContent = text;
      controller.tracePhaseEl.className = 'trace-meta' + (cls ? ' ' + cls : '');
    }
  }

  function appendTrace(controller, time, kindLabel, text, html, kindClass) {
    const row = el('div', 'trace-row' + (html ? ' expandable' : ''));
    row.append(
      el('span', 'trace-time', time || ''),
      el('span', 'trace-kind ' + (kindClass || 'kind-system'), kindLabel),
      el('span', 'trace-text', text)
    );
    if (html) {
      const body = el('div', 'trace-body md');
      body.innerHTML = html;
      row.append(body);
      row.addEventListener('click', () => row.classList.toggle('open'));
    }
    controller.traceList.append(row);
    while (controller.traceList.children.length > 240) {
      controller.traceList.firstElementChild.remove();
    }
    if (controller.traceList.isConnected) {
      const host = controller.traceList.closest('.trace-view');
      if (host) host.scrollTop = host.scrollHeight;
    }
  }

  function appendThink(controller, label, text, kind) {
    const line = el('div', 'think-step' + (kind ? ' ' + kind : ''));
    if (label) line.append(el('span', 'think-who', label));
    const compact = String(text || '').replace(/\s+/g, ' ').trim();
    line.append(el('span', 'think-line',
      compact.length > 160 ? compact.slice(0, 157) + '…' : compact));
    controller.stepsEl.append(line);
    while (controller.stepsEl.children.length > 200) {
      controller.stepsEl.firstElementChild.remove();
    }
  }

  function renderPlan(controller, plan) {
    controller.planSections = plan.sections || {};
    const teams = Array.isArray(plan.teams) ? plan.teams : [];
    const names = [];
    for (const team of teams) {
      const members = Array.isArray(team) ? team[1] : team.agents;
      for (const agent of members || []) names.push(AGENT_LABELS[agent] || agent);
    }
    if (names.length) {
      appendThink(controller, '团队', '已组建：' + names.join('、'), 'kind-system');
    }
  }

  function upsertSection(controller, time, key, html) {
    if (!key || !html) return;
    const title = controller.planSections[key] || key;
    appendTrace(controller, time, '报告', title, html, 'kind-data');
    if (key === 'final_trade_decision') {
      controller.finalHtml = html;
      appendThink(controller, '结论', '组合经理已给出最终交易决策', 'kind-data');
    }
  }

  function applyStats(controller, data) {
    controller.lastStats = data;
    controller.statsText = statLine(data);
    if (controller.traceStatsEl) controller.traceStatsEl.textContent = controller.statsText;
  }

  function statLine(data) {
    return [
      `LLM ${data.llm_calls ?? 0}`,
      `工具 ${data.tool_calls ?? 0}`,
      `Tokens ${fmtCount(data.tokens_in)}↑ ${fmtCount(data.tokens_out)}↓`,
      `Agent ${data.agents_done ?? 0}/${data.agents_total ?? 0}`,
      `报告 ${data.reports_done ?? 0}/${data.reports_total ?? 0}`,
      `用时 ${fmtElapsed(data.elapsed)}`,
    ].join(' · ');
  }

  function fmtCount(value) {
    const number = Number(value) || 0;
    if (number >= 1000) return (number / 1000).toFixed(1) + 'k';
    return String(number);
  }

  function fmtElapsed(seconds) {
    const total = Math.max(0, Math.round(Number(seconds) || 0));
    const minutes = String(Math.floor(total / 60)).padStart(2, '0');
    const rest = String(total % 60).padStart(2, '0');
    return `${minutes}:${rest}`;
  }

  function settleThinking(controller, title) {
    if (controller.thinkingSettled) return;
    controller.thinkingSettled = true;
    const fold = el('details', 'think-fold');
    const summary = el('summary');
    summary.append(el('span', 'fold-title', title));
    const count = controller.stepsEl.children.length;
    if (count) summary.append(el('span', 'fold-count', `${count} 步`));
    fold.append(summary, controller.statusLine, controller.stepsEl);
    controller.streamEl.replaceChildren(fold);
  }

  function buildRatingCard(rating, reportUrl) {
    const card = el('div', 'result-card');
    if (rating) {
      card.append(el('span', 'result-label', '最终评级'));
      card.append(el('span',
        'verdict-rating ' + (RATING_CLASS[rating] || 'rating-hold'),
        RATING_LABELS[rating] || rating));
    }
    if (reportUrl) {
      const link = el('a', 'report-link', '完整报告');
      link.href = reportUrl;
      link.target = '_blank';
      link.rel = 'noopener';
      card.append(link);
    }
    return card;
  }

  function buildStatsCard(stats, elapsed) {
    const card = el('div', 'result-card result-stats');
    const parts = [
      `LLM ${stats.llm_calls ?? 0}`,
      `工具 ${stats.tool_calls ?? 0}`,
      `${fmtCount(stats.tokens_in)}↑ ${fmtCount(stats.tokens_out)}↓`,
      `报告 ${stats.reports_done ?? 0}/${stats.reports_total ?? 0}`,
    ];
    if (elapsed !== undefined && elapsed !== null) parts.push(`用时 ${fmtElapsed(elapsed)}`);
    card.textContent = parts.join(' · ');
    return card;
  }

  function renderResult(controller) {
    const content = controller.row && controller.row.querySelector('.assistant-bubble .md');
    if (!content) return;
    const block = el('div', 'result-block');
    block.append(el('div', 'result-head', '研究结果'));
    if (controller.finalHtml) {
      const md = el('div', 'md');
      md.innerHTML = controller.finalHtml;
      block.append(md);
    } else {
      block.append(el('p', 'muted', '分析已完成，完整结论见下方报告链接。'));
    }
    const cards = el('div', 'result-cards');
    if (controller.rating || controller.reportUrl) {
      cards.append(buildRatingCard(controller.rating, controller.reportUrl));
    }
    if (controller.lastStats) {
      cards.append(buildStatsCard(controller.lastStats, controller.elapsed));
    }
    if (cards.children.length) block.append(cards);
    content.append(block);
  }

  function refreshTraceHeader(controller) {
    if (controller.tracePillEl) {
      controller.tracePillEl.className = 'status-pill ' + runStatusClass(controller);
      controller.tracePillEl.textContent = runStatusLabel(controller);
    }
    if (controller.tracePhaseEl) controller.tracePhaseEl.textContent = controller.phaseText;
  }

  function finishRun(controller, data) {
    if (controller.static) {
      if (controller.finished) return;
      controller.finished = true;
      if (data.report_url) controller.reportUrl = data.report_url;
      if (data.rating) controller.rating = data.rating;
      if (data.elapsed !== undefined && data.elapsed !== null) controller.elapsed = data.elapsed;
      controller.outcome = data.ok ? 'done' : data.cancelled ? 'cancelled' : 'failed';
      if (!data.ok && !data.cancelled && data.error) {
        controller.phaseText = '运行失败：' + data.error;
      }
      refreshTraceHeader(controller);
      return;
    }
    if (controller.finished) return;
    controller.finished = true;
    if (controller.source) controller.source.close();
    if (data.report_url) controller.reportUrl = data.report_url;
    if (data.rating) controller.rating = data.rating;
    if (data.elapsed !== undefined && data.elapsed !== null) controller.elapsed = data.elapsed;

    if (data.ok) {
      controller.outcome = 'done';
      settleThinking(controller, '研究思考过程');
      renderResult(controller);
      if (!state.active || state.active === controller) setChatStatus('就绪', 'done');
    } else if (data.cancelled) {
      controller.outcome = 'cancelled';
      settleThinking(controller, '运行已停止');
      addAssistantMessage('运行已停止，本次未记录决策。', null, controller.row);
      if (!state.active || state.active === controller) setChatStatus('就绪', '');
    } else {
      controller.outcome = 'failed';
      settleThinking(controller, '运行失败');
      if (!state.active || state.active === controller) setChatStatus('就绪', 'failed');
      if (!controller.restored) {
        const authHint = /api.?key|401|unauthor/i.test(data.error || '')
          ? '请检查密钥是否有效；Qwen / GLM / MiniMax 的区域账号还需在「模型服务」中选择对应区域（如「Qwen · 中国」）。'
          : '可以检查右侧「设置」中「模型服务」的配置后重试。';
        addAssistantMessage(
          `这次运行失败了：${data.error || '未知错误'}。${authHint}`,
          null,
          controller.row
        );
      }
    }

    refreshTraceHeader(controller);
    if (state.active === controller) state.active = null;
    newChatBtn.disabled = false;
    updateRunTools();
    refreshConversations();
    maybeScroll();
  }

  function finishFromStatus(controller, info) {
    const summary = info.summary || {};
    if (info.rating) controller.rating = info.rating;
    finishRun(controller, {
      ok: info.status === 'done' || summary.ok === true,
      cancelled: info.status === 'cancelled' || summary.cancelled === true,
      error: summary.error || '',
      rating: info.rating || summary.rating || '',
      report_url: summary.report_url || '',
      elapsed: summary.elapsed,
    });
  }

  function failRun(controller, message) {
    if (controller.finished) return;
    controller.finished = true;
    controller.outcome = 'failed';
    if (controller.source) controller.source.close();
    settleThinking(controller, '连接中断');
    if (!state.active || state.active === controller) setChatStatus('就绪', 'failed');
    if (state.active === controller) state.active = null;
    newChatBtn.disabled = false;
    refreshTraceHeader(controller);
    updateRunTools();
    if (!controller.restored) {
      addAssistantMessage(message, null, controller.row);
    }
  }

  function setChatStatus(text, dotState) {
    chatStatusEl.textContent = text;
    liveDotEl.className = 'live-dot' + (dotState ? ' ' + dotState : '');
  }
})();
