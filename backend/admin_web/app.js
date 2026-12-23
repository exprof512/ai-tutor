/* ExamTutor Admin SPA — vanilla JS, без внешних зависимостей.
 * Токен администратора хранится в sessionStorage; все запросы к /api/v1/admin.
 * Пользовательский текст экранируется через esc(); inline-обработчиков нет (CSP-safe).
 */
(function () {
  'use strict';

  const TOKEN_KEY = 'exam_admin_token';
  const metaApi = document.querySelector('meta[name="admin-api-base"]');
  const API_BASE = (metaApi && metaApi.content ? metaApi.content : '/api/v1/admin').replace(/\/+$/, '');
  const USER_API_BASE = API_BASE.replace(/\/admin$/, '');
  const modalRoot = document.getElementById('modal-root');
  const viewRoot = document.getElementById('view-root');

  const state = {
    token: sessionStorage.getItem(TOKEN_KEY) || '',
    admin: null,
    view: '',
    viewSeq: 0,
    filters: {},
    overviewDays: 30,
    aiTab: 'reports',
    materialsTab: 'tasks',
    verificationById: new Map(),
    modalOpen: false,
  };

  const LABELS = {
    ticketCategory: {
      improvement: 'Улучшение', bug: 'Ошибка', ai_answer: 'Жалоба на ответ AI',
      task_question: 'Вопрос по заданию', payment: 'Оплата и подписка',
      technical: 'Техническая проблема', other: 'Другое',
    },
    ticketStatus: { new: 'Новое', in_progress: 'В работе', waiting_user: 'Ждём ответа', resolved: 'Решено', closed: 'Закрыто' },
    priority: { low: 'Низкий', normal: 'Обычный', high: 'Высокий' },
    feedbackCategory: { suggestion: 'Идея', bug: 'Ошибка', content: 'Контент', other: 'Другое' },
    feedbackStatus: { new: 'Новое', reviewed: 'Просмотрено', archived: 'В архиве' },
    reviewStatus: { published: 'Опубликован', hidden: 'Скрыт' },
    aiStatus: { new: 'Новая', reviewed: 'Просмотрена', resolved: 'Решена', dismissed: 'Отклонена' },
    qeType: {
      answer_leak_guard: 'Утечка ответа', evaluator_conflict: 'Конфликт оценщика',
      verification_conflict: 'Конфликт верификации', invalid_ai_response: 'Некорректный AI-ответ',
      hallucinated_source: 'Галлюцинация источника', manual_review: 'Ручная проверка',
      user_report: 'Жалоба пользователя', other: 'Другое',
    },
    qeSeverity: { low: 'Низкий', medium: 'Средний', high: 'Высокий' },
    qeStatus: { open: 'Открыто', reviewed: 'Просмотрено', resolved: 'Решено' },
    verStatus: { confirmed: 'Подтверждено', needs_review: 'Требует проверки', overridden: 'Переопределено' },
    subStatus: { trialing: 'Пробный период', active: 'Активна', past_due: 'Просрочена', canceled: 'Отменена', expired: 'Истекла' },
    ruleSource: { authored: 'Авторское', official: 'Официальное', admin: 'Админ' },
    ruleType: {
      sympy_expression: 'sympy_expression — вычисление выражения',
      equation_roots: 'equation_roots — корни уравнения',
      symbolic_equivalence: 'symbolic_equivalence — эквивалентность',
      numeric_tolerance: 'numeric_tolerance — числовой допуск',
      criteria_check: 'criteria_check — критерии',
      domain_check: 'domain_check — ОДЗ/домен',
    },
  };

  const ROLES = { superadmin: 'Суперадмин', support: 'Поддержка', analyst: 'Аналитик', content_manager: 'Контент-менеджер' };

  // RBAC на фронте (сервер всё равно проверяет права и отвечает 403 admin_forbidden).
  const ROLE_VIEWS = {
    superadmin: ['overview', 'tickets', 'reviews', 'feedback', 'ai', 'verification', 'plans', 'subscriptions', 'materials', 'audit'],
    support: ['tickets', 'reviews', 'feedback', 'ai'],
    analyst: ['overview', 'subscriptions', 'audit'],
    content_manager: ['verification', 'materials'],
  };
  const ROLE_HINTS = {
    support: 'Ваша роль: поддержка — доступны обращения, отзывы, фидбек и жалобы на AI.',
    analyst: 'Ваша роль: аналитик — доступны обзор/экономика, подписки и аудит (только чтение).',
    content_manager: 'Ваша роль: контент-менеджер — доступны материалы и ручная проверка ответов.',
  };

  // -------------------------------------------------------------------------
  // Утилиты
  // -------------------------------------------------------------------------
  function el(id) { return document.getElementById(id); }

  function esc(value) {
    return String(value === null || value === undefined ? '' : value).replace(/[&<>"']/g, function (ch) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch];
    });
  }

  function fmtDate(value) {
    if (!value) return '—';
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return esc(value);
    return d.toLocaleString('ru-RU', { day: '2-digit', month: '2-digit', year: 'numeric', hour: '2-digit', minute: '2-digit' });
  }

  function fmtMoney(cents, currency) {
    if (cents === null || cents === undefined || cents === '') return '—';
    const n = Number(cents);
    if (!Number.isFinite(n)) return esc(cents);
    try {
      return new Intl.NumberFormat('ru-RU', { style: 'currency', currency: (currency || 'RUB'), maximumFractionDigits: 2 }).format(n / 100);
    } catch (e) {
      return (n / 100).toFixed(2) + ' ' + (currency || '');
    }
  }

  function fmtShare(value) {
    if (value === null || value === undefined || value === '') return '—';
    const n = Number(value);
    if (!Number.isFinite(n)) return esc(value);
    if (n <= 1) return (n * 100).toFixed(1).replace('.', ',') + '%';
    return String(n) + '%';
  }

  function fmtNumber(value) {
    if (value === null || value === undefined || value === '') return '—';
    const n = Number(value);
    if (!Number.isFinite(n)) return esc(value);
    return new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 4 }).format(n);
  }

  function stars(rating) {
    const n = Math.max(0, Math.min(5, Number(rating) || 0));
    return '★'.repeat(n) + '☆'.repeat(5 - n);
  }

  function options(map, selected) {
    return Object.keys(map).map(function (value) {
      return '<option value="' + esc(value) + '"' + (String(value) === String(selected) ? ' selected' : '') + '>' + esc(map[value]) + '</option>';
    }).join('');
  }

  function badgeHtml(label, kind) {
    return '<span class="badge badge-' + esc(kind || 'muted') + '">' + esc(label) + '</span>';
  }

  function statusKind(status) {
    switch (status) {
      case 'new': case 'open': case 'waiting_user': case 'past_due': case 'needs_review': return 'warn';
      case 'in_progress': case 'reviewed': case 'overridden': return 'info';
      case 'resolved': case 'published': case 'active': case 'trialing': case 'confirmed': return 'ok';
      case 'closed': case 'archived': case 'hidden': case 'dismissed': case 'canceled': case 'expired': return 'muted';
      default: return 'muted';
    }
  }

  function statusBadge(status, labels) {
    const map = labels || {};
    return badgeHtml(map[status] || status || '—', statusKind(status));
  }

  function toggleHidden(node, hidden) { if (node) node.classList.toggle('hidden', !!hidden); }

  function showInlineError(node, message) {
    if (!node) { toast(message, 'error'); return; }
    node.textContent = message || 'Произошла ошибка.';
    node.classList.remove('hidden');
  }

  function clearInlineError(node) { if (node) { node.textContent = ''; node.classList.add('hidden'); } }

  function toast(message, kind) {
    const root = el('toast-root');
    if (!root) return;
    const node = document.createElement('div');
    node.className = 'toast toast-' + (kind || 'info');
    node.textContent = String(message || '');
    root.appendChild(node);
    setTimeout(function () {
      node.classList.add('toast-out');
      setTimeout(function () { node.remove(); }, 280);
    }, 4600);
  }

  function showError(error) {
    if (error && error.status === 401) return; // уже обработано handleSessionExpired
    const message = (error && error.message) || 'Не удалось выполнить запрос.';
    toast(message, 'error');
    if (window.console && console.error) console.error(error);
  }

  function emptyBlock(title, text) {
    return '<div class="empty"><strong>' + esc(title) + '</strong>' + esc(text || '') + '</div>';
  }

  function pagerHtml(total, limit, offset, kind) {
    if (!total) return '';
    const from = offset + 1;
    const to = Math.min(total, offset + limit);
    return '<div class="pager"><div class="pager-info">Показаны ' + from + '–' + to + ' из ' + total + '</div>' +
      '<div class="pager-btns">' +
      '<button type="button" class="btn btn-sm" data-page="' + esc(kind) + '" data-offset="' + Math.max(0, offset - limit) + '"' + (offset <= 0 ? ' disabled' : '') + '>← Назад</button>' +
      '<button type="button" class="btn btn-sm" data-page="' + esc(kind) + '" data-offset="' + (offset + limit) + '"' + (offset + limit >= total ? ' disabled' : '') + '>Вперёд →</button>' +
      '</div></div>';
  }

  function bindPager(kind) {
    viewRoot.querySelectorAll('[data-page="' + kind + '"]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        const bucket = state.filters[kind] || {};
        bucket.offset = Math.max(0, Number(btn.dataset.offset || 0));
        state.filters[kind] = bucket;
        renderView();
      });
    });
  }

  function fv(form, name) {
    const node = form.elements.namedItem(name);
    if (!node) return '';
    return String(node.value || '').trim();
  }

  function fchecked(form, name) {
    const node = form.elements.namedItem(name);
    return !!(node && node.checked);
  }

  function getFilters(key, defaults) {
    const current = state.filters[key] || {};
    state.filters[key] = Object.assign({}, defaults, current);
    return state.filters[key];
  }

  function withQuery(path, query) {
    if (!query) return path;
    const params = new URLSearchParams();
    Object.keys(query).forEach(function (key) {
      const value = query[key];
      if (value !== undefined && value !== null && value !== '') params.set(key, value);
    });
    const qs = params.toString();
    if (!qs) return path;
    return path + (path.indexOf('?') === -1 ? '?' : '&') + qs;
  }

  function adminUrl(path, query) { return withQuery(API_BASE + path, query); }

  // -------------------------------------------------------------------------
  // Сеть
  // -------------------------------------------------------------------------
  function handleSessionExpired() {
    if (!state.token && !state.admin) return;
    state.token = '';
    state.admin = null;
    sessionStorage.removeItem(TOKEN_KEY);
    closeModal();
    showLogin('Сессия истекла или токен недействителен. Войдите снова.');
  }

  async function api(path, opts) {
    const options = opts || {};
    const method = options.method || 'GET';
    const url = adminUrl(path, options.query);
    const headers = {};
    if (options.auth !== false && state.token) headers.Authorization = 'Bearer ' + state.token;
    let body;
    if (options.body !== undefined) {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(options.body);
    }
    let response;
    try {
      response = await fetch(url, { method: method, headers: headers, body: body });
    } catch (networkError) {
      const e = new Error('Нет связи с сервером. Проверьте подключение и повторите попытку.');
      e.cause = networkError;
      throw e;
    }
    const contentType = response.headers.get('content-type') || '';
    let data = null;
    if (contentType.indexOf('application/json') !== -1) {
      try { data = await response.json(); } catch (parseError) { data = null; }
    } else {
      try { data = await response.text(); } catch (readError) { data = null; }
    }
    if (!response.ok) {
      if (response.status === 401 && options.auth !== false && !options.noAuthRedirect) handleSessionExpired();
      const error = new Error((data && data.error && data.error.message) || ('Ошибка запроса (' + response.status + ').'));
      error.status = response.status;
      error.code = data && data.error ? data.error.code : undefined;
      error.details = data && data.error ? data.error.details : undefined;
      throw error;
    }
    return data;
  }

  function filenameFromDisposition(header) {
    if (!header) return '';
    const utf = /filename\*=UTF-8''([^;]+)/i.exec(header);
    if (utf) { try { return decodeURIComponent(utf[1].replace(/["']/g, '')); } catch (e) { /* ignore */ } }
    const plain = /filename="?([^";]+)"?/i.exec(header);
    return plain ? plain[1] : '';
  }

  async function download(path, fallbackName, query) {
    try {
      const response = await fetch(adminUrl(path, query), { headers: { Authorization: 'Bearer ' + state.token } });
      if (response.status === 401) { handleSessionExpired(); return; }
      if (!response.ok) {
        let message = 'Не удалось скачать файл (' + response.status + ').';
        try { const data = await response.json(); if (data && data.error && data.error.message) message = data.error.message; } catch (e) { /* ignore */ }
        throw new Error(message);
      }
      const blob = await response.blob();
      const name = filenameFromDisposition(response.headers.get('content-disposition')) || fallbackName || 'export.csv';
      const link = document.createElement('a');
      const objectUrl = URL.createObjectURL(blob);
      link.href = objectUrl;
      link.download = name;
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(function () { URL.revokeObjectURL(objectUrl); }, 8000);
      toast('Файл сформирован: ' + name, 'success');
    } catch (error) { showError(error); }
  }

  async function attachmentBlob(id) {
    const response = await fetch(USER_API_BASE + '/support/attachments/' + encodeURIComponent(id), {
      headers: { Authorization: 'Bearer ' + state.token },
    });
    if (response.status === 401) { handleSessionExpired(); throw new Error('Требуется авторизация.'); }
    if (!response.ok) {
      let message = 'Не удалось загрузить вложение.';
      try { const data = await response.json(); if (data && data.error && data.error.message) message = data.error.message; } catch (e) { /* ignore */ }
      throw new Error(message);
    }
    return response.blob();
  }

  async function openAttachment(id, filename) {
    try {
      const blob = await attachmentBlob(id);
      const objectUrl = URL.createObjectURL(blob);
      const link = document.createElement('a');
      link.href = objectUrl;
      link.download = filename || 'attachment';
      document.body.appendChild(link);
      link.click();
      link.remove();
      setTimeout(function () { URL.revokeObjectURL(objectUrl); }, 8000);
    } catch (error) { showError(error); }
  }

  function bindAttachmentButtons(scope) {
    (scope || modalRoot).querySelectorAll('[data-attach-id]').forEach(function (btn) {
      btn.addEventListener('click', function () {
        openAttachment(btn.dataset.attachId, btn.dataset.attachName || 'attachment');
      });
    });
  }

  // -------------------------------------------------------------------------
  // Modal
  // -------------------------------------------------------------------------
  function openModal(title, bodyHtml, opts) {
    const options = opts || {};
    state.modalOpen = true;
    modalRoot.innerHTML =
      '<div class="modal-backdrop" data-modal-close></div>' +
      '<div class="modal' + (options.wide ? ' modal-wide' : '') + '" role="dialog" aria-modal="true" aria-label="' + esc(title) + '">' +
      '<div class="modal-head"><div><h2>' + esc(title) + '</h2>' + (options.subtitle ? '<div class="modal-head-sub">' + esc(options.subtitle) + '</div>' : '') + '</div>' +
      '<button type="button" class="icon-btn" data-modal-close aria-label="Закрыть">✕</button></div>' +
      '<div class="modal-body">' + bodyHtml + '</div></div>';
    modalRoot.classList.remove('hidden');
    document.body.classList.add('modal-open');
    modalRoot.querySelectorAll('[data-modal-close]').forEach(function (btn) {
      btn.addEventListener('click', closeModal);
    });
    bindAttachmentButtons(modalRoot);
  }

  function closeModal() {
    state.modalOpen = false;
    modalRoot.classList.add('hidden');
    modalRoot.innerHTML = '';
    document.body.classList.remove('modal-open');
  }

  document.addEventListener('keydown', function (event) {
    if (event.key === 'Escape' && state.modalOpen) closeModal();
  });

  // -------------------------------------------------------------------------
  // Login / shell / routing
  // -------------------------------------------------------------------------
  function showLogin(message) {
    closeModal();
    toggleHidden(el('shell'), true);
    toggleHidden(el('login-view'), false);
    const errBox = el('login-error');
    if (message) { errBox.textContent = message; errBox.classList.remove('hidden'); } else { errBox.textContent = ''; errBox.classList.add('hidden'); }
    const email = el('login-email');
    if (email) setTimeout(function () { email.focus(); }, 30);
  }

  function showShell() {
    toggleHidden(el('login-view'), true);
    toggleHidden(el('shell'), false);
    updateAdminChrome();
  }

  function updateAdminChrome() {
    const admin = state.admin || {};
    const label = admin.display_name || admin.email || 'Администратор';
    if (el('sidebar-admin-name')) el('sidebar-admin-name').textContent = label;
    if (el('sidebar-admin-role')) el('sidebar-admin-role').textContent = ROLES[admin.role] || admin.role || '—';
    if (el('admin-avatar')) el('admin-avatar').textContent = String(label || 'A').trim().charAt(0).toUpperCase() || 'A';
    if (el('topbar-admin')) {
      el('topbar-admin').textContent = (admin.email || '') + (admin.role ? ' · ' + (ROLES[admin.role] || admin.role) : '');
      el('topbar-admin').title = ROLE_HINTS[admin.role] || '';
    }
    applyRoleNav();
  }

  function allowedViews() {
    const role = state.admin && state.admin.role;
    return ROLE_VIEWS[role] || [];
  }

  function canView(view) { return allowedViews().indexOf(view) !== -1; }

  function defaultView() {
    const views = allowedViews();
    return views.indexOf('overview') !== -1 ? 'overview' : (views[0] || 'overview');
  }

  function applyRoleNav() {
    const views = allowedViews();
    document.querySelectorAll('#nav .nav-item').forEach(function (btn) {
      btn.classList.toggle('hidden', views.indexOf(btn.dataset.view) === -1);
    });
  }

  const VIEW_TITLES = {
    overview: 'Обзор и экономика', tickets: 'Обращения', reviews: 'Отзывы', feedback: 'Фидбек',
    ai: 'Жалобы на AI и качество', verification: 'Проверка ответов', plans: 'Тарифы и подписки',
    subscriptions: 'Подписки', materials: 'Материалы', audit: 'Аудит действий',
  };

  function parseHash() {
    const match = /^#\/([a-z]+)/.exec(location.hash || '');
    if (match && VIEW_TITLES[match[1]]) return match[1];
    return null;
  }

  function setActiveNav(view) {
    document.querySelectorAll('#nav .nav-item').forEach(function (btn) {
      btn.classList.toggle('is-active', btn.dataset.view === view);
    });
  }

  function navigate(view) {
    if (!VIEW_TITLES[view] || !canView(view)) view = defaultView();
    if (location.hash === '#/' + view) {
      state.view = view;
      renderView();
    } else {
      // Сбрасываем state.view, чтобы hashchange гарантированно перерисовал экран
      // (в т.ч. после повторного входа под той же ролью).
      state.view = '';
      location.hash = '#/' + view;
    }
  }

  function isCurrentView(seq) { return state.viewSeq === seq; }

  async function renderView() {
    if (!state.admin) return;
    let view = state.view || 'overview';
    if (!canView(view)) {
      view = defaultView();
      state.view = view;
    }
    const seq = ++state.viewSeq;
    setActiveNav(view);
    if (el('view-title')) el('view-title').textContent = VIEW_TITLES[view] || 'Администрирование';
    viewRoot.innerHTML = '<div class="card"><div class="loading">Загрузка…</div></div>';
    try {
      await VIEWS[view].render(seq);
    } catch (error) {
      if (!isCurrentView(seq) || (error && error.status === 401)) return;
      viewRoot.innerHTML = '<div class="error-box"><h3>Не удалось загрузить экран</h3><p>' + esc((error && error.message) || 'Неизвестная ошибка') + '</p>' +
        (error && error.code ? '<div class="error-detail">Код: ' + esc(error.code) + '</div>' : '') +
        '<div class="btn-row mt-16 center-row"><button type="button" class="btn btn-primary btn-sm" id="retry-view">Повторить</button></div></div>';
      const retry = el('retry-view');
      if (retry) retry.addEventListener('click', function () { renderView(); });
      showError(error);
    }
  }

  async function doLogin(event) {
    if (event) event.preventDefault();
    const email = fv(el('login-form'), 'email');
    const password = el('login-password') ? el('login-password').value : '';
    const errBox = el('login-error');
    clearInlineError(errBox);
    if (!email || !password) { showInlineError(errBox, 'Введите email и пароль.'); return; }
    const btn = el('login-submit');
    btn.disabled = true;
    const initialLabel = btn.textContent;
    btn.textContent = 'Вход…';
    try {
      const data = await api('/auth/login', { method: 'POST', body: { email: email, password: password }, auth: false, noAuthRedirect: true });
      state.token = data.access_token;
      state.admin = data.admin;
      sessionStorage.setItem(TOKEN_KEY, state.token);
      if (el('login-password')) el('login-password').value = '';
      showShell();
      toast('Добро пожаловать, ' + (data.admin.display_name || data.admin.email), 'success');
      if (ROLE_HINTS[data.admin.role]) toast(ROLE_HINTS[data.admin.role], 'info');
      navigate(parseHash() || defaultView());
    } catch (error) {
      showInlineError(errBox, error && error.message ? error.message : 'Не удалось войти.');
    } finally {
      btn.disabled = false;
      btn.textContent = initialLabel || 'Войти';
    }
  }

  function logout() {
    state.token = '';
    state.admin = null;
    state.view = '';
    state.filters = {};
    state.verificationById = new Map();
    sessionStorage.removeItem(TOKEN_KEY);
    closeModal();
    if (location.hash) {
      try { history.replaceState(null, '', location.pathname + location.search); } catch (e) { location.hash = ''; }
    }
    showLogin('');
  }

  async function boot() {
    bindStaticEvents();
    if (!state.token) { showLogin(''); return; }
    try {
      state.admin = await api('/me', { noAuthRedirect: true });
      showShell();
      navigate(parseHash() || defaultView());
    } catch (error) {
      state.token = '';
      state.admin = null;
      sessionStorage.removeItem(TOKEN_KEY);
      showLogin(error && error.status === 401 ? 'Сессия истекла. Войдите снова.' : '');
    }
  }

  function bindStaticEvents() {
    el('login-form').addEventListener('submit', doLogin);
    el('logout-btn').addEventListener('click', logout);
    el('refresh-btn').addEventListener('click', function () { renderView(); });
    const menuToggle = el('menu-toggle');
    if (menuToggle) {
      menuToggle.addEventListener('click', function () {
        const nav = el('nav');
        if (nav) nav.classList.toggle('is-collapsed');
      });
    }
    document.querySelectorAll('#nav .nav-item').forEach(function (btn) {
      btn.addEventListener('click', function () { navigate(btn.dataset.view); });
    });
    window.addEventListener('hashchange', function () {
      if (!state.admin) return;
      const view = parseHash();
      if (view && !canView(view)) {
        navigate(defaultView());
        return;
      }
      if (view && view !== state.view) {
        state.view = view;
        renderView();
      }
    });
    window.addEventListener('online', function () { toast('Соединение восстановлено.', 'success'); });
    window.addEventListener('offline', function () { toast('Нет сети. Изменения не сохранятся до восстановления соединения.', 'warn'); });
  }

  // -------------------------------------------------------------------------
  // Общие фрагменты
  // -------------------------------------------------------------------------
  function filterExportButton(id, label) {
    return '<button type="button" class="btn btn-sm" id="' + esc(id) + '">' + esc(label || 'Экспорт CSV') + '</button>';
  }

  function bindExport(id, path, fallbackName, query) {
    const btn = el(id);
    if (btn) btn.addEventListener('click', function () { download(path, fallbackName, query); });
  }

  function pageHead(title, text, actionsHtml) {
    return '<div class="page-head"><div class="page-head-text"><h2>' + esc(title) + '</h2><p>' + esc(text || '') + '</p></div>' +
      '<div class="page-actions">' + (actionsHtml || '') + '</div></div>';
  }

  function tabsHtml(items, active, attrName) {
    return '<div class="tabs" role="tablist">' + items.map(function (item) {
      return '<button type="button" role="tab" aria-selected="' + (item.value === active ? 'true' : 'false') + '" class="tab-btn' + (item.value === active ? ' is-active' : '') + '" data-' + attrName + '="' + esc(item.value) + '">' + esc(item.label) + '</button>';
    }).join('') + '</div>';
  }

  // =========================================================================
  // 1. Обзор и экономика
  // =========================================================================
  const ECON_LABELS = {
    'days': 'Период, дней',
    'insufficient_data': 'Недостаточно данных',
    'source': 'Источник расчёта',
    'ai.requests': 'AI-запросов',
    'ai.prompt_tokens': 'Prompt-токенов',
    'ai.completion_tokens': 'Completion-токенов',
    'ai.total_tokens': 'Всего токенов',
    'ai.cost_usd': 'Затраты на AI, $',
    'revenue.succeeded_cents': 'Выручка (успешные платежи)',
    'revenue.gross_cents': 'Выручка (gross)',
    'revenue.refunded_cents': 'Возвраты',
    'revenue.payments_count': 'Успешных платежей',
    'revenue.currency': 'Валюта выручки',
    'users.total': 'Всего пользователей',
    'users.paying': 'Платящих пользователей',
    'users.paying_share': 'Доля платящих',
    'avg_cost_per_tutor_session_usd': 'Средняя стоимость сессии тьютора, $',
    'avg_cost_per_user_month_usd': 'Средняя стоимость пользователя в месяц, $',
    'arpu_cents': 'ARPU',
    'arppu_cents': 'ARPPU',
    'mrr_cents': 'MRR (оценка)',
    'gross_margin_cents': 'Маржа',
    'retention.d1': 'Retention D1',
    'retention.d7': 'Retention D7',
    'retention.d30': 'Retention D30',
    'conversion.free_to_paid': 'Конверсия FREE → платный',
    'period_days': 'Период, дней',
    'since': 'Начало периода',
    'until': 'Конец периода',
    'generated_at': 'Рассчитано',
    'currency': 'Валюта',
    'ai_requests': 'AI-запросов',
    'ai_requests_ok': 'AI-запросов успешно',
    'ai_prompt_tokens': 'Prompt-токенов',
    'ai_completion_tokens': 'Completion-токенов',
    'ai_total_tokens': 'Всего токенов',
    'ai_cost_usd': 'Затраты на AI, $',
    'ai_avg_cost_per_request_usd': 'Средняя стоимость AI-запроса, $',
    'tutor_sessions': 'Сессий тьютора',
    'tutor_sessions_solved': 'Сессий тьютора решено',
    'avg_cost_per_solved_session_usd': 'Средняя стоимость решённой сессии, $',
    'avg_cost_per_active_user_usd': 'Средняя стоимость активного пользователя, $',
    'avg_cost_per_active_user_month_usd': 'Средняя стоимость активного пользователя в месяц, $',
    'active_users': 'Активных пользователей',
    'users_total': 'Всего пользователей',
    'paid_subscribers': 'Платных подписчиков',
    'paying_share': 'Доля платящих',
    'conversion.rate_any_subscription': 'Конверсия в любую подписку',
    'conversion.rate_paid': 'Конверсия в платную подписку',
    'conversion.users_with_any_subscription': 'Пользователей с любой подпиской',
    'conversion.users_paid': 'Платящих пользователей',
    'conversion.users_trial_only': 'Только пробный период',
    'conversion.free_users': 'Бесплатных пользователей',
    'retention_d1': 'Retention D1',
    'retention_d7': 'Retention D7',
    'retention_d30': 'Retention D30',
    'revenue_cents': 'Выручка (успешные платежи)',
    'refunds_cents': 'Возвраты',
    'net_revenue_cents': 'Чистая выручка',
    'payments_succeeded': 'Успешных платежей',
    'payments_refunded': 'Возвращённых платежей',
    'payments_failed': 'Неудачных платежей',
    'payments_pending': 'Ожидающих платежей',
    'paying_users_in_period': 'Платящих пользователей за период',
    'arpu_cents': 'ARPU',
    'arppu_cents': 'ARPPU',
    'mrr_cents': 'MRR (оценка)',
    'mrr_currency': 'Валюта MRR',
    'mrr_partial': 'MRR неполный',
    'insufficient_data': 'Недостаточно данных (причины)',
  };

  function flattenForTable(value, prefix, out) {
    const rows = out || [];
    if (value !== null && typeof value === 'object' && !Array.isArray(value)) {
      Object.keys(value).forEach(function (key) {
        flattenForTable(value[key], prefix ? prefix + '.' + key : key, rows);
      });
    } else {
      rows.push([prefix || 'value', value]);
    }
    return rows;
  }

  function formatEconValue(key, value, currency) {
    if (value === null || value === undefined || value === '') return '—';
    if (typeof value === 'boolean') return value ? 'да' : 'нет';
    if (Array.isArray(value)) {
      if (!value.length) return '— (пусто)';
      if (key === 'insufficient_data') return value.join(', ');
      if (key === 'cost_by_plan' || key === 'mrr_by_plan' || key === 'ai.by_provider' || key === 'ai.by_model' || key === 'revenue_by_currency' || key === 'retention') {
        return JSON.stringify(value, null, 2);
      }
      return JSON.stringify(value);
    }
    if (typeof value === 'number') {
      if (key.indexOf('rate') !== -1 || key.indexOf('_share') !== -1 || key.indexOf('retention_d') === 0 || key.indexOf('conversion.') === 0) return fmtShare(value);
      if (key.indexOf('_cents') !== -1 || key === 'revenue_cents' || key === 'net_revenue_cents' || key === 'refunds_cents') return fmtMoney(value, currency);
      if (key.indexOf('_usd') !== -1 || key.indexOf('cost') !== -1) return '$' + Number(value).toFixed(4);
      return fmtNumber(value);
    }
    if (typeof value === 'object') return JSON.stringify(value, null, 2);
    return String(value);
  }

  async function renderOverview(seq) {
    const days = state.overviewDays;
    viewRoot.innerHTML = pageHead('Обзор и экономика', 'Пользователи, подписки, обращения и расходы на AI. Экспорт — CSV (UTF-8 BOM, открывается в Excel).',
      '<label class="field field-inline"><span>Период</span><select id="ov-days" class="select-auto">' +
      [7, 30, 90].map(function (d) { return '<option value="' + d + '"' + (d === days ? ' selected' : '') + '>' + d + ' дней</option>'; }).join('') +
      '</select></label>' +
      '<button type="button" class="btn btn-sm" id="ov-refresh">Обновить</button>') +
      '<div id="ov-content"><div class="card"><div class="loading">Загрузка показателей…</div></div></div>';

    el('ov-days').addEventListener('change', function (event) {
      const parsed = Number(event.target.value);
      state.overviewDays = Number.isFinite(parsed) && parsed > 0 ? parsed : 30;
      renderView();
    });
    el('ov-refresh').addEventListener('click', function () { renderView(); });

    let overview;
    let economics;
    try {
      const results = await Promise.all([
        api('/analytics/overview'),
        api('/analytics/economics', { query: { days: days } }),
      ]);
      overview = results[0] || {};
      economics = results[1] || {};
    } catch (error) {
      if (!isCurrentView(seq) || (error && error.status === 401)) return;
      el('ov-content').innerHTML = '<div class="error-box"><h3>Не удалось загрузить аналитику</h3><p>' + esc(error.message || '') + '</p><button type="button" class="btn btn-primary btn-sm mt-12" id="ov-retry">Повторить</button></div>';
      el('ov-retry').addEventListener('click', function () { renderView(); });
      return;
    }
    if (!isCurrentView(seq)) return;

    const cards = [
      { label: 'Пользователи', value: fmtNumber(overview.users), note: 'всего в сервисе' },
      { label: 'Ученики', value: fmtNumber(overview.students), note: 'роль student' },
      { label: 'Родители', value: fmtNumber(overview.parents), note: 'роль parent' },
      { label: 'Активны за 7 дней', value: fmtNumber(overview.active_7d), note: 'попытки, тьютор, диагностика' },
      { label: 'Платные подписки', value: fmtNumber(overview.paid_subscribers), note: 'active + trialing, не free' },
      { label: 'Доля платящих', value: fmtShare(overview.paying_share), note: 'от всех пользователей' },
      { label: 'Открытые обращения', value: fmtNumber(overview.open_tickets), note: 'new / in_progress / waiting_user' },
      { label: 'Средняя оценка', value: overview.avg_rating === null || overview.avg_rating === undefined ? '—' : Number(overview.avg_rating).toFixed(2), note: 'опубликованные отзывы' },
      { label: 'AI-жалобы в работе', value: fmtNumber(overview.ai_reports_open), note: 'статус new' },
      { label: 'Quality events открыты', value: fmtNumber(overview.quality_events_open), note: 'статус open' },
    ];
    const cardsHtml = '<div class="cards">' + cards.map(function (card) {
      return '<div class="stat-card"><div class="stat-label">' + esc(card.label) + '</div><div class="stat-value">' + esc(card.value) + '</div><div class="stat-note">' + esc(card.note) + '</div></div>';
    }).join('') + '</div>';

    let planHtml = '';
    const byPlan = overview.subscriptions_by_plan;
    if (byPlan && typeof byPlan === 'object' && !Array.isArray(byPlan)) {
      const entries = Object.keys(byPlan).map(function (key) { return [key, Number(byPlan[key]) || 0]; });
      if (entries.length === 0) {
        planHtml = '<div class="empty"><strong>Платных подписок нет</strong>Пока нет активных подписок на платные тарифы.</div>';
      } else {
        const max = Math.max.apply(null, entries.map(function (pair) { return pair[1]; }).concat([1]));
        planHtml = entries.sort(function (a, b) { return b[1] - a[1]; }).map(function (pair) {
          return '<div class="bar-row"><span class="bar-label">' + esc(pair[0]) + '</span><progress class="bar" value="' + pair[1] + '" max="' + max + '"></progress><span class="bar-value">' + pair[1] + '</span></div>';
        }).join('');
      }
    } else {
      planHtml = '<div class="empty"><strong>Нет данных по тарифам</strong>Сервер не вернул subscriptions_by_plan.</div>';
    }

    const currency = (economics && economics.currency) || 'RUB';
    const econRows = flattenForTable(economics, '', []).filter(function (row) {
      // Плоские ключи — основной контракт analytics.economics; вложенные алиасы (ai.*, users.*, revenue.*) не дублируем.
      return row[0] !== 'source' && !/^(ai|users|revenue|period|definitions)\./.test(row[0]);
    });
    const econTable = econRows.length
      ? '<div class="table-wrap"><table class="table compact"><thead><tr><th>Показатель</th><th>Значение</th></tr></thead><tbody>' + econRows.map(function (row) {
        return '<tr><td>' + esc(ECON_LABELS[row[0]] || row[0]) + ' <span class="muted mono small">' + esc(row[0]) + '</span></td><td class="right nowrap">' + esc(formatEconValue(row[0], row[1], currency)) + '</td></tr>';
      }).join('') + '</tbody></table></div>'
      : '<div class="empty"><strong>Нет данных экономики</strong>За выбранный период нет активности.</div>';

    el('ov-content').innerHTML = cardsHtml +
      '<div class="grid-2">' +
      '<section class="card"><div class="card-head"><div><h3>Подписки по тарифам</h3><p class="card-sub">Активные и пробные подписки на платные тарифы</p></div></div>' + planHtml + '</section>' +
      '<section class="card"><div class="card-head"><div><h3>Экономика за ' + days + ' дн.</h3><p class="card-sub">AI-расходы, выручка, ARPU/ARPPU, MRR</p></div>' +
      (economics && economics.source === 'fallback' ? badgeHtml('резервный расчёт', 'warn') : '') + '</div>' + econTable + '</section>' +
      '</div>' +
      '<section class="card"><div class="card-head"><div><h3>Экспорт данных</h3><p class="card-sub">CSV с UTF-8 BOM; скачивание идёт с admin-токеном</p></div></div>' +
      '<div class="btn-row">' +
      '<button type="button" class="btn btn-sm" id="ov-export-econ">Экономика (CSV)</button>' +
      '<button type="button" class="btn btn-sm" id="ov-export-users">Пользователи (CSV)</button>' +
      '<button type="button" class="btn btn-sm" id="ov-export-payments">Платежи (CSV)</button>' +
      '<button type="button" class="btn btn-sm" id="ov-export-tickets">Обращения (CSV)</button>' +
      '</div></section>';

    bindExport('ov-export-econ', '/analytics/export', 'economics.csv', { dataset: 'economics', days: days });
    bindExport('ov-export-users', '/analytics/export', 'users.csv', { dataset: 'users' });
    bindExport('ov-export-payments', '/analytics/export', 'payments.csv', { dataset: 'payments' });
    bindExport('ov-export-tickets', '/analytics/export', 'tickets.csv', { dataset: 'tickets' });
  }

  // =========================================================================
  // 2. Обращения
  // =========================================================================
  function defaultTicketFilters() { return { status: '', category: '', q: '', limit: 20, offset: 0 }; }

  function ticketRowHtml(t) {
    const user = t.user || {};
    return '<tr>' +
      '<td><div class="cell-main mono-cell">' + esc(t.ticket_number) + '</div><div class="cell-sub">' + fmtDate(t.created_at) + '</div></td>' +
      '<td><div class="cell-main">' + esc(user.display_name || '—') + '</div><div class="cell-sub">' + esc(user.email || '') + '</div></td>' +
      '<td>' + badgeHtml(LABELS.ticketCategory[t.category] || t.category, 'accent') + '</td>' +
      '<td><div class="cell-main">' + esc(t.subject) + '</div><div class="cell-text short muted">' + esc(t.last_message_preview || '') + '</div></td>' +
      '<td>' + statusBadge(t.status, LABELS.ticketStatus) + '</td>' +
      '<td>' + badgeHtml(LABELS.priority[t.priority] || t.priority, t.priority === 'high' ? 'danger' : (t.priority === 'low' ? 'muted' : 'info')) + '</td>' +
      '<td class="right">' + Number(t.messages_count || 0) + (t.has_attachments ? ' <span title="Есть вложения">📎</span>' : '') + '</td>' +
      '<td class="col-actions"><button type="button" class="btn btn-sm btn-primary" data-open-ticket="' + esc(t.id) + '">Открыть</button></td>' +
      '</tr>';
  }

  async function renderTickets(seq) {
    const f = getFilters('tickets', defaultTicketFilters());
    viewRoot.innerHTML = pageHead('Обращения в поддержку', 'Поиск по номеру, теме, email и тексту сообщений. Внутренние заметки видны только администраторам и не уведомляют пользователя.',
      filterExportButton('tickets-export')) +
      '<div class="card"><form id="tickets-filter" class="filters" novalidate>' +
      '<label class="field"><span>Статус</span><select name="status"><option value="">Все статусы</option>' + options(LABELS.ticketStatus, f.status) + '</select></label>' +
      '<label class="field"><span>Категория</span><select name="category"><option value="">Все категории</option>' + options(LABELS.ticketCategory, f.category) + '</select></label>' +
      '<label class="field grow"><span>Поиск</span><input type="search" name="q" value="' + esc(f.q) + '" maxlength="200" placeholder="Номер, тема, email, текст"></label>' +
      '<div class="btn-row"><button type="submit" class="btn btn-primary btn-sm">Найти</button><button type="button" class="btn btn-sm" id="tickets-reset">Сбросить</button></div>' +
      '</form></div>' +
      '<div class="card"><div id="tickets-body"><div class="loading">Загрузка обращений…</div></div></div>';

    el('tickets-filter').addEventListener('submit', function (event) {
      event.preventDefault();
      const form = event.currentTarget;
      state.filters.tickets = { status: fv(form, 'status'), category: fv(form, 'category'), q: fv(form, 'q'), limit: f.limit, offset: 0 };
      renderView();
    });
    el('tickets-reset').addEventListener('click', function () { state.filters.tickets = defaultTicketFilters(); renderView(); });
    bindExport('tickets-export', '/tickets/export', 'tickets.csv', { status: f.status, category: f.category, q: f.q });

    const data = await api('/tickets', { query: { status: f.status, category: f.category, q: f.q, limit: f.limit, offset: f.offset } });
    if (!isCurrentView(seq)) return;
    const body = el('tickets-body');
    const items = data.items || [];
    if (!items.length) {
      body.innerHTML = emptyBlock('Обращений не найдено', 'Измените фильтры или дождитесь первых обращений.');
    } else {
      body.innerHTML = '<div class="table-wrap"><table class="table"><thead><tr><th>Номер / создано</th><th>Пользователь</th><th>Категория</th><th>Тема / последнее сообщение</th><th>Статус</th><th>Приоритет</th><th class="right">Сообщ.</th><th></th></tr></thead><tbody>' +
        items.map(ticketRowHtml).join('') + '</tbody></table></div>' + pagerHtml(data.total, f.limit, f.offset, 'tickets');
      body.querySelectorAll('[data-open-ticket]').forEach(function (btn) {
        btn.addEventListener('click', function () { openTicketModal(btn.dataset.openTicket).catch(showError); });
      });
      bindPager('tickets');
    }
  }

  function msgHtml(m) {
    let cls = 'msg-user';
    let role = 'Пользователь';
    let author = 'Пользователь';
    if (m.author_role === 'admin') {
      cls = m.is_internal_note ? 'msg-internal' : 'msg-admin';
      role = m.is_internal_note ? 'внутренняя заметка' : 'администратор';
      author = m.author_name || 'Администратор';
    }
    const atts = (m.attachments || []).map(function (a) {
      const kb = Math.max(1, Math.round(Number(a.size_bytes || 0) / 1024));
      return '<button type="button" class="attach-btn" data-attach-id="' + esc(a.id) + '" data-attach-name="' + esc(a.filename) + '" title="Скачать вложение">📎 ' + esc(a.filename) + ' <span class="muted">· ' + kb + ' КБ</span></button>';
    }).join('');
    return '<div class="msg ' + cls + '"><div class="msg-head"><span class="msg-author">' + esc(author) + '</span><span>' + esc(role) + '</span><span>·</span><span>' + fmtDate(m.created_at) + '</span>' +
      (m.is_internal_note ? badgeHtml('не видна пользователю', 'warn') : '') + '</div>' +
      '<div class="msg-body">' + esc(m.body) + '</div>' +
      (atts ? '<div class="msg-attachments">' + atts + '</div>' : '') + '</div>';
  }

  async function openTicketModal(id) {
    const t = await api('/tickets/' + encodeURIComponent(id));
    const user = t.user || {};
    const messages = t.messages || [];
    const ai = t.ai_report;
    let aiHtml = '';
    if (ai) {
      let sources = '';
      if (ai.sources !== null && ai.sources !== undefined) {
        try { sources = JSON.stringify(ai.sources, null, 2); } catch (e) { sources = String(ai.sources); }
      }
      aiHtml = '<div class="context-box"><h4>Контекст жалобы на ответ AI</h4>' +
        '<dl class="kv compact">' +
        '<dt>Описание пользователя</dt><dd>' + esc(ai.description || '—') + '</dd>' +
        '<dt>Провайдер / модель</dt><dd>' + esc(ai.provider || '—') + ' / ' + esc(ai.model || '—') + '</dd>' +
        '<dt>Версия промпта</dt><dd>' + esc(ai.prompt_version || '—') + '</dd>' +
        '<dt>Время ответа</dt><dd>' + fmtDate(ai.message_created_at) + '</dd>' +
        '<dt>Версия контекста</dt><dd>' + esc(ai.context_version || '—') + '</dd>' +
        '<dt>Статус жалобы</dt><dd>' + statusBadge(ai.status, LABELS.aiStatus) + '</dd>' +
        (ai.admin_note ? '<dt>Заметка админа</dt><dd>' + esc(ai.admin_note) + '</dd>' : '') +
        '</dl>' +
        '<div class="section-title">Снимок сообщения тьютора</div><pre class="text-block">' + esc(ai.message_text || '') + '</pre>' +
        (sources ? '<div class="section-title">Источники</div><pre class="code">' + esc(sources) + '</pre>' : '') +
        '</div>';
    }
    const metaRows = [
      ['Пользователь', esc(user.display_name || '—') + ' <span class="muted small">' + esc(user.email || '') + (user.role ? ' · ' + esc(user.role) : '') + '</span>'],
      ['Создано', fmtDate(t.created_at)],
      ['Последнее сообщение', fmtDate(t.last_message_at)],
      ['Закрыто', t.closed_at ? fmtDate(t.closed_at) : '—'],
      ['ID обращения', '<span class="mono-cell">' + esc(t.id) + '</span>'],
    ];
    if (t.tutor_session_id) metaRows.push(['Сессия тьютора', '<span class="mono-cell">' + esc(t.tutor_session_id) + '</span>']);
    if (t.task) metaRows.push(['Задание', '<span class="mono">' + esc(t.task.slug) + '</span> <span class="muted">· ' + esc(t.task.exam_type || '') + '</span><div class="small muted">' + esc(t.task.statement_preview || '') + '</div>']);
    else if (t.task_id) metaRows.push(['Задание ID', '<span class="mono-cell">' + esc(t.task_id) + '</span>']);
    if (t.ai_error_report_id) metaRows.push(['AI-жалоба ID', '<span class="mono-cell">' + esc(t.ai_error_report_id) + '</span>']);
    const kvHtml = '<dl class="kv compact">' + metaRows.map(function (row) { return '<dt>' + esc(row[0]) + '</dt><dd>' + row[1] + '</dd>'; }).join('') + '</dl>';

    openModal('Обращение ' + t.ticket_number,
      '<div class="inline-actions mb-8">' + statusBadge(t.status, LABELS.ticketStatus) + badgeHtml(LABELS.ticketCategory[t.category] || t.category, 'accent') + badgeHtml('Приоритет: ' + (LABELS.priority[t.priority] || t.priority), t.priority === 'high' ? 'danger' : (t.priority === 'low' ? 'muted' : 'info')) + '</div>' +
      '<h3 class="mb-8">' + esc(t.subject) + '</h3>' + kvHtml + aiHtml +
      '<div class="section-title">Переписка <span class="tab-count">' + messages.length + '</span></div>' +
      '<div class="thread">' + (messages.length ? messages.map(msgHtml).join('') : emptyBlock('Сообщений нет', '')) + '</div>' +
      '<div class="reply-box"><h4>Ответ администратора</h4>' +
      '<div class="form-grid">' +
      '<label class="field span-2"><span>Сообщение</span><textarea id="ticket-reply-message" maxlength="4000" placeholder="Текст ответа пользователю или внутренняя заметка…"></textarea></label>' +
      '<label class="field"><span>Статус после ответа</span><select id="ticket-reply-status"><option value="">По умолчанию — «Ждём ответа»</option>' + options(LABELS.ticketStatus, '') + '</select></label>' +
      '<div class="field"><span>Видимость</span><label class="checkbox-field"><input type="checkbox" id="ticket-reply-internal"> Внутренняя заметка (не видна пользователю)</label></div>' +
      '</div>' +
      '<p class="hint mt-8">Внутренняя заметка не меняет статус и не отправляет уведомление. Обычный ответ переводит обращение в «Ждём ответа», если статус не выбран явно. При переводе в «Решено» пользователь и родители получают уведомление.</p>' +
      '<p id="ticket-reply-error" class="form-error mt-8 hidden" role="alert"></p>' +
      '<div class="btn-row mt-12"><button type="button" class="btn btn-primary" id="ticket-reply-send">Отправить</button></div></div>' +
      '<hr class="divider">' +
      '<div class="inline-form">' +
      '<label class="field"><span>Статус обращения</span><select id="ticket-edit-status">' + options(LABELS.ticketStatus, t.status) + '</select></label>' +
      '<label class="field"><span>Приоритет</span><select id="ticket-edit-priority">' + options(LABELS.priority, t.priority) + '</select></label>' +
      '<div class="btn-row"><button type="button" class="btn btn-sm" id="ticket-update">Сохранить статус</button></div>' +
      '</div>', { wide: true });

    el('ticket-reply-send').addEventListener('click', async function () {
      const errEl = el('ticket-reply-error');
      clearInlineError(errEl);
      const message = el('ticket-reply-message').value.trim();
      const internal = el('ticket-reply-internal').checked;
      const status = el('ticket-reply-status').value;
      if (!message) { showInlineError(errEl, 'Введите текст сообщения.'); return; }
      const btn = el('ticket-reply-send');
      btn.disabled = true;
      btn.textContent = 'Отправка…';
      try {
        const body = { message: message, is_internal_note: internal };
        if (!internal && status) body.status = status;
        await api('/tickets/' + encodeURIComponent(t.id) + '/messages', { method: 'POST', body: body });
        toast(internal ? 'Внутренняя заметка сохранена.' : 'Ответ отправлен; пользователь уведомлён.', 'success');
        await renderView();
        await openTicketModal(t.id);
      } catch (error) {
        if (error && error.status === 401) return;
        showInlineError(errEl, error.message);
        btn.disabled = false;
        btn.textContent = 'Отправить';
      }
    });

    el('ticket-update').addEventListener('click', async function () {
      const btn = el('ticket-update');
      btn.disabled = true;
      try {
        await api('/tickets/' + encodeURIComponent(t.id), { method: 'PATCH', body: { status: el('ticket-edit-status').value, priority: el('ticket-edit-priority').value } });
        toast('Статус и приоритет обновлены.', 'success');
        await renderView();
        await openTicketModal(t.id);
      } catch (error) {
        if (error && error.status === 401) return;
        showError(error);
        btn.disabled = false;
      }
    });
  }

  // =========================================================================
  // 3. Отзывы
  // =========================================================================
  function defaultReviewFilters() { return { status: '', rating: '', q: '', limit: 20, offset: 0 }; }

  async function renderReviews(seq) {
    const f = getFilters('reviews', defaultReviewFilters());
    viewRoot.innerHTML = pageHead('Отзывы о приложении', 'Модерация публичных отзывов: скрытые отзывы не показываются в приложении. Заметка модератора хранится только в админке.',
      filterExportButton('reviews-export')) +
      '<div class="card"><form id="reviews-filter" class="filters" novalidate>' +
      '<label class="field"><span>Статус</span><select name="status"><option value="">Все статусы</option>' + options(LABELS.reviewStatus, f.status) + '</select></label>' +
      '<label class="field"><span>Оценка</span><select name="rating"><option value="">Любая</option>' + [5, 4, 3, 2, 1].map(function (r) { return '<option value="' + r + '"' + (String(r) === String(f.rating) ? ' selected' : '') + '>' + r + ' ★</option>'; }).join('') + '</select></label>' +
      '<label class="field grow"><span>Поиск</span><input type="search" name="q" value="' + esc(f.q) + '" maxlength="200" placeholder="Текст отзыва, email, имя"></label>' +
      '<div class="btn-row"><button type="submit" class="btn btn-primary btn-sm">Найти</button><button type="button" class="btn btn-sm" id="reviews-reset">Сбросить</button></div>' +
      '</form></div><div class="card"><div id="reviews-body"><div class="loading">Загрузка отзывов…</div></div></div>';

    el('reviews-filter').addEventListener('submit', function (event) {
      event.preventDefault();
      const form = event.currentTarget;
      state.filters.reviews = { status: fv(form, 'status'), rating: fv(form, 'rating'), q: fv(form, 'q'), limit: f.limit, offset: 0 };
      renderView();
    });
    el('reviews-reset').addEventListener('click', function () { state.filters.reviews = defaultReviewFilters(); renderView(); });
    bindExport('reviews-export', '/reviews/export', 'reviews.csv', { rating: f.rating, status: f.status, q: f.q });

    const data = await api('/reviews', { query: { rating: f.rating, status: f.status, q: f.q, limit: f.limit, offset: f.offset } });
    if (!isCurrentView(seq)) return;
    const body = el('reviews-body');
    const items = data.items || [];
    if (!items.length) { body.innerHTML = emptyBlock('Отзывов не найдено', 'Измените фильтры.'); return; }
    body.innerHTML = '<div class="table-wrap"><table class="table"><thead><tr><th>Дата</th><th>Пользователь</th><th>Оценка</th><th>Текст</th><th>Статус</th><th></th></tr></thead><tbody>' +
      items.map(function (r) {
        const user = r.user || {};
        return '<tr><td class="nowrap">' + fmtDate(r.created_at) + '</td>' +
          '<td><div class="cell-main">' + esc(user.display_name || '—') + '</div><div class="cell-sub">' + esc(user.email || '') + '</div></td>' +
          '<td><span class="stars">' + stars(r.rating) + '</span><span class="rating-num">' + esc(r.rating) + '</span></td>' +
          '<td><div class="cell-text short">' + esc(r.text || '— без текста —') + '</div></td>' +
          '<td>' + statusBadge(r.status, LABELS.reviewStatus) + '</td>' +
          '<td class="col-actions"><button type="button" class="btn btn-sm" data-open-review="' + esc(r.id) + '">Открыть</button></td></tr>';
      }).join('') + '</tbody></table></div>' + pagerHtml(data.total, f.limit, f.offset, 'reviews');
    body.querySelectorAll('[data-open-review]').forEach(function (btn) {
      const item = items.filter(function (r) { return r.id === btn.dataset.openReview; })[0];
      btn.addEventListener('click', function () { if (item) openReviewModal(item); });
    });
    bindPager('reviews');
  }

  function openReviewModal(r) {
    const user = r.user || {};
    openModal('Отзыв о приложении',
      '<dl class="kv compact"><dt>Пользователь</dt><dd>' + esc(user.display_name || '—') + ' <span class="muted small">' + esc(user.email || '') + '</span></dd>' +
      '<dt>Оценка</dt><dd><span class="stars">' + stars(r.rating) + '</span> <span class="rating-num">' + esc(r.rating) + ' / 5</span></dd>' +
      '<dt>Создан</dt><dd>' + fmtDate(r.created_at) + '</dd><dt>Изменён</dt><dd>' + fmtDate(r.updated_at) + '</dd>' +
      '<dt>ID</dt><dd class="mono-cell">' + esc(r.id) + '</dd></dl>' +
      '<div class="section-title">Текст отзыва</div><pre class="text-block">' + esc(r.text || '— без текста —') + '</pre>' +
      '<div class="form-grid mt-12">' +
      '<label class="field"><span>Статус</span><select id="review-status">' + options(LABELS.reviewStatus, r.status) + '</select></label>' +
      '<label class="field span-2"><span>Заметка модератора (необязательно)</span><textarea id="review-note" maxlength="1000" placeholder="Причина скрытия или комментарий">' + esc(r.moderation_note || '') + '</textarea></label>' +
      '</div><p id="review-error" class="form-error mt-8 hidden" role="alert"></p>' +
      '<div class="btn-row mt-12"><button type="button" class="btn btn-primary" id="review-save">Сохранить</button></div>');
    el('review-save').addEventListener('click', async function () {
      const errEl = el('review-error');
      clearInlineError(errEl);
      const btn = el('review-save');
      btn.disabled = true;
      try {
        const note = el('review-note').value.trim();
        await api('/reviews/' + encodeURIComponent(r.id), { method: 'PATCH', body: { status: el('review-status').value, moderation_note: note || null } });
        toast('Отзыв обновлён.', 'success');
        closeModal();
        await renderView();
      } catch (error) {
        if (error && error.status === 401) return;
        showInlineError(errEl, error.message);
        btn.disabled = false;
      }
    });
  }

  // =========================================================================
  // 4. Фидбек
  // =========================================================================
  function defaultFeedbackFilters() { return { status: '', category: '', rating: '', q: '', limit: 20, offset: 0 }; }

  async function renderFeedback(seq) {
    const f = getFilters('feedback', defaultFeedbackFilters());
    viewRoot.innerHTML = pageHead('Обратная связь', 'Идеи, баги и замечания к контенту. Обработка фиксируется в аудите; заметка администратора пользователю не показывается.',
      filterExportButton('feedback-export')) +
      '<div class="card"><form id="feedback-filter" class="filters" novalidate>' +
      '<label class="field"><span>Статус</span><select name="status"><option value="">Все статусы</option>' + options(LABELS.feedbackStatus, f.status) + '</select></label>' +
      '<label class="field"><span>Категория</span><select name="category"><option value="">Все категории</option>' + options(LABELS.feedbackCategory, f.category) + '</select></label>' +
      '<label class="field"><span>Оценка</span><select name="rating"><option value="">Любая</option>' + [5, 4, 3, 2, 1].map(function (r) { return '<option value="' + r + '"' + (String(r) === String(f.rating) ? ' selected' : '') + '>' + r + ' ★</option>'; }).join('') + '</select></label>' +
      '<label class="field grow"><span>Поиск</span><input type="search" name="q" value="' + esc(f.q) + '" maxlength="200" placeholder="Текст, email, имя"></label>' +
      '<div class="btn-row"><button type="submit" class="btn btn-primary btn-sm">Найти</button><button type="button" class="btn btn-sm" id="feedback-reset">Сбросить</button></div>' +
      '</form></div><div class="card"><div id="feedback-body"><div class="loading">Загрузка обратной связи…</div></div></div>';

    el('feedback-filter').addEventListener('submit', function (event) {
      event.preventDefault();
      const form = event.currentTarget;
      state.filters.feedback = { status: fv(form, 'status'), category: fv(form, 'category'), rating: fv(form, 'rating'), q: fv(form, 'q'), limit: f.limit, offset: 0 };
      renderView();
    });
    el('feedback-reset').addEventListener('click', function () { state.filters.feedback = defaultFeedbackFilters(); renderView(); });
    bindExport('feedback-export', '/feedback/export', 'feedback.csv', { status: f.status, category: f.category, rating: f.rating, q: f.q });

    const data = await api('/feedback', { query: { status: f.status, category: f.category, rating: f.rating, q: f.q, limit: f.limit, offset: f.offset } });
    if (!isCurrentView(seq)) return;
    const body = el('feedback-body');
    const items = data.items || [];
    if (!items.length) { body.innerHTML = emptyBlock('Сообщений нет', 'Измените фильтры.'); return; }
    body.innerHTML = '<div class="table-wrap"><table class="table"><thead><tr><th>Дата</th><th>Пользователь</th><th>Категория</th><th>Оценка</th><th>Сообщение</th><th>Статус</th><th></th></tr></thead><tbody>' +
      items.map(function (fb) {
        const user = fb.user || {};
        return '<tr><td class="nowrap">' + fmtDate(fb.created_at) + '</td>' +
          '<td><div class="cell-main">' + esc(user.display_name || '—') + '</div><div class="cell-sub">' + esc(user.email || '') + '</div></td>' +
          '<td>' + badgeHtml(LABELS.feedbackCategory[fb.category] || fb.category, 'accent') + '</td>' +
          '<td>' + (fb.rating ? '<span class="stars">' + stars(fb.rating) + '</span>' : '<span class="muted">—</span>') + '</td>' +
          '<td><div class="cell-text short">' + esc(fb.message) + '</div>' + (fb.attachment ? ' <span class="pill">📎 ' + esc(fb.attachment.filename) + '</span>' : '') + '</td>' +
          '<td>' + statusBadge(fb.status, LABELS.feedbackStatus) + '</td>' +
          '<td class="col-actions"><button type="button" class="btn btn-sm" data-open-feedback="' + esc(fb.id) + '">Открыть</button></td></tr>';
      }).join('') + '</tbody></table></div>' + pagerHtml(data.total, f.limit, f.offset, 'feedback');
    body.querySelectorAll('[data-open-feedback]').forEach(function (btn) {
      const item = items.filter(function (fb) { return fb.id === btn.dataset.openFeedback; })[0];
      btn.addEventListener('click', function () { if (item) openFeedbackModal(item); });
    });
    bindPager('feedback');
  }

  function openFeedbackModal(fb) {
    const user = fb.user || {};
    const att = fb.attachment
      ? '<div class="section-title">Вложение</div><button type="button" class="attach-btn" data-attach-id="' + esc(fb.attachment.id) + '" data-attach-name="' + esc(fb.attachment.filename) + '">📎 ' + esc(fb.attachment.filename) + ' <span class="muted">· ' + Math.max(1, Math.round(Number(fb.attachment.size_bytes || 0) / 1024)) + ' КБ</span></button>'
      : '';
    openModal('Сообщение обратной связи',
      '<dl class="kv compact"><dt>Пользователь</dt><dd>' + esc(user.display_name || '—') + ' <span class="muted small">' + esc(user.email || '') + '</span></dd>' +
      '<dt>Категория</dt><dd>' + badgeHtml(LABELS.feedbackCategory[fb.category] || fb.category, 'accent') + '</dd>' +
      '<dt>Оценка</dt><dd>' + (fb.rating ? '<span class="stars">' + stars(fb.rating) + '</span>' : '—') + '</dd>' +
      '<dt>Создано</dt><dd>' + fmtDate(fb.created_at) + '</dd><dt>ID</dt><dd class="mono-cell">' + esc(fb.id) + '</dd></dl>' +
      '<div class="section-title">Сообщение</div><pre class="text-block">' + esc(fb.message) + '</pre>' + att +
      '<div class="form-grid mt-12">' +
      '<label class="field"><span>Статус</span><select id="feedback-status">' + options({ reviewed: 'Просмотрено', archived: 'В архиве' }, fb.status === 'archived' ? 'archived' : 'reviewed') + '</select></label>' +
      '<label class="field span-2"><span>Заметка администратора (не видна пользователю)</span><textarea id="feedback-note" maxlength="2000" placeholder="Комментарий для команды">' + esc(fb.admin_note || '') + '</textarea></label>' +
      '</div><p id="feedback-error" class="form-error mt-8 hidden" role="alert"></p>' +
      '<div class="btn-row mt-12"><button type="button" class="btn btn-primary" id="feedback-save">Сохранить</button></div>');
    el('feedback-save').addEventListener('click', async function () {
      const errEl = el('feedback-error');
      clearInlineError(errEl);
      const btn = el('feedback-save');
      btn.disabled = true;
      try {
        const note = el('feedback-note').value.trim();
        await api('/feedback/' + encodeURIComponent(fb.id), { method: 'PATCH', body: { status: el('feedback-status').value, admin_note: note || null } });
        toast('Сообщение обратной связи обновлено.', 'success');
        closeModal();
        await renderView();
      } catch (error) {
        if (error && error.status === 401) return;
        showInlineError(errEl, error.message);
        btn.disabled = false;
      }
    });
  }

  // =========================================================================
  // 5. Жалобы на AI + Quality Events
  // =========================================================================
  function defaultAiFilters() { return { status: '', q: '', limit: 20, offset: 0 }; }
  function defaultQeFilters() { return { event_type: '', severity: '', status: '', q: '', limit: 20, offset: 0 }; }

  async function renderAi(seq) {
    const tab = state.aiTab === 'quality' ? 'quality' : 'reports';
    viewRoot.innerHTML = pageHead('Жалобы на AI и контроль качества', 'Жалобы содержат только снимок сообщения тьютора, задание, источники, модель/промпт и время — без истории диалога и лишних ПДн. События качества фиксируют конфликты верификации, галлюцинации источников и ручные проверки.',
      filterExportButton('ai-export')) +
      tabsHtml([{ value: 'reports', label: 'Жалобы на ответы AI' }, { value: 'quality', label: 'Quality Events' }], tab, 'ai-tab') +
      '<div id="ai-content"><div class="card"><div class="loading">Загрузка…</div></div></div>';

    viewRoot.querySelectorAll('[data-ai-tab]').forEach(function (btn) {
      btn.addEventListener('click', function () { state.aiTab = btn.dataset.aiTab; renderView(); });
    });

    if (tab === 'reports') {
      const f = getFilters('aiReports', defaultAiFilters());
      el('ai-content').innerHTML = '<div class="card"><form id="ai-filter" class="filters" novalidate>' +
        '<label class="field"><span>Статус</span><select name="status"><option value="">Все статусы</option>' + options(LABELS.aiStatus, f.status) + '</select></label>' +
        '<label class="field grow"><span>Поиск</span><input type="search" name="q" value="' + esc(f.q) + '" maxlength="200" placeholder="Описание, текст ответа, модель, email, номер обращения"></label>' +
        '<div class="btn-row"><button type="submit" class="btn btn-primary btn-sm">Найти</button><button type="button" class="btn btn-sm" id="ai-reset">Сбросить</button></div>' +
        '</form></div><div class="card"><div id="ai-body"><div class="loading">Загрузка жалоб…</div></div></div>';
      el('ai-filter').addEventListener('submit', function (event) {
        event.preventDefault();
        const form = event.currentTarget;
        state.filters.aiReports = { status: fv(form, 'status'), q: fv(form, 'q'), limit: f.limit, offset: 0 };
        renderView();
      });
      el('ai-reset').addEventListener('click', function () { state.filters.aiReports = defaultAiFilters(); renderView(); });
      bindExport('ai-export', '/ai-reports/export', 'ai_reports.csv', { status: f.status, q: f.q });

      const data = await api('/ai-reports', { query: { status: f.status, q: f.q, limit: f.limit, offset: f.offset } });
      if (!isCurrentView(seq)) return;
      const body = el('ai-body');
      const items = data.items || [];
      if (!items.length) { body.innerHTML = emptyBlock('Жалоб не найдено', 'Измените фильтры.'); return; }
      body.innerHTML = '<div class="table-wrap"><table class="table"><thead><tr><th>Дата</th><th>Пользователь</th><th>Обращение</th><th>Статус</th><th>Описание</th><th>Модель</th><th></th></tr></thead><tbody>' +
        items.map(function (r) {
          const user = r.user || {};
          return '<tr><td class="nowrap">' + fmtDate(r.created_at) + '</td>' +
            '<td><div class="cell-main">' + esc(user.display_name || '—') + '</div><div class="cell-sub">' + esc(user.email || '') + '</div></td>' +
            '<td class="mono-cell">' + esc(r.ticket_number || '—') + '</td>' +
            '<td>' + statusBadge(r.status, LABELS.aiStatus) + '</td>' +
            '<td><div class="cell-text short">' + esc(r.description || '— без описания —') + '</div></td>' +
            '<td><div class="cell-sub">' + esc(r.provider || '—') + ' / ' + esc(r.model || '—') + '</div></td>' +
            '<td class="col-actions"><button type="button" class="btn btn-sm" data-open-ai="' + esc(r.id) + '">Открыть</button></td></tr>';
        }).join('') + '</tbody></table></div>' + pagerHtml(data.total, f.limit, f.offset, 'aiReports');
      body.querySelectorAll('[data-open-ai]').forEach(function (btn) {
        btn.addEventListener('click', function () { openAiReportModal(btn.dataset.openAi).catch(showError); });
      });
      bindPager('aiReports');
      return;
    }

    const f = getFilters('qualityEvents', defaultQeFilters());
    el('ai-content').innerHTML = '<div class="card"><form id="qe-filter" class="filters" novalidate>' +
      '<label class="field"><span>Тип события</span><select name="event_type"><option value="">Все типы</option>' + options(LABELS.qeType, f.event_type) + '</select></label>' +
      '<label class="field"><span>Важность</span><select name="severity"><option value="">Любая</option>' + options(LABELS.qeSeverity, f.severity) + '</select></label>' +
      '<label class="field"><span>Статус</span><select name="status"><option value="">Все статусы</option>' + options(LABELS.qeStatus, f.status) + '</select></label>' +
      '<label class="field grow"><span>Поиск</span><input type="search" name="q" value="' + esc(f.q) + '" maxlength="200" placeholder="Модель, провайдер, email, details"></label>' +
      '<div class="btn-row"><button type="submit" class="btn btn-primary btn-sm">Найти</button><button type="button" class="btn btn-sm" id="qe-reset">Сбросить</button></div>' +
      '</form></div><div class="card"><div id="qe-body"><div class="loading">Загрузка событий…</div></div></div>';
    el('qe-filter').addEventListener('submit', function (event) {
      event.preventDefault();
      const form = event.currentTarget;
      state.filters.qualityEvents = { event_type: fv(form, 'event_type'), severity: fv(form, 'severity'), status: fv(form, 'status'), q: fv(form, 'q'), limit: f.limit, offset: 0 };
      renderView();
    });
    el('qe-reset').addEventListener('click', function () { state.filters.qualityEvents = defaultQeFilters(); renderView(); });
    bindExport('ai-export', '/quality-events/export', 'quality_events.csv', { event_type: f.event_type, severity: f.severity, status: f.status, q: f.q });

    const data = await api('/quality-events', { query: { event_type: f.event_type, severity: f.severity, status: f.status, q: f.q, limit: f.limit, offset: f.offset } });
    if (!isCurrentView(seq)) return;
    const body = el('qe-body');
    const items = data.items || [];
    if (!items.length) { body.innerHTML = emptyBlock('Событий не найдено', 'Измените фильтры.'); return; }
    body.innerHTML = '<div class="table-wrap"><table class="table"><thead><tr><th>Дата</th><th>Тип</th><th>Важность</th><th>Пользователь</th><th>Модель</th><th>Статус</th><th></th></tr></thead><tbody>' +
      items.map(function (q) {
        const user = q.user || {};
        return '<tr><td class="nowrap">' + fmtDate(q.created_at) + '</td>' +
          '<td><div class="cell-main">' + esc(LABELS.qeType[q.event_type] || q.event_type) + '</div><div class="cell-sub mono">' + esc(q.event_type) + '</div></td>' +
          '<td>' + badgeHtml(LABELS.qeSeverity[q.severity] || q.severity, q.severity === 'high' ? 'danger' : (q.severity === 'low' ? 'muted' : 'warn')) + '</td>' +
          '<td>' + (q.user ? '<div class="cell-main">' + esc(user.display_name || '—') + '</div><div class="cell-sub">' + esc(user.email || '') + '</div>' : '<span class="muted">—</span>') + '</td>' +
          '<td><div class="cell-sub">' + esc(q.provider || '—') + ' / ' + esc(q.model || '—') + '</div></td>' +
          '<td>' + statusBadge(q.status, LABELS.qeStatus) + '</td>' +
          '<td class="col-actions"><button type="button" class="btn btn-sm" data-open-qe="' + esc(q.id) + '">Открыть</button></td></tr>';
      }).join('') + '</tbody></table></div>' + pagerHtml(data.total, f.limit, f.offset, 'qualityEvents');
    body.querySelectorAll('[data-open-qe]').forEach(function (btn) {
      const item = items.filter(function (q) { return q.id === btn.dataset.openQe; })[0];
      btn.addEventListener('click', function () { if (item) openQualityEventModal(item); });
    });
    bindPager('qualityEvents');
  }

  async function openAiReportModal(id) {
    const r = await api('/ai-reports/' + encodeURIComponent(id));
    const user = r.user || {};
    let sources = '';
    if (r.sources !== null && r.sources !== undefined) {
      try { sources = JSON.stringify(r.sources, null, 2); } catch (e) { sources = String(r.sources); }
    }
    const ticket = r.ticket;
    const task = r.task;
    openModal('Жалоба на ответ AI',
      '<div class="inline-actions mb-8">' + statusBadge(r.status, LABELS.aiStatus) + badgeHtml(r.provider || '—', 'muted') + badgeHtml(r.model || '—', 'accent') + '</div>' +
      '<dl class="kv compact">' +
      '<dt>Пользователь</dt><dd>' + esc(user.display_name || '—') + ' <span class="muted small">' + esc(user.email || '') + '</span></dd>' +
      '<dt>Обращение</dt><dd>' + (ticket ? '<span class="mono">' + esc(ticket.ticket_number) + '</span> ' + statusBadge(ticket.status, LABELS.ticketStatus) : '—') + '</dd>' +
      '<dt>Задание</dt><dd>' + (task ? '<span class="mono">' + esc(task.slug) + '</span> <span class="muted">· ' + esc(task.exam_type || '') + '</span><div class="small muted">' + esc(task.statement_preview || '') + '</div>' : '—') + '</dd>' +
      '<dt>Провайдер / модель / промпт</dt><dd>' + esc(r.provider || '—') + ' / ' + esc(r.model || '—') + ' / ' + esc(r.prompt_version || '—') + '</dd>' +
      '<dt>Время ответа тьютора</dt><dd>' + fmtDate(r.message_created_at) + '</dd>' +
      '<dt>Создана</dt><dd>' + fmtDate(r.created_at) + '</dd><dt>Обновлена</dt><dd>' + fmtDate(r.updated_at) + '</dd>' +
      '<dt>Версия контекста</dt><dd>' + esc(r.context_version || '—') + '</dd>' +
      '<dt>ID жалобы</dt><dd class="mono-cell">' + esc(r.id) + '</dd>' +
      '</dl>' +
      '<div class="context-box"><h4>Описание пользователя</h4><pre class="text-block">' + esc(r.description || '— пользователь не оставил пояснений —') + '</pre>' +
      '<div class="section-title">Снимок сообщения тьютора</div><pre class="text-block">' + esc(r.message_text || '') + '</pre>' +
      (sources ? '<div class="section-title">Источники</div><pre class="code">' + esc(sources) + '</pre>' : '') + '</div>' +
      '<div class="form-grid">' +
      '<label class="field"><span>Статус жалобы</span><select id="ai-status">' + options(LABELS.aiStatus, r.status) + '</select></label>' +
      '<label class="field span-2"><span>Заметка администратора (не видна пользователю)</span><textarea id="ai-note" maxlength="2000" placeholder="Вывод проверки">' + esc(r.admin_note || '') + '</textarea></label>' +
      '</div><p id="ai-error" class="form-error mt-8 hidden" role="alert"></p>' +
      '<div class="btn-row mt-12"><button type="button" class="btn btn-primary" id="ai-save">Сохранить</button>' +
      (ticket ? '<button type="button" class="btn" id="ai-open-ticket">Открыть обращение</button>' : '') + '</div>');
    if (ticket) {
      el('ai-open-ticket').addEventListener('click', function () { openTicketModal(ticket.id).catch(showError); });
    }
    el('ai-save').addEventListener('click', async function () {
      const errEl = el('ai-error');
      clearInlineError(errEl);
      const btn = el('ai-save');
      btn.disabled = true;
      try {
        const note = el('ai-note').value.trim();
        await api('/ai-reports/' + encodeURIComponent(r.id), { method: 'PATCH', body: { status: el('ai-status').value, admin_note: note || null } });
        toast('Жалоба обновлена.', 'success');
        closeModal();
        await renderView();
      } catch (error) {
        if (error && error.status === 401) return;
        showInlineError(errEl, error.message);
        btn.disabled = false;
      }
    });
  }

  function openQualityEventModal(q) {
    let details = '';
    if (q.details !== null && q.details !== undefined) {
      try { details = JSON.stringify(q.details, null, 2); } catch (e) { details = String(q.details); }
    }
    const user = q.user || {};
    openModal('Событие контроля качества',
      '<div class="inline-actions mb-8">' + statusBadge(q.status, LABELS.qeStatus) + badgeHtml(LABELS.qeSeverity[q.severity] || q.severity, q.severity === 'high' ? 'danger' : (q.severity === 'low' ? 'muted' : 'warn')) + badgeHtml(LABELS.qeType[q.event_type] || q.event_type, 'accent') + '</div>' +
      '<dl class="kv compact">' +
      '<dt>Тип</dt><dd><span class="mono">' + esc(q.event_type) + '</span></dd>' +
      '<dt>Создано</dt><dd>' + fmtDate(q.created_at) + '</dd>' +
      '<dt>Решено</dt><dd>' + (q.resolved_at ? fmtDate(q.resolved_at) : '—') + '</dd>' +
      '<dt>Пользователь</dt><dd>' + (user.email ? esc(user.display_name || '—') + ' <span class="muted small">' + esc(user.email) + '</span>' : '—') + '</dd>' +
      '<dt>Провайдер / модель / промпт</dt><dd>' + esc(q.provider || '—') + ' / ' + esc(q.model || '—') + ' / ' + esc(q.prompt_version || '—') + '</dd>' +
      (q.task_id ? '<dt>Задание ID</dt><dd class="mono-cell">' + esc(q.task_id) + '</dd>' : '') +
      (q.tutor_session_id ? '<dt>Сессия тьютора</dt><dd class="mono-cell">' + esc(q.tutor_session_id) + '</dd>' : '') +
      (q.tutor_message_id ? '<dt>Сообщение тьютора</dt><dd class="mono-cell">' + esc(q.tutor_message_id) + '</dd>' : '') +
      '</dl>' +
      '<div class="section-title">Детали</div>' + (details ? '<pre class="code">' + esc(details) + '</pre>' : '<span class="muted">Нет деталей</span>') +
      '<div class="form-grid mt-12"><label class="field"><span>Статус события</span><select id="qe-status">' + options({ reviewed: 'Просмотрено', resolved: 'Решено' }, q.status === 'resolved' ? 'resolved' : 'reviewed') + '</select></label></div>' +
      '<p id="qe-error" class="form-error mt-8 hidden" role="alert"></p>' +
      '<div class="btn-row mt-12"><button type="button" class="btn btn-primary" id="qe-save">Сохранить</button></div>');
    el('qe-save').addEventListener('click', async function () {
      const errEl = el('qe-error');
      clearInlineError(errEl);
      const btn = el('qe-save');
      btn.disabled = true;
      try {
        await api('/quality-events/' + encodeURIComponent(q.id), { method: 'PATCH', body: { status: el('qe-status').value } });
        toast('Событие качества обновлено.', 'success');
        closeModal();
        await renderView();
      } catch (error) {
        if (error && error.status === 401) return;
        showInlineError(errEl, error.message);
        btn.disabled = false;
      }
    });
  }

  // =========================================================================
  // 6. Проверка ответов (manual review)
  // =========================================================================
  function defaultVerificationFilters() { return { status: '', needs_review: '', task_id: '', limit: 20, offset: 0 }; }

  async function renderVerification(seq) {
    const f = getFilters('verification', defaultVerificationFilters());
    viewRoot.innerHTML = pageHead('Ручная проверка ответов', 'Результаты Verification Engine. Ручная проверка эксперта ставит method=manual_review, level=5, confidence=1.0, снимает requires_manual_review и пишет событие качества manual_review + аудит.') +
      '<div class="card"><form id="verification-filter" class="filters" novalidate>' +
      '<label class="field"><span>Ручная проверка</span><select name="needs_review"><option value="">Все</option><option value="true"' + (f.needs_review === 'true' ? ' selected' : '') + '>Требуют проверки</option><option value="false"' + (f.needs_review === 'false' ? ' selected' : '') + '>Не требуют</option></select></label>' +
      '<label class="field"><span>Статус</span><select name="status"><option value="">Все статусы</option>' + options(LABELS.verStatus, f.status) + '</select></label>' +
      '<label class="field grow"><span>ID задания (UUID)</span><input type="search" name="task_id" value="' + esc(f.task_id) + '" maxlength="36" placeholder="например, 0d7f…" spellcheck="false"></label>' +
      '<div class="btn-row"><button type="submit" class="btn btn-primary btn-sm">Найти</button><button type="button" class="btn btn-sm" id="verification-reset">Сбросить</button></div>' +
      '</form></div><div class="card"><div id="verification-body"><div class="loading">Загрузка результатов…</div></div></div>';

    el('verification-filter').addEventListener('submit', function (event) {
      event.preventDefault();
      const form = event.currentTarget;
      state.filters.verification = { status: fv(form, 'status'), needs_review: fv(form, 'needs_review'), task_id: fv(form, 'task_id'), limit: f.limit, offset: 0 };
      renderView();
    });
    el('verification-reset').addEventListener('click', function () { state.filters.verification = defaultVerificationFilters(); renderView(); });

    const data = await api('/verification/results', { query: { status: f.status, needs_review: f.needs_review, task_id: f.task_id, limit: f.limit, offset: f.offset } });
    if (!isCurrentView(seq)) return;
    const body = el('verification-body');
    const items = data.items || [];
    state.verificationById = new Map();
    items.forEach(function (item) { state.verificationById.set(item.id, item); });
    if (!items.length) { body.innerHTML = emptyBlock('Результатов не найдено', 'Измените фильтры или дождитесь проверок ответов.'); return; }
    body.innerHTML = '<div class="table-wrap"><table class="table"><thead><tr><th>Дата</th><th>Пользователь / задание</th><th>Ответ</th><th>Вердикт</th><th>Метод</th><th>Уверен.</th><th>Статус</th><th></th></tr></thead><tbody>' +
      items.map(function (r) {
        const user = r.user || {};
        return '<tr><td class="nowrap">' + fmtDate(r.created_at) + '</td>' +
          '<td><div class="cell-main">' + esc(user.display_name || user.email || '—') + '</div><div class="cell-sub">' + esc(r.task_slug || r.task_id || '—') + '</div></td>' +
          '<td><div class="cell-text short">' + esc(r.answer_text || '—') + '</div>' + (r.requires_manual_review ? ' ' + badgeHtml('нужна проверка', 'warn') : '') + '</td>' +
          '<td>' + (r.is_correct ? badgeHtml('Верно', 'ok') : badgeHtml('Неверно', 'danger')) + '</td>' +
          '<td><div class="cell-sub mono">' + esc(r.verification_method) + '</div><div class="cell-sub">уровень ' + esc(r.verification_level === null || r.verification_level === undefined ? '—' : r.verification_level) + '</div></td>' +
          '<td class="nowrap">' + esc(Math.round(Number(r.confidence || 0) * 100)) + '%</td>' +
          '<td>' + statusBadge(r.status, LABELS.verStatus) + '</td>' +
          '<td class="col-actions"><button type="button" class="btn btn-sm ' + (r.requires_manual_review ? 'btn-primary' : '') + '" data-open-verification="' + esc(r.id) + '">Проверить</button></td></tr>';
      }).join('') + '</tbody></table></div>' + pagerHtml(data.total, f.limit, f.offset, 'verification');
    body.querySelectorAll('[data-open-verification]').forEach(function (btn) {
      btn.addEventListener('click', function () { openVerificationModal(btn.dataset.openVerification); });
    });
    bindPager('verification');
  }

  function openVerificationModal(id) {
    const r = state.verificationById.get(id);
    if (!r) { toast('Результат не найден в текущей выборке. Обновите список.', 'warn'); return; }
    const user = r.user || {};
    let dims = '';
    if (r.dimensions !== null && r.dimensions !== undefined) {
      try { dims = JSON.stringify(r.dimensions, null, 2); } catch (e) { dims = String(r.dimensions); }
    }
    let warnings = '';
    if (r.warnings && r.warnings.length) {
      try { warnings = JSON.stringify(r.warnings, null, 2); } catch (e) { warnings = String(r.warnings); }
    }
    let sources = '';
    if (r.sources && r.sources.length) {
      try { sources = JSON.stringify(r.sources, null, 2); } catch (e) { sources = String(r.sources); }
    }
    openModal('Ручная проверка ответа',
      '<div class="inline-actions mb-8">' + statusBadge(r.status, LABELS.verStatus) + (r.requires_manual_review ? badgeHtml('требует ручной проверки', 'warn') : '') +
      badgeHtml(r.task_slug || 'задание не указано', 'accent') + '</div>' +
      '<dl class="kv compact">' +
      '<dt>Пользователь</dt><dd>' + esc(user.display_name || '—') + ' <span class="muted small">' + esc(user.email || '') + '</span></dd>' +
      '<dt>Ответ пользователя</dt><dd><pre class="text-block">' + esc(r.answer_text || '—') + '</pre></dd>' +
      '<dt>Эталон</dt><dd><pre class="text-block">' + esc(r.reference_answer || '—') + '</pre></dd>' +
      '<dt>Текущий вердикт</dt><dd>' + (r.is_correct ? badgeHtml('Верно', 'ok') : badgeHtml('Неверно', 'danger')) + ' · <span class="mono">' + esc(r.verification_method) + '</span> · уровень ' + esc(r.verification_level === null || r.verification_level === undefined ? '—' : r.verification_level) + ' · ' + esc(Math.round(Number(r.confidence || 0) * 100)) + '%</dd>' +
      (r.explanation ? '<dt>Объяснение</dt><dd>' + esc(r.explanation) + '</dd>' : '') +
      (r.review_note ? '<dt>Прошлое ревью</dt><dd>' + esc(r.review_note) + ' <span class="muted small">(' + fmtDate(r.reviewed_at) + ')</span></dd>' : '') +
      '<dt>Создано</dt><dd>' + fmtDate(r.created_at) + '</dd>' +
      '<dt>ID результата</dt><dd class="mono-cell">' + esc(r.id) + '</dd>' +
      '</dl>' +
      (dims ? '<div class="section-title">Измерения (dimensions)</div><pre class="code">' + esc(dims) + '</pre>' : '') +
      (warnings ? '<div class="section-title">Предупреждения</div><pre class="code">' + esc(warnings) + '</pre>' : '') +
      (sources ? '<div class="section-title">Источники</div><pre class="code">' + esc(sources) + '</pre>' : '') +
      '<div class="section-title">Решение эксперта</div>' +
      '<div class="form-grid">' +
      '<div class="field"><span>Вердикт <span class="req">*</span></span><div class="btn-row" role="radiogroup" aria-label="Вердикт эксперта">' +
      '<label class="checkbox-field"><input type="radio" name="verdict" value="true"' + (r.is_correct ? ' checked' : '') + '> Верно</label>' +
      '<label class="checkbox-field"><input type="radio" name="verdict" value="false"' + (!r.is_correct ? ' checked' : '') + '> Неверно</label>' +
      '</div></div>' +
      '<label class="field span-2"><span>Комментарий эксперта</span><textarea id="verification-note" maxlength="2000" placeholder="Почему ответ признан верным/неверным"></textarea></label>' +
      '</div><p id="verification-error" class="form-error mt-8 hidden" role="alert"></p>' +
      '<p class="hint mt-8">После сохранения: метод <code>manual_review</code>, уровень 5, уверенность 1.0, статус <code>overridden</code>, <code>requires_manual_review=false</code>; создаётся событие качества <code>manual_review</code> и запись аудита.</p>' +
      '<div class="btn-row mt-12"><button type="button" class="btn btn-primary" id="verification-save">Подтвердить решение</button></div>', { wide: true });

    el('verification-save').addEventListener('click', async function () {
      const errEl = el('verification-error');
      clearInlineError(errEl);
      const checked = modalRoot.querySelector('input[name="verdict"]:checked');
      if (!checked) { showInlineError(errEl, 'Выберите вердикт: «Верно» или «Неверно».'); return; }
      const btn = el('verification-save');
      btn.disabled = true;
      btn.textContent = 'Сохранение…';
      try {
        const note = el('verification-note').value.trim();
        await api('/verification/results/' + encodeURIComponent(r.id) + '/review', { method: 'POST', body: { is_correct: checked.value === 'true', note: note || null } });
        toast('Ручная проверка сохранена; событие качества создано.', 'success');
        closeModal();
        await renderView();
      } catch (error) {
        if (error && error.status === 401) return;
        showInlineError(errEl, error.message);
        btn.disabled = false;
        btn.textContent = 'Подтвердить решение';
      }
    });
  }

  // =========================================================================
  // 7. Тарифы и подписки
  // =========================================================================
  function planPriceSummary(p) {
    const m = p.price_monthly_cents === null || p.price_monthly_cents === undefined ? 'мес: —' : 'мес: ' + fmtMoney(p.price_monthly_cents, p.currency);
    const y = p.price_yearly_cents === null || p.price_yearly_cents === undefined ? 'год: —' : 'год: ' + fmtMoney(p.price_yearly_cents, p.currency);
    return m + ' · ' + y + ' · trial ' + (p.trial_days || 0) + ' дн.';
  }

  function planFormHtml(p) {
    const features = JSON.stringify(p.features || {}, null, 2);
    const limits = JSON.stringify(p.limits || {}, null, 2);
    const regions = p.region_prices === null || p.region_prices === undefined ? 'null' : JSON.stringify(p.region_prices, null, 2);
    return '<details class="card plan-card"' + (p.code === 'pro' ? ' open' : '') + '>' +
      '<summary><span class="plan-summary-main"><span class="plan-code">' + esc(p.code) + '</span><strong>' + esc(p.name) + '</strong>' +
      (p.is_active ? badgeHtml('Активен', 'ok') : badgeHtml('Скрыт', 'muted')) + (p.is_placeholder_pricing ? badgeHtml('placeholder-цены', 'warn') : '') +
      '</span><span class="muted small">' + esc(planPriceSummary(p)) + '</span></summary>' +
      '<form class="plan-form" data-plan-form="' + esc(p.code) + '" novalidate>' +
      '<div class="form-grid">' +
      '<label class="field"><span>Название</span><input type="text" name="name" value="' + esc(p.name) + '" maxlength="80" required></label>' +
      '<label class="field"><span>Валюта (ISO-4217)</span><input type="text" name="currency" value="' + esc(p.currency) + '" maxlength="8" required></label>' +
      '<label class="field span-2"><span>Описание</span><textarea name="description" maxlength="4000" rows="2">' + esc(p.description || '') + '</textarea></label>' +
      '<label class="field"><span>Цена за месяц, коп. (пусто = null)</span><input type="number" name="price_monthly_cents" min="0" step="1" value="' + (p.price_monthly_cents === null || p.price_monthly_cents === undefined ? '' : esc(p.price_monthly_cents)) + '" placeholder="не задана"></label>' +
      '<label class="field"><span>Цена за год, коп. (пусто = null)</span><input type="number" name="price_yearly_cents" min="0" step="1" value="' + (p.price_yearly_cents === null || p.price_yearly_cents === undefined ? '' : esc(p.price_yearly_cents)) + '" placeholder="не задана"></label>' +
      '<label class="field"><span>Пробный период, дней</span><input type="number" name="trial_days" min="0" max="365" step="1" value="' + esc(p.trial_days === null || p.trial_days === undefined ? 0 : p.trial_days) + '"></label>' +
      '<label class="field"><span>Сортировка</span><input type="number" name="sort_order" min="0" max="10000" step="1" value="' + esc(p.sort_order === null || p.sort_order === undefined ? 0 : p.sort_order) + '"></label>' +
      '<label class="field"><span>Google Play product (месяц)</span><input type="text" name="google_play_product_monthly" value="' + esc(p.google_play_product_monthly || '') + '" maxlength="100" spellcheck="false"></label>' +
      '<label class="field"><span>Google Play product (год)</span><input type="text" name="google_play_product_yearly" value="' + esc(p.google_play_product_yearly || '') + '" maxlength="100" spellcheck="false"></label>' +
      '<div class="span-2 plan-form"><div class="checkbox-row"><label class="checkbox-field"><input type="checkbox" name="is_active"' + (p.is_active ? ' checked' : '') + '> Активен (виден в приложении)</label>' +
      '<label class="checkbox-field"><input type="checkbox" name="is_placeholder_pricing"' + (p.is_placeholder_pricing ? ' checked' : '') + '> Цены — placeholder (не выдуманы)</label></div></div>' +
      '<label class="field span-2"><span>features (JSON: {"признак": true/false})</span><textarea name="features" class="json-area" rows="6" spellcheck="false">' + esc(features) + '</textarea></label>' +
      '<label class="field span-2"><span>limits (JSON: {"лимит": число ≥ 0}; <code>ai_cost_per_day_usd</code> может быть дробным)</span><textarea name="limits" class="json-area" rows="8" spellcheck="false">' + esc(limits) + '</textarea></label>' +
      '<label class="field span-2"><span>region_prices (JSON или null): {"RU": {"currency":"RUB","monthly_cents":null,"yearly_cents":null}}</span><textarea name="region_prices" class="json-area" rows="6" spellcheck="false">' + esc(regions) + '</textarea></label>' +
      '</div>' +
      '<p class="form-error mt-8 hidden" data-plan-error role="alert"></p>' +
      '<div class="plan-actions"><button type="submit" class="btn btn-primary btn-sm">Сохранить тариф</button><span class="hint">Суммы — в минимальных единицах (копейки/центы). Код тарифа не меняется; все правки пишутся в аудит.</span></div>' +
      '</form></details>';
  }

  function defaultSubFilters() { return { status: '', user_id: '', limit: 20, offset: 0 }; }

  async function renderPlans(seq) {
    // Для роли analyst доступен только экран «Подписки» (без чтения /plans и без мутаций).
    const onlySubs = state.view === 'subscriptions';
    const sf = getFilters('subs', defaultSubFilters());
    const plansActions = onlySubs ? '' :
      '<button type="button" class="btn btn-sm" id="billing-reconcile">Запустить сверку</button>' +
      '<button type="button" class="btn btn-sm" id="plans-refresh">Обновить</button>';
    viewRoot.innerHTML = pageHead(onlySubs ? 'Подписки пользователей' : 'Тарифы и подписки',
      onlySubs
        ? 'Просмотр подписок пользователей. Роль «аналитик» работает в режиме только чтения: отмена, возврат и сверка недоступны.'
        : 'Цены, лимиты, признаки и пробные периоды меняются без изменения кода. Ниже — подписки пользователей: отмена, возврат и сверка.',
      plansActions) +
      (onlySubs ? '' : '<div id="plans-body"><div class="card"><div class="loading">Загрузка тарифов…</div></div></div>') +
      '<div class="card" id="subs-card"><div class="card-head"><div><h3>Подписки пользователей</h3><p class="card-sub">Отмена в конце периода отключает автопродление; немедленная — прекращает доступ. Возврат — только полный, через успешный платёж.</p></div></div>' +
      '<form id="subs-filter" class="filters" novalidate>' +
      '<label class="field"><span>Статус</span><select name="status"><option value="">Все статусы</option>' + options(LABELS.subStatus, sf.status) + '</select></label>' +
      '<label class="field grow"><span>ID пользователя (UUID)</span><input type="search" name="user_id" value="' + esc(sf.user_id) + '" maxlength="36" placeholder="фильтр по user_id" spellcheck="false"></label>' +
      '<div class="btn-row"><button type="submit" class="btn btn-primary btn-sm">Найти</button><button type="button" class="btn btn-sm" id="subs-reset">Сбросить</button></div>' +
      '</form><div id="subs-body" class="mt-12"><div class="loading">Загрузка подписок…</div></div></div>';

    if (!onlySubs) {
      el('plans-refresh').addEventListener('click', function () { renderView(); });
      el('billing-reconcile').addEventListener('click', async function () {
        const btn = el('billing-reconcile');
        if (!window.confirm('Запустить сверку подписок: продлить mock-подписки и истекшие перевести в expired?')) return;
        btn.disabled = true;
        try {
          const summary = await api('/billing/reconcile', { method: 'POST', body: {} });
          toast('Сверка выполнена: ' + JSON.stringify(summary), 'success');
          await renderView();
        } catch (error) { if (error.status !== 401) { showError(error); btn.disabled = false; } }
      });
    }
    el('subs-filter').addEventListener('submit', function (event) {
      event.preventDefault();
      const form = event.currentTarget;
      state.filters.subs = { status: fv(form, 'status'), user_id: fv(form, 'user_id'), limit: sf.limit, offset: 0 };
      renderView();
    });
    el('subs-reset').addEventListener('click', function () { state.filters.subs = defaultSubFilters(); renderView(); });

    const results = await Promise.all([
      onlySubs ? Promise.resolve({ items: [] }) : api('/plans'),
      api('/subscriptions', { query: { status: sf.status, user_id: sf.user_id, limit: sf.limit, offset: sf.offset } }),
    ]);
    if (!isCurrentView(seq)) return;
    const plans = (results[0] && results[0].items) || [];
    const subs = results[1] || { items: [], total: 0 };

    if (!onlySubs) el('plans-body').innerHTML = '<div class="plan-grid">' + plans.map(planFormHtml).join('') + '</div>';

    viewRoot.querySelectorAll('[data-plan-form]').forEach(function (form) {
      form.addEventListener('submit', async function (event) {
        event.preventDefault();
        const code = form.dataset.planForm;
        const errEl = form.querySelector('[data-plan-error]');
        clearInlineError(errEl);
        let body;
        function nullableInt(raw, label) {
          const text = String(raw === null || raw === undefined ? '' : raw).trim();
          if (text === '') return null;
          const num = Number(text);
          if (!Number.isFinite(num) || !Number.isInteger(num)) throw new Error(label + ' должно быть целым числом или пустым.');
          return num;
        }
        try {
          const trial = nullableInt(fv(form, 'trial_days'), 'Пробный период');
          const sortOrder = nullableInt(fv(form, 'sort_order'), 'Сортировка');
          let features;
          let limits;
          let regionPrices;
          try { features = JSON.parse(fv(form, 'features') || '{}'); } catch (e) { throw new Error('features: некорректный JSON (' + e.message + ').'); }
          try { limits = JSON.parse(fv(form, 'limits') || '{}'); } catch (e) { throw new Error('limits: некорректный JSON (' + e.message + ').'); }
          const regionsRaw = fv(form, 'region_prices');
          try { regionPrices = !regionsRaw || regionsRaw === 'null' ? null : JSON.parse(regionsRaw); } catch (e) { throw new Error('region_prices: некорректный JSON (' + e.message + ').'); }
          body = {
            name: fv(form, 'name'),
            description: fv(form, 'description'),
            currency: fv(form, 'currency').toUpperCase(),
            price_monthly_cents: nullableInt(fv(form, 'price_monthly_cents'), 'Цена за месяц'),
            price_yearly_cents: nullableInt(fv(form, 'price_yearly_cents'), 'Цена за год'),
            trial_days: trial === null ? 0 : trial,
            sort_order: sortOrder === null ? 0 : sortOrder,
            google_play_product_monthly: fv(form, 'google_play_product_monthly') || null,
            google_play_product_yearly: fv(form, 'google_play_product_yearly') || null,
            is_active: fchecked(form, 'is_active'),
            is_placeholder_pricing: fchecked(form, 'is_placeholder_pricing'),
            features: features,
            limits: limits,
            region_prices: regionPrices,
          };
          if (typeof body.features !== 'object' || body.features === null || Array.isArray(body.features)) throw new Error('features должен быть JSON-объектом.');
          if (typeof body.limits !== 'object' || body.limits === null || Array.isArray(body.limits)) throw new Error('limits должен быть JSON-объектом.');
        } catch (validationError) {
          showInlineError(errEl, validationError.message);
          return;
        }
        const btn = form.querySelector('button[type="submit"]');
        btn.disabled = true;
        btn.textContent = 'Сохранение…';
        try {
          await api('/plans/' + encodeURIComponent(code), { method: 'PATCH', body: body });
          toast('Тариф ' + code + ' сохранён. Изменения применены.', 'success');
          await renderView();
        } catch (error) {
          if (error && error.status === 401) return;
          showInlineError(errEl, error.message);
          btn.disabled = false;
          btn.textContent = 'Сохранить тариф';
        }
      });
    });

    const subsBody = el('subs-body');
    const subItems = subs.items || [];
    if (!subItems.length) {
      subsBody.innerHTML = emptyBlock('Подписок не найдено', 'Измените фильтры или дождитесь первых подписок.');
    } else {
      subsBody.innerHTML = '<div class="table-wrap"><table class="table"><thead><tr><th>Пользователь</th><th>Тариф</th><th>Статус</th><th>Период</th><th>Провайдер</th><th>Автопродление</th><th></th></tr></thead><tbody>' +
        subItems.map(function (s) {
          const user = s.user || {};
          const canCancel = s.status === 'active' || s.status === 'trialing' || s.status === 'past_due';
          return '<tr><td><div class="cell-main">' + esc(user.display_name || '—') + '</div><div class="cell-sub">' + esc(user.email || '') + '</div><div class="cell-sub mono">' + esc(s.user_id) + '</div></td>' +
            '<td><div class="cell-main">' + esc(s.plan_code || '—') + '</div><div class="cell-sub">' + esc(s.plan_name || '') + '</div><div class="cell-sub">' + esc(s.billing_period === 'yearly' ? 'годовой период' : 'месячный период') + '</div></td>' +
            '<td>' + statusBadge(s.status, LABELS.subStatus) + (s.cancel_at_period_end ? '<div class="cell-sub">' + badgeHtml('отмена в конце периода', 'warn') + '</div>' : '') + '</td>' +
            '<td class="nowrap"><div class="cell-sub">с ' + fmtDate(s.current_period_start) + '</div><div class="cell-main">по ' + fmtDate(s.current_period_end) + '</div>' + (s.ended_at ? '<div class="cell-sub">завершена ' + fmtDate(s.ended_at) + '</div>' : '') + '</td>' +
            '<td><div class="cell-main">' + esc(s.provider) + '</div><div class="cell-sub mono">' + esc(s.provider_subscription_id || '—') + '</div><div class="cell-sub">последний платёж: ' + esc(s.last_payment_status || '—') + '</div></td>' +
            '<td>' + (s.auto_renew ? badgeHtml('вкл', 'ok') : badgeHtml('выкл', 'muted')) + (s.trial_end ? '<div class="cell-sub">trial до ' + fmtDate(s.trial_end) + '</div>' : '') + '</td>' +
            '<td class="col-actions"><div class="btn-row actions-right">' +
            (canCancel && !s.cancel_at_period_end ? '<button type="button" class="btn btn-sm" data-sub-action="cancel_later" data-sub-id="' + esc(s.id) + '">Отключить автопродление</button>' : '') +
            (canCancel ? '<button type="button" class="btn btn-sm btn-danger" data-sub-action="cancel" data-sub-id="' + esc(s.id) + '">Отменить сразу</button>' : '') +
            '<button type="button" class="btn btn-sm btn-danger" data-sub-action="refund" data-sub-id="' + esc(s.id) + '">Возврат</button>' +
            '</div></td></tr>';
        }).join('') + '</tbody></table></div>' + pagerHtml(subs.total, sf.limit, sf.offset, 'subs');
      subsBody.querySelectorAll('[data-sub-action]').forEach(function (btn) {
        btn.addEventListener('click', async function () {
          const id = btn.dataset.subId;
          const action = btn.dataset.subAction;
          const base = '/subscriptions/' + encodeURIComponent(id);
          let confirmText = '';
          let path = '';
          let body = {};
          if (action === 'cancel') {
            confirmText = 'Отменить подписку НЕМЕДЛЕННО? Доступ к платным функциям прекратится сразу.';
            path = base + '/cancel';
            body = { immediate: true, reason: 'Отмена через админ-панель' };
          } else if (action === 'cancel_later') {
            confirmText = 'Отключить автопродление? Подписка останется активной до конца оплаченного периода.';
            path = base + '/cancel';
            body = { immediate: false, reason: 'Отключение автопродления через админ-панель' };
          } else if (action === 'refund') {
            confirmText = 'Вернуть платёж и отменить подписку? Возврат необратим и возможен только в полной сумме.';
            path = base + '/refund';
            body = { reason: 'Возврат через админ-панель' };
          } else { return; }
          if (!window.confirm(confirmText)) return;
          btn.disabled = true;
          try {
            const result = await api(path, { method: 'POST', body: body });
            toast((result && result.message) || 'Операция выполнена.', 'success');
            await renderView();
          } catch (error) {
            if (error && error.status === 401) return;
            showError(error);
            btn.disabled = false;
          }
        });
      });
      bindPager('subs');
    }
  }

  // =========================================================================
  // 8. Материалы
  // =========================================================================
  function defaultMaterialTaskFilters() { return { q: '', exam_type: '', is_verified: '', limit: 20, offset: 0 }; }
  function defaultRuleFilters() { return { q: '', is_active: '', limit: 50, offset: 0 }; }

  async function renderMaterials(seq) {
    const tab = state.materialsTab === 'rules' ? 'rules' : (state.materialsTab === 'skills' ? 'skills' : 'tasks');
    viewRoot.innerHTML = pageHead('Материалы', 'Задания, правила проверки и граф навыков. Правка условия/эталона влияет на проверку ответов; изменения пишутся в аудит. Правила и навыки — read-only для графа, правила можно редактировать.',
      filterExportButton('materials-export')) +
      tabsHtml([{ value: 'tasks', label: 'Задания' }, { value: 'rules', label: 'Правила проверки' }, { value: 'skills', label: 'Навыки (read-only)' }], tab, 'materials-tab') +
      '<div id="materials-content"><div class="card"><div class="loading">Загрузка…</div></div></div>';
    viewRoot.querySelectorAll('[data-materials-tab]').forEach(function (btn) {
      btn.addEventListener('click', function () { state.materialsTab = btn.dataset.materialsTab; renderView(); });
    });

    if (tab === 'tasks') {
      const f = getFilters('materialTasks', defaultMaterialTaskFilters());
      el('materials-content').innerHTML = '<div class="card"><form id="material-tasks-filter" class="filters" novalidate>' +
        '<label class="field grow"><span>Поиск</span><input type="search" name="q" value="' + esc(f.q) + '" maxlength="200" placeholder="slug, условие, ответ, решение"></label>' +
        '<label class="field"><span>Экзамен</span><select name="exam_type"><option value="">Все</option><option value="oge"' + (f.exam_type === 'oge' ? ' selected' : '') + '>ОГЭ</option><option value="ege"' + (f.exam_type === 'ege' ? ' selected' : '') + '>ЕГЭ</option></select></label>' +
        '<label class="field"><span>Верификация</span><select name="is_verified"><option value="">Любая</option><option value="true"' + (f.is_verified === 'true' ? ' selected' : '') + '>Проверено</option><option value="false"' + (f.is_verified === 'false' ? ' selected' : '') + '>Не проверено</option></select></label>' +
        '<div class="btn-row"><button type="submit" class="btn btn-primary btn-sm">Найти</button><button type="button" class="btn btn-sm" id="material-tasks-reset">Сбросить</button></div>' +
        '</form></div><div class="card"><div id="material-tasks-body"><div class="loading">Загрузка заданий…</div></div></div>';
      el('material-tasks-filter').addEventListener('submit', function (event) {
        event.preventDefault();
        const form = event.currentTarget;
        state.filters.materialTasks = { q: fv(form, 'q'), exam_type: fv(form, 'exam_type'), is_verified: fv(form, 'is_verified'), limit: f.limit, offset: 0 };
        renderView();
      });
      el('material-tasks-reset').addEventListener('click', function () { state.filters.materialTasks = defaultMaterialTaskFilters(); renderView(); });
      bindExport('materials-export', '/materials/tasks/export', 'tasks.csv', { q: f.q, exam_type: f.exam_type, is_verified: f.is_verified });
      const data = await api('/materials/tasks', { query: { q: f.q, exam_type: f.exam_type, is_verified: f.is_verified, limit: f.limit, offset: f.offset } });
      if (!isCurrentView(seq)) return;
      const body = el('material-tasks-body');
      const items = data.items || [];
      if (!items.length) { body.innerHTML = emptyBlock('Заданий не найдено', 'Измените фильтры.'); return; }
      body.innerHTML = '<div class="table-wrap"><table class="table"><thead><tr><th>Slug / экзамен</th><th>Тема</th><th>Условие</th><th>Проверка</th><th>Правила / навыки</th><th>Попытки</th><th></th></tr></thead><tbody>' +
        items.map(function (t) {
          return '<tr><td><div class="cell-main mono-cell">' + esc(t.slug) + '</div><div class="cell-sub">' + esc(t.exam_type) + ' · №' + esc(t.exam_number) + ' · сложн. ' + esc(t.difficulty) + '</div></td>' +
            '<td>' + esc(t.topic_title || '—') + '</td>' +
            '<td><div class="cell-text short">' + esc(t.statement_preview || '') + '</div></td>' +
            '<td>' + (t.is_verified ? badgeHtml('Проверено', 'ok') : badgeHtml('Не проверено', 'warn')) + '</td>' +
            '<td class="nowrap">' + esc(t.rules_count) + ' / ' + esc(t.skills_count) + '</td>' +
            '<td class="right">' + esc(t.attempts_count) + '</td>' +
            '<td class="col-actions"><button type="button" class="btn btn-sm" data-open-material="' + esc(t.id) + '">Открыть</button></td></tr>';
        }).join('') + '</tbody></table></div>' + pagerHtml(data.total, f.limit, f.offset, 'materialTasks');
      body.querySelectorAll('[data-open-material]').forEach(function (btn) {
        btn.addEventListener('click', function () { openMaterialModal(btn.dataset.openMaterial).catch(showError); });
      });
      bindPager('materialTasks');
      return;
    }

    if (tab === 'rules') {
      const f = getFilters('rules', defaultRuleFilters());
      el('materials-content').innerHTML = '<div class="card"><form id="rules-filter" class="filters" novalidate>' +
        '<label class="field grow"><span>Поиск</span><input type="search" name="q" value="' + esc(f.q) + '" maxlength="200" placeholder="Код правила, описание, выражение, slug задания"></label>' +
        '<label class="field"><span>Активность</span><select name="is_active"><option value="">Любая</option><option value="true"' + (f.is_active === 'true' ? ' selected' : '') + '>Активные</option><option value="false"' + (f.is_active === 'false' ? ' selected' : '') + '>Выключенные</option></select></label>' +
        '<div class="btn-row"><button type="submit" class="btn btn-primary btn-sm">Найти</button><button type="button" class="btn btn-sm" id="rules-reset">Сбросить</button></div>' +
        '</form></div><div class="card"><div id="rules-body"><div class="loading">Загрузка правил…</div></div></div>';
      el('rules-filter').addEventListener('submit', function (event) {
        event.preventDefault();
        const form = event.currentTarget;
        state.filters.rules = { q: fv(form, 'q'), is_active: fv(form, 'is_active'), limit: f.limit, offset: 0 };
        renderView();
      });
      el('rules-reset').addEventListener('click', function () { state.filters.rules = defaultRuleFilters(); renderView(); });
      const exp = el('materials-export');
      if (exp) exp.classList.add('hidden');
      const data = await api('/materials/verification-rules', { query: { q: f.q, is_active: f.is_active, limit: f.limit, offset: f.offset } });
      if (!isCurrentView(seq)) return;
      const body = el('rules-body');
      const items = data.items || [];
      if (!items.length) { body.innerHTML = emptyBlock('Правил не найдено', 'Измените фильтры или запустите seed правил.'); return; }
      body.innerHTML = '<div class="table-wrap"><table class="table"><thead><tr><th>Код / задание</th><th>Тип</th><th>Выражение</th><th>Активно</th><th>Обновлено</th><th></th></tr></thead><tbody>' +
        items.map(function (r) {
          return '<tr><td><div class="cell-main mono-cell">' + esc(r.code) + '</div><div class="cell-sub">' + esc(r.task_slug || '—') + ' · ' + esc(r.subject_code) + '</div></td>' +
            '<td><div class="cell-main mono small-mono">' + esc(r.rule_type) + '</div><div class="cell-sub">' + esc(LABELS.ruleSource[r.source] || r.source) + '</div></td>' +
            '<td><div class="cell-text short mono">' + esc(r.expression || '—') + '</div><div class="cell-sub">' + esc(r.description || '') + '</div></td>' +
            '<td>' + (r.is_active ? badgeHtml('Активно', 'ok') : badgeHtml('Выключено', 'muted')) + '</td>' +
            '<td class="nowrap">' + fmtDate(r.updated_at) + '</td>' +
            '<td class="col-actions"><button type="button" class="btn btn-sm" data-open-rule="' + esc(r.id) + '">Редактировать</button></td></tr>';
        }).join('') + '</tbody></table></div>' + pagerHtml(data.total, f.limit, f.offset, 'rules');
      body.querySelectorAll('[data-open-rule]').forEach(function (btn) {
        const item = items.filter(function (r) { return r.id === btn.dataset.openRule; })[0];
        btn.addEventListener('click', function () { if (item) openRuleModal(item); });
      });
      bindPager('rules');
      return;
    }

    const exp = el('materials-export');
    if (exp) exp.classList.add('hidden');
    const data = await api('/materials/skills', { query: { limit: 200 } });
    if (!isCurrentView(seq)) return;
    const items = data.items || [];
    const body = '<div class="card"><div class="card-head"><div><h3>Граф навыков</h3><p class="card-sub">Навыки, пререквизиты и привязанные задания. Раздел только для чтения.</p></div><span class="pill">Всего: ' + esc(data.total) + (data.total > items.length ? ' · показано ' + items.length : '') + '</span></div>' +
      (items.length ? '<div class="skill-list">' + items.map(function (s) {
        const prereqs = (s.prerequisites || []).map(function (p) { return '<li><span class="mono">' + esc(p.code) + '</span> — ' + esc(p.title) + ' <span class="muted">(' + (p.strength === 'required' ? 'обязательный' : 'рекомендуемый') + ')</span></li>'; }).join('');
        const tasks = (s.tasks || []).map(function (t) { return '<li><span class="mono">' + esc(t.slug) + '</span> <span class="muted">· вес ' + esc(t.weight) + (t.is_primary ? ' · основной' : '') + '</span></li>'; }).join('');
        return '<article class="skill-card"><h4>' + esc(s.title) + '</h4><div class="skill-code">' + esc(s.code) + '</div>' +
          '<div class="skill-meta">' + badgeHtml(s.kind === 'domain' ? 'домен' : 'навык', 'muted') + (s.exam_type ? badgeHtml(s.exam_type, 'accent') : '') + badgeHtml('сложность ' + s.difficulty, 'muted') + (s.is_active ? '' : badgeHtml('неактивен', 'warn')) + '</div>' +
          (s.description ? '<p class="small muted">' + esc(s.description) + '</p>' : '') +
          '<div class="section-title">Пререквизиты</div>' + (prereqs ? '<ul>' + prereqs + '</ul>' : '<span class="small muted">Нет</span>') +
          '<div class="section-title">Задания</div>' + (tasks ? '<ul>' + tasks + '</ul>' : '<span class="small muted">Нет привязок</span>') +
          '</article>';
      }).join('') + '</div>' : emptyBlock('Навыков нет', 'Запустите seed навыков (scripts/seed_skills.py).')) + '</div>';
    el('materials-content').innerHTML = body;
  }

  async function openMaterialModal(id) {
    const t = await api('/materials/tasks/' + encodeURIComponent(id));
    const answer = t.answer || {};
    const rules = t.verification_rules || [];
    const skills = t.skills || [];
    const rulesTable = rules.length
      ? '<div class="table-wrap"><table class="table compact"><thead><tr><th>Код</th><th>Тип</th><th>Выражение</th><th>Статус</th></tr></thead><tbody>' + rules.map(function (r) {
        return '<tr><td class="mono-cell">' + esc(r.code) + '</td><td class="mono small-mono">' + esc(r.rule_type) + '</td><td class="mono-cell">' + esc(r.expression || '—') + '</td><td>' + (r.is_active ? badgeHtml('Активно', 'ok') : badgeHtml('Выключено', 'muted')) + '</td></tr>';
      }).join('') + '</tbody></table></div>'
      : '<span class="muted small">Правил проверки нет — редактируются во вкладке «Правила проверки».</span>';
    const skillsChips = skills.length
      ? '<div class="chip-list">' + skills.map(function (s) { return '<span class="pill">' + esc(s.code) + ' · ' + esc(s.title) + (s.is_primary ? ' · основной' : '') + '</span>'; }).join('') + '</div>'
      : '<span class="muted small">Навыки не привязаны.</span>';
    const usage = t.usage || {};
    openModal('Задание ' + t.slug,
      '<div class="inline-actions mb-8">' + (t.is_verified ? badgeHtml('Проверено', 'ok') : badgeHtml('Не проверено', 'warn')) + badgeHtml(t.exam_type, 'accent') + badgeHtml('№' + t.exam_number, 'muted') + badgeHtml('сложность ' + t.difficulty, 'muted') + badgeHtml(t.task_type + ' / ' + t.answer_format, 'muted') + '</div>' +
      '<dl class="kv compact"><dt>ID</dt><dd class="mono-cell">' + esc(t.id) + '</dd>' +
      '<dt>Тема</dt><dd>' + esc(t.topic ? t.topic.title + ' (' + t.topic.code + ')' : '—') + '</dd>' +
      '<dt>Источник</dt><dd>' + esc(t.source ? t.source.label + ' · ' + t.source.kind : '—') + '</dd>' +
      '<dt>Использование</dt><dd><div class="usage-grid"><span class="usage-chip">Попытки: <strong>' + esc(usage.attempts) + '</strong></span><span class="usage-chip">Сессии тьютора: <strong>' + esc(usage.tutor_sessions) + '</strong></span><span class="usage-chip">Проверки: <strong>' + esc(usage.verification_results) + '</strong></span></div></dd>' +
      '<dt>Обновлено</dt><dd>' + fmtDate(t.updated_at) + '</dd></dl>' +
      '<div class="section-title">Редактирование задания</div>' +
      '<form id="material-form" novalidate><div class="form-grid">' +
      '<label class="field span-2"><span>Условие (statement)</span><textarea name="statement" rows="4" maxlength="10000" required>' + esc(t.statement || '') + '</textarea></label>' +
      '<label class="field"><span>Правильный ответ</span><input type="text" name="correct_answer" value="' + esc(answer.correct_answer || '') + '" maxlength="255" required></label>' +
      '<div class="field"><span>Верификация</span><label class="checkbox-field"><input type="checkbox" name="is_verified"' + (t.is_verified ? ' checked' : '') + '> Задание проверено</label></div>' +
      '<label class="field span-2"><span>Решение (solution)</span><textarea name="solution" rows="4" maxlength="20000" required>' + esc(answer.solution || '') + '</textarea></label>' +
      '<label class="field span-2"><span>Объяснение концепции</span><textarea name="concept_explanation" rows="3" maxlength="20000" required>' + esc(answer.concept_explanation || '') + '</textarea></label>' +
      '<label class="field span-2"><span>Подсказки (по одной на строку, 1–8)</span><textarea name="hint_ladder" rows="4">' + esc((answer.hint_ladder || []).join('\n')) + '</textarea></label>' +
      '<label class="field span-2"><span>criteria (JSON или null)</span><textarea name="criteria" class="json-area" rows="4" spellcheck="false">' + esc(answer.criteria === null || answer.criteria === undefined ? 'null' : JSON.stringify(answer.criteria, null, 2)) + '</textarea></label>' +
      '</div><p class="form-error mt-8 hidden" id="material-error" role="alert"></p>' +
      '<div class="plan-actions"><button type="submit" class="btn btn-primary btn-sm" id="material-save">Сохранить изменения</button><span class="hint">Правка эталона/условия влияет на проверку ответов; slug, экзамен и тип не меняются.</span></div></form>' +
      '<div class="section-title">Правила проверки</div>' + rulesTable +
      '<div class="section-title">Навыки</div>' + skillsChips, { wide: true });

    el('material-form').addEventListener('submit', async function (event) {
      event.preventDefault();
      const form = event.currentTarget;
      const errEl = el('material-error');
      clearInlineError(errEl);
      let body;
      try {
        const hints = fv(form, 'hint_ladder').split('\n').map(function (line) { return line.trim(); }).filter(function (line) { return line.length > 0; });
        if (!hints.length) throw new Error('Нужна хотя бы одна подсказка.');
        if (hints.length > 8) throw new Error('Слишком много подсказок (максимум 8).');
        const criteriaRaw = fv(form, 'criteria');
        let criteria = null;
        if (criteriaRaw && criteriaRaw !== 'null') {
          try { criteria = JSON.parse(criteriaRaw); } catch (e) { throw new Error('criteria: некорректный JSON (' + e.message + ').'); }
          if (typeof criteria !== 'object' || criteria === null || Array.isArray(criteria)) throw new Error('criteria должен быть JSON-объектом или null.');
        }
        body = {
          statement: fv(form, 'statement'), correct_answer: fv(form, 'correct_answer'), solution: fv(form, 'solution'),
          concept_explanation: fv(form, 'concept_explanation'), hint_ladder: hints, is_verified: fchecked(form, 'is_verified'), criteria: criteria,
        };
        if (!body.statement) throw new Error('Условие не может быть пустым.');
        if (!body.correct_answer) throw new Error('Правильный ответ не может быть пустым.');
        if (!body.solution) throw new Error('Решение не может быть пустым.');
        if (!body.concept_explanation) throw new Error('Объяснение концепции не может быть пустым.');
      } catch (validationError) { showInlineError(errEl, validationError.message); return; }
      const btn = el('material-save');
      btn.disabled = true;
      btn.textContent = 'Сохранение…';
      try {
        await api('/materials/tasks/' + encodeURIComponent(t.id), { method: 'PATCH', body: body });
        toast('Задание сохранено. Изменения в аудите.', 'success');
        await renderView();
        await openMaterialModal(t.id);
      } catch (error) {
        if (error && error.status === 401) return;
        showInlineError(errEl, error.message);
        btn.disabled = false;
        btn.textContent = 'Сохранить изменения';
      }
    });
  }

  function openRuleModal(r) {
    const expectedText = r.expected === null || r.expected === undefined ? 'null' : JSON.stringify(r.expected, null, 2);
    const configText = r.config === null || r.config === undefined ? 'null' : JSON.stringify(r.config, null, 2);
    openModal('Правило проверки ' + r.code,
      '<dl class="kv compact"><dt>Код</dt><dd class="mono-cell">' + esc(r.code) + '</dd><dt>Задание</dt><dd>' + esc(r.task_slug || '—') + '</dd><dt>ID</dt><dd class="mono-cell">' + esc(r.id) + '</dd><dt>Создано / обновлено</dt><dd>' + fmtDate(r.created_at) + ' / ' + fmtDate(r.updated_at) + '</dd></dl>' +
      '<form id="rule-form" class="mt-12" novalidate><div class="form-grid">' +
      '<label class="field"><span>Тип правила</span><select name="rule_type">' + options(LABELS.ruleType, r.rule_type) + '</select></label>' +
      '<label class="field"><span>Предмет</span><input type="text" name="subject_code" value="' + esc(r.subject_code || 'math') + '" maxlength="32"></label>' +
      '<label class="field"><span>Переменная</span><input type="text" name="variable" value="' + esc(r.variable || '') + '" maxlength="16" placeholder="например, x"></label>' +
      '<label class="field"><span>Источник</span><select name="source">' + options(LABELS.ruleSource, r.source) + '</select></label>' +
      '<label class="field span-2"><span>expression</span><textarea name="expression" rows="2" class="json-area" spellcheck="false">' + esc(r.expression || '') + '</textarea></label>' +
      '<label class="field span-2"><span>description</span><textarea name="description" rows="2" maxlength="2000">' + esc(r.description || '') + '</textarea></label>' +
      '<label class="field"><span>expected (JSON или null)</span><textarea name="expected" rows="4" class="json-area" spellcheck="false">' + esc(expectedText) + '</textarea></label>' +
      '<label class="field"><span>config (JSON-объект или null)</span><textarea name="config" rows="4" class="json-area" spellcheck="false">' + esc(configText) + '</textarea></label>' +
      '<div class="span-2"><label class="checkbox-field"><input type="checkbox" name="is_active"' + (r.is_active ? ' checked' : '') + '> Правило активно (используется движком проверки)</label></div>' +
      '</div><p class="form-error mt-8 hidden" id="rule-error" role="alert"></p>' +
      '<div class="plan-actions"><button type="submit" class="btn btn-primary btn-sm" id="rule-save">Сохранить правило</button><span class="hint">Код и задание не меняются. Выключенное правило не применяется; правки в аудите.</span></div></form>', { wide: true });

    el('rule-form').addEventListener('submit', async function (event) {
      event.preventDefault();
      const form = event.currentTarget;
      const errEl = el('rule-error');
      clearInlineError(errEl);
      let body;
      try {
        function parseJsonOrNull(raw, label, mustBeObject) {
          const text = String(raw || '').trim();
          if (!text || text === 'null') return null;
          let parsed;
          try { parsed = JSON.parse(text); } catch (e) { throw new Error(label + ': некорректный JSON (' + e.message + ').'); }
          if (mustBeObject && (typeof parsed !== 'object' || parsed === null || Array.isArray(parsed))) throw new Error(label + ' должен быть JSON-объектом или null.');
          return parsed;
        }
        body = {
          rule_type: fv(form, 'rule_type'), source: fv(form, 'source'), subject_code: fv(form, 'subject_code'),
          variable: fv(form, 'variable') || null, expression: fv(form, 'expression') || null, description: fv(form, 'description') || null,
          expected: parseJsonOrNull(fv(form, 'expected'), 'expected', false),
          config: parseJsonOrNull(fv(form, 'config'), 'config', true),
          is_active: fchecked(form, 'is_active'),
        };
        if (!body.subject_code) throw new Error('Предмет не может быть пустым.');
      } catch (validationError) { showInlineError(errEl, validationError.message); return; }
      const btn = el('rule-save');
      btn.disabled = true;
      btn.textContent = 'Сохранение…';
      try {
        await api('/materials/verification-rules/' + encodeURIComponent(r.id), { method: 'PATCH', body: body });
        toast('Правило проверки сохранено.', 'success');
        closeModal();
        await renderView();
      } catch (error) {
        if (error && error.status === 401) return;
        showInlineError(errEl, error.message);
        btn.disabled = false;
        btn.textContent = 'Сохранить правило';
      }
    });
  }

  // =========================================================================
  // 9. Аудит
  // =========================================================================
  function defaultAuditFilters() { return { action: '', entity_type: '', limit: 50, offset: 0 }; }

  async function renderAudit(seq) {
    const f = getFilters('audit', defaultAuditFilters());
    viewRoot.innerHTML = pageHead('Аудит действий администраторов', 'Журнал всех мутаций: ответы и статусы обращений, модерация, тарифы, материалы, ручные проверки, возвраты и сверка. Записи только для чтения.') +
      '<div class="card"><form id="audit-filter" class="filters" novalidate>' +
      '<label class="field"><span>Действие</span><input type="text" name="action" value="' + esc(f.action) + '" maxlength="80" placeholder="например, ticket.reply"></label>' +
      '<label class="field"><span>Тип сущности</span><input type="text" name="entity_type" value="' + esc(f.entity_type) + '" maxlength="64" placeholder="например, support_ticket"></label>' +
      '<div class="btn-row"><button type="submit" class="btn btn-primary btn-sm">Найти</button><button type="button" class="btn btn-sm" id="audit-reset">Сбросить</button></div>' +
      '</form></div><div class="card"><div id="audit-body"><div class="loading">Загрузка журнала…</div></div></div>';
    el('audit-filter').addEventListener('submit', function (event) {
      event.preventDefault();
      const form = event.currentTarget;
      state.filters.audit = { action: fv(form, 'action'), entity_type: fv(form, 'entity_type'), limit: f.limit, offset: 0 };
      renderView();
    });
    el('audit-reset').addEventListener('click', function () { state.filters.audit = defaultAuditFilters(); renderView(); });
    const data = await api('/audit-logs', { query: { action: f.action, entity_type: f.entity_type, limit: f.limit, offset: f.offset } });
    if (!isCurrentView(seq)) return;
    const body = el('audit-body');
    const items = data.items || [];
    if (!items.length) { body.innerHTML = emptyBlock('Записей нет', 'Измените фильтры.'); return; }
    body.innerHTML = '<div class="table-wrap"><table class="table"><thead><tr><th>Время</th><th>Администратор</th><th>Действие</th><th>Сущность</th><th>IP</th><th></th></tr></thead><tbody>' +
      items.map(function (a) {
        return '<tr><td class="nowrap">' + fmtDate(a.created_at) + '</td>' +
          '<td><div class="cell-main">' + esc(a.admin_email) + '</div></td>' +
          '<td><div class="cell-main mono">' + esc(a.action) + '</div></td>' +
          '<td><div class="cell-main">' + esc(a.entity_type) + '</div><div class="cell-sub mono-cell">' + esc(a.entity_id || '—') + '</div></td>' +
          '<td class="mono-cell">' + esc(a.ip_address || '—') + '</td>' +
          '<td class="col-actions"><button type="button" class="btn btn-sm" data-open-audit="' + esc(a.id) + '">Детали</button></td></tr>';
      }).join('') + '</tbody></table></div>' + pagerHtml(data.total, f.limit, f.offset, 'audit');
    body.querySelectorAll('[data-open-audit]').forEach(function (btn) {
      const item = items.filter(function (a) { return a.id === btn.dataset.openAudit; })[0];
      btn.addEventListener('click', function () {
        if (!item) return;
        let details = '';
        if (item.details !== null && item.details !== undefined) {
          try { details = JSON.stringify(item.details, null, 2); } catch (e) { details = String(item.details); }
        }
        openModal('Запись аудита',
          '<dl class="kv compact"><dt>Время</dt><dd>' + fmtDate(item.created_at) + '</dd><dt>Администратор</dt><dd>' + esc(item.admin_email) + '</dd>' +
          '<dt>Действие</dt><dd class="mono">' + esc(item.action) + '</dd><dt>Сущность</dt><dd>' + esc(item.entity_type) + ' · <span class="mono-cell">' + esc(item.entity_id || '—') + '</span></dd>' +
          '<dt>IP</dt><dd class="mono-cell">' + esc(item.ip_address || '—') + '</dd><dt>ID записи</dt><dd class="mono-cell">' + esc(item.id) + '</dd></dl>' +
          '<div class="section-title">details</div>' + (details ? '<pre class="code">' + esc(details) + '</pre>' : '<span class="muted">Без деталей</span>'));
      });
    });
    bindPager('audit');
  }

  // =========================================================================
  // Реестр экранов и запуск
  // =========================================================================
  const VIEWS = {
    overview: { render: renderOverview },
    tickets: { render: renderTickets },
    reviews: { render: renderReviews },
    feedback: { render: renderFeedback },
    ai: { render: renderAi },
    verification: { render: renderVerification },
    plans: { render: renderPlans },
    subscriptions: { render: renderPlans },
    materials: { render: renderMaterials },
    audit: { render: renderAudit },
  };

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot);
  } else {
    boot();
  }
})();
