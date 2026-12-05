// Наводка — кабинет агентства. Данные из API выводятся только через textContent и проверенные ссылки.

const $ = (sel) => document.querySelector(sel);

const state = {
  me: null,
  leads: [],
  counts: {},
  total: 0,
  stage: "",
  q: "",
  painOnly: false,
  service: "",       // фильтр CRM по услуге
  due: 0,            // сколько лидов пора дожать
  draft: null,       // черновик открытой карточки: { leadId, data, kind, text, dirty }
  byService: {},
  withPain: 0,
  runs: [],
  pollTimer: null,
  open: null,          // лид в карточке
  lastFocus: null,
  authMode: "login",
  pitch: null,         // {leadId, number} — сообщение в карточке
  langs: {},           // leadId → язык сообщения для бизнеса в заливе: "en" | "ar"
};

const LIMITS = [50, 100, 200, 300, 500];

// ---------- API ----------

class ApiError extends Error {
  constructor(status, message) { super(message); this.status = status; }
}

const FIELD_HINTS = {
  agency: "Название агентства — от 2 символов",
  email: "Проверьте e-mail",
  password: "Пароль — не короче 8 символов",
  city: "Укажите город",
  niche: "Укажите нишу, например «стоматология»",
  limit: "Выберите, сколько мест проверить",
  note: "Заметка слишком длинная",
};

function messageFrom(status, body) {
  const detail = body && body.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    const fields = [...new Set(detail.map((d) => (d.loc || []).at(-1)))];
    const hints = fields.map((f) => FIELD_HINTS[f]).filter(Boolean);
    if (hints.length) return hints.join(". ");
  }
  if (status >= 500) return "Сервер не ответил. Попробуйте ещё раз через минуту.";
  return "Не получилось. Проверьте данные и попробуйте ещё раз.";
}

async function api(path, { method = "GET", body } = {}) {
  let res;
  try {
    res = await fetch(path, {
      method,
      credentials: "same-origin",
      headers: body ? { "Content-Type": "application/json" } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError(0, "Нет связи с сервером. Проверьте интернет.");
  }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    if (res.status === 401 && state.me && !path.startsWith("/api/auth/")) showAuth();
    throw new ApiError(res.status, messageFrom(res.status, data));
  }
  return data;
}

// ---------- утилиты ----------

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) if (c != null && c !== false) node.append(c);
  return node;
}

function safeUrl(raw) {
  if (!raw) return null;
  let s = String(raw).trim();
  if (!/^[a-z][a-z0-9+.-]*:/i.test(s)) s = "https://" + s;
  try {
    const u = new URL(s);
    return u.protocol === "https:" || u.protocol === "http:" ? u.href : null;
  } catch { return null; }
}

function hostOf(raw) {
  const u = safeUrl(raw);
  if (!u) return "";
  const h = new URL(u).hostname.replace(/^www\./, "");
  return h;
}

function plural(n, one, few, many) {
  const m10 = n % 10, m100 = n % 100;
  if (m10 === 1 && m100 !== 11) return one;
  if (m10 >= 2 && m10 <= 4 && (m100 < 12 || m100 > 14)) return few;
  return many;
}

const fmtRating = (r) => (r == null ? "—" : Number(r).toLocaleString("ru-RU", { minimumFractionDigits: 1, maximumFractionDigits: 1 }));

function fmtWhen(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  const today = new Date();
  const time = d.toLocaleTimeString("ru-RU", { hour: "2-digit", minute: "2-digit" });
  if (d.toDateString() === today.toDateString()) return `сегодня в ${time}`;
  return d.toLocaleDateString("ru-RU", { day: "numeric", month: "long" }) + ` в ${time}`;
}

function setHeat(node, score) {
  const s = Math.max(0, Math.min(100, Number(score) || 0));
  node.style.setProperty("--s", s);
  node.classList.toggle("is-hot", s >= 85);
  node.classList.toggle("is-warm", s >= 60 && s < 85);
}

let toastTimer;
function toast(text) {
  const t = $("#toast");
  t.textContent = text;
  t.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.hidden = true; }, 3800);
}

const statusLabel = (key) => (state.me?.statuses || {})[key] || key;
const serviceShort = (key) => (state.me?.services || []).find((s) => s.key === key)?.short || key;
const manyServices = () => Object.keys(state.byService).length > 1;

// ---------- вход ----------

function setAuthMode(mode) {
  state.authMode = mode;
  const reg = mode === "register";
  $("#tab-login").setAttribute("aria-selected", String(!reg));
  $("#tab-register").setAttribute("aria-selected", String(reg));
  document.querySelectorAll("[data-only='register']").forEach((n) => { n.hidden = !reg; });
  $("#auth-submit").textContent = reg ? "Создать кабинет" : "Войти";
  const pw = $("#auth-form").elements.password;
  pw.autocomplete = reg ? "new-password" : "current-password";
  $("#auth-error").textContent = "";
}

function showAuth() {
  stopPolling();
  closeDrawer();
  state.me = null;
  $("#app").hidden = true;
  $("#auth").hidden = false;
  $("#boot").hidden = true;
}

async function submitAuth(e) {
  e.preventDefault();
  const f = e.currentTarget.elements;
  const reg = state.authMode === "register";
  const body = { email: f.email.value.trim(), password: f.password.value };
  if (reg) body.agency = f.agency.value.trim();

  const err = $("#auth-error");
  if (!body.email || !body.password || (reg && !body.agency)) {
    err.textContent = reg ? "Заполните название агентства, e-mail и пароль" : "Введите e-mail и пароль";
    return;
  }
  const btn = $("#auth-submit");
  btn.disabled = true;
  err.textContent = "";
  try {
    const me = await api(reg ? "/api/auth/register" : "/api/auth/login", { method: "POST", body });
    f.password.value = "";
    await enterApp(me).catch((ex) => toast(ex.message));
  } catch (ex) {
    err.textContent = ex.message;
  } finally {
    btn.disabled = false;
  }
}

async function logout() {
  try { await api("/api/auth/logout", { method: "POST" }); } catch { /* всё равно выходим */ }
  state.leads = []; state.runs = [];
  showAuth();
  setAuthMode("login");
}

// ---------- кабинет ----------

async function enterApp(me) {
  state.me = me;
  $("#agency-name").textContent = me.agency;
  $("#demo-note").hidden = !me.demo;

  const svc = $("#service");
  svc.replaceChildren(...me.services.map((s) => el("option", {
    value: s.key, text: s.available ? s.sell : `${s.sell} (нет в демо)`, disabled: !s.available,
  })));
  let saved = "site";
  try { saved = localStorage.getItem("navodka-service") || "site"; } catch { /* приватный режим */ }
  const ok = me.services.find((s) => s.key === saved && s.available);
  svc.value = ok ? saved : "site";
  $("#sphere").replaceChildren(...(me.spheres || []).map((sp) => el("option", { value: sp.label, text: sp.title })));
  syncExpertChoice();

  const sel = $("#limit");
  sel.replaceChildren(...LIMITS.filter((n) => n <= me.max_limit).map((n) => el("option", { value: n, text: String(n) })));
  sel.value = String(Math.min(200, me.max_limit));
  renderBilling(me.billing);

  $("#auth").hidden = true;
  $("#app").hidden = false;
  $("#boot").hidden = true;
  await Promise.all([loadLeads(), loadRuns()]);
}

// ---------- поиски ----------

const INSTAGRAM_NICHE = "фрилансеры в instagram";
const isInstagram = (niche) => (niche || "").trim().toLowerCase().replace(/\s+/g, " ") === INSTAGRAM_NICHE;

// фрилансеров из Instagram Наводка ищет только под «парсер клиентов» и не больше 100 профилей
function syncInstagramChoice() {
  const f = $("#finder").elements;
  if (!isInstagram(f.niche.value)) return;
  if ([...f.service.options].some((o) => o.value === "leadparser" && !o.disabled)) f.service.value = "leadparser";
  if (Number(f.limit.value) > 100) {
    const fit = [...f.limit.options].map((o) => Number(o.value)).filter((n) => n <= 100).pop();
    if (fit) f.limit.value = String(fit);
  }
}

// эксперты из Instagram: после «эксперты» появляется выбор сферы; услуги — только те, что эксперту нужны
const EXPERTS_NICHE = "эксперты";
const INSTAGRAM_ONLY = ["launch"];  // услуги только для экспертов из Instagram
const expertServices = () => state.me?.expert_services || [];
const isExperts = (niche) => (niche || "").trim().toLowerCase().replace(/\s+/g, " ") === EXPERTS_NICHE;

function syncExpertChoice() {
  const f = $("#finder").elements;
  const on = isExperts(f.niche.value);
  $("#sphere-word").hidden = !on;
  $("#sphere-wrap").hidden = !on;
  [...f.service.options].forEach((o) => {
    const svc = (state.me?.services || []).find((s) => s.key === o.value);
    const expertOnly = INSTAGRAM_ONLY.includes(o.value);
    o.disabled = (svc && !svc.available) || (on ? !expertServices().includes(o.value) : expertOnly);
    if (svc && expertOnly) o.textContent = on ? svc.sell : `${svc.sell} (для экспертов)`;
  });
  if (!on) {
    if (INSTAGRAM_ONLY.includes(f.service.value)) f.service.value = "site";
    return;
  }
  if (!expertServices().includes(f.service.value)) f.service.value = expertServices()[0] || "site";
  if (Number(f.limit.value) > 100) {
    const fit = [...f.limit.options].map((o) => Number(o.value)).filter((n) => n <= 100).pop();
    if (fit) f.limit.value = String(fit);
  }
}

async function startSearch(e) {
  e.preventDefault();
  const f = e.currentTarget.elements;
  const body = {
    niche: f.niche.value.trim(), city: f.city.value.trim(), limit: Number(f.limit.value), service: f.service.value,
  };
  if (isExperts(body.niche)) body.niche = `${EXPERTS_NICHE}: ${f.sphere.value}`;  // «эксперты: фитнес»
  try { localStorage.setItem("navodka-service", body.service); } catch { /* не страшно */ }
  const err = $("#finder-error");
  if (body.niche.length < 2) { err.textContent = FIELD_HINTS.niche; f.niche.focus(); return; }
  if (body.city.length < 2) { err.textContent = FIELD_HINTS.city; f.city.focus(); return; }

  const btn = $("#finder-go");
  btn.disabled = true;
  err.textContent = "";
  try {
    const run = await api("/api/searches", { method: "POST", body });
    state.runs = [run, ...state.runs.filter((r) => r.id !== run.id)];
    renderRuns();
    pollSoon();
    refreshBilling();
  } catch (ex) {
    err.textContent = ex.message;
    if (ex.status === 402) openPricing();
  } finally {
    btn.disabled = isBusy();
  }
}

// ---------- подписка: оплата переводом в Kaspi, владелец подтверждает ----------

const money = (n) => `${n.toLocaleString("ru-RU")} ₸`;
const shortDate = (iso) => new Date(`${iso}T00:00:00`).toLocaleDateString("ru-RU", { day: "numeric", month: "short" });

function renderBilling(b) {
  state.billing = b;
  const chip = $("#plan-chip");
  if (!b || (!b.paywall && b.kind === "trial" && !b.admin)) { chip.hidden = true; return; }
  chip.hidden = false;
  chip.dataset.kind = b.kind;
  chip.dataset.empty = String((b.kind === "trial" && b.trial_left === 0 && !b.pending) || b.renew_soon);
  chip.textContent = b.kind === "owner" ? "Владелец: заявки на оплату"
    : b.pending ? "Оплата на проверке"
    : b.kind === "paid" ? `Тариф «${b.plan_name}» до ${shortDate(b.until)}`
    : b.trial_left > 0 ? `Пробный: ${b.trial_left} из ${b.trial_total} поисков` : "Пробные поиски закончились";
  const sel = $("#limit");  // в пробном поиске — до 50 мест
  if (b.kind === "trial" && b.paywall && Number(sel.value) > b.trial_max_places) sel.value = String(b.trial_max_places);
  if (b.renew_soon && !state.remindedRenew) {
    state.remindedRenew = true;
    toast(`Тариф «${b.plan_name}» заканчивается ${shortDate(b.until)}. Продлите его в «Тарифах».`);
  }
}

async function refreshBilling() {
  try { renderBilling((await api("/api/me")).billing); } catch { /* не мешаем поиску */ }
}

function openPlanChip() {
  if (state.billing?.kind === "owner") openAdmin(); else openPricing();
}

function openPricing() {
  const b = state.billing;
  if (!b) return;
  const pending = b.pending ? b.plans.find((p) => p.key === b.pending.plan) : null;
  $("#pricing-lead").textContent = pending
    ? `Заявка на тариф «${pending.name}» (${money(b.pending.amount)}) ждёт проверки. Тариф включится, как только мы увидим перевод в Kaspi.`
    : b.kind === "paid"
      ? `Тариф «${b.plan_name}» действует до ${shortDate(b.until)}. Оплатите ещё месяц — срок продлится на 30 дней.`
      : `В пробном режиме — ${b.trial_total} поиска до ${b.trial_max_places} мест, осталось ${b.trial_left}. Тариф оплачивается переводом в Kaspi на 30 дней.`;
  $("#tiers").replaceChildren(...b.plans.map((p) => {
    const current = b.kind === "paid" && b.plan === p.key;
    const label = current ? "Продлить на 30 дней" : "Оплатить через Kaspi";
    const btn = el("button", { class: `btn ${p.key === "agency" ? "btn-primary" : "btn-quiet"}`, type: "button", text: label });
    btn.disabled = Boolean(b.pending);
    btn.addEventListener("click", () => showPayStep(p));
    return el("div", { class: `tier${p.key === "agency" ? " is-main" : ""}${current ? " is-current" : ""}` },
      el("p", { class: "tier-name", text: p.name }),
      el("p", { class: "tier-price" }, money(p.price), el("small", { text: " в месяц" })),
      el("ul", { class: "tier-facts" },
        el("li", { text: `${p.places.toLocaleString("ru-RU")} мест в месяц` }),
        el("li", { text: p.note })),
      btn);
  }));
  $("#pay-step").hidden = true;
  $("#tiers").hidden = false;
  $("#pricing-foot").textContent = "Мы не берём данные карты: вы переводите деньги в Kaspi, а мы включаем тариф вручную, обычно в течение часа.";
  $("#pricing").showModal();
}

function showPayStep(plan) {
  const b = state.billing;
  state.payPlan = plan;
  $("#tiers").hidden = true;
  $("#pay-step").hidden = false;
  $("#pay-amount").textContent = `${money(plan.price)} — тариф «${plan.name}» на 30 дней`;
  $("#pay-details").textContent = b.kaspi.details || "Реквизиты Kaspi скоро появятся здесь. Пока напишите нам — пришлём их лично.";
  const link = $("#pay-link");
  link.hidden = !b.kaspi.url;
  if (b.kaspi.url) link.href = b.kaspi.url;
  $("#pay-error").textContent = "";
  $("#pay-payer").value = "";
  $("#pay-payer").focus();
}

async function sendPayment(e) {
  e.preventDefault();
  const payer = $("#pay-payer").value.trim();
  if (payer.length < 2) { $("#pay-error").textContent = "Напишите, как вы подписаны в Kaspi: имя и первая буква фамилии."; return; }
  const btn = $("#pay-send");
  btn.disabled = true;
  try {
    const me = await api("/api/billing/request", { method: "POST", body: { plan: state.payPlan.key, payer } });
    renderBilling(me.billing);
    $("#pricing").close();
    toast("Заявка отправлена. Включим тариф, как только увидим перевод.");
  } catch (ex) {
    $("#pay-error").textContent = ex.message;
  } finally {
    btn.disabled = false;
  }
}

// ---------- заявки на оплату (только владелец) ----------

const PAY_STATUS = { pending: "Ждёт проверки", approved: "Включено", rejected: "Отклонено" };

async function openAdmin() {
  $("#admin").showModal();
  await loadAdmin();
}

async function loadAdmin() {
  const box = $("#admin-list");
  let rows;
  try { rows = await api("/api/admin/payments"); } catch (ex) { box.replaceChildren(el("p", { text: ex.message })); return; }
  if (!rows.length) { box.replaceChildren(el("p", { class: "admin-empty", text: "Заявок пока нет. Они появятся, когда агентство нажмёт «Я оплатил»." })); return; }
  box.replaceChildren(...rows.map((r) => {
    const when = new Date(r.created_at).toLocaleString("ru-RU", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });
    const actions = el("div", { class: "admin-actions" });
    if (r.status === "pending") {
      const ok = el("button", { class: "btn btn-primary", type: "button", text: "Деньги пришли — включить" });
      const no = el("button", { class: "btn btn-quiet", type: "button", text: "Отклонить" });
      ok.addEventListener("click", () => decidePayment(r.id, true, ok));
      no.addEventListener("click", () => decidePayment(r.id, false, no));
      actions.append(ok, no);
    } else {
      actions.append(el("span", { class: `pay-status is-${r.status}`, text: PAY_STATUS[r.status] || r.status }));
    }
    return el("div", { class: `admin-row${r.status === "pending" ? " is-pending" : ""}` },
      el("div", { class: "admin-main" },
        el("p", { class: "admin-who", text: `${r.agency} · ${r.email}` }),
        el("p", { class: "admin-what", text: `${money(r.amount)} — «${r.plan_name}», отправитель в Kaspi: ${r.payer}` }),
        el("p", { class: "admin-when", text: r.until && r.status === "approved" ? `${when} · тариф до ${shortDate(r.until)}` : when })),
      actions);
  }));
}

async function decidePayment(id, approve, btn) {
  btn.disabled = true;
  try {
    await api(`/api/admin/payments/${id}`, { method: "POST", body: { approve } });
    toast(approve ? "Тариф включён на 30 дней" : "Заявка отклонена");
    await loadAdmin();
  } catch (ex) {
    toast(ex.message);
    btn.disabled = false;
  }
}

const ACTIVE = ["queued", "places", "reviews"];
const isBusy = () => state.runs.some((r) => ACTIVE.includes(r.status));

async function loadRuns() {
  const before = new Map(state.runs.map((r) => [r.id, r.status]));
  state.runs = await api("/api/searches");
  renderRuns();

  const finished = state.runs.filter((r) => {
    const was = before.get(r.id);
    return ACTIVE.includes(was) && (r.status === "done" || r.status === "error");
  });
  for (const r of finished) {
    if (r.status === "done") {
      await loadLeads(r.id);
      toast(r.added ? `Добавлено ${r.added} ${plural(r.added, "новый лид", "новых лида", "новых лидов")}` : "Новых лидов нет: все найденные уже в CRM");
    } else {
      toast("Поиск остановился с ошибкой");
    }
  }
  $("#finder-go").disabled = isBusy();
  if (isBusy()) pollSoon(); else stopPolling();
}

function pollSoon() {
  stopPolling();
  state.pollTimer = setTimeout(() => loadRuns().catch(() => pollSoon()), 2500);
}
function stopPolling() { clearTimeout(state.pollTimer); state.pollTimer = null; }

function runResult(r) {
  if (ACTIVE.includes(r.status)) {
    const text = r.status === "reviews"
      ? `Читаю отзывы в 2ГИС у ${r.leads} ${plural(r.leads, "места", "мест", "мест")}`
      : isInstagram(r.niche) ? "Ищу фрилансеров в Instagram. Обычно 1–3 минуты." : "Ищу места в 2ГИС. Обычно 1–3 минуты.";
    return [el("span", { text }), el("span", { class: "run-progress", "aria-hidden": "true" })];
  }
  if (r.status === "error") return r.error || "Поиск остановился с ошибкой";
  const found = `Проверено ${r.found} ${plural(r.found, "место", "места", "мест")}`;
  const leads = `${r.leads} ${plural(r.leads, "подходит", "подходят", "подходят")}`;
  const added = r.added ? `новых в CRM ${r.added}` : "новых нет";
  const reviews = r.reviews_failed ? ", отзывы получить не удалось"
    : r.reviews_checked ? `, отзывы прочитаны у ${r.reviews_checked}` : "";
  return `${found}, ${leads}, ${added}${reviews}`;
}

function renderRuns() {
  const list = $("#runs");
  list.replaceChildren(...state.runs.slice(0, 5).map((r) => {
    const cls = r.status === "done" ? "is-done" : r.status === "error" ? "is-error" : "is-running";
    return el("li", { class: `run ${cls}` },
      el("span", { class: "run-mark", "aria-hidden": "true" }),
      el("span", { class: "run-what", title: `${r.niche}, ${r.city}` }, `${r.niche}, ${r.city}`,
        el("span", { class: "service-tag", text: serviceShort(r.service) })),
      el("span", { class: "run-result" }, runResult(r)),
      el("span", { class: "run-when", text: fmtWhen(r.created_at) }),
    );
  }));
}

// ---------- лиды ----------

function leadParams() {
  const params = new URLSearchParams();
  if (state.stage === "due") params.set("due", "true");
  else if (state.stage) params.set("status", state.stage);
  if (state.q) params.set("q", state.q);
  if (state.painOnly) params.set("pain", "true");
  if (state.service) params.set("service", state.service);
  return params;
}

async function loadLeads(freshSearchId, prefetched) {
  const params = leadParams();
  const data = prefetched || await api("/api/leads" + (params.size ? "?" + params : ""));
  state.leads = data.leads;
  state.counts = data.counts;
  state.total = data.total;
  state.withPain = data.with_pain;
  state.due = data.due || 0;
  if (state.stage === "due" && !state.due) state.stage = "";
  state.byService = data.by_service || {};
  renderFunnel(data.funnel);
  renderServiceFilter();
  $("#pain-toggle").hidden = !(state.me.reviews || state.withPain);
  $("#pain-count").textContent = String(state.withPain);
  $("#export").href = "/api/leads.csv" + (params.size ? "?" + params : "");
  renderStages();
  renderLeads(freshSearchId);
}

// ---------- воронка до сделки ----------

const FUNNEL_STEPS = [
  ["found", "Найдено"],
  ["contacted", "Написали"],
  ["opened", "Открыли разбор"],
  ["replied", "Ответили"],
  ["won", "Сделка"],
];

function renderFunnel(f) {
  const box = $("#funnel");
  box.hidden = !f || !f.found;
  if (box.hidden) return;
  const prev = state.funnel || {};
  box.replaceChildren(...FUNNEL_STEPS.map(([key, label], i) => {
    const n = f[key] || 0;
    const base = i ? f[FUNNEL_STEPS[i - 1][0]] || 0 : 0;
    const pct = i && base ? `${Math.round((n / base) * 100)}%` : "";
    const grew = state.funnel && n > (prev[key] || 0);
    // хвост подписи прячется на узком экране, чтобы карточки не росли в высоту
    const [head, note] = !i ? ["лидов", " в CRM"] : pct ? [pct, " с прошлого шага"] : ["—", ""];
    return el("li", { class: `funnel-step f-${key}${key === "won" ? " is-won" : ""}${grew ? " is-bump" : ""}`,
                      title: head + note },
      el("span", { class: "funnel-num", text: String(n) }),
      el("span", { class: "funnel-label", text: label }),
      el("span", { class: "funnel-rate" }, head, el("span", { class: "funnel-rate-note", text: note })),
    );
  }));
  state.funnel = f;
}

function renderServiceFilter() {
  const wrap = $("#service-filter-wrap");
  wrap.hidden = !manyServices() && !state.service;
  if (wrap.hidden) return;
  const total = Object.values(state.byService).reduce((a, b) => a + b, 0);
  const opts = [el("option", { value: "", text: `Все услуги (${total})` })];
  for (const s of state.me.services) {
    if (state.byService[s.key]) opts.push(el("option", { value: s.key, text: `${s.short} (${state.byService[s.key]})` }));
  }
  const sel = $("#service-filter");
  sel.replaceChildren(...opts);
  sel.value = state.service;
}

function renderStages() {
  const keys = ["", ...Object.keys(state.me.statuses)];
  const due = state.due || state.stage === "due" ? [el("button", {
    class: "stage stage-due", type: "button", "aria-current": String(state.stage === "due"),
    onclick: () => { state.stage = "due"; loadLeads().catch((ex) => toast(ex.message)); },
  }, "Дожать", el("span", { class: "stage-count", text: String(state.due) }))] : [];
  $("#stages").replaceChildren(...due, ...keys.map((key) => {
    const count = key ? state.counts[key] || 0 : state.total;
    return el("button", {
      class: "stage", type: "button", "aria-current": String(state.stage === key),
      onclick: () => { state.stage = key; loadLeads().catch((ex) => toast(ex.message)); },
    }, key ? statusLabel(key) : "Все", el("span", { class: "stage-count", text: String(count) }));
  }));
}

function contactChips(lead, big = false) {
  const chips = [];
  const wa = safeUrl(lead.whatsapp);
  if (wa) chips.push(el("a", { class: "chip chip-wa", href: wa, target: "_blank", rel: "noopener noreferrer", text: "WhatsApp" }));
  const ig = safeUrl(lead.instagram);
  if (ig) chips.push(el("a", { class: "chip", href: ig, target: "_blank", rel: "noopener noreferrer", text: "Instagram" }));
  const gis = safeUrl(lead.twogis_url);
  if (gis) {
    const label = gis.includes("instagram.com") ? "Instagram" : "2ГИС";
    chips.push(el("a", { class: "chip", href: gis, target: "_blank", rel: "noopener noreferrer", text: label }));
  }
  if (big && lead.phone) chips.push(el("a", { class: "chip", href: "tel:" + lead.phone.replace(/[^\d+]/g, ""), text: lead.phone }));
  return chips;
}

function statusSelect(lead) {
  const sel = el("select", { class: `status-select st-${lead.status}`, "aria-label": `Этап: ${lead.name}` },
    Object.keys(state.me.statuses).map((k) => el("option", { value: k, text: statusLabel(k) })));
  sel.value = lead.status;
  sel.addEventListener("click", (e) => e.stopPropagation());
  sel.addEventListener("change", () => setStatus(lead, sel.value));
  return sel;
}

function renderLeads(freshSearchId) {
  const body = $("#leads-body");
  const empty = $("#empty");
  const table = $("#leads");

  if (!state.leads.length) {
    table.hidden = true;
    empty.hidden = false;
    if (state.total === 0) {
      empty.replaceChildren(
        el("p", { class: "empty-title", text: "Здесь появятся ваши лиды" }),
        el("p", { text: "Впишите нишу и город в строку поиска выше и нажмите «Найти клиентов». Наводка проверит места в 2ГИС и добавит сюда тех, кому нужен сайт." }),
      );
    } else {
      empty.replaceChildren(
        el("p", { class: "empty-title", text: "Ничего не нашлось" }),
        el("p", { text: state.painOnly ? "Жалоб в отзывах у лидов этого этапа не нашли. Снимите галочку, чтобы увидеть всех."
          : state.q ? "Попробуйте другой запрос или сбросьте фильтр этапа." : "На этом этапе пока нет лидов." }),
      );
    }
    return;
  }
  table.hidden = false;
  empty.hidden = true;

  body.replaceChildren(...state.leads.map((lead) => {
    const heat = el("span", { class: "heat" }, el("b", { text: String(lead.score) }));
    setHeat(heat, lead.score);
    const siteHost = hostOf(lead.site);
    const tr = el("tr", {
      class: freshSearchId && lead.search_id === freshSearchId ? "is-fresh" : null,
      tabindex: "0",
      "aria-label": `${lead.name}, балл ${lead.score}`,
      onclick: (e) => { if (!e.target.closest("a, select")) openDrawer(lead); },
      onkeydown: (e) => { if (e.key === "Enter" && e.target === e.currentTarget) openDrawer(lead); },
    },
      el("td", { class: "c-score" }, heat),
      el("td", { class: "c-biz" },
        el("div", { class: "lead-name", text: lead.name }),
        el("div", { class: "lead-addr", text: [lead.address, lead.city].filter(Boolean).join(", ") }),
        lead.note ? el("div", { class: "lead-note", text: lead.note }) : null,
        lead.due ? el("span", { class: "due-tag", text: "Пора дожать" }) : null,
        signalBadge(lead),
      ),
      el("td", { class: "c-reason" },
        manyServices() && !state.service
          ? el("span", { class: "lead-service" }, el("span", { class: "service-tag", text: serviceShort(lead.service) }))
          : null,
        el("span", { class: "lead-reason", text: lead.reason }),
        siteHost ? el("span", { class: "lead-site", text: siteHost }) : null,
        // у чат-бота и онлайн-записи причина — это и есть жалоба из отзывов, второй раз не повторяем
        lead.pain && !["chatbot", "booking"].includes(lead.service)
          ? el("span", { class: "pain lead-pain", text: `В отзывах: ${lead.pain}` }) : null,
      ),
      el("td", { class: "c-rating" },
        el("div", { class: "lead-rating", text: fmtRating(lead.rating) }),
        el("div", { class: "lead-reviews", text: `${lead.reviews} ${plural(lead.reviews, "отзыв", "отзыва", "отзывов")}` }),
      ),
      el("td", { class: "c-contact" }, el("div", { class: "contact" }, contactChips(lead))),
      el("td", { class: "c-status" }, statusSelect(lead)),
    );
    return tr;
  }));
}

async function patchLead(lead, changes) {
  const updated = await api(`/api/leads/${lead.id}`, { method: "PATCH", body: changes });
  Object.assign(lead, updated);
  return updated;
}

async function setStatus(lead, status) {
  const prev = lead.status;
  if (prev === status) return;
  try {
    await patchLead(lead, { status });
    state.counts[prev] = Math.max(0, (state.counts[prev] || 0) - 1);
    state.counts[status] = (state.counts[status] || 0) + 1;
    toast(`${lead.name}: ${statusLabel(status)}`);
    if (state.stage && state.stage !== status) state.leads = state.leads.filter((l) => l.id !== lead.id);
    renderStages();
    renderLeads();
    if (state.open && state.open.id === lead.id) renderDrawer();
    refreshDue();
  } catch (ex) {
    toast(ex.message);
    renderLeads();
  }
}

// ---------- карточка ----------

function openDrawer(lead) {
  state.lastFocus = document.activeElement;
  state.open = lead;
  renderDrawer();
  $("#scrim").hidden = false;
  $("#drawer").hidden = false;
  $("#d-close").focus();
}

function closeDrawer() {
  if (!state.open) return;
  flushNote();
  state.open = null;
  $("#scrim").hidden = true;
  $("#drawer").hidden = true;
  if (state.lastFocus && document.contains(state.lastFocus)) state.lastFocus.focus();
}

function renderDrawer() {
  const lead = state.open;
  setHeat($("#d-heat"), lead.score);
  $("#d-score").textContent = String(lead.score);
  $("#d-name").textContent = lead.name;
  $("#d-meta").textContent = [lead.category, lead.city].filter(Boolean).join(", ");
  $("#d-reason").textContent = lead.reason;
  $("#d-actions").replaceChildren(...contactChips(lead, true));
  renderOutreach(lead);
  renderVoices(lead);
  renderReportStat(lead);
  if (!state.pitch || state.pitch.leadId !== lead.id) resetPitch();

  $("#d-stages").replaceChildren(...Object.keys(state.me.statuses).map((k) =>
    el("button", {
      type: "button", class: `stage-option st-${k}`, "aria-pressed": String(lead.status === k),
      text: statusLabel(k), onclick: () => setStatus(lead, k),
    })));

  const note = $("#d-note");
  if (document.activeElement !== note) note.value = lead.note || "";
  $("#d-saved").textContent = "";

  const site = safeUrl(lead.site);
  const facts = [
    ["Услуга", serviceShort(lead.service)],
    ["Адрес", lead.address || "—"],
    ["Телефон", lead.phone || "—"],
    ["Сайт или страница", site ? el("a", { href: site, target: "_blank", rel: "noopener noreferrer", text: hostOf(lead.site) }) : "нет"],
    ["Рейтинг", `${fmtRating(lead.rating)}, ${lead.reviews} ${plural(lead.reviews, "отзыв", "отзыва", "отзывов")}`],
    lead.base_score != null && lead.base_score !== lead.score ? ["Балл без отзывов", String(lead.base_score)] : null,
    ["Ниша поиска", lead.niche || "—"],
    ["Найден", lead.found_at ? new Date(lead.found_at).toLocaleDateString("ru-RU", { day: "numeric", month: "long", year: "numeric" }) : "—"],
  ];
  $("#d-facts").replaceChildren(...facts.filter(Boolean).flatMap(([k, v]) => [el("dt", { text: k }), el("dd", {}, v)]));
}

// ---------- сообщение владельцу ----------

function whatsappWithText(url, text) {
  const safe = safeUrl(url);
  if (!safe) return null;
  try {
    const u = new URL(safe);
    if (["wa.me", "api.whatsapp.com"].includes(u.hostname)) u.searchParams.set("text", text);
    return u.toString();
  } catch { return safe; }
}

async function renderOutreach(lead) {
  const same = state.draft && state.draft.leadId === lead.id;
  let data;
  const wanted = state.langs[lead.id];
  const url = `/api/leads/${lead.id}/draft` + (wanted ? `?lang=${encodeURIComponent(wanted)}` : "");
  try { data = await api(url); } catch (ex) { $("#d-out-hint").textContent = ex.message; return; }
  if (!state.open || state.open.id !== lead.id) return;  // карточку уже закрыли или открыли другую
  state.langs[lead.id] = data.lang;
  paintLangs(data);
  const kind = same && state.draft.dirty ? state.draft.kind : data.suggest;
  const text = same && state.draft.dirty && state.draft.kind === kind ? state.draft.text : data[kind];
  state.draft = { leadId: lead.id, data, kind, text, dirty: same && state.draft.dirty,
    number: data.wa_number || (same ? state.draft.number : null) };
  if (data.report_url) {  // разбор уже собран: ссылка на него — рядом с кнопками
    const report = $("#d-pitch-report");
    report.href = data.report_url;
    report.hidden = false;
  }
  paintOutreach(lead);
}

function paintOutreach(lead) {
  const d = state.draft;
  $("#d-kind-first").setAttribute("aria-pressed", String(d.kind === "first"));
  $("#d-kind-followup").setAttribute("aria-pressed", String(d.kind === "followup"));
  const msg = $("#d-msg");
  if (document.activeElement !== msg) msg.value = d.text;
  const wa = d.number ? waHref(d.number, d.text) : whatsappWithText(lead.whatsapp, d.text);
  const link = $("#d-wa");
  link.hidden = !wa;
  if (wa) link.href = wa;

  const hint = $("#d-out-hint");
  hint.classList.toggle("is-due", Boolean(lead.due));
  const when = lead.remind_at ? new Date(lead.remind_at).toLocaleDateString("ru-RU", { day: "numeric", month: "long" }) : "";
  hint.textContent = lead.status !== "contacted"
    ? (lead.status === "new" ? "Готовый текст по причине лида — поправьте под себя и отправьте. После отправки Наводка напомнит дожать через 3 дня." : "")
    : lead.due ? "Ответа нет — пора написать ещё раз."
    : lead.remind_at ? `Если не ответят, напомню ${when}.`
    : d.data.followups >= d.data.followups_max ? "Вы уже дважды напомнили о себе. Если ответа нет — переведите лид в «Отказ»." : "";
  $("#d-snooze").hidden = !(lead.status === "contacted" && lead.remind_at);
  $("#d-sent").textContent = d.kind === "followup" ? "Отметить: напомнил" : "Отметить: отправил";
}

// залив: черновик и разбор на английском или арабском
function paintLangs(data) {
  const box = $("#d-langs");
  const langs = (data && data.langs) || [];
  box.hidden = langs.length < 2;
  box.querySelectorAll("[data-lang]").forEach((b) => {
    b.hidden = !langs.includes(b.dataset.lang);
    b.setAttribute("aria-pressed", String(b.dataset.lang === data.lang));
  });
  if (langs.length > 1) $("#d-pitch-kk").hidden = true;  // казахский — только для Казахстана
}

function isGulfDraft() {
  return Boolean(state.draft && state.draft.data && (state.draft.data.langs || []).length > 1);
}

function switchLang(lang) {
  const lead = state.open;
  if (!lead || state.langs[lead.id] === lang) return;
  state.langs[lead.id] = lang;
  if (state.pitch && state.pitch.leadId === lead.id) { makePitch({ lang }); return; }
  if (state.draft) state.draft.dirty = false;
  renderOutreach(lead);
}

function switchKind(kind) {
  const d = state.draft;
  if (!d || d.kind === kind) return;
  d.kind = kind;
  d.text = d.data[kind] || d.text;
  d.dirty = false;
  paintOutreach(state.open);
}

async function markSent() {
  const lead = state.open;
  const d = state.draft;
  if (!lead || !d) return;
  try {
    if (d.kind === "followup" && lead.status === "contacted") {
      await patchLead(lead, { followup: "sent" });
      toast(lead.remind_at ? "Записал. Если снова не ответят — напомню через 3 дня." : "Записал. Больше напоминать не буду.");
    } else if (lead.status !== "contacted") {
      await setStatus(lead, "contacted");
      toast("Отмечено: «Написали». Если не ответят — напомню через 3 дня.");
    }
    state.draft.dirty = false;
    renderDrawer();
    renderLeads();
    refreshDue();
  } catch (ex) { toast(ex.message); }
}

async function snooze() {
  const lead = state.open;
  try {
    await patchLead(lead, { followup: "snooze" });
    toast("Напомню через 3 дня");
    renderDrawer();
    renderLeads();
    refreshDue();
  } catch (ex) { toast(ex.message); }
}

async function copyMessage() {
  try {
    await navigator.clipboard.writeText($("#d-msg").value);
    toast("Текст скопирован. После отправки нажмите «Отметить: отправил».");
  } catch { toast("Не получилось скопировать — выделите текст и скопируйте вручную."); }
}

async function refreshDue() {
  try {
    const params = new URLSearchParams({ due: "true" });
    const data = await api("/api/leads?" + params);
    state.due = data.due || 0;
    renderFunnel(data.funnel);
    if (state.stage === "due") { state.leads = data.leads; renderLeads(); }
    renderStages();
  } catch { /* не мешаем работе */ }
}

function renderVoices(lead) {
  const box = $("#d-voices");
  if (lead.reviews_checked == null) { box.hidden = true; return; }
  box.hidden = false;
  const sum = $("#d-pain");
  if (lead.pain) {
    sum.textContent = lead.pain;
    sum.classList.remove("is-calm");
  } else {
    sum.textContent = lead.reviews_checked
      ? `Прочитали ${lead.reviews_checked} ${plural(lead.reviews_checked, "свежий отзыв", "свежих отзыва", "свежих отзывов")}: жалоб на связь и запись нет.`
      : "Отзывов с текстом нет.";
    sum.classList.add("is-calm");
  }
  $("#d-quotes").replaceChildren(...(lead.pain_quotes || []).map((q) => {
    const when = q.date ? new Date(q.date).toLocaleDateString("ru-RU", { day: "numeric", month: "long", year: "numeric" }) : "";
    const link = safeUrl(q.url);
    const meta = [q.rating ? `${q.rating} из 5` : null, when].filter(Boolean).join(", ");
    return el("blockquote", { class: "quote" },
      `«${q.quote}»`,
      el("span", { class: "voice-meta" }, meta,
        link ? [meta ? " — " : "", el("a", { href: link, target: "_blank", rel: "noopener noreferrer", text: "в 2ГИС" })] : null),
    );
  }));
}

// ---------- первое сообщение и разбор ----------

function signalBadge(lead) {
  if (lead.interest_at) return el("div", {}, el("span", { class: "signal signal-hot", text: "✋ Хочет обсудить" }));
  if (lead.report_views) {
    return el("div", {}, el("span", { class: "signal signal-hot", text: `👀 Открыл разбор ×${lead.report_views}` }));
  }
  if (lead.report_token) return el("div", {}, el("span", { class: "signal", text: "Разбор отправлен" }));
  return null;
}

function renderReportStat(lead) {
  const box = $("#d-report-stat");
  box.classList.toggle("is-hot", Boolean(lead.interest_at || lead.report_views));
  if (lead.interest_at) {
    box.replaceChildren("✋ ", el("b", { text: "Нажал «Хочу обсудить»" }), ` ${fmtWhen(lead.interest_at)}. Звоните, пока горячо.`);
  } else if (lead.report_views) {
    box.replaceChildren("👀 Разбор открыли ", el("b", { text: `${lead.report_views} ${plural(lead.report_views, "раз", "раза", "раз")}` }),
      `, последний — ${fmtWhen(lead.report_seen_at)}`);
  } else if (lead.report_token) {
    box.textContent = "Разбор ещё не открывали. Как только откроют — лид загорится.";
  } else {
    box.textContent = "Готовое сообщение со ссылкой на личный разбор: отзывы клиентов и сравнение с конкурентами.";
  }
}

function resetPitch() {
  state.pitch = null;
  $("#d-pitch-go").textContent = "Написать с разбором";
  $("#d-pitch-go").disabled = false;
  $("#d-pitch-ai").hidden = true;
  $("#d-pitch-kk").hidden = true;
  const report = $("#d-pitch-report");
  report.hidden = !state.open?.report_token;
}

function waHref(number, text) {
  return `https://wa.me/${number || ""}?text=${encodeURIComponent(text)}`;
}

// «Написать с разбором», «Переписать с AI», «Қазақша»: первое сообщение со ссылкой на личный разбор
// попадает в общее поле сообщения — дальше те же кнопки отправки и напоминания «дожать»
async function makePitch(opts = {}, button = $("#d-pitch-go")) {
  const lead = state.open;
  if (!lead) return;
  const label = button.textContent;
  button.disabled = true;
  button.setAttribute("aria-busy", "true");
  if (opts.ai || opts.lang === "kk") button.textContent = "Claude пишет…";
  try {
    const body = { ...opts };
    if (!body.lang && state.langs[lead.id]) body.lang = state.langs[lead.id];
    const res = await api(`/api/leads/${lead.id}/pitch`, { method: "POST", body });
    if (state.open !== lead) return;
    if (res.lang && res.lang !== "kk") state.langs[lead.id] = res.lang;
    Object.assign(lead, res.lead);
    state.pitch = { leadId: lead.id, number: res.wa_number };
    if (!state.draft || state.draft.leadId !== lead.id) {
      state.draft = { leadId: lead.id, data: { first: "", followup: "", followups: 0, followups_max: 2 }, kind: "first" };
    }
    Object.assign(state.draft, { kind: "first", text: res.text, dirty: true, number: res.wa_number });
    $("#d-msg").value = res.text;
    const report = $("#d-pitch-report");
    report.href = res.report_url;
    report.hidden = false;
    $("#d-pitch-ai").hidden = !state.me.ai;
    $("#d-pitch-kk").hidden = !state.me.ai || isGulfDraft();
    if (isGulfDraft()) paintLangs({ ...state.draft.data, lang: state.langs[lead.id] });
    $("#d-pitch-go").textContent = "Собрать заново";
    if ((opts.ai || opts.lang === "kk") && !res.ai) toast("AI сейчас недоступен — оставили шаблон");
    paintOutreach(lead);
    renderReportStat(lead);
    renderLeads();
  } catch (ex) {
    toast(ex.message);
  } finally {
    button.disabled = false;
    button.removeAttribute("aria-busy");
    if (button.textContent === "Claude пишет…") button.textContent = label;
  }
}

// Владелец бизнеса открыл разбор или нажал «Хочу обсудить» — подсвечиваем сразу, без перезагрузки
async function watchSignals() {
  if (!state.me || document.hidden) return;
  const params = leadParams();
  let data;
  try { data = await api("/api/leads" + (params.size ? "?" + params : "")); } catch { return; }
  const before = new Map(state.leads.map((l) => [l.id, l]));
  let changed = false;
  for (const fresh of data.leads) {
    const old = before.get(fresh.id);
    if (!old) { changed = true; continue; }
    if (fresh.interest_at && !old.interest_at) { toast(`✋ ${fresh.name} хочет обсудить!`); changed = true; }
    else if ((fresh.report_views || 0) > (old.report_views || 0)) { toast(`👀 ${fresh.name} открыл ваш разбор`); changed = true; }
    else if (fresh.status !== old.status) changed = true;
  }
  if (!changed) return;
  const open = state.open;
  await loadLeads(undefined, data);
  if (open) {
    const fresh = state.leads.find((l) => l.id === open.id);
    if (fresh) {
      const { note } = open;
      Object.assign(open, fresh, notePending && notePending.lead === open ? { note } : {});
      renderReportStat(open);
      $("#d-stages").querySelectorAll(".stage-option").forEach((b, i) => {
        b.setAttribute("aria-pressed", String(Object.keys(state.me.statuses)[i] === open.status));
      });
    }
  }
}

let noteTimer = null;
let notePending = null;

function scheduleNote() {
  const lead = state.open;
  if (!lead) return;
  notePending = { lead, value: $("#d-note").value };
  $("#d-saved").textContent = "";
  clearTimeout(noteTimer);
  noteTimer = setTimeout(flushNote, 700);
}

async function flushNote() {
  clearTimeout(noteTimer);
  const pending = notePending;
  notePending = null;
  if (!pending || pending.value === (pending.lead.note || "")) return;
  try {
    await patchLead(pending.lead, { note: pending.value });
    if (state.open === pending.lead) $("#d-saved").textContent = "Заметка сохранена";
    renderLeads();
  } catch (ex) {
    if (state.open === pending.lead) $("#d-saved").textContent = ex.message;
  }
}

function trapFocus(e) {
  if (e.key !== "Tab" || $("#drawer").hidden) return;
  const items = [...$("#drawer").querySelectorAll("a[href], button, textarea, select, input")].filter((n) => !n.disabled);
  if (!items.length) return;
  const first = items[0], last = items.at(-1);
  if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
  else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
}

// ---------- старт ----------

function init() {
  document.querySelectorAll(".auth-sample .heat").forEach((n) => setHeat(n, n.dataset.score));
  document.querySelectorAll(".auth-switch button").forEach((b) => b.addEventListener("click", () => setAuthMode(b.dataset.mode)));
  $("#auth-form").addEventListener("submit", submitAuth);
  $("#logout").addEventListener("click", logout);
  $("#finder").addEventListener("submit", startSearch);
  $("#plan-chip").addEventListener("click", openPlanChip);
  $("#pay-step").addEventListener("submit", sendPayment);
  $("#pay-back").addEventListener("click", () => { $("#pay-step").hidden = true; $("#tiers").hidden = false; });
  $("#admin-close").addEventListener("click", () => $("#admin").close());
  $("#pricing-close").addEventListener("click", () => $("#pricing").close());
  $("#finder").elements.niche.addEventListener("change", syncInstagramChoice);
  $("#finder").elements.niche.addEventListener("change", syncExpertChoice);
  $("#finder").elements.niche.addEventListener("input", syncExpertChoice);
  $("#scrim").addEventListener("click", closeDrawer);
  $("#d-close").addEventListener("click", closeDrawer);
  $("#d-note").addEventListener("input", scheduleNote);
  $("#d-kind-first").addEventListener("click", () => switchKind("first"));
  $("#d-kind-followup").addEventListener("click", () => switchKind("followup"));
  $("#d-msg").addEventListener("input", (e) => {
    if (!state.draft) return;
    state.draft.text = e.target.value;
    state.draft.dirty = true;
    const wa = state.draft.number ? waHref(state.draft.number, e.target.value)
      : whatsappWithText(state.open?.whatsapp, e.target.value);
    if (wa) $("#d-wa").href = wa;
  });
  $("#d-wa").addEventListener("click", () => setTimeout(markSent, 300));
  $("#d-copy").addEventListener("click", copyMessage);
  $("#d-sent").addEventListener("click", markSent);
  $("#d-snooze").addEventListener("click", snooze);
  $("#d-note").addEventListener("blur", flushNote);
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.open) closeDrawer();
    trapFocus(e);
  });

  $("#service-filter").addEventListener("change", (e) => {
    state.service = e.target.value;
    loadLeads().catch((ex) => toast(ex.message));
  });

  $("#pain-only").addEventListener("change", (e) => {
    state.painOnly = e.target.checked;
    loadLeads().catch((ex) => toast(ex.message));
  });

  let qTimer;
  $("#q").addEventListener("input", (e) => {
    clearTimeout(qTimer);
    qTimer = setTimeout(() => { state.q = e.target.value.trim(); loadLeads().catch((ex) => toast(ex.message)); }, 250);
  });

  window.addEventListener("beforeunload", () => { if (notePending) flushNote(); });

  $("#d-pitch-go").addEventListener("click", () => makePitch({}));
  $("#d-pitch-ai").addEventListener("click", (e) => makePitch({ ai: true }, e.currentTarget));
  $("#d-pitch-kk").addEventListener("click", (e) => makePitch({ ai: true, lang: "kk" }, e.currentTarget));
  $("#d-langs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-lang]");
    if (b) switchLang(b.dataset.lang);
  });
  setInterval(watchSignals, 6000);

  api("/api/me").then(
    (me) => enterApp(me).catch((ex) => toast(ex.message)),
    () => { showAuth(); setAuthMode("login"); },
  );
}

init();
