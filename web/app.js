/* AI 数学解题助手 —— 前端交互（原生 JS，无第三方依赖） */
(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);

  const els = {
    app: $('app'),
    chat: $('chat'),
    welcome: $('welcome'),
    form: $('form'),
    input: $('input'),
    sendBtn: $('sendBtn'),
    sendLabel: document.querySelector('#sendBtn .send-label'),
    stopBtn: $('stopBtn'),
    newChat: $('newChat'),
    counter: $('counter'),
    status: $('status'),
    statusText: $('statusText'),
    notice: $('notice'),
    siteStats: $('siteStats'),
    solveTotal: $('solveTotal'),
    levelHint: $('levelHint'),
    jumpBottom: $('jumpBottom'),
    historyBtn: $('historyBtn'),
    historyPanel: $('historyPanel'),
    historyList: $('historyList'),
    historyClear: $('historyClear'),
    themeBtn: $('themeBtn'),
  };

  const state = {
    level: 3,
    maxChars: 1500,
    busy: false,
    controller: null,
    history: [], // [{role, content}]，最多最近 3 轮（发给后端）
    sessionId: 0,
    session: null, // 当前会话（本地历史记录对象）
  };

  const LEVELS = [
    { value: 1, name: '启发提示' },
    { value: 2, name: '关键思路' },
    { value: 3, name: '名师精讲' },
  ];

  // 档位说明行（随选中档位切换，让「这一档给什么」可读）
  const LEVEL_HINTS = {
    1: { title: '启发提示', text: '只给方向与关键点拨，不写步骤、不给答案。' },
    2: { title: '关键思路', text: '给出思路和一步关键提示（含公式与理由），不算出最终答案。' },
    3: { title: '名师精讲', text: '完整规范解答，每一步都给教材依据，答完可逐步追问。' },
  };

  // 等待态三阶段（每 5s 推进一格；首字到达即切流式正文）
  const THINKING_STEPS = ['正在审题，识别考点与年级段', '正在定位教材知识点与二级结论', '正在组织分步解答'];

  // 本地历史会话（仅存本机浏览器，不上传）
  const HISTORY_KEY = 'tipoplan.history.v1';
  const HISTORY_MAX = 50;

  // ---------------- 小工具 ----------------
  class ApiError extends Error {
    constructor(status, message, code) {
      super(message);
      this.name = 'ApiError';
      this.status = status;
      this.code = code;
    }
  }

  const ESCAPE_MAP = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  const escapeHtml = (s) => String(s).replace(/[&<>"']/g, (c) => ESCAPE_MAP[c]);

  function defaultMessage(status) {
    switch (status) {
      case 400: return '请求有误，请检查题目内容。';
      case 413: return '题目内容过长，请精简后再试。';
      case 429: return '提问有点频繁，请稍等几秒再试。';
      case 503: return 'AI 模型正在加载，请稍等几秒再试。';
      default: return '服务暂时不可用，请稍后重试。';
    }
  }

  function isNearBottom() {
    return els.chat.scrollHeight - els.chat.scrollTop - els.chat.clientHeight < 140;
  }

  function scrollBottom(force = false) {
    if (force || isNearBottom()) {
      els.chat.scrollTop = els.chat.scrollHeight;
    }
  }

  // 回到底部浮球：上滚超过 140px 时出现，点击回到底部并恢复自动跟随
  function updateJump() {
    if (!els.jumpBottom) return;
    if (els.app.classList.contains('is-home')) {
      els.jumpBottom.hidden = true;
      return;
    }
    const distance = els.chat.scrollHeight - els.chat.scrollTop - els.chat.clientHeight;
    els.jumpBottom.hidden = distance <= 140;
  }

  // ---------------- 轻量文本渲染（先转义，再加样式，杜绝 XSS） ----------------
  const MATH_SYMBOLS = [
    [/\\times/g, '×'],
    [/\\cdot/g, '·'],
    [/\\div/g, '÷'],
    [/\\pm/g, '±'],
    [/\\mp/g, '∓'],
    [/\\leq/g, '≤'],
    [/\\le(?![a-z])/g, '≤'],
    [/\\geq/g, '≥'],
    [/\\ge(?![a-z])/g, '≥'],
    [/\\neq/g, '≠'],
    [/\\ne(?![a-z])/g, '≠'],
    [/\\approx/g, '≈'],
    [/\\pi(?![a-z])/g, 'π'],
    [/\\alpha/g, 'α'],
    [/\\beta/g, 'β'],
    [/\\theta/g, 'θ'],
    [/\\angle/g, '∠'],
    [/\\triangle/g, '△'],
    [/\\circ/g, '°'],
    [/\\left|\\right/g, ''],
    [/\\[,;:!]/g, ' '],
    [/\\mathbb\{R\}/g, 'ℝ'],
    [/\\mathbb\{N\}/g, 'ℕ'],
    [/\\mathbb\{Z\}/g, 'ℤ'],
    [/\\mathbb\{Q\}/g, 'ℚ'],
    [/\\mathbb\{C\}/g, 'ℂ'],
    [/\\infty/g, '∞'],
    [/\\in(?![a-z])/g, '∈'],
    [/\\notin/g, '∉'],
    [/\\subseteq/g, '⊆'],
    [/\\subset/g, '⊂'],
    [/\\supseteq/g, '⊇'],
    [/\\supset/g, '⊃'],
    [/\\cup/g, '∪'],
    [/\\cap/g, '∩'],
    [/\\forall/g, '∀'],
    [/\\exists/g, '∃'],
    [/\\Rightarrow/g, '⇒'],
    [/\\Leftrightarrow/g, '⇔'],
    [/\\rightarrow/g, '→'],
    [/\\to(?![a-z])/g, '→'],
    [/\\cdots/g, '⋯'],
    [/\\ldots/g, '…'],
    [/\\dots/g, '…'],
    [/\\sim/g, '∼'],
    [/\\perp/g, '⊥'],
    [/\\parallel/g, '∥'],
    [/\\cong/g, '≌'],
    [/\\equiv/g, '≡'],
    [/\\text\{([^{}]*)\}/g, '$1'],
    [/\\mathrm\{([^{}]*)\}/g, '$1'],
    [/\\(sin|cos|tan|cot|sec|csc|log|ln|lg|lim|max|min)/g, '$1'],
  ];
  const SUPERSCRIPT = {
    '-': '⁻', '0': '⁰', '1': '¹', '2': '²', '3': '³',
    '4': '⁴', '5': '⁵', '6': '⁶', '7': '⁷', '8': '⁸', '9': '⁹',
  };

  function prettyMath(expr) {
    const wrap = (s) => (/^[\w.]+$/.test(s.trim()) ? s.trim() : `(${s.trim()})`);
    let s = expr
      .replace(/\\sqrt\{([^{}]*)\}/g, (m, a) => `√${wrap(a)}`)
      .replace(/\\frac\{([^{}]*)\}\{([^{}]*)\}/g, (m, a, b) => `${wrap(a)}/${wrap(b)}`);
    for (const [re, rep] of MATH_SYMBOLS) s = s.replace(re, rep);
    // x^2 / x^{2} → 上标数字；x_{1} / x_1 → 下标
    s = s.replace(/\^\{?(-?\d+)\}?/g, (m, digits) =>
      digits.split('').map((ch) => SUPERSCRIPT[ch] || ch).join('')
    );
    s = s
      .replace(/_\{([^{}]*)\}/g, (m, sub) => `<sub>${sub}</sub>`)
      .replace(/_([A-Za-z0-9])/g, (m, ch) => `<sub>${ch}</sub>`);
    return s;
  }

  const LABEL_RE =
    /^(\s*)(教材依据|教材知识点|二级结论|易错与质疑点|易错点|质疑点|思路|解析|复核|答案|知识点|注意|提示|总结|解|证明)(\s*[:：])/;
  const STEP_LINE_RE = /^\s*(\d+)\s*[.、]\s*(.*)$/;

  // 行内格式化：标签 chip、加粗、$...$ 数学片段（输入必须是已转义的 HTML）
  function formatInline(escapedLine, labels = true) {
    let html = escapedLine;
    if (labels) {
      html = html.replace(LABEL_RE, '$1<span class="label">$2$3</span>');
    }
    return html
      .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
      .replace(
        /(^|[^\\])\$([^$\n]+?)\$/g,
        (m, prefix, expr) => `${prefix}<span class="math">${prettyMath(expr)}</span>`
      );
  }

  // 编号行渲染为「步骤轨道」：编号圆点 + 竖线 + 正文
  function renderAnswer(text) {
    const rawLines = text.split('\n');
    const escapedLines = escapeHtml(text).split('\n');
    return escapedLines
      .map((line, i) => {
        const raw = rawLines[i] || '';
        if (!line.trim()) return '<div class="line gap"></div>';
        if (/^\s*答案\s*[:：]/.test(raw)) {
          return `<div class="line answer">${formatInline(line)}</div>`;
        }
        const step = raw.match(STEP_LINE_RE);
        if (step) {
          const body = formatInline(escapeHtml(step[2]), false);
          const nextIsStep = STEP_LINE_RE.test(rawLines[i + 1] || '');
          return [
            `<div class="line step${nextIsStep ? '' : ' no-rail'}">`,
            `<div class="step-rail"><div class="step-no">${escapeHtml(step[1])}</div><div class="step-line"></div></div>`,
            `<div class="step-text">${body}</div>`,
            '</div>',
          ].join('');
        }
        return `<div class="line">${formatInline(line)}</div>`;
      })
      .join('');
  }

  // 给每个编号步骤加「追问这一步」胶囊（流式结束后调用，避免反复重建）
  function decorateSteps(content) {
    content.querySelectorAll('.line.step').forEach((line) => {
      if (line.querySelector('.step-ask')) return;
      const textEl = line.querySelector('.step-text') || line;
      const noEl = line.querySelector('.step-no');
      const flat = (textEl.textContent || '').replace(/\s+/g, ' ').trim();
      let stepNo = noEl ? (noEl.textContent || '').trim() : '';
      let fullText = flat;
      if (!stepNo) {
        const match = flat.match(/^(\d+)\s*[.、]\s*(.*)$/);
        if (!match) return;
        stepNo = match[1];
        fullText = (match[2] || '').trim();
      }
      if (!fullText) return;
      const snippet = fullText.slice(0, 60) + (fullText.length > 60 ? '…' : '');
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'step-ask';
      btn.textContent = '追问这一步';
      btn.title = `针对第 ${stepNo} 步提问`;
      btn.addEventListener('click', () => {
        els.input.value = `关于第 ${stepNo} 步「${snippet}」：为什么这样做？`;
        autoGrow();
        updateCounter();
        els.input.focus();
        els.input.setSelectionRange(els.input.value.length, els.input.value.length);
        showNotice('已填入追问，可改成你想问的问题后发送。');
      });
      textEl.appendChild(btn);
    });
  }

  // ---------------- 提示条 ----------------
  let noticeTimer = null;
  function showNotice(message) {
    els.notice.textContent = message;
    els.notice.hidden = false;
    clearTimeout(noticeTimer);
    noticeTimer = setTimeout(() => {
      els.notice.hidden = true;
    }, 4500);
  }
  function hideNotice() {
    clearTimeout(noticeTimer);
    els.notice.hidden = true;
  }

  function bindCopy(btn, getText) {
    if (!btn || btn.dataset.bound) return;
    btn.dataset.bound = '1';
    btn.addEventListener('click', async () => {
      try {
        await navigator.clipboard.writeText(getText());
        btn.textContent = '已复制';
      } catch (_) {
        btn.textContent = '复制失败';
      }
      setTimeout(() => {
        btn.textContent = '复制';
      }, 1600);
    });
  }

  // ---------------- 消息渲染 ----------------
  function appendUserMessage(text) {
    const row = document.createElement('div');
    row.className = 'msg user';
    const bubble = document.createElement('div');
    bubble.className = 'bubble';
    bubble.textContent = text;
    row.appendChild(bubble);
    els.chat.appendChild(row);
    scrollBottom(true);
  }

  // 助手消息骨架：头像 + 气泡（可选等待态）+ meta（用时/复制/停止）
  function createAssistantShell(withTyping) {
    const row = document.createElement('div');
    row.className = 'msg assistant';
    const parts = [
      '<div class="avatar" aria-hidden="true"><img src="/assets/logo-mark.png" alt="" width="28" height="28"></div>',
      '<div class="msg-main">',
      '  <div class="bubble">',
    ];
    if (withTyping) {
      parts.push(
        '    <div class="typing" role="status">',
        '      <div class="thinking-steps">',
        THINKING_STEPS.map(
          (step, i) =>
            `        <div class="t-step" data-step="${i}"><span class="t-ic" aria-hidden="true">✓</span>${escapeHtml(step)}</div>`
        ).join(''),
        '      </div>',
        '    </div>'
      );
    }
    parts.push(
      '    <div class="content"></div>',
      '  </div>',
      '  <div class="msg-meta">',
      '    <span class="meta-info"></span>',
      '    <button type="button" class="meta-stop" hidden>停止</button>',
      '    <button type="button" class="copy" hidden>复制</button>',
      '  </div>',
      '</div>'
    );
    row.innerHTML = parts.join('\n');
    els.chat.appendChild(row);
    return {
      row,
      typing: row.querySelector('.typing'),
      content: row.querySelector('.content'),
      metaInfo: row.querySelector('.meta-info'),
      stopLink: row.querySelector('.meta-stop'),
      copyBtn: row.querySelector('.copy'),
    };
  }

  // 错误卡片：标题讲结果 + 原因行解释 + 两个动作按钮（重试本题 / 修改题目）
  function buildErrorCard(message, question) {
    const card = document.createElement('div');
    card.className = 'error-card';
    const title = document.createElement('div');
    title.className = 'e-title';
    title.textContent = '⚠ 这次没能给出解答';
    const reason = document.createElement('div');
    reason.className = 'e-reason';
    reason.textContent = `${message} 你的题目还在，不会丢失。`;
    const actions = document.createElement('div');
    actions.className = 'e-actions';
    const retry = document.createElement('button');
    retry.type = 'button';
    retry.className = 'e-btn primary';
    retry.textContent = '重试本题';
    retry.addEventListener('click', () => {
      card.closest('.msg').remove();
      submitQuestion(question, { fromRetry: true });
    });
    const edit = document.createElement('button');
    edit.type = 'button';
    edit.className = 'e-btn secondary';
    edit.textContent = '修改题目';
    edit.addEventListener('click', () => {
      els.input.value = question;
      autoGrow();
      updateCounter();
      els.input.focus();
      els.input.setSelectionRange(question.length, question.length);
      showNotice('已把题目填回输入框，修改后再发送。');
    });
    actions.append(retry, edit);
    card.append(title, reason, actions);
    return card;
  }

  function createAssistantMessage(question) {
    const { row, typing, content, metaInfo, stopLink, copyBtn } = createAssistantShell(true);
    row.classList.add('streaming');
    stopLink.addEventListener('click', stopGeneration);
    scrollBottom(true);
    updateJump();

    const t0 = performance.now();
    let raw = '';
    let elapsedMs = null;
    bindCopy(copyBtn, () => raw);

    // 等待态：三阶段进度，每 5s 推进一格
    const paintThinking = (secs) => {
      const stage = Math.min(THINKING_STEPS.length - 1, Math.floor(secs / 5));
      typing.querySelectorAll('.t-step').forEach((node) => {
        const i = Number(node.dataset.step);
        node.classList.toggle('done', i < stage);
        node.classList.toggle('doing', i === stage && !raw);
      });
    };
    paintThinking(0);

    const ticker = setInterval(() => {
      if (!row.classList.contains('streaming')) return;
      const elapsed = (performance.now() - t0) / 1000;
      const secs = elapsed.toFixed(1);
      if (!raw) {
        paintThinking(elapsed);
        metaInfo.textContent = `思考中 · ${secs}s`;
        stopLink.hidden = false;
      } else {
        metaInfo.textContent = `生成中 · ${secs}s`;
        stopLink.hidden = true;
      }
    }, 100);

    const view = {
      row,
      question,
      get raw() {
        return raw;
      },
      get elapsedMs() {
        return elapsedMs;
      },
      append(delta) {
        raw += delta;
        typing.hidden = true;
        stopLink.hidden = true;
        content.innerHTML = renderAnswer(raw);
        scrollBottom();
        updateJump();
      },
      finish(opts = {}) {
        const { error = '', note = '', elapsedMs: reportedMs = null } = opts;
        clearInterval(ticker);
        row.classList.remove('streaming');
        typing.hidden = true;
        stopLink.hidden = true;
        elapsedMs = reportedMs ?? performance.now() - t0;
        const secs = (Math.max(0, elapsedMs) / 1000).toFixed(1);

        if (error) {
          row.classList.add('has-error');
          const avatar = row.querySelector('.avatar');
          if (avatar) {
            avatar.classList.add('is-error');
            avatar.textContent = '!';
          }
          if (!raw) {
            content.innerHTML = '';
            content.appendChild(buildErrorCard(error, question));
          } else {
            const tip = document.createElement('div');
            tip.className = 'inline-error';
            tip.textContent = error;
            content.appendChild(tip);
          }
          metaInfo.textContent = `未完成 · ${secs}s`;
          scrollBottom();
          updateJump();
          return;
        }

        if (!raw && note) {
          content.innerHTML = '';
          const tip = document.createElement('div');
          tip.className = 'stopped';
          tip.textContent = note;
          content.appendChild(tip);
        }
        metaInfo.textContent = `${note ? note + ' · ' : ''}用时 ${secs}s`;
        if (raw.trim()) {
          decorateSteps(content);
          copyBtn.hidden = false;
        }
        scrollBottom();
        updateJump();
      },
    };
    return view;
  }

  // 历史会话恢复：把已完成的回答以静态消息渲染回来
  function appendStaticAssistant(turn) {
    const { row, content, metaInfo, copyBtn } = createAssistantShell(false);
    content.innerHTML = renderAnswer(turn.a);
    decorateSteps(content);
    const ms = Number(turn.ms);
    const secs = Number.isFinite(ms) && ms > 0 ? `用时 ${(ms / 1000).toFixed(1)}s` : '';
    metaInfo.textContent = turn.note ? `${turn.note}${secs ? ' · ' + secs : ''}` : secs;
    if (turn.a.trim()) {
      copyBtn.hidden = false;
      bindCopy(copyBtn, () => turn.a);
    }
    return row;
  }

  // ---------------- 历史记录（发给后端的最近 3 轮） ----------------
  function recordTurn(question, answer) {
    if (!answer || !answer.trim()) return;
    state.history.push({ role: 'user', content: question });
    state.history.push({ role: 'assistant', content: answer.trim() });
    state.history = state.history.slice(-6);
    while (state.history.length && state.history[0].role !== 'user') {
      state.history.shift();
    }
  }

  function rebuildHistoryFromTurns(turns) {
    const out = [];
    for (const t of turns.slice(-3)) {
      out.push({ role: 'user', content: t.q });
      out.push({ role: 'assistant', content: t.a });
    }
    return out;
  }

  // ---------------- 本地会话历史（localStorage，仅存本机） ----------------
  function newSessionId() {
    return `s${Date.now().toString(36)}${Math.random().toString(36).slice(2, 7)}`;
  }

  function sanitizeSessions(raw) {
    if (!Array.isArray(raw)) return [];
    const out = [];
    for (const s of raw) {
      if (!s || typeof s !== 'object') continue;
      const turns = Array.isArray(s.turns)
        ? s.turns
            .filter((t) => t && typeof t.q === 'string' && typeof t.a === 'string')
            .map((t) => ({ q: t.q, a: t.a, ms: Number.isFinite(t.ms) ? t.ms : null }))
        : [];
      if (!turns.length) continue;
      out.push({
        id: typeof s.id === 'string' && s.id ? s.id : newSessionId(),
        title: typeof s.title === 'string' && s.title ? s.title : turns[0].q,
        level: [1, 2, 3].includes(s.level) ? s.level : 3,
        createdAt: Number(s.createdAt) || Date.now(),
        updatedAt: Number(s.updatedAt) || Date.now(),
        turns,
      });
    }
    out.sort((a, b) => b.updatedAt - a.updatedAt);
    return out.slice(0, HISTORY_MAX);
  }

  function loadSessions() {
    try {
      return sanitizeSessions(JSON.parse(localStorage.getItem(HISTORY_KEY) || '[]'));
    } catch (_) {
      return [];
    }
  }

  function saveSessions(list) {
    let items = list.slice().sort((a, b) => b.updatedAt - a.updatedAt).slice(0, HISTORY_MAX);
    while (items.length) {
      try {
        localStorage.setItem(HISTORY_KEY, JSON.stringify(items));
        return;
      } catch (_) {
        items = items.slice(0, -1); // 存储配额不足：丢弃最旧会话后重试
      }
    }
    try {
      localStorage.removeItem(HISTORY_KEY);
    } catch (_) {
      /* 忽略 */
    }
  }

  function persistCurrentSession() {
    if (!state.session || !state.session.turns.length) return;
    state.session.updatedAt = Date.now();
    const others = loadSessions().filter((s) => s.id !== state.session.id);
    saveSessions([state.session, ...others]);
  }

  function formatWhen(ts, now = new Date()) {
    const d = new Date(ts);
    if (Number.isNaN(d.getTime())) return '';
    const pad = (n) => String(n).padStart(2, '0');
    const hm = `${pad(d.getHours())}:${pad(d.getMinutes())}`;
    if (d.toDateString() === now.toDateString()) return `今天 ${hm}`;
    const y = new Date(now.getTime());
    y.setDate(now.getDate() - 1);
    if (d.toDateString() === y.toDateString()) return `昨天 ${hm}`;
    if (d.getFullYear() === now.getFullYear()) return `${d.getMonth() + 1} 月 ${d.getDate()} 日`;
    return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
  }

  function levelName(level) {
    const hit = LEVELS.find((item) => item.value === level);
    return hit ? hit.name : '名师精讲';
  }

  function renderHistoryList() {
    const sessions = loadSessions();
    els.historyList.innerHTML = '';
    if (!sessions.length) {
      const empty = document.createElement('div');
      empty.className = 'hp-empty';
      empty.textContent = '还没有历史会话。问一道题后会自动保存在本机浏览器里。';
      els.historyList.appendChild(empty);
      return;
    }
    for (const s of sessions) {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'hp-item';
      btn.dataset.id = s.id;
      const title = document.createElement('div');
      title.className = 'hp-title';
      title.textContent = s.title;
      const meta = document.createElement('div');
      meta.className = 'hp-meta';
      meta.textContent = `${formatWhen(s.updatedAt)} · ${s.turns.length} 轮对话 · ${levelName(s.level)}`;
      btn.append(title, meta);
      btn.addEventListener('click', () => openSession(s.id));
      els.historyList.appendChild(btn);
    }
  }

  let clearConfirm = false;
  let clearTimer = null;
  function resetHistoryClear() {
    clearConfirm = false;
    clearTimeout(clearTimer);
    els.historyClear.classList.remove('is-confirm');
    els.historyClear.textContent = '清空全部';
  }

  function openSession(id) {
    const found = loadSessions().find((s) => s.id === id);
    if (!found) return;
    closeHistory();
    resetConversation({ focus: false });
    state.session = JSON.parse(JSON.stringify(found));
    state.history = rebuildHistoryFromTurns(found.turns);
    setLevel(found.level);
    els.app.classList.remove('is-home');
    for (const turn of found.turns) {
      appendUserMessage(turn.q);
      appendStaticAssistant(turn);
    }
    els.chat.scrollTop = els.chat.scrollHeight;
    updateJump();
    els.input.focus({ preventScroll: true });
  }

  function toggleHistory(open) {
    const next = typeof open === 'boolean' ? open : els.historyPanel.hidden;
    if (next) {
      resetHistoryClear();
      renderHistoryList();
      els.historyPanel.hidden = false;
    } else {
      els.historyPanel.hidden = true;
    }
    els.historyBtn.setAttribute('aria-expanded', next ? 'true' : 'false');
  }

  function closeHistory() {
    toggleHistory(false);
  }

  // ---------------- SSE 读取 ----------------
  async function consumeSSE(response, onEvent) {
    if (!response.body) {
      throw new ApiError(0, '当前浏览器不支持流式输出，请更换新版浏览器。');
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let buffer = '';
    try {
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, '\n');
        let idx;
        while ((idx = buffer.indexOf('\n\n')) >= 0) {
          const block = buffer.slice(0, idx);
          buffer = buffer.slice(idx + 2);
          const dataLines = [];
          for (const line of block.split('\n')) {
            if (line.startsWith('data:')) dataLines.push(line.slice(5).trim());
          }
          if (!dataLines.length) continue;
          const payload = dataLines.join('\n');
          if (!payload) continue;
          let event;
          try {
            event = JSON.parse(payload);
          } catch (_) {
            continue; // 忽略无法解析的心跳/脏数据
          }
          onEvent(event);
        }
      }
    } finally {
      try {
        reader.releaseLock();
      } catch (_) {
        /* 忽略 */
      }
    }
  }

  // ---------------- 提交问题 ----------------
  function setBusy(busy) {
    state.busy = busy;
    els.sendBtn.disabled = busy;
    els.sendLabel.textContent = busy ? '思考中…' : '发送';
    els.stopBtn.hidden = !busy;
  }

  function stopGeneration() {
    if (state.controller) {
      try {
        state.controller.abort();
      } catch (_) {
        /* 忽略 */
      }
    }
  }

  async function submitQuestion(text, options = {}) {
    if (state.busy) return;
    const question = (typeof text === 'string' ? text : els.input.value).trim();
    if (!question) {
      showNotice('请先输入题目。');
      els.input.focus();
      return;
    }
    if (question.length > state.maxChars) {
      showNotice(`题目太长了（${question.length} 字），请精简到 ${state.maxChars} 字以内。`);
      return;
    }

    hideNotice();
    if (!options.fromRetry) {
      els.app.classList.remove('is-home');
      els.input.value = '';
      autoGrow();
      updateCounter();
      appendUserMessage(question);
      if (!state.session) {
        state.session = {
          id: newSessionId(),
          title: question,
          level: state.level,
          createdAt: Date.now(),
          updatedAt: Date.now(),
          turns: [],
        };
      }
    }

    const session = state.sessionId;
    const levelUsed = state.level;
    const view = createAssistantMessage(question);
    const controller = new AbortController();
    state.controller = controller;
    setBusy(true);

    let finished = false;
    let failed = false;

    try {
      const resp = await fetch('/api/ask/stream', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          question,
          level: levelUsed,
          history: state.history,
        }),
        signal: controller.signal,
      });

      if (!resp.ok) {
        let message = defaultMessage(resp.status);
        let code = '';
        try {
          const payload = await resp.json();
          if (payload && payload.error && payload.error.message) {
            message = payload.error.message;
            code = payload.error.code || '';
          }
        } catch (_) {
          /* 非 JSON 错误响应，使用默认提示 */
        }
        throw new ApiError(resp.status, message, code);
      }

      await consumeSSE(resp, (event) => {
        if (event.type === 'delta') {
          view.append(event.text || '');
        } else if (event.type === 'done') {
          finished = true;
          view.finish({ elapsedMs: event.elapsed_ms ?? null });
          refreshStats();
        } else if (event.type === 'error') {
          finished = true;
          failed = true;
          view.finish({
            error: event.message || 'AI 回答生成失败，请稍后重试。',
          });
        }
      });

      if (!finished) {
        if (view.raw.trim()) {
          finished = true;
          view.finish({});
        } else {
          throw new ApiError(0, '连接中断了，请检查网络后重试。');
        }
      }
    } catch (err) {
      if (err && err.name === 'AbortError') {
        view.finish({ note: '已停止生成' });
      } else {
        failed = true;
        let message = '出了点小问题，请稍后重试。';
        if (err instanceof ApiError) {
          message = err.message;
        } else if (err instanceof TypeError) {
          message = '网络连接失败，请检查网络后重试。';
        }
        view.finish({ error: message });
      }
    } finally {
      if (state.sessionId === session) {
        state.controller = null;
        setBusy(false);
        const answer = view.raw.trim();
        if (!failed || answer) {
          recordTurn(question, answer);
        }
        if (answer && state.session) {
          state.session.turns.push({ q: question, a: answer, ms: view.elapsedMs });
          state.session.level = levelUsed;
          state.session.updatedAt = Date.now();
          persistCurrentSession();
          if (!els.historyPanel.hidden) renderHistoryList();
        }
        updateJump();
        if (!failed && finished) {
          els.input.focus();
        }
      }
    }
  }

  // ---------------- 输入框 ----------------
  function autoGrow() {
    const el = els.input;
    el.style.height = 'auto';
    const next = Math.min(el.scrollHeight, 200);
    el.style.height = `${Math.max(next, 34)}px`;
  }

  function updateCounter() {
    const len = els.input.value.length;
    els.counter.textContent = `${len} / ${state.maxChars}`;
    els.counter.classList.toggle('is-warn', len > state.maxChars * 0.9);
  }

  function renderLevelHint() {
    if (!els.levelHint) return;
    const info = LEVEL_HINTS[state.level] || LEVEL_HINTS[3];
    els.levelHint.innerHTML = `<b>${escapeHtml(info.title)}</b> — ${escapeHtml(info.text)}`;
  }

  function setLevel(level) {
    state.level = level;
    document.querySelectorAll('.level').forEach((btn) => {
      const active = Number(btn.dataset.level) === level;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-checked', active ? 'true' : 'false');
    });
    renderLevelHint();
  }

  // ---------------- 状态灯 ----------------
  function setStatus(stateName, text) {
    els.status.dataset.state = stateName;
    els.statusText.textContent = text;
  }

  function applyStatus(data) {
    if (data.limits && Number.isFinite(data.limits.max_question_chars)) {
      state.maxChars = data.limits.max_question_chars;
      els.input.maxLength = state.maxChars;
      updateCounter();
    }
    const labels = { llama: 'llama.cpp', transformers: 'transformers', api: '云端 API' };
    const backend = labels[data.backend] || '';
    if (data.ready) {
      setStatus('ok', backend ? `模型就绪 · ${backend}` : '模型就绪');
    } else if (data.error) {
      setStatus('error', '模型暂不可用');
    } else if (data.loading) {
      setStatus('loading', '模型加载中…');
    } else {
      setStatus('loading', '模型启动中…');
    }
  }

  let statusTimer = null;
  async function refreshStatus() {
    clearTimeout(statusTimer);
    let delay = 30000;
    try {
      const resp = await fetch('/api/status', { cache: 'no-store' });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const data = await resp.json();
      applyStatus(data);
      if (!data.ready) delay = data.error ? 10000 : 2000;
    } catch (_) {
      setStatus('offline', '服务连接失败');
      delay = 5000;
    }
    statusTimer = setTimeout(refreshStatus, delay);
  }

  // ---------------- 全网累计解题次数 ----------------
  function renderStats(total) {
    if (!els.siteStats || !els.solveTotal) return;
    const n = Number(total);
    if (!Number.isFinite(n) || n < 0) return;
    els.solveTotal.textContent = Math.floor(n).toLocaleString('zh-CN');
    els.siteStats.hidden = false;
  }

  async function refreshStats() {
    try {
      const resp = await fetch('/api/stats', { cache: 'no-store' });
      if (!resp.ok) return;
      const data = await resp.json();
      renderStats(data.solve_total);
    } catch (_) {
      /* 计数仅作展示，失败静默 */
    }
  }

  // ---------------- 新对话 ----------------
  function resetConversation(options = {}) {
    const { focus = true } = options;
    if (state.controller) {
      try {
        state.controller.abort();
      } catch (_) {
        /* 忽略 */
      }
    }
    state.sessionId += 1;
    state.controller = null;
    state.history = [];
    state.session = null;
    setBusy(false);
    hideNotice();
    els.chat.querySelectorAll('.msg').forEach((node) => node.remove());
    els.app.classList.add('is-home');
    els.input.value = '';
    autoGrow();
    updateCounter();
    els.chat.scrollTop = 0;
    updateJump();
    if (focus) els.input.focus();
  }

  // ---------------- 事件绑定 ----------------
  function bindEvents() {
    if (window.TipoTheme) window.TipoTheme.refresh();
    if (els.themeBtn && window.TipoTheme) {
      els.themeBtn.addEventListener('click', (e) => {
        const rect = els.themeBtn.getBoundingClientRect();
        // 键盘触发（detail === 0）没有鼠标坐标，从按钮中心扩散
        const keyboard = e.detail === 0;
        const x = keyboard ? rect.left + rect.width / 2 : e.clientX;
        const y = keyboard ? rect.top + rect.height / 2 : e.clientY;
        window.TipoTheme.toggle({ x, y });
      });
    }

    els.form.addEventListener('submit', (e) => {
      e.preventDefault();
      submitQuestion();
    });

    els.input.addEventListener('input', () => {
      autoGrow();
      updateCounter();
    });

    els.input.addEventListener('keydown', (e) => {
      if (e.key !== 'Enter') return;
      if (e.shiftKey || e.isComposing || e.keyCode === 229) return;
      e.preventDefault();
      submitQuestion();
    });

    els.stopBtn.addEventListener('click', stopGeneration);

    els.newChat.addEventListener('click', () => {
      closeHistory();
      resetConversation();
    });

    document.querySelectorAll('.level').forEach((btn) => {
      btn.addEventListener('click', () => setLevel(Number(btn.dataset.level)));
    });

    document.querySelectorAll('.sample').forEach((btn) => {
      btn.addEventListener('click', () => {
        const sample = btn.dataset.sample || '';
        els.input.value = sample;
        autoGrow();
        updateCounter();
        submitQuestion();
      });
    });

    if (els.jumpBottom) {
      els.jumpBottom.addEventListener('click', () => {
        els.chat.scrollTop = els.chat.scrollHeight;
        updateJump();
      });
    }

    els.chat.addEventListener('scroll', updateJump, { passive: true });

    if (els.historyBtn && els.historyPanel) {
      els.historyBtn.addEventListener('click', () => toggleHistory());
      els.historyClear.addEventListener('click', () => {
        if (!clearConfirm) {
          clearConfirm = true;
          els.historyClear.classList.add('is-confirm');
          els.historyClear.textContent = '再点一次确认';
          clearTimer = setTimeout(resetHistoryClear, 4000);
          return;
        }
        try {
          localStorage.removeItem(HISTORY_KEY);
        } catch (_) {
          /* 忽略 */
        }
        resetHistoryClear();
        renderHistoryList();
      });
      document.addEventListener('pointerdown', (e) => {
        if (els.historyPanel.hidden) return;
        if (els.historyPanel.contains(e.target) || els.historyBtn.contains(e.target)) return;
        closeHistory();
      });
      document.addEventListener('keydown', (e) => {
        if (e.key === 'Escape' && !els.historyPanel.hidden) closeHistory();
      });
    }
  }

  // ---------------- 启动 ----------------
  bindEvents();
  autoGrow();
  updateCounter();
  renderLevelHint();
  refreshStatus();
  refreshStats();
  if (window.matchMedia && window.matchMedia('(pointer: fine)').matches) {
    els.input.focus({ preventScroll: true }); // 桌面端像 Google 首页一样直接可输入
  }
})();
