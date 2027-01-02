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
  };

  const state = {
    level: 3,
    maxChars: 1500,
    busy: false,
    controller: null,
    history: [], // [{role, content}]，最多最近 3 轮
    sessionId: 0,
  };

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
    // x^2 / x^{2} → 上标数字
    s = s.replace(/\^\{?(-?\d+)\}?/g, (m, digits) =>
      digits.split('').map((ch) => SUPERSCRIPT[ch] || ch).join('')
    );
    return s;
  }

  function renderAnswer(text) {
    const escaped = escapeHtml(text);
    const lines = escaped.split('\n');
    return lines
      .map((line) => {
        const isAnswer = /^\s*答案\s*[:：]/.test(line);
        const isStep = /^\s*\d+\s*[.、]/.test(line);
        let html = line
          .replace(
            /^(\s*)(教材依据|教材知识点|二级结论|易错与质疑点|易错点|质疑点|思路|解析|复核|答案|知识点|注意|提示|总结|解|证明)(\s*[:：])/,
            '$1<span class="label">$2$3</span>'
          )
          .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
          .replace(
            /(^|[^\\])\$([^$\n]+?)\$/g,
            (m, prefix, expr) => `${prefix}<span class="math">${prettyMath(expr)}</span>`
          );
        if (!line.trim()) return '<div class="line gap"></div>';
        if (isAnswer) return `<div class="line answer">${html}</div>`;
        if (isStep) return `<div class="line step">${html}</div>`;
        return `<div class="line">${html}</div>`;
      })
      .join('');
  }

  // 给每个编号步骤加「追问这一步」按钮（流式结束后调用，避免反复重建）
  function decorateSteps(content) {
    content.querySelectorAll('.line.step').forEach((line) => {
      if (line.querySelector('.step-ask')) return;
      const match = (line.textContent || '').match(/^\s*(\d+)\s*[.、]\s*(.*)$/);
      if (!match) return;
      const stepNo = match[1];
      const fullText = (match[2] || '').replace(/\s+/g, ' ').trim();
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
      line.appendChild(btn);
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

  function createAssistantMessage(question) {
    const row = document.createElement('div');
    row.className = 'msg assistant streaming';
    row.innerHTML = [
      '<div class="avatar" aria-hidden="true"><img src="/assets/logo-mark.png" alt="" width="28" height="28"></div>',
      '<div class="msg-main">',
      '  <div class="bubble">',
      '    <div class="typing" role="status">',
      '      <span class="dots" aria-hidden="true"><i></i><i></i><i></i></span>',
      '      <span class="typing-text">正在思考，马上开始解答…</span>',
      '    </div>',
      '    <div class="content"></div>',
      '  </div>',
      '  <div class="msg-meta">',
      '    <span class="meta-info"></span>',
      '    <button type="button" class="copy" hidden>复制</button>',
      '  </div>',
      '</div>',
    ].join('');
    els.chat.appendChild(row);
    scrollBottom(true);

    const content = row.querySelector('.content');
    const typing = row.querySelector('.typing');
    const metaInfo = row.querySelector('.meta-info');
    const copyBtn = row.querySelector('.copy');
    const t0 = performance.now();
    let raw = '';

    const ticker = setInterval(() => {
      if (!row.classList.contains('streaming')) return;
      const secs = ((performance.now() - t0) / 1000).toFixed(1);
      if (!raw) {
        metaInfo.textContent = `思考中 · ${secs}s（老师正在推理，请稍候）`;
      } else {
        metaInfo.textContent = `生成中 · ${secs}s`;
      }
    }, 100);

    const view = {
      row,
      question,
      get raw() {
        return raw;
      },
      append(delta) {
        raw += delta;
        typing.hidden = true;
        content.innerHTML = renderAnswer(raw);
        scrollBottom();
      },
      finish({ error = '', note = '', canRetry = false, elapsedMs = null } = {}) {
        clearInterval(ticker);
        row.classList.remove('streaming');
        typing.hidden = true;
        const secs = ((elapsedMs ?? performance.now() - t0) / 1000).toFixed(1);

        if (error) {
          row.classList.add('has-error');
          if (!raw) {
            content.innerHTML = '';
            const box = document.createElement('div');
            box.className = 'error-box';
            const msg = document.createElement('p');
            msg.textContent = error;
            box.appendChild(msg);
            if (canRetry) {
              const btn = document.createElement('button');
              btn.type = 'button';
              btn.className = 'retry';
              btn.textContent = '重试';
              btn.addEventListener('click', () => {
                row.remove();
                submitQuestion(question, { fromRetry: true });
              });
              box.appendChild(btn);
            }
            content.appendChild(box);
          } else {
            const tip = document.createElement('div');
            tip.className = 'inline-error';
            tip.textContent = error;
            content.appendChild(tip);
          }
          metaInfo.textContent = `未完成 · ${secs}s`;
          scrollBottom();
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
          copyBtn.addEventListener('click', async () => {
            try {
              await navigator.clipboard.writeText(raw);
              copyBtn.textContent = '已复制';
            } catch (_) {
              copyBtn.textContent = '复制失败';
            }
            setTimeout(() => {
              copyBtn.textContent = '复制';
            }, 1600);
          });
        }
        scrollBottom();
      },
    };
    return view;
  }

  // ---------------- 历史记录 ----------------
  function recordTurn(question, answer) {
    if (!answer || !answer.trim()) return;
    state.history.push({ role: 'user', content: question });
    state.history.push({ role: 'assistant', content: answer.trim() });
    state.history = state.history.slice(-6);
    while (state.history.length && state.history[0].role !== 'user') {
      state.history.shift();
    }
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
    }

    const session = state.sessionId;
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
          level: state.level,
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
            canRetry: !view.raw,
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
        view.finish({ error: message, canRetry: !view.raw });
      }
    } finally {
      if (state.sessionId === session) {
        state.controller = null;
        setBusy(false);
        if (!failed || view.raw.trim()) {
          recordTurn(question, view.raw);
        }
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

  function setLevel(level) {
    state.level = level;
    document.querySelectorAll('.level').forEach((btn) => {
      const active = Number(btn.dataset.level) === level;
      btn.classList.toggle('is-active', active);
      btn.setAttribute('aria-checked', active ? 'true' : 'false');
    });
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
  function resetConversation() {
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
    setBusy(false);
    hideNotice();
    els.chat.querySelectorAll('.msg').forEach((node) => node.remove());
    els.app.classList.add('is-home');
    els.input.value = '';
    autoGrow();
    updateCounter();
    els.chat.scrollTop = 0;
    els.input.focus();
  }

  // ---------------- 事件绑定 ----------------
  function bindEvents() {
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

    els.stopBtn.addEventListener('click', () => {
      if (state.controller) {
        try {
          state.controller.abort();
        } catch (_) {
          /* 忽略 */
        }
      }
    });

    els.newChat.addEventListener('click', resetConversation);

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
  }

  // ---------------- 启动 ----------------
  bindEvents();
  autoGrow();
  updateCounter();
  refreshStatus();
  refreshStats();
  if (window.matchMedia && window.matchMedia('(pointer: fine)').matches) {
    els.input.focus({ preventScroll: true }); // 桌面端像 Google 首页一样直接可输入
  }
})();
