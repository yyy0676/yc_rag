(() => {
  'use strict';

  const $ = (selector, root = document) => root.querySelector(selector);
  const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));
  const CHAT_KEY = 'yc_rag_chat_v1';
  const SCOPE_KEY = 'yc_rag_chat_scope_v1';
  const MDN_SAMPLE = 'https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API';

  const ICONS = {
    alert: '<path d="M12 4 3.5 19h17L12 4Z"/><path d="M12 10v4M12 17v.1"/>',
    check: '<path d="m5 12 4.5 4.5L19 7"/>',
    close: '<path d="M6 6l12 12M18 6 6 18"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    trash: '<path d="M4 7h16M9 7V4h6v3M7 7l.8 13h8.4L17 7M10 11v5M14 11v5"/>',
    download: '<path d="M12 4v11M8 11l4 4 4-4M5 20h14"/>',
    upload: '<path d="M12 16V5M8 9l4-4 4 4M5 20h14"/>',
    refresh: '<path d="M20 11a8 8 0 1 0-2.3 6.2M20 5v6h-6"/>',
    chevron: '<path d="m6 9 6 6 6-6"/>',
    arrow: '<path d="M7 17 17 7M8 7h9v9"/>',
    search: '<circle cx="11" cy="11" r="6.5"/><path d="m16 16 4 4"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 7.5v.2"/>',
    book: '<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5v-15Z"/><path d="M4 20.5A2.5 2.5 0 0 1 6.5 18H20v3H6.5A2.5 2.5 0 0 1 4 20.5ZM8 7.5h8M8 11h5"/>',
    spark: '<path d="M12 3.5 14.1 9l5.9.3-4.6 3.7 1.6 5.7L12 15.6l-5 3.1 1.6-5.7L4 9.3 9.9 9 12 3.5Z"/>',
    terminal: '<path d="m5 7 5 5-5 5M12 17h7"/>',
    prompt: '<path d="M7 3.5h8l4 4V20a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4.5a1 1 0 0 1 1-1Z"/><path d="M14.5 3.5V8H19M9 12h6M9 16h4"/>',
    plug: '<path d="M9 3v5M15 3v5M6.5 8h11v4.5a5.5 5.5 0 0 1-11 0V8ZM12 18v3"/>',
    link: '<path d="M10.5 13.5a4 4 0 0 0 5.7 0l2.6-2.6a4 4 0 0 0-5.7-5.7l-1.5 1.5"/><path d="M13.5 10.5a4 4 0 0 0-5.7 0l-2.6 2.6a4 4 0 0 0 5.7 5.7l1.5-1.5"/>',
    globe: '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c2.6 2.5 4 5.5 4 9s-1.4 6.5-4 9c-2.6-2.5-4-5.5-4-9s1.4-6.5 4-9Z"/>',
    file: '<path d="M7 3.5h8l4 4V20a1 1 0 0 1-1 1H7a1 1 0 0 1-1-1V4.5a1 1 0 0 1 1-1Z"/><path d="M14.5 3.5V8H19M9 12h6M9 16h4"/>',
    chat: '<path d="M20 15a3 3 0 0 1-3 3H8l-4 3V6a3 3 0 0 1 3-3h10a3 3 0 0 1 3 3v9Z"/>',
    vector: '<path d="M12 3 4 7v5c0 4.6 3.2 7.7 8 9 4.8-1.3 8-4.4 8-9V7l-8-4Z"/><path d="m9 12 2 2 4-4"/>'
  };

  const state = {
    activeView: 'chat',
    models: { models: [], active_chat_id: null, active_embedding_id: null },
    modelsLoaded: false,
    modelsError: false,
    knowledge: [],
    knowledgeLoaded: false,
    knowledgeError: false,
    skills: [],
    skillErrors: [],
    skillsLoaded: false,
    mcp: [],
    mcpLoaded: false,
    chat: [],
    sending: false,
    chatScope: 'all',
    slash: { open: false, active: 0, items: [] },
    modalResolve: null
  };

  function escapeHtml(value) {
    return String(value ?? '').replace(/[&<>"']/g, (ch) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  }

  function icon(name, extraClass = '') {
    return `<svg class="icon ${extraClass}" viewBox="0 0 24 24" fill="none" aria-hidden="true" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">${ICONS[name] || ''}</svg>`;
  }

  function safeUrl(value) {
    if (!value) return '';
    try {
      const parsed = new URL(String(value), window.location.origin);
      return parsed.protocol === 'http:' || parsed.protocol === 'https:' ? parsed.href : '';
    } catch (error) {
      return '';
    }
  }

  function formatDate(value) {
    if (!value) return '—';
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return String(value);
    const pad = (part) => String(part).padStart(2, '0');
    return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
  }

  function formatNumber(value) {
    const numeric = Number(value || 0);
    return Number.isFinite(numeric) ? numeric.toLocaleString('zh-CN') : '0';
  }

  async function api(path, options = {}) {
    const method = options.method || 'GET';
    const init = { method, headers: { Accept: 'application/json', ...(options.headers || {}) } };
    if (options.body !== undefined) {
      if (options.body instanceof FormData) {
        init.body = options.body;
      } else {
        init.headers['Content-Type'] = 'application/json';
        init.body = JSON.stringify(options.body);
      }
    }
    let response;
    try {
      response = await fetch(path, init);
    } catch (error) {
      throw new Error('无法连接本地服务，请确认 YC-RAG 仍在运行。');
    }
    const text = await response.text();
    let data = null;
    if (text) {
      try {
        data = JSON.parse(text);
      } catch (error) {
        data = null;
      }
    }
    if (!response.ok) {
      const message = data && typeof data.error === 'string' ? data.error : `请求失败（HTTP ${response.status}）`;
      throw new Error(message);
    }
    if (data === null) {
      throw new Error('服务返回了无法解析的数据。');
    }
    return data;
  }

  function toast(message, type = 'success', duration) {
    const root = $('#toast-root');
    if (!root) return;
    const element = document.createElement('div');
    const iconName = type === 'success' ? 'check' : (type === 'info' ? 'info' : 'alert');
    element.className = `toast ${type}`;
    element.innerHTML = `${icon(iconName)}<span>${escapeHtml(message)}</span>`;
    root.appendChild(element);
    const timeout = duration ?? (type === 'error' ? 6500 : 4200);
    window.setTimeout(() => {
      element.classList.add('hide');
      window.setTimeout(() => element.remove(), 240);
    }, timeout);
  }

  function openModal({ title, subtitle = '', body, wide = false, eyebrow = 'YC-RAG' }) {
    const root = $('#modal-root');
    if (state.modalResolve) {
      const pending = state.modalResolve;
      state.modalResolve = null;
      pending(false);
    }
    root.innerHTML = `<div class="modal-card ${wide ? 'modal-wide' : ''}" role="dialog" aria-modal="true" aria-labelledby="modal-title">
      <div class="modal-head">
        <div>
          <p class="eyebrow">${escapeHtml(eyebrow)}</p>
          <h2 id="modal-title">${escapeHtml(title)}</h2>
          ${subtitle ? `<p>${escapeHtml(subtitle)}</p>` : ''}
        </div>
        <button type="button" class="icon-btn" data-modal-close aria-label="关闭">${icon('close')}</button>
      </div>
      <div class="modal-body" id="modal-body">${body}</div>
    </div>`;
    root.hidden = false;
    document.body.style.overflow = 'hidden';
    const focusTarget = root.querySelector('input:not([type="hidden"]):not([type="checkbox"]), textarea, select');
    if (focusTarget) window.setTimeout(() => focusTarget.focus(), 30);
  }

  function closeModal() {
    const root = $('#modal-root');
    if (!root || root.hidden) return;
    root.hidden = true;
    root.innerHTML = '';
    document.body.style.overflow = '';
    const resolver = state.modalResolve;
    state.modalResolve = null;
    if (resolver) resolver(false);
  }

  function confirmDialog({ title, message, confirmText = '删除', cancelText = '取消', danger = true }) {
    return new Promise((resolve) => {
      openModal({
        title,
        eyebrow: '请确认',
        body: `<p class="confirm-message">${escapeHtml(message).replace(/\n/g, '<br>')}</p>
          <div class="modal-actions">
            <button type="button" class="btn btn-ghost" id="confirm-cancel">${escapeHtml(cancelText)}</button>
            <button type="button" class="btn ${danger ? 'btn-danger' : 'btn-primary'}" id="confirm-ok">${escapeHtml(confirmText)}</button>
          </div>`
      });
      state.modalResolve = resolve;
      $('#confirm-cancel').addEventListener('click', () => {
        const pending = state.modalResolve;
        state.modalResolve = null;
        closeModal();
        if (pending) pending(false);
      });
      $('#confirm-ok').addEventListener('click', () => {
        const pending = state.modalResolve;
        state.modalResolve = null;
        closeModal();
        if (pending) pending(true);
      });
    });
  }

  function errorState(title, message, retryKey) {
    return `<div class="error-state"><strong>${escapeHtml(title)}</strong><div>${escapeHtml(message)}</div>${retryKey ? `<button type="button" class="btn btn-ghost btn-sm" data-retry="${escapeHtml(retryKey)}">${icon('refresh')}重试</button>` : ''}</div>`;
  }

  async function uploadZipFile(file, endpoint, onSuccess) {
    if (!file) return;
    const formData = new FormData();
    formData.append('file', file, file.name);
    toast(`正在处理 ${file.name}…`, 'info', 2400);
    try {
      const data = await api(endpoint, { method: 'POST', body: formData });
      await onSuccess(data);
    } catch (error) {
      toast(error.message || '上传失败', 'error', 7500);
    }
  }

  function inlineMarkdown(raw) {
    const codeTokens = [];
    let working = String(raw ?? '');
    working = working.replace(/`([^`\n]+)`/g, (match, content) => {
      codeTokens.push(`<code>${escapeHtml(content)}</code>`);
      return `\u0001${codeTokens.length - 1}\u0001`;
    });
    let result = escapeHtml(working);
    result = result.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    result = result.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>');
    result = result.replace(/\u0001(\d+)\u0001/g, (match, index) => codeTokens[Number(index)] || '');
    return result;
  }

  function renderMarkdown(rawText) {
    const raw = String(rawText ?? '').replace(/\r\n/g, '\n');
    const codeBlocks = [];
    const withoutFences = raw.replace(/```[^\n`]*\n?([\s\S]*?)```/g, (match, code) => {
      codeBlocks.push(code.replace(/\n$/, ''));
      return `\n\u0002CODE${codeBlocks.length - 1}\u0002\n`;
    });
    const lines = withoutFences.split('\n');
    const html = [];
    let paragraph = [];
    let listType = '';

    const flushParagraph = () => {
      if (!paragraph.length) return;
      const content = paragraph.join(' ').trim();
      paragraph = [];
      if (content) html.push(`<p>${inlineMarkdown(content)}</p>`);
    };
    const closeList = () => {
      if (!listType) return;
      html.push(listType === 'ol' ? '</ol>' : '</ul>');
      listType = '';
    };
    const openList = (type) => {
      if (listType === type) return;
      closeList();
      listType = type;
      html.push(type === 'ol' ? '<ol>' : '<ul>');
    };

    for (const line of lines) {
      const trimmed = line.trim();
      const codeMatch = trimmed.match(/^\u0002CODE(\d+)\u0002$/);
      if (codeMatch) {
        flushParagraph();
        closeList();
        html.push(`<pre><code>${escapeHtml(codeBlocks[Number(codeMatch[1])] || '')}</code></pre>`);
        continue;
      }
      if (!trimmed) {
        flushParagraph();
        closeList();
        continue;
      }
      const headingMatch = trimmed.match(/^(#{1,6})\s+(.+)$/);
      if (headingMatch) {
        flushParagraph();
        closeList();
        const level = Math.min(6, Math.max(3, headingMatch[1].length + 2));
        html.push(`<h${level}>${inlineMarkdown(headingMatch[2])}</h${level}>`);
        continue;
      }
      if (/^(-{3,}|\*{3,}|_{3,})$/.test(trimmed)) {
        flushParagraph();
        closeList();
        html.push('<hr>');
        continue;
      }
      const unordered = trimmed.match(/^[-*+]\s+(.+)$/);
      if (unordered) {
        flushParagraph();
        openList('ul');
        html.push(`<li>${inlineMarkdown(unordered[1])}</li>`);
        continue;
      }
      const ordered = trimmed.match(/^\d+[.)]\s+(.+)$/);
      if (ordered) {
        flushParagraph();
        openList('ol');
        html.push(`<li>${inlineMarkdown(ordered[1])}</li>`);
        continue;
      }
      if (trimmed.startsWith('>')) {
        flushParagraph();
        closeList();
        html.push(`<blockquote>${inlineMarkdown(trimmed.replace(/^>\s?/, ''))}</blockquote>`);
        continue;
      }
      closeList();
      paragraph.push(trimmed);
    }
    flushParagraph();
    closeList();
    return html.join('');
  }

  function getActiveModel(kind) {
    const activeId = kind === 'chat' ? state.models.active_chat_id : state.models.active_embedding_id;
    return state.models.models.find((model) => model.id === activeId && model.kind === kind) || null;
  }

  function normalizeTrace(call) {
    if (!call || typeof call !== 'object') return { name: 'unknown', arguments: {}, result: '', error: null, round: 0 };
    return {
      name: String(call.name || 'unknown'),
      arguments: call.arguments && typeof call.arguments === 'object' ? call.arguments : {},
      result: typeof call.result === 'string' ? call.result : (call.result === undefined ? '' : String(call.result)),
      error: call.error ? String(call.error) : null,
      round: Number(call.round || 0)
    };
  }

  function normalizeAssistantMessage(data) {
    const message = {
      role: 'assistant',
      content: typeof data.answer === 'string' ? data.answer : (typeof data.content === 'string' ? data.content : '')
    };
    if (Array.isArray(data.sources)) {
      message.sources = data.sources.filter((item) => item && typeof item === 'object').map((item) => ({
        chunk_id: String(item.chunk_id || ''),
        index_id: String(item.index_id || ''),
        index_title: String(item.index_title || ''),
        url: String(item.url || ''),
        heading: String(item.heading || ''),
        snippet: String(item.snippet || '')
      }));
    }
    if (Array.isArray(data.tool_calls)) {
      message.tool_calls = data.tool_calls.map(normalizeTrace);
    }
    if (Array.isArray(data.warnings)) {
      message.warnings = data.warnings.filter((item) => typeof item === 'string');
    }
    if (data.skill && typeof data.skill === 'object') {
      message.skill = { slash: String(data.skill.slash || ''), name: String(data.skill.name || ''), kind: String(data.skill.kind || '') };
    }
    if (data.error) message.error = true;
    return message;
  }

  function normalizeStoredMessage(item) {
    if (!item || typeof item !== 'object') return null;
    if (item.role === 'user') {
      return typeof item.content === 'string' ? { role: 'user', content: item.content } : null;
    }
    if (item.role === 'assistant') {
      if (item.error) {
        return { role: 'assistant', content: String(item.content || '请求失败'), error: true };
      }
      return normalizeAssistantMessage(item);
    }
    return null;
  }

  function loadChatFromStorage() {
    try {
      const raw = window.localStorage.getItem(CHAT_KEY);
      if (!raw) return;
      const parsed = JSON.parse(raw);
      if (Array.isArray(parsed)) {
        state.chat = parsed.map(normalizeStoredMessage).filter(Boolean).slice(-80);
      }
    } catch (error) {
      state.chat = [];
    }
  }

  function saveChat() {
    try {
      window.localStorage.setItem(CHAT_KEY, JSON.stringify(state.chat.slice(-80)));
    } catch (error) {
      return;
    }
  }

  function renderSources(sources) {
    if (!Array.isArray(sources) || !sources.length) return '';
    const cards = sources.map((source) => {
      const url = safeUrl(source.url);
      const title = escapeHtml(source.index_title || '知识库');
      const heading = source.heading ? `<div class="source-heading">${escapeHtml(source.heading)}</div>` : '';
      const snippet = source.snippet ? `<p class="source-snippet">${escapeHtml(source.snippet)}</p>` : '';
      const top = `<div class="source-card-top"><span class="source-index-title">${title}</span>${url ? icon('arrow', 'source-arrow') : ''}</div>`;
      if (url) {
        return `<a class="source-card" href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer" title="${escapeHtml(source.url)}">${top}${heading}${snippet}</a>`;
      }
      return `<div class="source-card">${top}${heading}${snippet}</div>`;
    }).join('');
    return `<div class="sources-block"><div class="sources-heading">${icon('book')}参考来源<span class="sources-count">${sources.length}</span></div><div class="sources-grid">${cards}</div></div>`;
  }

  function renderToolTrace(calls) {
    if (!Array.isArray(calls) || !calls.length) return '';
    const steps = calls.map((rawCall, index) => {
      const call = normalizeTrace(rawCall);
      let prettyArguments = '{}';
      try {
        prettyArguments = JSON.stringify(call.arguments ?? {}, null, 2);
      } catch (error) {
        prettyArguments = String(call.arguments);
      }
      return `<div class="trace-step">
        <div class="trace-step-head">
          <span class="trace-step-index">步骤 ${index + 1}</span>
          <span class="trace-tool-name">${escapeHtml(call.name)}</span>
          ${call.error ? '<span class="trace-failed">执行失败</span>' : ''}
        </div>
        <div class="trace-label">调用参数</div>
        <pre class="trace-pre">${escapeHtml(prettyArguments)}</pre>
        ${call.error ? `<div class="trace-label">错误信息</div><pre class="trace-pre trace-error">${escapeHtml(call.error)}</pre>` : ''}
        ${call.result ? `<div class="trace-label">返回结果</div><pre class="trace-pre">${escapeHtml(call.result)}</pre>` : ''}
      </div>`;
    }).join('');
    return `<details class="tool-trace"><summary>${icon('terminal')}<span>工具调用过程</span><span class="trace-count">${calls.length} 步</span>${icon('chevron', 'trace-chevron')}</summary><div class="trace-body">${steps}</div></details>`;
  }

  function renderMessage(message) {
    if (message.role === 'user') {
      return `<div class="message user"><div class="message-bubble">${escapeHtml(message.content || '')}</div></div>`;
    }
    const badge = message.skill && message.skill.slash
      ? `<span class="skill-badge">${icon('spark')}来自技能 ${escapeHtml(message.skill.slash)}</span>`
      : '<span>YC-RAG</span>';
    const warnings = Array.isArray(message.warnings) && message.warnings.length
      ? `<div class="message-warnings">${message.warnings.map((warning) => `<div class="warning-line">${icon('alert')}<span>${escapeHtml(warning)}</span></div>`).join('')}</div>`
      : '';
    const markdown = message.error
      ? `<div class="md-content"><p>${escapeHtml(message.content || '请求失败，请稍后重试。')}</p></div>`
      : `<div class="md-content">${renderMarkdown(message.content || '')}</div>`;
    return `<div class="message assistant ${message.error ? 'error' : ''}">
      <div class="message-avatar">Y</div>
      <div class="message-bubble">
        <div class="message-role">${badge}</div>
        ${markdown}
        ${warnings}
        ${renderToolTrace(message.tool_calls)}
        ${renderSources(message.sources)}
      </div>
    </div>`;
  }

  function renderWelcome() {
    const chat = getActiveModel('chat');
    const chatReady = Boolean(chat && chat.has_api_key);
    const enabledCount = state.knowledge.filter((item) => item.enabled).length;
    let note;
    if (state.modelsError || state.knowledgeError) {
      note = '<span class="warn-text">无法读取本地服务状态，请确认服务仍在运行。</span>';
    } else if (!state.modelsLoaded || !state.knowledgeLoaded) {
      note = '<span>正在检查模型与知识库…</span>';
    } else if (!chatReady) {
      note = `<span class="warn-text">${chat ? '对话模型还未填写 API Key。' : '还没有配置对话模型。'}</span><button type="button" class="link-btn" data-goto="models">去模型设置</button>`;
    } else if (!enabledCount) {
      note = `<span>还没有启用的知识库，先添加一份资料效果更好。</span><button type="button" class="link-btn" data-goto="knowledge">添加知识</button>`;
    } else {
      note = `<strong>${escapeHtml(chat.display_name || chat.model)}</strong><span>已就绪</span><span>·</span><span>${enabledCount} 个知识库参与检索</span>`;
    }
    return `<div class="chat-welcome">
      <div class="welcome-mark">${icon('spark')}</div>
      <p class="eyebrow">LOCAL-FIRST · KNOWLEDGE ASSISTANT</p>
      <h2>今天想从哪份资料开始？</h2>
      <p>直接提问，YC-RAG 会先在启用的知识库里检索，再带着出处回答。输入 <code>/</code> 可以点名一个技能来干活。</p>
      <div class="welcome-grid">
        <button type="button" class="prompt-card" data-prompt="请用三句话总结我知识库里的核心内容，并标注出处。">
          <span class="prompt-icon">${icon('book')}</span>
          <strong>梳理知识库</strong>
          <small>用三句话总结核心内容</small>
        </button>
        <button type="button" class="prompt-card" data-prompt="请解释我知识库里的关键概念，并附上出处链接。">
          <span class="prompt-icon">${icon('search')}</span>
          <strong>查一个概念</strong>
          <small>解释关键概念并给出处</small>
        </button>
        <button type="button" class="prompt-card" data-prompt="/echo 你好，测试一下技能">
          <span class="prompt-icon">${icon('terminal')}</span>
          <strong>试一个技能</strong>
          <small>用 /echo 测试技能执行</small>
        </button>
      </div>
      <div class="welcome-note">${note}</div>
    </div>`;
  }

  function renderTypingIndicator() {
    return `<div class="message assistant typing-message">
      <div class="message-avatar">Y</div>
      <div class="typing-bubble"><span class="typing-dots"><i></i><i></i><i></i></span><span>正在检索资料并思考…</span></div>
    </div>`;
  }

  function scrollChatToBottom() {
    const box = $('#chat-messages');
    if (box) box.scrollTop = box.scrollHeight;
  }

  function renderChat() {
    const container = $('#chat-messages');
    if (!container) return;
    if (!state.chat.length) {
      container.innerHTML = renderWelcome();
    } else {
      container.innerHTML = state.chat.map(renderMessage).join('') + (state.sending ? renderTypingIndicator() : '');
    }
    window.requestAnimationFrame(scrollChatToBottom);
  }

  function updateComposerState() {
    const button = $('#chat-send');
    const label = $('#chat-send-label');
    if (button) {
      button.disabled = state.sending;
      button.classList.toggle('is-sending', state.sending);
    }
    if (label) label.textContent = state.sending ? '生成中' : '发送';
    const status = $('#composer-status');
    if (status) status.textContent = state.sending ? '正在检索资料并生成回答…' : '';
    const clear = $('#chat-clear-btn');
    if (clear) clear.disabled = state.sending;
  }

  function updateChatToolbar() {
    const chat = getActiveModel('chat');
    const embedding = getActiveModel('embedding');
    const chip = $('#chat-model-chip');
    const chipText = $('#chat-model-chip-text');
    const sideChat = $('#side-chat-model');
    const sideEmbedding = $('#side-embedding-model');
    const embedText = $('#chat-embedding-chip-text');
    if (!chip) return;
    if (state.modelsError && !state.modelsLoaded) {
      chip.classList.add('warn');
      chipText.textContent = '无法读取模型配置';
      if (sideChat) sideChat.textContent = '加载失败';
      if (sideEmbedding) sideEmbedding.textContent = '加载失败';
      if (embedText) embedText.textContent = '向量：—';
    } else if (!state.modelsLoaded) {
      chipText.textContent = '检查模型…';
    } else {
      const ready = Boolean(chat && chat.has_api_key);
      chip.classList.toggle('warn', !ready);
      chipText.textContent = chat
        ? (chat.has_api_key ? `${chat.display_name || chat.model} · ${chat.model}` : `${chat.display_name || chat.model} · 缺少 API Key`)
        : '未配置对话模型 · 去设置';
      if (sideChat) {
        sideChat.textContent = chat ? (chat.has_api_key ? (chat.display_name || chat.model) : `${chat.display_name || chat.model}（缺 Key）`) : '未配置';
        sideChat.style.color = ready ? '' : '#f0c88d';
      }
      if (sideEmbedding) {
        sideEmbedding.textContent = embedding ? (embedding.display_name || embedding.model) : '未启用';
        sideEmbedding.style.color = '';
      }
      if (embedText) {
        embedText.textContent = embedding
          ? (embedding.has_api_key ? `向量：${embedding.display_name || embedding.model}` : `向量：${embedding.display_name || embedding.model}（缺 Key，仅关键词）`)
          : '向量：仅关键词';
      }
    }
    const scope = $('#chat-scope');
    if (scope) {
      const enabled = state.knowledge.filter((item) => item.enabled);
      if (state.chatScope !== 'all' && !enabled.some((item) => item.id === state.chatScope)) {
        state.chatScope = 'all';
      }
      if (!enabled.length) {
        scope.innerHTML = '<option value="all">暂无启用的知识库</option>';
        scope.value = 'all';
        scope.disabled = true;
      } else {
        scope.disabled = false;
        scope.innerHTML = `<option value="all">全部启用知识库（${enabled.length}）</option>` + enabled.map((item) => `<option value="${escapeHtml(item.id)}">${escapeHtml(item.title || item.id)}</option>`).join('');
        scope.value = state.chatScope;
      }
    }
    if (!state.chat.length) renderChat();
  }

  function autoResizeComposer() {
    const input = $('#chat-input');
    if (!input) return;
    input.style.height = 'auto';
    input.style.height = `${Math.min(input.scrollHeight || 27, 180)}px`;
  }

  function slashQuery() {
    const input = $('#chat-input');
    if (!input) return null;
    const value = input.value;
    if (!value.startsWith('/') || /\s/.test(value)) return null;
    return value.toLowerCase();
  }

  function renderSlashMenu() {
    const menu = $('#slash-menu');
    if (!menu) return;
    if (!state.slash.open) {
      menu.hidden = true;
      menu.innerHTML = '';
      return;
    }
    menu.hidden = false;
    if (!state.skills.some((skill) => skill.enabled)) {
      menu.innerHTML = '<div class="slash-empty">暂无已启用的技能，请到 Skills 页面安装或启用。</div>';
      return;
    }
    if (!state.slash.items.length) {
      menu.innerHTML = '<div class="slash-empty">没有匹配的技能。按 Enter 发送会提示当前可用技能。</div>';
      return;
    }
    menu.innerHTML = state.slash.items.map((skill, index) => `<button type="button" class="slash-item ${index === state.slash.active ? 'active' : ''}" role="option" aria-selected="${index === state.slash.active}" data-slash-index="${index}">
      <span class="slash-code">${escapeHtml(skill.slash)}</span>
      <span class="slash-info"><strong>${escapeHtml(skill.name)}</strong><small>${escapeHtml(skill.description)}</small></span>
      <span class="slash-kind">${skill.kind === 'script' ? '脚本' : '提示词'}</span>
    </button>`).join('');
  }

  function updateSlashMenu() {
    const query = slashQuery();
    if (query === null || state.sending) {
      state.slash.open = false;
      state.slash.items = [];
      renderSlashMenu();
      return;
    }
    const enabled = state.skills.filter((skill) => skill.enabled);
    const nameQuery = query.slice(1).toLowerCase();
    state.slash.items = enabled.filter((skill) => skill.slash.toLowerCase().startsWith(query) || String(skill.name || '').toLowerCase().includes(nameQuery));
    state.slash.open = true;
    if (state.slash.active >= state.slash.items.length) state.slash.active = 0;
    renderSlashMenu();
    const active = $('#slash-menu .slash-item.active');
    if (active) active.scrollIntoView({ block: 'nearest' });
  }

  function selectSlash(index) {
    const skill = state.slash.items[index];
    if (!skill) return;
    const input = $('#chat-input');
    input.value = `${skill.slash} `;
    state.slash.open = false;
    state.slash.items = [];
    state.slash.active = 0;
    renderSlashMenu();
    autoResizeComposer();
    input.focus();
  }

  async function sendChat() {
    if (state.sending) return;
    const input = $('#chat-input');
    const text = input.value.trim();
    if (!text) {
      input.focus();
      return;
    }
    const history = state.chat
      .filter((message) => !message.error && (message.role === 'user' || message.role === 'assistant') && typeof message.content === 'string')
      .slice(-12)
      .map((message) => ({ role: message.role, content: message.content }));
    state.chat.push({ role: 'user', content: text });
    input.value = '';
    autoResizeComposer();
    state.slash.open = false;
    state.slash.items = [];
    renderSlashMenu();
    saveChat();
    state.sending = true;
    updateComposerState();
    renderChat();
    try {
      const payload = { message: text, history };
      if (state.chatScope !== 'all') {
        const enabledIds = state.knowledge.filter((item) => item.enabled).map((item) => item.id);
        if (enabledIds.includes(state.chatScope)) payload.index_ids = [state.chatScope];
      }
      const data = await api('/api/chat', { method: 'POST', body: payload });
      state.chat.push(normalizeAssistantMessage(data));
    } catch (error) {
      state.chat.push({ role: 'assistant', content: error.message || '请求失败，请稍后重试。', error: true });
    } finally {
      state.sending = false;
      saveChat();
      updateComposerState();
      renderChat();
    }
  }

  async function loadModels() {
    try {
      const data = await api('/api/models');
      state.models = {
        models: Array.isArray(data.models) ? data.models : [],
        active_chat_id: data.active_chat_id || null,
        active_embedding_id: data.active_embedding_id || null
      };
      state.modelsLoaded = true;
      state.modelsError = false;
      renderModels();
      updateChatToolbar();
      return true;
    } catch (error) {
      if (!state.modelsLoaded) state.modelsError = true;
      renderModelsLoadError(error.message);
      updateChatToolbar();
      toast(error.message, 'error');
      return false;
    }
  }

  function renderModelsLoadError(message) {
    const root = $('#model-sections');
    if (!root) return;
    root.innerHTML = errorState('无法加载模型配置', message, 'models');
  }

  function modelCard(model, active) {
    const isChat = model.kind === 'chat';
    const keyMasked = model.api_key || '未填写';
    return `<article class="model-card ${active ? 'is-active' : ''}">
      <div class="model-card-top">
        <div class="model-type-icon ${isChat ? '' : 'embedding'}">${icon(isChat ? 'chat' : 'vector')}</div>
        <div class="model-heading">
          <h3>${escapeHtml(model.display_name || '未命名模型')}${active ? '<span class="pill pill-success">当前使用</span>' : ''}</h3>
          <div class="model-id">${escapeHtml(model.model || '')}</div>
        </div>
      </div>
      <dl class="model-details">
        <div><dt>Base URL</dt><dd>${escapeHtml(model.base_url || '—')}</dd></div>
        <div><dt>API Key</dt><dd><code>${escapeHtml(keyMasked)}</code>${model.has_api_key ? '' : ' <span class="pill pill-warn">未填写</span>'}</dd></div>
      </dl>
      <div class="model-foot">
        <span class="model-test-result">尚未测试</span>
        <div class="model-actions">
          ${active ? '' : `<button type="button" class="btn btn-soft btn-sm" data-model-action="activate" data-id="${escapeHtml(model.id)}">设为当前</button>`}
          <button type="button" class="btn btn-ghost btn-sm" data-model-action="test" data-id="${escapeHtml(model.id)}">测试连接</button>
          <button type="button" class="btn btn-ghost btn-sm" data-model-action="edit" data-id="${escapeHtml(model.id)}">编辑</button>
          <button type="button" class="icon-btn" data-model-action="delete" data-id="${escapeHtml(model.id)}" aria-label="删除模型" title="删除模型">${icon('trash')}</button>
        </div>
      </div>
    </article>`;
  }

  function modelSection(kind, title, description, models, activeId) {
    const cards = models.length
      ? `<div class="model-grid">${models.map((model) => modelCard(model, activeId === model.id)).join('')}</div>`
      : `<div class="empty-inline">${icon(kind === 'chat' ? 'chat' : 'vector')}<span>还没有${kind === 'chat' ? '对话' : '嵌入'}模型。</span><button type="button" class="btn btn-soft btn-sm" data-model-add="${kind}">${icon('plus')}添加一个</button></div>`;
    return `<section class="model-section">
      <div class="model-section-head">
        <div>
          <h2>${escapeHtml(title)} <span class="section-count">${models.length}</span></h2>
          <p>${escapeHtml(description)}</p>
        </div>
        <button type="button" class="btn btn-ghost btn-sm" data-model-add="${kind}">${icon('plus')}添加${kind === 'chat' ? '对话' : '嵌入'}模型</button>
      </div>
      ${cards}
    </section>`;
  }

  function renderModels() {
    const root = $('#model-sections');
    if (!root) return;
    const chatModels = state.models.models.filter((model) => model.kind === 'chat');
    const embeddingModels = state.models.models.filter((model) => model.kind === 'embedding');
    root.innerHTML =
      modelSection('chat', '对话模型', '负责理解问题、决定是否调用工具并生成最终回答。', chatModels, state.models.active_chat_id) +
      modelSection('embedding', '嵌入模型', '负责把知识块与查询转成向量，让检索能按语义命中。', embeddingModels, state.models.active_embedding_id);
  }

  function readModelForm(model) {
    const payload = {
      display_name: $('#model-display-name').value.trim(),
      kind: $('#model-kind').value,
      base_url: $('#model-base-url').value.trim(),
      model: $('#model-model').value.trim()
    };
    if (model) payload.id = model.id;
    const key = $('#model-api-key').value.trim();
    if (key) payload.api_key = key;
    return payload;
  }

  function openModelModal(model = null, presetKind = 'chat') {
    const editing = Boolean(model);
    const kind = editing ? model.kind : (presetKind === 'embedding' ? 'embedding' : 'chat');
    const body = `<form id="model-form" autocomplete="off" novalidate>
      <div class="field-row">
        <div class="field">
          <label for="model-display-name">显示名称</label>
          <input id="model-display-name" type="text" maxlength="80" placeholder="例如：DeepSeek 对话" value="${escapeHtml(model ? model.display_name : '')}">
        </div>
        <div class="field">
          <label for="model-kind">类型</label>
          <select id="model-kind">
            <option value="chat" ${kind === 'chat' ? 'selected' : ''}>对话模型（chat）</option>
            <option value="embedding" ${kind === 'embedding' ? 'selected' : ''}>嵌入模型（embedding）</option>
          </select>
        </div>
      </div>
      <div class="field">
        <label for="model-base-url">Base URL</label>
        <input id="model-base-url" type="url" placeholder="https://api.deepseek.com/v1" value="${escapeHtml(model ? model.base_url : '')}">
        <p class="hint">填写到 <code>/v1</code> 这一级即可，YC-RAG 会自动拼接接口路径。</p>
      </div>
      <div class="field-row">
        <div class="field">
          <label for="model-model">模型名称（model）</label>
          <input id="model-model" type="text" placeholder="例如：deepseek-chat" value="${escapeHtml(model ? model.model : '')}">
        </div>
        <div class="field">
          <label for="model-api-key">API Key ${editing ? '<span class="optional">留空表示不修改</span>' : ''}</label>
          <input id="model-api-key" type="password" autocomplete="new-password" placeholder="${editing ? escapeHtml(model.has_api_key ? `当前：${model.api_key || ''}（留空不修改）` : '当前未填写') : 'sk-…'}">
        </div>
      </div>
      <label class="checkbox-row"><input type="checkbox" id="model-set-active" checked><span id="model-active-label">保存后设为当前${kind === 'chat' ? '对话' : '嵌入'}模型</span></label>
      <div id="model-modal-result" class="modal-test-result"></div>
      <div class="form-error" id="model-form-error"></div>
      <div class="modal-actions">
        <button type="button" class="btn btn-ghost" data-modal-close>取消</button>
        <button type="button" class="btn btn-soft" id="model-test-btn">${icon('refresh')}测试连接</button>
        <button type="submit" class="btn btn-primary" id="model-save-btn">保存模型</button>
      </div>
    </form>`;
    openModal({
      title: editing ? '编辑模型' : '添加模型',
      subtitle: editing ? 'API Key 留空会保持原来的 Key 不变；当前 Key：' + (model.api_key || '未填写') : '对话模型用于生成回答，嵌入模型用于把知识块转成向量。',
      body
    });
    const form = $('#model-form');
    const kindSelect = $('#model-kind');
    const activeLabel = $('#model-active-label');
    kindSelect.addEventListener('change', () => {
      activeLabel.textContent = `保存后设为当前${kindSelect.value === 'chat' ? '对话' : '嵌入'}模型`;
    });
    const showError = (message) => {
      const box = $('#model-form-error');
      box.textContent = message;
      box.classList.add('show');
    };
    $('#model-test-btn').addEventListener('click', async () => {
      const button = $('#model-test-btn');
      const box = $('#model-modal-result');
      const payload = readModelForm(model);
      if (!payload.base_url || !payload.model) {
        box.className = 'modal-test-result show bad';
        box.textContent = '请先填写 Base URL 和模型名称。';
        return;
      }
      box.className = 'modal-test-result show';
      box.textContent = '正在测试连接…';
      button.disabled = true;
      try {
        const data = await api('/api/models/test', { method: 'POST', body: payload });
        box.className = `modal-test-result show ${data.ok ? 'ok' : 'bad'}`;
        box.textContent = data.ok ? (data.message || '连接成功。') : (data.error || '连接失败。');
      } catch (error) {
        box.className = 'modal-test-result show bad';
        box.textContent = error.message || '连接失败。';
      } finally {
        button.disabled = false;
      }
    });
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const errorBox = $('#model-form-error');
      errorBox.classList.remove('show');
      const payload = readModelForm(model);
      if (!payload.display_name || !payload.base_url || !payload.model) {
        showError('请填写显示名称、Base URL 和模型名称。');
        return;
      }
      const saveButton = $('#model-save-btn');
      const shouldActivate = $('#model-set-active').checked;
      saveButton.disabled = true;
      const oldText = saveButton.textContent;
      saveButton.textContent = '保存中…';
      try {
        const data = await api('/api/models', { method: 'POST', body: payload });
        if (shouldActivate) {
          await api(`/api/models/${encodeURIComponent(data.model.id)}/activate`, { method: 'POST', body: {} });
        }
        closeModal();
        await loadModels();
        toast(shouldActivate ? '模型已保存并设为当前。' : '模型已保存。', 'success');
      } catch (error) {
        showError(error.message || '保存失败，请稍后重试。');
        saveButton.disabled = false;
        saveButton.textContent = oldText;
      }
    });
  }

  async function handleModelAction(action, id, button) {
    const model = state.models.models.find((item) => item.id === id);
    if (!model) return;
    if (action === 'activate') {
      button.disabled = true;
      try {
        await api(`/api/models/${encodeURIComponent(id)}/activate`, { method: 'POST', body: {} });
        await loadModels();
        toast(`已切换到「${model.display_name || model.model}」。`, 'success');
      } catch (error) {
        button.disabled = false;
        toast(error.message, 'error');
      }
      return;
    }
    if (action === 'test') {
      const result = button.closest('.model-card').querySelector('.model-test-result');
      button.disabled = true;
      result.textContent = '测试中…';
      result.className = 'model-test-result';
      try {
        const data = await api('/api/models/test', { method: 'POST', body: { id } });
        result.textContent = data.ok ? (data.message || '连接成功') : (data.error || '连接失败');
        result.classList.add(data.ok ? 'ok' : 'bad');
        toast(data.ok ? '连接测试通过。' : (data.error || '连接测试失败。'), data.ok ? 'success' : 'error');
      } catch (error) {
        result.textContent = error.message;
        result.classList.add('bad');
        toast(error.message, 'error');
      } finally {
        button.disabled = false;
      }
      return;
    }
    if (action === 'edit') {
      openModelModal(model, model.kind);
      return;
    }
    if (action === 'delete') {
      const confirmed = await confirmDialog({
        title: '删除这个模型配置？',
        message: `将删除「${model.display_name || model.model}」的本地配置。不会影响模型服务商那边的账号。`,
        confirmText: '删除模型'
      });
      if (!confirmed) return;
      try {
        await api(`/api/models/${encodeURIComponent(id)}`, { method: 'DELETE' });
        await loadModels();
        toast('模型配置已删除。', 'success');
      } catch (error) {
        toast(error.message, 'error');
      }
    }
  }

  async function loadKnowledge() {
    try {
      const data = await api('/api/knowledge');
      state.knowledge = Array.isArray(data.indexes) ? data.indexes : [];
      state.knowledgeLoaded = true;
      state.knowledgeError = false;
      renderKnowledge();
      updateChatToolbar();
      return true;
    } catch (error) {
      if (!state.knowledgeLoaded) state.knowledgeError = true;
      const root = $('#kb-list');
      if (root) root.innerHTML = errorState('无法加载知识库', error.message, 'knowledge');
      updateChatToolbar();
      toast(error.message, 'error');
      return false;
    }
  }

  function embeddingBadge(meta) {
    if (meta.embedding_status === 'ready' && Number(meta.embedding_dim) > 0) {
      return `<span class="pill pill-vector" title="由 ${escapeHtml(meta.embedding_model_name || '嵌入模型')} 生成">向量 · ${escapeHtml(meta.embedding_model_name || '已就绪')} · ${Number(meta.embedding_dim)} 维</span>`;
    }
    if (meta.embedding_status === 'failed') {
      return `<span class="pill pill-warn" title="${escapeHtml(meta.embedding_error || '生成向量失败')}">向量失败 · 仅关键词</span>`;
    }
    return '<span class="pill pill-neutral">仅关键词</span>';
  }

  function knowledgeCard(meta) {
    const enabled = Boolean(meta.enabled);
    const sourceTypes = { url: '网页', text: '粘贴文本', file: '文本文件' };
    const url = safeUrl(meta.url);
    const iconName = meta.source_type === 'url' ? 'globe' : (meta.source_type === 'file' ? 'file' : 'prompt');
    let sourceLine;
    if (url) {
      sourceLine = `<div class="kb-url-row"><a class="kb-url" href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer" title="${escapeHtml(meta.url)}">${escapeHtml(meta.url)}</a></div>`;
    } else if (meta.filename) {
      sourceLine = `<div class="kb-url-row"><span class="kb-url">文件：${escapeHtml(meta.filename)}</span></div>`;
    } else {
      sourceLine = '<div class="kb-url-row"><span class="kb-url">本地粘贴或上传的文本内容</span></div>';
    }
    return `<article class="kb-card ${enabled ? '' : 'is-disabled'}">
      <div class="kb-card-head">
        <div class="kb-title-row">
          <div class="kb-icon">${icon(iconName)}</div>
          <div class="kb-title-wrap">
            <h3>${escapeHtml(meta.title || meta.id)}</h3>
            <div class="kb-tags">
              <span class="pill pill-neutral">${escapeHtml(sourceTypes[meta.source_type] || '知识库')}</span>
              <span class="pill ${enabled ? 'pill-success' : 'pill-neutral'}">${enabled ? '已启用' : '已停用'}</span>
              ${embeddingBadge(meta)}
            </div>
          </div>
        </div>
      </div>
      ${sourceLine}
      <div class="kb-stats">
        <span><strong>${formatNumber(meta.chunk_count)}</strong>块</span>
        <span><strong>${formatNumber(meta.char_count)}</strong>字符</span>
      </div>
      <div class="kb-foot">
        <span class="kb-date">${formatDate(meta.created_at)}</span>
        <button type="button" class="btn btn-ghost btn-sm" data-kb-action="view" data-id="${escapeHtml(meta.id)}">${icon('book')}查看分块</button>
        <button type="button" class="btn btn-ghost btn-sm" data-kb-action="toggle" data-id="${escapeHtml(meta.id)}">${enabled ? '停用' : '启用'}</button>
        <button type="button" class="btn btn-ghost btn-sm" data-kb-action="export" data-id="${escapeHtml(meta.id)}">${icon('download')}导出</button>
        <button type="button" class="icon-btn" data-kb-action="delete" data-id="${escapeHtml(meta.id)}" aria-label="删除知识库" title="删除知识库">${icon('trash')}</button>
      </div>
    </article>`;
  }

  function renderKnowledge() {
    const root = $('#kb-list');
    if (!root) return;
    if (!state.knowledge.length) {
      root.innerHTML = `<div class="empty-state">
        <div class="empty-art">${icon('book')}</div>
        <h3>还没有知识库</h3>
        <p>抓取一个网页、粘贴一段文本，或上传 txt / md 文件。每份内容都会成为独立索引，可以单独启停、导出和迁移。</p>
        <div class="empty-actions">
          <button type="button" class="btn btn-primary" data-kb-action="add">${icon('plus')}添加第一份知识</button>
          <button type="button" class="btn btn-ghost" data-kb-action="add-sample">${icon('globe')}试试 MDN Fetch API</button>
        </div>
      </div>`;
      return;
    }
    root.innerHTML = state.knowledge.map(knowledgeCard).join('');
  }

  function triggerKnowledgeExport(id) {
    const anchor = document.createElement('a');
    anchor.href = `/api/knowledge/${encodeURIComponent(id)}/export`;
    anchor.download = '';
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    toast('已开始下载 ZIP。', 'info');
  }

  async function openKnowledgeDetail(id) {
    try {
      const data = await api(`/api/knowledge/${encodeURIComponent(id)}?preview=12`);
      const meta = data.index;
      const chunks = Array.isArray(data.chunks) ? data.chunks : [];
      const sourceTypes = { url: '网页 URL', text: '粘贴文本', file: '文本文件' };
      const url = safeUrl(meta.url);
      const embeddingText = meta.embedding_status === 'ready' && Number(meta.embedding_dim) > 0
        ? `${meta.embedding_model_name || '嵌入模型'} · ${Number(meta.embedding_dim)} 维`
        : (meta.embedding_status === 'failed' ? '向量生成失败，仅关键词' : '未生成向量，仅关键词');
      const metaGrid = `<div class="detail-meta-grid">
        <div class="detail-meta-item"><span>原始标题</span><strong>${escapeHtml(meta.title || meta.id)}</strong></div>
        <div class="detail-meta-item"><span>来源类型</span><strong>${escapeHtml(sourceTypes[meta.source_type] || meta.source_type || '未知')}</strong></div>
        <div class="detail-meta-item"><span>文本块 / 字符数</span><strong>${formatNumber(meta.chunk_count)} 块 · ${formatNumber(meta.char_count)} 字符</strong></div>
        <div class="detail-meta-item"><span>创建时间</span><strong>${formatDate(meta.created_at)}</strong></div>
        <div class="detail-meta-item"><span>嵌入模型</span><strong>${escapeHtml(embeddingText)}</strong></div>
        <div class="detail-meta-item"><span>内容哈希（SHA-256）</span><strong>${escapeHtml(meta.content_hash || '—')}</strong></div>
        <div class="detail-meta-item full"><span>原始链接</span>${url ? `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${escapeHtml(meta.url)}</a>` : `<strong>${meta.filename ? '文件：' + escapeHtml(meta.filename) : '—'}</strong>`}</div>
      </div>`;
      const embeddingError = meta.embedding_status === 'failed' && meta.embedding_error
        ? `<div class="detail-embedding-error">向量生成失败：${escapeHtml(meta.embedding_error)}</div>`
        : '';
      const chunkHtml = chunks.length ? chunks.map((chunk) => {
        const chunkUrl = safeUrl(chunk.url);
        return `<div class="chunk-item">
          <div class="chunk-item-head">
            <span class="chunk-heading">#${Number(chunk.seq) + 1} · ${escapeHtml(chunk.heading || '（无章节）')}</span>
            <span class="chunk-meta">${formatNumber(String(chunk.text || '').length)} 字符</span>
          </div>
          <p class="chunk-text">${escapeHtml(chunk.text || '')}</p>
          ${chunkUrl ? `<a class="chunk-link" href="${escapeHtml(chunkUrl)}" target="_blank" rel="noopener noreferrer">${icon('link')}打开原文定位</a>` : ''}
        </div>`;
      }).join('') : '<div class="map-empty">这个索引没有可预览的文本块。</div>';
      const body = `${metaGrid}${embeddingError}
        <div class="detail-section-title">文本块预览 <small>显示前 ${chunks.length} 块 / 共 ${formatNumber(meta.chunk_count)} 块</small></div>
        <div class="chunk-list">${chunkHtml}</div>
        <div class="modal-actions">
          <button type="button" class="btn btn-ghost left" id="detail-export-btn">${icon('download')}导出 ZIP</button>
          <button type="button" class="btn btn-primary" data-modal-close>关闭</button>
        </div>`;
      openModal({ title: meta.title || '知识库详情', eyebrow: '知识库详情', subtitle: `索引 ID：${meta.id}`, body, wide: true });
      const exportButton = $('#detail-export-btn');
      if (exportButton) exportButton.addEventListener('click', () => triggerKnowledgeExport(meta.id));
    } catch (error) {
      toast(error.message, 'error');
    }
  }

  function openAddKnowledge(initialTab = 'url', prefillUrl = '') {
    const embedding = getActiveModel('embedding');
    const embeddingReady = Boolean(embedding && embedding.has_api_key);
    const hint = embeddingReady
      ? `当前嵌入模型：${escapeHtml(embedding.display_name || embedding.model)}。入库时会自动生成向量，同时建立关键词索引。`
      : '当前没有可用的嵌入模型，本次会建立纯关键词索引（中文与英文关键词检索仍可用）。以后配置嵌入模型后可重新添加此资料生成向量。';
    const body = `<form id="kb-add-form" autocomplete="off" novalidate>
      <div class="segmented" role="tablist" aria-label="添加方式">
        <button type="button" data-kb-tab="url" class="${initialTab === 'url' ? 'active' : ''}">网页 URL</button>
        <button type="button" data-kb-tab="text" class="${initialTab === 'text' ? 'active' : ''}">粘贴文本</button>
        <button type="button" data-kb-tab="file" class="${initialTab === 'file' ? 'active' : ''}">上传 txt / md</button>
      </div>
      <p class="form-hint">${hint}</p>
      <div data-kb-panel="url" ${initialTab === 'url' ? '' : 'hidden'}>
        <div class="field">
          <label for="kb-url">网址</label>
          <input id="kb-url" type="url" placeholder="https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API" value="${escapeHtml(prefillUrl)}">
          <p class="hint">YC-RAG 会用标准库抓取页面，优先提取 article / main 里的正文，过滤导航与广告等噪声。只支持 HTML 与纯文本页面。</p>
        </div>
        <div class="field">
          <label for="kb-url-title">自定义标题 <span class="optional">可选，默认使用页面标题</span></label>
          <input id="kb-url-title" type="text" maxlength="200" placeholder="留空则自动识别">
        </div>
        <div class="sample-row">
          <span class="hint">没有现成的网址？可以先用 MDN 的 Fetch API 页面试试。</span>
          <button type="button" class="link-btn" id="kb-sample-url">填入 MDN 示例</button>
        </div>
      </div>
      <div data-kb-panel="text" ${initialTab === 'text' ? '' : 'hidden'}>
        <div class="field">
          <label for="kb-text-title">标题</label>
          <input id="kb-text-title" type="text" maxlength="200" placeholder="例如：新人入职手册">
        </div>
        <div class="field">
          <label for="kb-text">文本内容</label>
          <textarea id="kb-text" rows="9" placeholder="直接粘贴资料。支持 Markdown 标题（# / ## / ###）与代码块；没有标题的纯文本会按段落切块。"></textarea>
          <p class="hint">建议至少几十个字符。首行是 Markdown 标题时，标题留空也能自动采用它。</p>
        </div>
      </div>
      <div data-kb-panel="file" ${initialTab === 'file' ? '' : 'hidden'}>
        <div class="field">
          <label for="kb-file-title">标题 <span class="optional">可选，默认使用文件名或文档内标题</span></label>
          <input id="kb-file-title" type="text" maxlength="200" placeholder="留空自动识别">
        </div>
        <div class="field">
          <span class="field-label">选择文本文件</span>
          <label class="dropzone" id="kb-dropzone" for="kb-file">
            ${icon('upload')}
            <strong>点击选择 .txt / .md 文件</strong>
            <span>在浏览器本地读取为 UTF-8 文本，再上传建立索引。PDF、Word、Excel 等请交给后续 Skill 处理。</span>
          </label>
          <input id="kb-file" type="file" accept=".txt,.md,.markdown,text/plain,text/markdown" hidden>
          <p class="hint" id="kb-file-hint">尚未选择文件。最大 5 MB。</p>
        </div>
      </div>
      <div class="form-error" id="kb-form-error"></div>
      <div class="modal-actions">
        <button type="button" class="btn btn-ghost" data-modal-close>取消</button>
        <button type="submit" class="btn btn-primary" id="kb-submit">${icon('plus')}开始建立索引</button>
      </div>
    </form>`;
    openModal({ title: '添加知识', subtitle: '每份资料单独建一个索引目录，互不影响。', body, wide: false });
    let tab = initialTab;
    let selectedFile = null;
    let selectedFileText = '';
    const form = $('#kb-add-form');
    const errorBox = $('#kb-form-error');
    const showError = (message) => {
      errorBox.textContent = message;
      errorBox.classList.add('show');
    };
    const setTab = (name) => {
      tab = name;
      errorBox.classList.remove('show');
      $$('[data-kb-tab]', form).forEach((button) => button.classList.toggle('active', button.dataset.kbTab === name));
      $$('[data-kb-panel]', form).forEach((panel) => { panel.hidden = panel.dataset.kbPanel !== name; });
    };
    $$('[data-kb-tab]', form).forEach((button) => button.addEventListener('click', () => setTab(button.dataset.kbTab)));
    $('#kb-sample-url').addEventListener('click', () => {
      $('#kb-url').value = MDN_SAMPLE;
      $('#kb-url').focus();
    });
    const fileInput = $('#kb-file');
    const dropzone = $('#kb-dropzone');
    const fileHint = $('#kb-file-hint');
    fileInput.addEventListener('change', async () => {
      const file = fileInput.files && fileInput.files[0];
      if (!file) return;
      errorBox.classList.remove('show');
      if (file.size > 5 * 1024 * 1024) {
        selectedFile = null;
        selectedFileText = '';
        showError('文件超过 5 MB，请拆分后再上传。');
        return;
      }
      try {
        const text = await file.text();
        if (!text.trim()) {
          selectedFile = null;
          selectedFileText = '';
          showError('文件内容为空。');
          return;
        }
        selectedFile = file;
        selectedFileText = text;
        dropzone.classList.add('has-file');
        dropzone.innerHTML = `${icon('file')}<strong>${escapeHtml(file.name)}</strong><span>${formatNumber(text.length)} 字符 · 点击可更换文件</span>`;
        fileHint.textContent = '文件已在浏览器中读取为文本，尚未上传。';
      } catch (error) {
        selectedFile = null;
        selectedFileText = '';
        showError('读取文件失败，请确认它是 UTF-8 编码的文本文件。');
      }
    });
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      errorBox.classList.remove('show');
      let payload = null;
      if (tab === 'url') {
        const url = $('#kb-url').value.trim();
        if (!url) {
          showError('请输入要抓取的网址。');
          return;
        }
        payload = { source_type: 'url', url };
        const title = $('#kb-url-title').value.trim();
        if (title) payload.title = title;
      } else if (tab === 'text') {
        const text = $('#kb-text').value;
        if (!text.trim()) {
          showError('请粘贴要入库的文本内容。');
          return;
        }
        payload = { source_type: 'text', text };
        const title = $('#kb-text-title').value.trim();
        if (title) payload.title = title;
      } else {
        if (!selectedFile || !selectedFileText.trim()) {
          showError('请先选择一个 .txt 或 .md 文件。');
          return;
        }
        payload = { source_type: 'file', filename: selectedFile.name, content: selectedFileText };
        const title = $('#kb-file-title').value.trim();
        if (title) payload.title = title;
      }
      const submitButton = $('#kb-submit');
      submitButton.disabled = true;
      const oldText = submitButton.innerHTML;
      submitButton.textContent = tab === 'url' ? '正在抓取并建立索引…' : '正在建立索引…';
      try {
        const data = await api('/api/knowledge', { method: 'POST', body: payload });
        closeModal();
        await loadKnowledge();
        const meta = data.index || {};
        toast(`「${meta.title || '新知识'}」已入库：${formatNumber(meta.chunk_count)} 块 · ${formatNumber(meta.char_count)} 字符`, 'success', 5000);
        if (Array.isArray(data.warnings)) {
          data.warnings.forEach((warning) => toast(warning, 'warning', 7000));
        }
      } catch (error) {
        showError(error.message || '建立索引失败，请稍后重试。');
        submitButton.disabled = false;
        submitButton.innerHTML = oldText;
      }
    });
  }

  async function handleKnowledgeAction(action, id, button) {
    if (action === 'add') {
      openAddKnowledge('url');
      return;
    }
    if (action === 'add-sample') {
      openAddKnowledge('url', MDN_SAMPLE);
      return;
    }
    const meta = state.knowledge.find((item) => item.id === id);
    if (!meta) return;
    if (action === 'view') {
      await openKnowledgeDetail(id);
      return;
    }
    if (action === 'toggle') {
      button.disabled = true;
      try {
        await api(`/api/knowledge/${encodeURIComponent(id)}`, { method: 'PATCH', body: { enabled: !meta.enabled } });
        await loadKnowledge();
        toast(meta.enabled ? `已停用「${meta.title}」。` : `已启用「${meta.title}」。`, 'success');
      } catch (error) {
        button.disabled = false;
        toast(error.message, 'error');
      }
      return;
    }
    if (action === 'export') {
      triggerKnowledgeExport(id);
      return;
    }
    if (action === 'delete') {
      const confirmed = await confirmDialog({
        title: '删除这份知识？',
        message: `将永久删除「${meta.title || id}」的独立索引目录，包括它的向量与文本块，且无法恢复。\n建议先导出 ZIP 备份。`,
        confirmText: '删除知识库'
      });
      if (!confirmed) return;
      try {
        await api(`/api/knowledge/${encodeURIComponent(id)}`, { method: 'DELETE' });
        await loadKnowledge();
        toast('知识库已删除。', 'success');
      } catch (error) {
        toast(error.message, 'error');
      }
    }
  }

  async function runKnowledgeSearch(event) {
    if (event) event.preventDefault();
    const input = $('#kb-search-input');
    const button = $('#kb-search-btn');
    const resultsBox = $('#kb-search-results');
    const query = input.value.trim();
    if (!query) {
      toast('请输入要检索的关键词或问题。', 'info');
      input.focus();
      return;
    }
    button.disabled = true;
    const oldText = button.textContent;
    button.textContent = '检索中…';
    try {
      const data = await api('/api/search', { method: 'POST', body: { query, top_k: 6 } });
      resultsBox.hidden = false;
      const results = Array.isArray(data.results) ? data.results : [];
      const warnings = Array.isArray(data.warnings) ? data.warnings : [];
      const warningHtml = warnings.map((warning) => `<div class="warning-line">${icon('alert')}<span>${escapeHtml(warning)}</span></div>`).join('');
      if (!results.length) {
        resultsBox.innerHTML = `<div class="search-summary">查询：${escapeHtml(query)} · 0 条结果</div>${warningHtml ? `<div class="message-warnings">${warningHtml}</div>` : ''}<div class="search-empty">没有找到相关段落。可以尝试减少关键词、改用同义词，或确认相关索引已启用。</div>`;
        return;
      }
      const modes = { keyword: '关键词', semantic: '语义' };
      const rows = results.map((result) => {
        const url = safeUrl(result.url);
        const modesHtml = (result.matched_by || []).map((mode) => `<span class="pill ${mode === 'semantic' ? 'pill-vector' : 'pill-neutral'}">${escapeHtml(modes[mode] || mode)}</span>`).join('');
        return `<div class="search-result">
          <div class="search-result-head"><span class="search-result-title">${escapeHtml(result.index_title || '知识库')}</span><span class="search-result-heading">${escapeHtml(result.heading || '')}</span>${modesHtml}</div>
          <p>${escapeHtml(result.text || '')}</p>
          ${url ? `<a href="${escapeHtml(url)}" target="_blank" rel="noopener noreferrer">${icon('link')}打开原文定位</a>` : ''}
        </div>`;
      }).join('');
      resultsBox.innerHTML = `<div class="search-summary">查询：${escapeHtml(query)} · 返回 ${results.length} 条${data.semantic_used ? ' · 已使用语义向量' : ''}</div>${warningHtml ? `<div class="message-warnings">${warningHtml}</div>` : ''}${rows}`;
    } catch (error) {
      resultsBox.hidden = false;
      resultsBox.innerHTML = `<div class="search-empty">检索失败：${escapeHtml(error.message)}</div>`;
    } finally {
      button.disabled = false;
      button.textContent = oldText;
    }
  }

  async function loadSkills() {
    try {
      const data = await api('/api/skills');
      state.skills = Array.isArray(data.skills) ? data.skills : [];
      state.skillErrors = Array.isArray(data.errors) ? data.errors : [];
      state.skillsLoaded = true;
      renderSkills();
      updateSlashMenu();
      return true;
    } catch (error) {
      const root = $('#skills-list');
      if (root) root.innerHTML = errorState('无法加载技能', error.message, 'skills');
      toast(error.message, 'error');
      return false;
    }
  }

  function renderSkills() {
    const errorsRoot = $('#skill-errors');
    const listRoot = $('#skills-list');
    if (!listRoot) return;
    if (errorsRoot) {
      errorsRoot.innerHTML = state.skillErrors.length
        ? `<div class="skill-errors-card"><strong>有 ${state.skillErrors.length} 个技能目录无法加载</strong>${state.skillErrors.map((item) => `<div class="skill-error-row"><span><code>${escapeHtml(item.directory || '未知目录')}</code>：${escapeHtml(item.error || '格式错误')}</span><button type="button" class="icon-btn" data-skill-action="delete" data-id="${escapeHtml(item.directory || '')}" aria-label="删除无效技能" title="删除这个技能目录">${icon('trash')}</button></div>`).join('')}</div>`
        : '';
    }
    if (!state.skills.length) {
      listRoot.innerHTML = `<div class="empty-state">
        <div class="empty-art">${icon('spark')}</div>
        <h3>还没有安装 Skill</h3>
        <p>点击右上角“安装 ZIP”导入技能包，或把 <code>skills/&lt;名字&gt;/SKILL.md</code> 放到项目的 skills 目录。仓库自带 <code>echo</code> 与 <code>meeting_notes</code> 两个示例。</p>
        <div class="empty-actions"><button type="button" class="btn btn-primary" id="skill-empty-install">${icon('upload')}安装 ZIP</button></div>
      </div>`;
      const emptyInstall = $('#skill-empty-install');
      if (emptyInstall) emptyInstall.addEventListener('click', () => $('#skill-zip-input').click());
      return;
    }
    listRoot.innerHTML = state.skills.map((skill) => `<article class="skill-card ${skill.enabled ? '' : 'is-disabled'}">
      <div class="skill-head">
        <div class="skill-icon ${skill.kind === 'prompt' ? 'prompt' : ''}">${icon(skill.kind === 'script' ? 'terminal' : 'prompt')}</div>
        <div class="skill-head-main">
          <div class="skill-title-row"><h3>${escapeHtml(skill.name || skill.id)}</h3><span class="skill-slash">${escapeHtml(skill.slash)}</span></div>
          <p class="skill-desc">${escapeHtml(skill.description || '')}</p>
        </div>
        <button type="button" class="switch ${skill.enabled ? 'on' : ''}" role="switch" aria-checked="${skill.enabled}" aria-label="${skill.enabled ? '停用' : '启用'}技能 ${escapeHtml(skill.name || skill.id)}" data-skill-action="toggle" data-id="${escapeHtml(skill.id)}"><span></span></button>
      </div>
      <div class="skill-meta">
        <span class="pill ${skill.kind === 'script' ? 'pill-script' : 'pill-prompt'}">${skill.kind === 'script' ? '脚本型' : '提示词型'}</span>
        <span class="pill pill-neutral">v${escapeHtml(skill.version || '1.0.0')}</span>
        ${skill.entry ? `<span class="skill-entry">entry: ${escapeHtml(skill.entry)}</span>` : '<span class="skill-entry">无 entry · 正文即指令</span>'}
      </div>
      <div class="skill-foot">
        <span class="skill-tool-name" title="注册给模型的工具名">模型工具：${escapeHtml(skill.tool_name || '')}</span>
        <button type="button" class="btn btn-ghost btn-sm" data-skill-action="view" data-id="${escapeHtml(skill.id)}">${icon('book')}查看 SKILL.md</button>
        <button type="button" class="icon-btn" data-skill-action="delete" data-id="${escapeHtml(skill.id)}" aria-label="删除技能" title="删除技能">${icon('trash')}</button>
      </div>
    </article>`).join('');
  }

  async function handleSkillAction(action, id, button) {
    const skill = state.skills.find((item) => item.id === id);
    if (action === 'toggle') {
      if (!skill) return;
      button.disabled = true;
      try {
        await api(`/api/skills/${encodeURIComponent(id)}`, { method: 'PATCH', body: { enabled: !skill.enabled } });
        await loadSkills();
        toast(skill.enabled ? `已停用技能 ${skill.slash}。` : `已启用技能 ${skill.slash}。`, 'success');
      } catch (error) {
        button.disabled = false;
        toast(error.message, 'error');
      }
      return;
    }
    if (action === 'view') {
      try {
        const data = await api(`/api/skills/${encodeURIComponent(id)}`);
        const detail = data.skill || {};
        const meta = `<div class="detail-meta-grid">
          <div class="detail-meta-item"><span>斜杠命令</span><strong>${escapeHtml(detail.slash || '—')}</strong></div>
          <div class="detail-meta-item"><span>类型</span><strong>${detail.kind === 'script' ? '脚本型（entry: ' + escapeHtml(detail.entry || '') + '）' : '提示词型'}</strong></div>
          <div class="detail-meta-item"><span>版本</span><strong>${escapeHtml(detail.version || '—')}</strong></div>
          <div class="detail-meta-item"><span>模型工具名</span><strong>${escapeHtml(detail.tool_name || '—')}</strong></div>
        </div>`;
        const body = `${meta}<div class="detail-section-title">SKILL.md 正文</div><pre class="skill-doc">${escapeHtml(detail.body || '（正文为空）')}</pre>
          <details class="tool-schema"><summary>查看完整文件（含 frontmatter）</summary><pre>${escapeHtml(detail.content || '')}</pre></details>
          <div class="modal-actions"><button type="button" class="btn btn-primary" data-modal-close>关闭</button></div>`;
        openModal({ title: detail.name || id, eyebrow: 'Skill 详情', subtitle: 'SKILL.md 中的正文会作为提示词指令或脚本说明使用。', body, wide: true });
      } catch (error) {
        toast(error.message, 'error');
      }
      return;
    }
    if (action === 'delete') {
      const label = skill ? (skill.name || skill.id) : id;
      const confirmed = await confirmDialog({
        title: '删除这个技能？',
        message: `将永久删除技能目录「${label}」及其中的全部文件。此操作不会影响知识库。`,
        confirmText: '删除技能'
      });
      if (!confirmed) return;
      try {
        await api(`/api/skills/${encodeURIComponent(id)}`, { method: 'DELETE' });
        await loadSkills();
        toast('技能已删除。', 'success');
      } catch (error) {
        toast(error.message, 'error');
      }
    }
  }

  async function loadMcp() {
    try {
      const data = await api('/api/mcp');
      state.mcp = Array.isArray(data.servers) ? data.servers : [];
      state.mcpLoaded = true;
      renderMcp();
      return true;
    } catch (error) {
      const root = $('#mcp-list');
      if (root) root.innerHTML = errorState('无法加载 MCP 服务状态', error.message, 'mcp');
      toast(error.message, 'error');
      return false;
    }
  }

  function renderMcp() {
    const root = $('#mcp-list');
    if (!root) return;
    if (!state.mcp.length) {
      root.innerHTML = `<div class="empty-state">
        <div class="empty-art">${icon('plug')}</div>
        <h3>还没有接入 MCP 服务</h3>
        <p>MCP 让 YC-RAG 通过标准协议调用外部工具。仓库自带一个极简 stdio 示例，默认不启用；点击下方按钮会自动填入示例配置，再由你确认添加。</p>
        <div class="empty-actions">
          <button type="button" class="btn btn-primary" data-mcp-action="open-example">${icon('plus')}载入示例配置</button>
          <button type="button" class="btn btn-ghost" data-mcp-action="refresh">${icon('refresh')}刷新状态</button>
        </div>
      </div>`;
      return;
    }
    root.innerHTML = state.mcp.map((server) => {
      const connected = server.status === 'connected';
      const statusLabel = connected ? '已连接' : (server.status === 'disabled' ? '已停用' : '连接失败');
      const statusClass = connected ? 'pill-success' : (server.status === 'disabled' ? 'pill-neutral' : 'pill-danger');
      const tools = Array.isArray(server.tools) ? server.tools : [];
      const toolsHtml = connected
        ? (tools.length ? `<div class="mcp-tools"><div class="tool-section-title">已注册给模型的工具<span>${tools.length}</span></div>${tools.map((tool) => `<div class="tool-row">
            <code class="tool-registered">${escapeHtml(tool.registered_name || '')}</code>
            <div class="tool-info"><strong>${escapeHtml(tool.name || '')}</strong><p>${escapeHtml(tool.description || '（没有描述）')}</p>
              <details class="tool-schema"><summary>查看参数结构</summary><pre>${escapeHtml(JSON.stringify(tool.input_schema || { type: 'object', properties: {} }, null, 2))}</pre></details>
            </div>
          </div>`).join('')}</div>` : '<div class="mcp-note">已连接，但服务没有声明任何工具。</div>')
        : '';
      const errorHtml = server.status === 'error' && server.error ? `<div class="mcp-error">${icon('alert')}<span>${escapeHtml(server.error)}</span></div>` : '';
      const disabledHtml = server.status === 'disabled' ? '<div class="mcp-note">服务已停用，其工具不会注册给模型，也不会被启动。</div>' : '';
      const envNote = server.env_count ? `<div class="mcp-note">环境变量：${Number(server.env_count)} 项（值已隐藏，仅保存在本机配置中）。</div>` : '';
      return `<article class="mcp-card ${server.status === 'error' ? 'error' : ''}">
        <div class="mcp-head">
          <div class="mcp-icon">${icon('plug')}</div>
          <div class="mcp-main">
            <div class="mcp-title-row"><h3>${escapeHtml(server.name || '')}</h3><span class="pill ${statusClass}">${statusLabel}</span></div>
            <code class="mcp-command">${escapeHtml(server.command || '')}${Array.isArray(server.args) && server.args.length ? ' ' + escapeHtml(server.args.join(' ')) : ''}</code>
          </div>
          <div class="mcp-controls">
            <button type="button" class="switch ${server.enabled ? 'on' : ''}" role="switch" aria-checked="${server.enabled}" aria-label="${server.enabled ? '停用' : '启用'} MCP 服务 ${escapeHtml(server.name || '')}" data-mcp-action="toggle" data-name="${escapeHtml(server.name || '')}"><span></span></button>
            ${server.enabled ? `<button type="button" class="btn btn-ghost btn-sm" data-mcp-action="reconnect" data-name="${escapeHtml(server.name || '')}">${icon('refresh')}重新连接</button>` : ''}
            <button type="button" class="icon-btn" data-mcp-action="delete" data-name="${escapeHtml(server.name || '')}" aria-label="删除 MCP 服务" title="删除 MCP 服务">${icon('trash')}</button>
          </div>
        </div>
        ${errorHtml}
        ${disabledHtml}
        ${toolsHtml}
        ${envNote}
      </article>`;
    }).join('');
  }

  function openMcpModal(prefillExample = false) {
    const example = prefillExample || false;
    const body = `<form id="mcp-form" autocomplete="off" novalidate>
      <div class="field-row">
        <div class="field">
          <label for="mcp-name">服务名称</label>
          <input id="mcp-name" type="text" maxlength="40" placeholder="例如：demo" value="${example ? 'demo' : ''}">
          <p class="hint">字母、数字、点、下划线、连字符，长度 1–40；用于生成 mcp__服务__工具 的工具名。</p>
        </div>
        <div class="field">
          <label for="mcp-command">启动命令</label>
          <input id="mcp-command" type="text" placeholder="例如：python" value="${example ? 'python' : ''}">
          <p class="hint">直接启动可执行文件，不经过 shell。参数在下方单独填写。</p>
        </div>
      </div>
      <div class="field">
        <label for="mcp-args">启动参数 <span class="optional">每行一个参数</span></label>
        <textarea id="mcp-args" rows="3" placeholder="examples/example_mcp_server.py">${example ? 'examples/example_mcp_server.py' : ''}</textarea>
        <p class="hint">参数原样传给进程；相对路径以 YC-RAG 项目根目录为基准，子进程也在这个目录启动。</p>
      </div>
      <div class="field">
        <label for="mcp-env">环境变量 <span class="optional">可选，每行 KEY=VALUE</span></label>
        <textarea id="mcp-env" rows="3" placeholder="API_TOKEN=..."></textarea>
        <p class="hint">会合并到当前进程环境后传给 MCP 子进程。保存后界面只显示键名与数量，不显示值。</p>
      </div>
      <label class="checkbox-row"><input type="checkbox" id="mcp-enabled" checked><span>保存后立即启用并尝试连接</span></label>
      <div class="form-error" id="mcp-form-error"></div>
      <div class="modal-actions">
        <button type="button" class="link-btn left" id="mcp-fill-example">载入示例配置</button>
        <button type="button" class="btn btn-ghost" data-modal-close>取消</button>
        <button type="submit" class="btn btn-primary" id="mcp-save-btn">${icon('plus')}保存并连接</button>
      </div>
    </form>`;
    openModal({ title: '添加 MCP 服务', subtitle: '使用标准 MCP stdio JSON-RPC 2.0 协议连接本地子进程服务。', body });
    const fillExample = () => {
      $('#mcp-name').value = 'demo';
      $('#mcp-command').value = 'python';
      $('#mcp-args').value = 'examples/example_mcp_server.py';
      $('#mcp-env').value = '';
      $('#mcp-enabled').checked = true;
      $('#mcp-form-error').classList.remove('show');
    };
    $('#mcp-fill-example').addEventListener('click', fillExample);
    const form = $('#mcp-form');
    form.addEventListener('submit', async (event) => {
      event.preventDefault();
      const errorBox = $('#mcp-form-error');
      errorBox.classList.remove('show');
      const showError = (message) => {
        errorBox.textContent = message;
        errorBox.classList.add('show');
      };
      const name = $('#mcp-name').value.trim();
      const command = $('#mcp-command').value.trim();
      if (!name || !command) {
        showError('请填写服务名称和启动命令。');
        return;
      }
      const args = $('#mcp-args').value.split(/\r?\n/).map((line) => line.trim()).filter(Boolean);
      const env = {};
      for (const rawLine of $('#mcp-env').value.split(/\r?\n/)) {
        const line = rawLine.trim();
        if (!line) continue;
        const index = line.indexOf('=');
        if (index <= 0) {
          showError(`环境变量格式应为 KEY=VALUE，无法解析这一行：${line}`);
          return;
        }
        env[line.slice(0, index).trim()] = line.slice(index + 1).trim();
      }
      const payload = { name, command, args, env, enabled: $('#mcp-enabled').checked };
      const button = $('#mcp-save-btn');
      button.disabled = true;
      const oldText = button.innerHTML;
      button.textContent = payload.enabled ? '正在连接…' : '保存中…';
      try {
        const data = await api('/api/mcp', { method: 'POST', body: payload });
        closeModal();
        await loadMcp();
        const server = data.server || {};
        if (server.status === 'error') {
          toast(`已保存，但连接失败：${server.error || '未知错误'}`, 'error', 8000);
        } else if (server.enabled) {
          toast(`MCP 服务「${name}」已连接，发现 ${Array.isArray(server.tools) ? server.tools.length : 0} 个工具。`, 'success');
        } else {
          toast(`MCP 服务「${name}」已保存（当前停用）。`, 'success');
        }
      } catch (error) {
        showError(error.message || '保存失败，请稍后重试。');
        button.disabled = false;
        button.innerHTML = oldText;
      }
    });
  }

  async function handleMcpAction(action, name, button) {
    const server = state.mcp.find((item) => item.name === name);
    if (action === 'open-example') {
      openMcpModal(true);
      return;
    }
    if (action === 'refresh') {
      await loadMcp();
      return;
    }
    if (!server) return;
    if (action === 'toggle') {
      button.disabled = true;
      if (!server.enabled) toast(`正在连接「${name}」…`, 'info', 2200);
      try {
        const data = await api(`/api/mcp/${encodeURIComponent(name)}`, { method: 'PATCH', body: { enabled: !server.enabled } });
        await loadMcp();
        const updated = data.server || {};
        if (!server.enabled && updated.status === 'error') {
          toast(`已启用，但连接失败：${updated.error || '未知错误'}`, 'error', 8000);
        } else {
          toast(server.enabled ? `已停用 MCP 服务「${name}」。` : `已启用 MCP 服务「${name}」。`, 'success');
        }
      } catch (error) {
        button.disabled = false;
        toast(error.message, 'error');
      }
      return;
    }
    if (action === 'reconnect') {
      button.disabled = true;
      toast(`正在重新连接「${name}」…`, 'info', 2200);
      try {
        const data = await api(`/api/mcp/${encodeURIComponent(name)}/reconnect`, { method: 'POST', body: {} });
        await loadMcp();
        const updated = data.server || {};
        if (updated.status === 'error') toast(`连接失败：${updated.error || '未知错误'}`, 'error', 8000);
        else toast(`MCP 服务「${name}」已重新连接。`, 'success');
      } catch (error) {
        button.disabled = false;
        toast(error.message, 'error');
      }
      return;
    }
    if (action === 'delete') {
      const confirmed = await confirmDialog({
        title: '删除这个 MCP 服务？',
        message: `将停止并删除 MCP 服务「${name}」的本地配置。它提供的工具会立刻从模型工具列表中移除。`,
        confirmText: '删除 MCP 服务'
      });
      if (!confirmed) return;
      try {
        await api(`/api/mcp/${encodeURIComponent(name)}`, { method: 'DELETE' });
        await loadMcp();
        toast('MCP 服务已删除。', 'success');
      } catch (error) {
        toast(error.message, 'error');
      }
    }
  }

  const viewTitles = { chat: '对话', knowledge: '知识库', skills: 'Skills', mcp: 'MCP', models: '模型设置' };
  const loaders = { models: loadModels, knowledge: loadKnowledge, skills: loadSkills, mcp: loadMcp };

  function switchView(view, options = {}) {
    if (!viewTitles[view]) return;
    state.activeView = view;
    $$('.nav-item').forEach((button) => button.classList.toggle('active', button.dataset.view === view));
    $$('.view').forEach((panel) => panel.classList.toggle('active', panel.dataset.viewPanel === view));
    document.title = `${viewTitles[view]} · YC-RAG`;
    if (window.history && window.history.replaceState) {
      window.history.replaceState(null, '', `#${view}`);
    }
    state.slash.open = false;
    renderSlashMenu();
    if (view !== 'chat') {
      const scroller = $('.main');
      if (scroller) scroller.scrollTop = 0;
    }
    if (options.refresh !== false && view !== 'chat' && loaders[view]) {
      loaders[view]();
    }
  }

  async function handleDocumentClick(event) {
    const target = event.target;
    const retry = target.closest('[data-retry]');
    if (retry) {
      const key = retry.dataset.retry;
      retry.disabled = true;
      if (loaders[key]) await loaders[key]();
      return;
    }
    const goto = target.closest('[data-goto]');
    if (goto) {
      switchView(goto.dataset.goto);
      return;
    }
    if (state.slash.open && !target.closest('.composer-wrap')) {
      state.slash.open = false;
      renderSlashMenu();
    }
  }

  function bindEvents() {
    $$('.nav-item').forEach((button) => button.addEventListener('click', () => switchView(button.dataset.view)));
    document.addEventListener('click', handleDocumentClick);
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      const modal = $('#modal-root');
      if (modal && !modal.hidden) {
        closeModal();
      } else if (state.slash.open) {
        state.slash.open = false;
        renderSlashMenu();
      }
    });
    const modalRoot = $('#modal-root');
    modalRoot.addEventListener('click', (event) => {
      if (event.target === modalRoot || event.target.closest('[data-modal-close]')) closeModal();
    });

    const modelSections = $('#model-sections');
    modelSections.addEventListener('click', (event) => {
      const add = event.target.closest('[data-model-add]');
      if (add) {
        openModelModal(null, add.dataset.modelAdd);
        return;
      }
      const button = event.target.closest('[data-model-action]');
      if (button) handleModelAction(button.dataset.modelAction, button.dataset.id, button);
    });
    $('#model-add-btn').addEventListener('click', () => openModelModal(null, 'chat'));

    $('#kb-add-btn').addEventListener('click', () => openAddKnowledge('url'));
    $('#kb-import-btn').addEventListener('click', () => $('#kb-zip-input').click());
    $('#kb-list').addEventListener('click', (event) => {
      const button = event.target.closest('[data-kb-action]');
      if (button) handleKnowledgeAction(button.dataset.kbAction, button.dataset.id, button);
    });
    $('#kb-search-form').addEventListener('submit', runKnowledgeSearch);
    $('#kb-zip-input').addEventListener('change', async (event) => {
      const file = event.target.files && event.target.files[0];
      event.target.value = '';
      if (!file) return;
      await uploadZipFile(file, '/api/knowledge/import', async (data) => {
        await loadKnowledge();
        const meta = data.index || {};
        toast(`已导入「${meta.title || '知识库'}」：${formatNumber(meta.chunk_count)} 块 · ${formatNumber(meta.char_count)} 字符`, 'success', 5000);
        if (Array.isArray(data.warnings)) data.warnings.forEach((warning) => toast(warning, 'warning', 7000));
      });
    });

    $('#skill-install-btn').addEventListener('click', () => $('#skill-zip-input').click());
    $('#skills-list').addEventListener('click', (event) => {
      const button = event.target.closest('[data-skill-action]');
      if (button) handleSkillAction(button.dataset.skillAction, button.dataset.id, button);
    });
    $('#skill-errors').addEventListener('click', (event) => {
      const button = event.target.closest('[data-skill-action]');
      if (button) handleSkillAction(button.dataset.skillAction, button.dataset.id, button);
    });
    $('#skill-zip-input').addEventListener('change', async (event) => {
      const file = event.target.files && event.target.files[0];
      event.target.value = '';
      if (!file) return;
      await uploadZipFile(file, '/api/skills/install', async (data) => {
        await loadSkills();
        const skill = data.skill || {};
        toast(`技能「${skill.name || skill.id || '新技能'}」已安装，可用 ${skill.slash || '斜杠命令'} 调用。`, 'success', 5000);
      });
    });

    $('#mcp-add-btn').addEventListener('click', () => openMcpModal(false));
    $('#mcp-refresh-btn').addEventListener('click', async () => {
      const button = $('#mcp-refresh-btn');
      button.disabled = true;
      await loadMcp();
      button.disabled = false;
      toast('MCP 服务状态已刷新。', 'info', 2400);
    });
    $('#mcp-list').addEventListener('click', (event) => {
      const button = event.target.closest('[data-mcp-action]');
      if (button) handleMcpAction(button.dataset.mcpAction, button.dataset.name, button);
    });

    $('#chat-send').addEventListener('click', sendChat);
    const chatInput = $('#chat-input');
    chatInput.addEventListener('input', () => {
      autoResizeComposer();
      state.slash.active = 0;
      updateSlashMenu();
    });
    chatInput.addEventListener('keydown', (event) => {
      if (event.isComposing || event.keyCode === 229) return;
      if (state.slash.open && state.slash.items.length) {
        if (event.key === 'ArrowDown') {
          event.preventDefault();
          state.slash.active = (state.slash.active + 1) % state.slash.items.length;
          renderSlashMenu();
          const active = $('#slash-menu .slash-item.active');
          if (active) active.scrollIntoView({ block: 'nearest' });
          return;
        }
        if (event.key === 'ArrowUp') {
          event.preventDefault();
          state.slash.active = (state.slash.active - 1 + state.slash.items.length) % state.slash.items.length;
          renderSlashMenu();
          const active = $('#slash-menu .slash-item.active');
          if (active) active.scrollIntoView({ block: 'nearest' });
          return;
        }
        if (event.key === 'Tab' || (event.key === 'Enter' && !event.shiftKey)) {
          event.preventDefault();
          selectSlash(state.slash.active);
          return;
        }
      }
      if (event.key === 'Escape' && state.slash.open) {
        event.preventDefault();
        state.slash.open = false;
        renderSlashMenu();
        return;
      }
      if (event.key === 'Enter' && !event.shiftKey) {
        event.preventDefault();
        sendChat();
      }
    });
    $('#slash-menu').addEventListener('click', (event) => {
      const item = event.target.closest('[data-slash-index]');
      if (item) selectSlash(Number(item.dataset.slashIndex));
    });
    $('#chat-messages').addEventListener('click', (event) => {
      const prompt = event.target.closest('[data-prompt]');
      if (prompt) {
        chatInput.value = prompt.dataset.prompt || '';
        autoResizeComposer();
        chatInput.focus();
        state.slash.active = 0;
        updateSlashMenu();
      }
    });
    $('#chat-scope').addEventListener('change', (event) => {
      state.chatScope = event.target.value || 'all';
      try {
        window.localStorage.setItem(SCOPE_KEY, state.chatScope);
      } catch (error) {
        return;
      }
    });
    $('#chat-model-chip').addEventListener('click', () => switchView('models', { refresh: false }));
    $('#chat-clear-btn').addEventListener('click', async () => {
      if (state.sending) {
        toast('回答生成中，请稍候再清空。', 'info');
        return;
      }
      if (!state.chat.length) {
        toast('当前对话已经是空的。', 'info');
        return;
      }
      const confirmed = await confirmDialog({
        title: '清空对话记录？',
        message: '这会清除当前浏览器里保存的全部聊天记录，但不会删除知识库、技能或模型配置。',
        confirmText: '清空对话'
      });
      if (!confirmed) return;
      state.chat = [];
      saveChat();
      renderChat();
      toast('对话已清空。', 'success');
    });
  }

  async function init() {
    bindEvents();
    loadChatFromStorage();
    try {
      const storedScope = window.localStorage.getItem(SCOPE_KEY);
      if (storedScope) state.chatScope = storedScope;
    } catch (error) {
      state.chatScope = 'all';
    }
    $('#kb-list').innerHTML = '<div class="loading-placeholder">正在加载知识库…</div>';
    $('#model-sections').innerHTML = '<div class="loading-placeholder">正在加载模型配置…</div>';
    $('#skills-list').innerHTML = '<div class="loading-placeholder">正在加载技能…</div>';
    $('#mcp-list').innerHTML = '<div class="loading-placeholder">正在加载 MCP 服务…</div>';
    renderChat();
    updateComposerState();
    updateChatToolbar();
    autoResizeComposer();
    await Promise.allSettled([loadModels(), loadKnowledge(), loadSkills(), loadMcp()]);
    const requestedView = window.location.hash.replace(/^#/, '');
    switchView(viewTitles[requestedView] ? requestedView : 'chat', { refresh: false });
    updateChatToolbar();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
