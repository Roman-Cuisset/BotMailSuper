const tg = window.Telegram?.WebApp;
tg?.ready();
tg?.expand();

function applyTheme() {
  const scheme = tg?.colorScheme || (window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light");
  document.documentElement.dataset.theme = scheme;
  try {
    const bg = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim();
    const surface = getComputedStyle(document.documentElement).getPropertyValue("--surface").trim();
    if (bg) tg?.setBackgroundColor?.(bg);
    if (surface) tg?.setHeaderColor?.(surface);
  } catch {}
}
applyTheme();
tg?.onEvent?.("themeChanged", applyTheme);

const state = { contacts: [], drafts: [], history: [], user: null, lang: "en", view: "compose" };
let pendingSendKey = null;
const initData = tg?.initData || "";
const deploymentPrefix = location.pathname.startsWith("/botmailsuper") ? "/botmailsuper" : "";
const apiBase = `${location.origin}${deploymentPrefix}`;
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];

const messages = {
  en: {
    ready: "Ready to send", hello: "Hello", composeEyebrow: "New message", compose: "Compose",
    recipients: "Recipient(s)", subject: "Subject", message: "Message", files: "Add files",
    fileLimits: "10 files · 25 MB maximum", choose: "＋ Choose", clearFiles: "Clear",
    save: "Save", send: "Send", sending: "Sending…", contactsEyebrow: "Address book",
    contacts: "Contacts", search: "Search contacts", draftsEyebrow: "Saved messages",
    drafts: "Drafts", activityEyebrow: "Recent activity", history: "History",
    accountEyebrow: "Profile and delivery", account: "Account", write: "Write",
    activity: "Activity", language: "Language", newContact: "New contact",
    editContact: "Edit contact", cancel: "Cancel", close: "Close", saved: "Saved",
    deleted: "Deleted", edit: "Edit", open: "Open", noneContacts: "No contacts yet",
    noneDrafts: "No drafts saved", noneHistory: "No messages sent yet", noSubject: "No subject",
    accepted: "Accepted", failed: "Failed", uncertain: "Uncertain",
    acceptedHelp: "Accepted by the mail server; final delivery is not guaranteed.",
    uncertainHelp: "Interrupted during SMTP handoff; acceptance is unknown.",
    attachments: "Attachments", noAttachments: "None", confirmDelete: "Delete this item?",
    smtpDefault: "The service's primary SMTP account will be used.",
    auth: "Open this page from the bot button in Telegram.", server: "Server unavailable",
    retry: "Retry", loading: "Loading…", quota: "Quota", to: "To", subjectShort: "Subject",
    emailPlaceholder: "name@example.com", subjectPlaceholder: "What is this about?",
    messagePlaceholder: "Write your message…", addContact: "Add a contact", smtp: "SMTP sender",
    limits: "Sending limits", limitsText: "10 recipients, 10 files, 20 MB per file and 25 MB total.",
    vipLimitsText: "VIP: up to 50 recipients, 10 files, 20 MB per file and 25 MB total.",
    anonymous: "Send anonymously", name: "Name", email: "Email", draftName: "Draft name",
    historyUnavailable: "Content unavailable for messages sent before detailed history was enabled.",
    sentCount: n => `${n} email(s) accepted by the mail server`,
  },
  fr: {
    ready: "Prêt à envoyer", hello: "Bonjour", composeEyebrow: "Nouveau message", compose: "Composer",
    recipients: "Destinataire(s)", subject: "Sujet", message: "Message", files: "Ajouter des fichiers",
    fileLimits: "10 fichiers · 25 Mo maximum", choose: "＋ Choisir", clearFiles: "Effacer",
    save: "Enregistrer", send: "Envoyer", sending: "Envoi…", contactsEyebrow: "Carnet d’adresses",
    contacts: "Contacts", search: "Rechercher un contact", draftsEyebrow: "Messages enregistrés",
    drafts: "Brouillons", activityEyebrow: "Activité récente", history: "Historique",
    accountEyebrow: "Profil et envoi", account: "Compte", write: "Écrire",
    activity: "Activité", language: "Langue", newContact: "Nouveau contact",
    editContact: "Modifier le contact", cancel: "Annuler", close: "Fermer", saved: "Enregistré",
    deleted: "Supprimé", edit: "Modifier", open: "Ouvrir", noneContacts: "Aucun contact",
    noneDrafts: "Aucun brouillon", noneHistory: "Aucun envoi", noSubject: "Sans sujet",
    accepted: "Accepté", failed: "Échec", uncertain: "Incertain",
    acceptedHelp: "Accepté par le serveur de messagerie ; la livraison finale n’est pas garantie.",
    uncertainHelp: "Interrompu pendant la transmission SMTP ; l’acceptation est inconnue.",
    attachments: "Pièces jointes", noAttachments: "Aucune", confirmDelete: "Supprimer cet élément ?",
    smtpDefault: "Le compte SMTP principal du service sera utilisé.",
    auth: "Ouvrez cette page depuis le bouton du bot Telegram.", server: "Serveur indisponible",
    retry: "Réessayer", loading: "Chargement…", quota: "Quota", to: "À", subjectShort: "Objet",
    emailPlaceholder: "nom@exemple.com", subjectPlaceholder: "De quoi s’agit-il ?",
    messagePlaceholder: "Écrivez votre message…", addContact: "Ajouter un contact", smtp: "Expéditeur SMTP",
    limits: "Limites d’envoi", limitsText: "10 destinataires, 10 fichiers, 20 Mo par fichier et 25 Mo au total.",
    vipLimitsText: "VIP : jusqu’à 50 destinataires, 10 fichiers, 20 Mo par fichier et 25 Mo au total.",
    anonymous: "Envoyer anonymement", name: "Nom", email: "E-mail", draftName: "Nom du brouillon",
    historyUnavailable: "Contenu indisponible pour les messages envoyés avant l’activation de l’historique détaillé.",
    sentCount: n => `${n} e-mail(s) accepté(s) par le serveur`,
  },
  ru: {
    ready: "Готово к отправке", hello: "Здравствуйте", composeEyebrow: "Новое сообщение", compose: "Написать",
    recipients: "Получатель(и)", subject: "Тема", message: "Сообщение", files: "Добавить файлы",
    fileLimits: "До 10 файлов · всего 25 МБ", choose: "＋ Выбрать", clearFiles: "Очистить",
    save: "Сохранить", send: "Отправить", sending: "Отправка…", contactsEyebrow: "Адресная книга",
    contacts: "Контакты", search: "Поиск контактов", draftsEyebrow: "Сохранённые сообщения",
    drafts: "Черновики", activityEyebrow: "Последние действия", history: "История",
    accountEyebrow: "Профиль и отправка", account: "Аккаунт", write: "Написать",
    activity: "История", language: "Язык", newContact: "Новый контакт",
    editContact: "Изменить контакт", cancel: "Отмена", close: "Закрыть", saved: "Сохранено",
    deleted: "Удалено", edit: "Изменить", open: "Открыть", noneContacts: "Контактов нет",
    noneDrafts: "Черновиков нет", noneHistory: "Отправлений нет", noSubject: "Без темы",
    accepted: "Принято", failed: "Ошибка", uncertain: "Неизвестно",
    acceptedHelp: "Сервер принял письмо, но окончательная доставка не гарантирована.",
    uncertainHelp: "Передача SMTP была прервана; статус принятия неизвестен.",
    attachments: "Вложения", noAttachments: "Нет", confirmDelete: "Удалить этот элемент?",
    smtpDefault: "Будет использован основной SMTP-аккаунт сервиса.",
    auth: "Откройте эту страницу кнопкой из Telegram-бота.", server: "Сервер недоступен",
    retry: "Повторить", loading: "Загрузка…", quota: "Квота", to: "Кому", subjectShort: "Тема",
    emailPlaceholder: "name@example.com", subjectPlaceholder: "О чём это письмо?",
    messagePlaceholder: "Напишите сообщение…", addContact: "Добавить контакт", smtp: "SMTP-отправитель",
    limits: "Ограничения отправки", limitsText: "10 получателей, 10 файлов, 20 МБ на файл и 25 МБ всего.",
    vipLimitsText: "VIP: до 50 получателей, 10 файлов, 20 МБ на файл и 25 МБ всего.",
    anonymous: "Отправить анонимно", name: "Имя", email: "E-mail", draftName: "Название черновика",
    historyUnavailable: "Содержимое недоступно для писем, отправленных до включения подробной истории.",
    sentCount: n => `Сервер принял писем: ${n}`,
  },
};

function t(k) { return (messages[state.lang] || messages.en)[k] ?? messages.en[k] ?? k; }
function escapeHtml(v) { const e = document.createElement("span"); e.textContent = v ?? ""; return e.innerHTML; }
function toast(m) {
  const e = $("#toast");
  e.textContent = m;
  e.classList.add("show");
  clearTimeout(toast._timer);
  toast._timer = setTimeout(() => e.classList.remove("show"), 2600);
}
function askConfirm(message) {
  return new Promise(resolve => {
    if (tg?.showConfirm) {
      try { tg.showConfirm(message, ok => resolve(Boolean(ok))); return; } catch {}
    }
    resolve(window.confirm(message));
  });
}

async function api(path, options = {}) {
  options.headers = { ...(options.headers || {}), Authorization: `tma ${initData}` };
  const response = await fetch(`${apiBase}${path}`, options);
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || t("server"));
  return data;
}

function empty(label) { return `<div class="empty-state">${escapeHtml(label)}</div>`; }

function syncBackButton() {
  const openDialog = $$("dialog[open]").pop();
  if (openDialog || state.view !== "compose") {
    tg?.BackButton?.show?.();
  } else {
    tg?.BackButton?.hide?.();
  }
}

tg?.BackButton?.onClick?.(() => {
  const openDialog = $$("dialog[open]").pop();
  if (openDialog) {
    openDialog.close();
    syncBackButton();
  } else if (state.view !== "compose") {
    switchView("compose");
  }
});

function switchView(name) {
  state.view = name;
  $$(".view").forEach(e => e.classList.toggle("active", e.id === `${name}-view`));
  $$("nav button").forEach(e => e.classList.toggle("active", e.dataset.view === name));
  tg?.HapticFeedback?.selectionChanged?.();
  syncBackButton();
  scrollTo({ top: 0, behavior: "smooth" });
}

function localDate(value) {
  if (!value) return "";
  const iso = value.includes("T") ? value : `${value.replace(" ", "T")}Z`;
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? value : new Intl.DateTimeFormat(state.lang, { dateStyle: "short", timeStyle: "short" }).format(date);
}

function statusLabel(s) {
  if (s === "failed") return t("failed");
  if (s === "uncertain") return t("uncertain");
  return t("accepted");
}

function addRecipientEmail(email) {
  const input = $("#recipients");
  const existing = input.value.split(/[,;]+/).map(s => s.trim()).filter(Boolean);
  if (!existing.some(e => e.toLowerCase() === email.toLowerCase())) {
    existing.push(email);
  }
  input.value = existing.join(", ");
  pendingSendKey = null;
}

function renderContacts(filter = "") {
  const term = filter.toLowerCase();
  const rows = state.contacts.filter(c => `${c.name} ${c.email}`.toLowerCase().includes(term));
  $("#contacts-list").innerHTML = rows.length
    ? rows.map(c => `<div class="list-item"><div><strong>${escapeHtml(c.name)}</strong><small>${escapeHtml(c.email)}</small></div><div class="list-actions"><button type="button" class="icon-btn use-contact" data-email="${escapeHtml(c.email)}">${t("write")}</button><button type="button" class="icon-btn edit-contact" data-id="${c.id}">${t("edit")}</button><button type="button" class="icon-btn danger delete-contact" data-id="${c.id}" aria-label="${t("cancel")}">×</button></div></div>`).join("")
    : empty(t("noneContacts"));
  $("#contact-chips").innerHTML = state.contacts.slice(0, 8)
    .map(c => `<button type="button" class="chip use-contact" data-email="${escapeHtml(c.email)}">${escapeHtml(c.name)}</button>`).join("");
}

function renderDrafts() {
  $("#drafts-list").innerHTML = state.drafts.length
    ? state.drafts.map(d => `<div class="list-item"><div><strong>${escapeHtml(d.name)}</strong><small>${escapeHtml(d.subject || t("noSubject"))}${d.to_email ? ` · ${escapeHtml(d.to_email)}` : ""}</small></div><div class="list-actions"><button type="button" class="icon-btn load-draft" data-id="${d.id}">${t("open")}</button><button type="button" class="icon-btn danger delete-draft" data-id="${d.id}">×</button></div></div>`).join("")
    : empty(t("noneDrafts"));
}

function renderHistory() {
  $("#history-list").innerHTML = state.history.length
    ? state.history.map(h => `<button type="button" class="list-item history-item" data-id="${h.id}"><div><strong>${escapeHtml(h.to_email)}</strong><small>${escapeHtml(h.subject || t("noSubject"))} · ${escapeHtml(localDate(h.sent_at))}</small></div><span class="status ${escapeHtml(h.status)}">${statusLabel(h.status)}</span></button>`).join("")
    : empty(t("noneHistory"));
}

function applyLanguage() {
  document.documentElement.lang = state.lang;
  [
    [".page-heading span", "composeEyebrow"], [".page-heading h1", "compose"],
    ["#contacts-view .section-title span", "contactsEyebrow"], ["#contacts-view h2", "contacts"],
    ["#drafts-view .section-title span", "draftsEyebrow"], ["#drafts-view h2", "drafts"],
    ["#history-view .section-title span", "activityEyebrow"], ["#history-view h2", "history"],
    ["#account-view .section-title span", "accountEyebrow"], ["#account-view h2", "account"],
    ["#language-title", "language"],
  ].forEach(([s, k]) => { const e = $(s); if (e) e.textContent = t(k); });
  $$("[data-i18n]").forEach(e => { e.textContent = t(e.dataset.i18n); });
  $$("[data-i18n-placeholder]").forEach(e => { e.placeholder = t(e.dataset.i18nPlaceholder); });
  $$("[data-i18n-aria]").forEach(e => { e.setAttribute("aria-label", t(e.dataset.i18nAria)); });
  $(".file-copy b").textContent = t("files");
  $(".file-copy small").textContent = t("fileLimits");
  $(".file-button").textContent = t("choose");
  $("#save-draft").textContent = t("save");
  $("#send-button span").textContent = t("send");
  $("#contact-search").placeholder = t("search");
  ["write", "contacts", "drafts", "activity", "account"].forEach((k, i) => { $$("nav button span")[i].textContent = t(k); });
  $("#language-select").value = state.lang;
  if (state.user) $("#welcome").textContent = state.user.first_name ? `${t("hello")} ${state.user.first_name}` : t("ready");
  if (state.accounts) {
    $("#accounts-list").textContent = state.accounts.length
      ? state.accounts.map(a => `${a.email_address} · ${a.label || "SMTP"}${a.is_primary ? " · ★" : ""}`).join("\n")
      : t("smtpDefault");
  }
  $("#limits-copy").textContent = state.is_vip ? t("vipLimitsText") : t("limitsText");
  renderContacts($("#contact-search").value);
  renderDrafts();
  renderHistory();
}

function openContact(c = null) {
  const f = $("#contact-form");
  f.reset();
  f.elements.id.value = c?.id || "";
  f.elements.name.value = c?.name || "";
  f.elements.email.value = c?.email || "";
  $("#contact-dialog-title").textContent = c ? t("editContact") : t("newContact");
  $("#contact-dialog").showModal();
  syncBackButton();
}

function openHistory(h) {
  $("#history-title").textContent = h.subject || t("noSubject");
  const badge = $("#history-status-badge");
  badge.className = `status ${h.status}`;
  badge.textContent = statusLabel(h.status);
  const detail = h.status === "failed" ? (h.error || t("failed")) : h.status === "uncertain" ? (h.error || t("uncertainHelp")) : t("acceptedHelp");
  $("#history-meta").textContent = `${h.to_email} · ${localDate(h.sent_at)}\n${detail}`;
  $("#history-body").textContent = h.body || t("historyUnavailable");
  let names = [];
  try { names = JSON.parse(h.attachments || "[]"); } catch {}
  $("#history-attachments").textContent = `${t("attachments")}: ${names.length ? names.join(", ") : t("noAttachments")}`;
  $("#history-dialog").showModal();
  syncBackButton();
}

function formatBytes(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function updateFileBar() {
  const files = [...$("#attachments").files];
  if (!files.length) {
    $("#file-bar").hidden = true;
    $("#file-list").textContent = "";
    return;
  }
  $("#file-bar").hidden = false;
  $("#file-list").textContent = files.map(f => `${f.name} (${formatBytes(f.size)})`).join(" · ");
}

async function load() {
  if (!initData) {
    $("main").innerHTML = `<div class="card"><h3>${escapeHtml(t("auth"))}</h3></div>`;
    return;
  }
  $("#contacts-list").innerHTML = empty(t("loading"));
  $("#drafts-list").innerHTML = empty(t("loading"));
  $("#history-list").innerHTML = empty(t("loading"));
  try {
    const d = await api("/api/miniapp/bootstrap");
    Object.assign(state, d);
    state.lang = messages[d.lang] ? d.lang : "en";
    $("#quota").textContent = `${d.quota.used} / ${d.quota.limit < 0 ? "∞" : d.quota.limit}`;
    $("#account-name").textContent = [d.user.first_name, d.user.last_name].filter(Boolean).join(" ") || d.user.username || "Telegram";
    $("#account-id").textContent = `ID ${d.user.id}`;
    $("#avatar").textContent = ($("#account-name").textContent[0] || "B").toUpperCase();
    $("#vip-star").hidden = !d.is_vip;
    $("#vip-account").hidden = !d.is_vip;
    $("#anonymous-option").hidden = !d.is_vip;
    applyLanguage();
  } catch (e) {
    $("#welcome").textContent = t("server");
    $("#compose-view").innerHTML = `<div class="card"><h3>${escapeHtml(t("server"))}</h3><p>${escapeHtml(e.message)}</p><button type="button" class="primary" id="retry-load">${escapeHtml(t("retry"))}</button></div>`;
    $("#retry-load")?.addEventListener("click", () => location.reload());
  }
}

// Hide bottom nav when virtual keyboard shrinks mobile viewport
if (window.visualViewport) {
  const baseHeight = window.innerHeight;
  window.visualViewport.addEventListener("resize", () => {
    const keyboardOpen = window.innerWidth < 700 && (baseHeight - window.visualViewport.height > 140);
    document.body.classList.toggle("keyboard-open", keyboardOpen);
  });
}

$$("nav button").forEach(b => b.addEventListener("click", () => switchView(b.dataset.view)));
$("#new-contact").addEventListener("click", () => openContact());
$$(".close-dialog").forEach(b => b.addEventListener("click", () => { b.closest("dialog").close(); syncBackButton(); }));
$$("dialog").forEach(d => d.addEventListener("close", syncBackButton));
$("#contact-search").addEventListener("input", e => renderContacts(e.target.value));
$("#attachments").addEventListener("change", updateFileBar);
$("#clear-files").addEventListener("click", () => { $("#attachments").value = ""; updateFileBar(); });

$("#language-select").addEventListener("change", async e => {
  const old = state.lang;
  state.lang = e.target.value;
  applyLanguage();
  try {
    await api("/api/miniapp/language", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ lang: state.lang }) });
    $("#welcome").textContent = state.user?.first_name ? `${t("hello")} ${state.user.first_name}` : t("ready");
  } catch (err) {
    state.lang = old;
    applyLanguage();
    toast(err.message);
  }
});

document.addEventListener("click", async e => {
  const use = e.target.closest(".use-contact");
  if (use) {
    addRecipientEmail(use.dataset.email);
    switchView("compose");
    return;
  }
  const edit = e.target.closest(".edit-contact");
  if (edit) {
    openContact(state.contacts.find(c => c.id === Number(edit.dataset.id)));
    return;
  }
  const hist = e.target.closest(".history-item");
  if (hist) {
    openHistory(state.history.find(h => h.id === Number(hist.dataset.id)));
    return;
  }
  const loadButton = e.target.closest(".load-draft");
  if (loadButton) {
    const d = state.drafts.find(x => x.id === Number(loadButton.dataset.id));
    if (d) {
      $("#recipients").value = d.to_email;
      $("#subject").value = d.subject;
      $("#body").value = d.body;
      pendingSendKey = null;
      switchView("compose");
    }
    return;
  }
  const cd = e.target.closest(".delete-contact");
  if (cd && await askConfirm(t("confirmDelete"))) {
    try {
      await api(`/api/miniapp/contacts/${cd.dataset.id}`, { method: "DELETE" });
      state.contacts = state.contacts.filter(c => c.id !== Number(cd.dataset.id));
      renderContacts($("#contact-search").value);
      toast(t("deleted"));
    } catch (err) { toast(err.message); }
    return;
  }
  const dd = e.target.closest(".delete-draft");
  if (dd && await askConfirm(t("confirmDelete"))) {
    try {
      await api(`/api/miniapp/drafts/${dd.dataset.id}`, { method: "DELETE" });
      state.drafts = state.drafts.filter(d => d.id !== Number(dd.dataset.id));
      renderDrafts();
      toast(t("deleted"));
    } catch (err) { toast(err.message); }
  }
});

$("#contact-form").addEventListener("submit", async e => {
  e.preventDefault();
  const v = Object.fromEntries(new FormData(e.target));
  const id = v.id;
  delete v.id;
  try {
    const d = await api(id ? `/api/miniapp/contacts/${id}` : "/api/miniapp/contacts", {
      method: id ? "PUT" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(v),
    });
    state.contacts = state.contacts.filter(c => c.id !== d.contact.id);
    state.contacts.push(d.contact);
    state.contacts.sort((a, b) => a.name.localeCompare(b.name));
    renderContacts($("#contact-search").value);
    e.target.reset();
    $("#contact-dialog").close();
    toast(t("saved"));
  } catch (err) { toast(err.message); }
});

$("#save-draft").addEventListener("click", () => { $("#draft-dialog").showModal(); syncBackButton(); });
$("#draft-form").addEventListener("submit", async e => {
  e.preventDefault();
  const name = new FormData(e.target).get("name");
  try {
    const d = await api("/api/miniapp/drafts", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ name, to_email: $("#recipients").value, subject: $("#subject").value, body: $("#body").value }),
    });
    state.drafts = state.drafts.filter(x => x.id !== d.draft.id);
    state.drafts.unshift(d.draft);
    renderDrafts();
    e.target.reset();
    $("#draft-dialog").close();
    toast(t("saved"));
  } catch (err) { toast(err.message); }
});

$("#compose-form").addEventListener("input", () => { pendingSendKey = null; });
$("#compose-form").addEventListener("submit", async e => {
  e.preventDefault();
  const b = $("#send-button");
  b.disabled = true;
  b.querySelector("span").textContent = t("sending");
  pendingSendKey = pendingSendKey || (crypto.randomUUID ? crypto.randomUUID() : `${Date.now()}-${Math.random().toString(16).slice(2)}`);
  try {
    const d = await api("/api/miniapp/send", {
      method: "POST",
      headers: { "Idempotency-Key": pendingSendKey },
      body: new FormData(e.target),
    });
    pendingSendKey = null;
    toast(t("sentCount")(d.results.length));
    e.target.reset();
    updateFileBar();
    await load();
    tg?.HapticFeedback?.notificationOccurred?.("success");
  } catch (err) {
    pendingSendKey = null;
    toast(err.message);
    tg?.HapticFeedback?.notificationOccurred?.("error");
  } finally {
    b.disabled = false;
    b.querySelector("span").textContent = t("send");
  }
});

load();
