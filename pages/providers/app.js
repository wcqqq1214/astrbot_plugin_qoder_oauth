import { strings } from "./strings.js";

const bridge = window.AstrBotPluginView ?? window.AstrBotPluginPage;
const context = await bridge.ready();
const byId = (id) => document.getElementById(id);
const startButton = byId("start");
const cancelButton = byId("cancel");
const usageButton = byId("usage");
const loginIntro = byId("login-intro");
const loginNameInput = byId("login-name");
const patInput = byId("pat-input");
const patPanel = byId("pat-panel");
const methodButtons = {
  pat: byId("method-pat"),
  device: byId("method-device"),
};
const devicePanel = byId("device-panel");
const loginState = byId("login-state");
const stateIcon = byId("state-icon");
const statusDetail = byId("status-detail");
const savedProvider = byId("saved-provider");
const doneButton = byId("done");
const verifyUrl = byId("verify-url");
const openVerify = byId("open-verify");
const copyUrlButton = byId("copy-url");
const copyStatus = byId("copy-status");
const status = byId("status");
const statusDots = byId("status-dots");
const error = byId("error");
const loginDialog = byId("login-dialog");
const closeButton = byId("close-login");
const providerList = byId("providers");
const saveError = byId("save-error");
const settingsDialog = byId("settings-dialog");
const settingsNameInput = byId("settings-name");
const settingsSave = byId("settings-save");
const settingsCancel = byId("settings-cancel");
const closeSettingsButton = byId("close-settings");
const settingsRouting = {
  fixed: byId("settings-routing-fixed"),
  auto: byId("settings-routing-auto"),
};
const modelsAccountSelect = byId("models-account");
const modelsLoadButton = byId("models-load");
// Every Qoder Personal Access Token starts with this prefix; see
// src/qoder/auth.py::pat_is_valid.
const PAT_PREFIX = "pt-";
const AUTHORIZE_HOST = "qoder.com";
const chevronIcon = '<svg viewBox="0 0 24 24"><path d="M9 6l6 6-6 6"/></svg>';
const copyIcon =
  '<svg class="icon-copy" viewBox="0 0 24 24" aria-hidden="true"><rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15V6a2 2 0 0 1 2-2h9"/></svg>';
const copiedIcon = '<svg class="icon-copied" viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12 4 4 10-10"/></svg>';
const stateIcons = {
  ok: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M8.2 12.4l2.6 2.6 5-5.2"/></svg>',
  warn: '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><path d="M12 7.6v5.2M12 16.4h.01"/></svg>',
};
const gearIcon =
  '<svg viewBox="0 0 24 24"><path d="M12.22 2h-.44a2 2 0 0 0-2 2v.18a2 2 0 0 1-1 1.73l-.43.25a2 2 0 0 1-2 0l-.15-.08a2 2 0 0 0-2.73.73l-.22.38a2 2 0 0 0 .73 2.73l.15.1a2 2 0 0 1 1 1.72v.51a2 2 0 0 1-1 1.74l-.15.09a2 2 0 0 0-.73 2.73l.22.38a2 2 0 0 0 2.73.73l.15-.08a2 2 0 0 1 2 0l.43.25a2 2 0 0 1 1 1.73V20a2 2 0 0 0 2 2h.44a2 2 0 0 0 2-2v-.18a2 2 0 0 1 1-1.73l.43-.25a2 2 0 0 1 2 0l.15.08a2 2 0 0 0 2.73-.73l.22-.39a2 2 0 0 0-.73-2.73l-.15-.08a2 2 0 0 1-1-1.74v-.5a2 2 0 0 1 1-1.74l.15-.09a2 2 0 0 0 .73-2.73l-.22-.38a2 2 0 0 0-2.73-.73l-.15.08a2 2 0 0 1-2 0l-.43-.25a2 2 0 0 1-1-1.73V4a2 2 0 0 0-2-2z"/><circle cx="12" cy="12" r="3"/></svg>';
// Rows persist across refreshes and are updated in place, so focus inside a
// row and the expanded quota panel survive the 30-second refresh.
const rowNodes = new Map();
const bindingNodes = new Map();
const optionSignatures = new WeakMap();
const maxConsecutivePollFailures = 5;
// The backend polls Qoder's device endpoint every two seconds; see
// src/qoder/constants.py::DEVICE_POLL_INTERVAL_SECONDS.
const devicePollSeconds = 2;
const warningStates = ["cooling", "degraded"];
const dangerStates = ["reauth_required", "invalid"];
const signedOutStates = ["not_logged_in", "invalid"];

const locales = { zh: "zh-CN", en: "en-US", ru: "ru-RU", ja: "ja-JP" };
let language = "zh";
let dateLocale = locales.zh;

function resolveLanguage(locale) {
  const key = String(locale || "zh-CN").toLowerCase().split(/[-_]/)[0];
  return Object.hasOwn(locales, key) ? key : "en";
}
let t = strings.zh;
let pollTimer = null;
let activeSessionId = null;
let consecutivePollFailures = 0;
let providers = [];
let loginSourceId = null;
let refreshPromise = null;
let panelSequence = 0;
let activeUsageRequests = 0;
const usageQueue = [];
let cancelling = false;
let lastUpdated = null;
let pageErrorMessage = "";
let saveErrorMessage = "";

// Keep UI-generated messages translatable while preserving server details.
// The server reports its own errors as stable codes, translated here.
function messageText(message) {
  if (typeof message === "function") return message();
  return (typeof message === "string" && Object.hasOwn(t.errors, message) && t.errors[message]) || message;
}

function showPageError(message) {
  pageErrorMessage = message;
  byId("page-error").textContent = messageText(message);
  byId("page-error").hidden = !message;
}
// Login dialog view. `activeSessionId` stays the only signal that a server
// device session may still finish; `phase` decides what the dialog shows.
const login = {
  // idle | requesting | waiting | saving | success | timeout | expired | cancelled | failed
  phase: "idle",
  // "pat" | "device"
  method: "pat",
  url: "",
  error: "",
  note: "",
  retrying: false,
  // The server reported that authorization finished and is being saved.
  saving: false,
  savedId: null,
  // Provider-list request sequence when the login succeeded. The saved
  // provider is shown only from a list requested after that point.
  listAfter: 0,
};
const formPhases = ["idle", "requesting", "timeout", "expired", "cancelled", "failed"];
const copyTimers = new Map();
let listRequestSeq = 0;
let listedSeq = 0;
// Provider writes. Each source has one promise chain so its updates reach the
// server in order. `pendingChanges` holds the values the user asked for while
// they are queued or in flight; `providers` only holds server-confirmed state.
const saveChains = new Map();
const pendingChanges = new Map();
// A list or usage response issued before a write settled may describe the
// previous state. Every write start and finish bumps the sequence so such a
// response keeps the locally confirmed editable fields instead.
const lastMutation = new Map();
let mutationSeq = 0;
const editableFields = ["name", "enabled", "routing_mode"];
// The open settings dialog. A session is bound to one source ID for its whole
// lifetime and is replaced, never mutated, when the dialog opens again, so a
// late reply can compare identity before touching the dialog. `base` holds
// the values the draft started from: only fields the user changed are sent,
// and refreshes never rewrite what they typed.
let settings = null;
let accountRouting = null;
let defaultAccountBusy = false;
// Model catalogue and per-model bindings.
let modelsSequence = 0;
let modelsState = { loading: false, error: "", models: null, accountId: null };
let modelsRenderKey = null;
let bindingsBusy = null;
const methodSegments = segmentedControl("login-methods", () => login.method, setLoginMethod);
const routingSegments = segmentedControl(
  "settings-routing",
  () => settings?.draft.routing_mode,
  setSettingsRouting,
);

function applyLocale(locale) {
  language = resolveLanguage(locale);
  dateLocale = locales[language];
  t = strings[language];
  document.documentElement.lang = dateLocale;
  document.title = t.title;
  for (const [id, value] of Object.entries({
    title: t.title,
    "add-provider-label": t.add,
    "empty-title": t.emptyTitle,
    "empty-pat": t.methodPat,
    "empty-device": t.methodDevice,
    "settings-kicker": t.settingsTitle,
    "settings-name-label": t.nameShort,
    "settings-routing-label": t.routingLabel,
    "settings-routing-fixed": t.routingFixed,
    "settings-routing-auto": t.routingAuto,
    "settings-cancel": t.cancelEdit,
    "settings-save": t.saveName,
    "settings-account-label": t.accountLabel,
    "settings-reauth": t.renew,
    "settings-remove-title": t.removeTitle,
    "settings-remove-keep": t.keep,
    "login-name-label": t.name,
    "login-name-optional": t.optional,
    "login-method-label": t.methodLabel,
    "method-pat": t.methodPat,
    "method-device": t.methodDevice,
    "pat-label": t.patLabel,
    "pat-hint": t.patHint,
    "pat-manage": t.patManageLink,
    "pat-notice": t.patNotice,
    "device-hint": t.deviceHint,
    "open-verify": t.openAuthorize,
    "copy-url": t.copyUrl,
    "bindings-title": t.bindingsTitle,
    "models-title": t.modelsTitle,
    "models-account-label": t.modelsAccountLabel,
  }))
    byId(id).textContent = value;
  closeButton.setAttribute("aria-label", t.close);
  closeButton.setAttribute("title", t.close);
  closeSettingsButton.setAttribute("aria-label", t.close);
  closeSettingsButton.setAttribute("title", t.close);
  verifyUrl.setAttribute("aria-label", t.authorizeLink);
  setRefreshing(usageButton.disabled);
  providerList.setAttribute("aria-label", t.title);
  usageButton.setAttribute("title", t.refresh);
  byId("updated").setAttribute("title", t.automatic);
}

applyLocale(context?.locale || bridge.getLocale());

function clearPollTimer() {
  if (pollTimer !== null) {
    window.clearTimeout(pollTimer);
    pollTimer = null;
  }
}

function schedulePoll(sessionId, intervalSeconds) {
  clearPollTimer();
  pollTimer = window.setTimeout(
    () => void poll(sessionId, intervalSeconds),
    intervalSeconds * 1000,
  );
}

// `cooldown_until` is an epoch in seconds; quota timestamps are milliseconds.
function resetSeconds(timestamp) {
  return typeof timestamp === "number" && Number.isFinite(timestamp) && timestamp > 0
    ? timestamp
    : null;
}

function msToSeconds(timestamp) {
  const seconds = resetSeconds(timestamp);
  return seconds === null ? null : seconds / 1000;
}

function formatAbsolute(seconds) {
  if (seconds === null) return "";
  const date = new Date(seconds * 1000);
  if (!Number.isFinite(date.getTime())) return "";
  const locale = dateLocale;
  const time = date.toLocaleTimeString(locale, {
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
  if (date.toDateString() === new Date().toDateString())
    return `${t.today} ${time}`;
  const day = date.toLocaleDateString(locale, { month: "short", day: "numeric" });
  return `${day} ${time}`;
}

function formatRelative(seconds) {
  if (seconds === null) return "";
  const diff = seconds - Date.now() / 1000;
  if (!Number.isFinite(diff)) return "";
  if (diff <= 60) return t.soon;
  if (diff < 3600) return t.resetIn(Math.ceil(diff / 60), "m");
  if (diff < 36 * 3600) return t.resetIn(Math.round(diff / 3600), "h");
  return t.resetIn(Math.round(diff / 86400), "d");
}

function formatAmount(value) {
  if (typeof value !== "number" || !Number.isFinite(value)) return "—";
  return new Intl.NumberFormat(dateLocale, { maximumFractionDigits: 2 }).format(value);
}

function formatTokens(value) {
  return typeof value === "number" && Number.isFinite(value) && value > 0
    ? new Intl.NumberFormat(dateLocale).format(value)
    : "—";
}

function element(tag, className, value) {
  const node = document.createElement(tag);
  node.className = className || "";
  if (value !== undefined) node.textContent = value;
  return node;
}

// A radio group whose thumb follows the checked option's measured box:
// 200ms from wherever the thumb is now, direct alignment on resize. Only the
// checked option is in the Tab order; the arrow keys select and wrap.
function segmentedControl(groupId, value, onSelect) {
  const group = byId(groupId);
  const children = [...group.children];
  const thumb = children.find((child) => child.className === "segment-thumb");
  const buttons = children.filter((child) => child.getAttribute("role") === "radio");
  let geometry = null;
  let animation = null;

  function place(animate) {
    const checked = buttons.find((button) => button.getAttribute("aria-checked") === "true");
    const track = group.getBoundingClientRect();
    const target = checked?.getBoundingClientRect();
    // Hidden, or nothing selected: there is no box to follow.
    if (!target?.width) {
      animation?.cancel();
      geometry = null;
      thumb.style.visibility = "hidden";
      return;
    }
    // Snap to device pixels so the thumb's edges stay crisp.
    const dpr = window.devicePixelRatio || 1;
    const snap = (n) => Math.round(n * dpr) / dpr;
    const next = {
      left: snap(target.left) - snap(track.left),
      top: snap(target.top) - snap(track.top),
      width: snap(target.right) - snap(target.left),
      height: snap(target.bottom) - snap(target.top),
    };
    const previous = geometry;
    // An unchanged target leaves a running animation alone.
    if (previous && Object.keys(next).every((key) => previous[key] === next[key])) return;
    // Read the visible box first: the style and the running animation are
    // about to change it, and the new animation starts from where it is now.
    const current = animate && previous ? thumb.getBoundingClientRect() : null;
    thumb.style.visibility = "visible";
    thumb.style.width = `${next.width}px`;
    thumb.style.height = `${next.height}px`;
    thumb.style.transform = `translate(${next.left}px, ${next.top}px)`;
    animation?.cancel();
    if (current && !window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      animation = thumb.animate(
        [
          {
            transform: `translate(${current.left - track.left}px, ${current.top - track.top}px) scaleX(${current.width / next.width})`,
          },
          { transform: `translate(${next.left}px, ${next.top}px) scaleX(1)` },
        ],
        { duration: 200, easing: "cubic-bezier(.32,.72,0,1)" },
      );
    }
    geometry = next;
  }

  function sync() {
    const selected = value();
    for (const button of buttons) {
      const on = button.getAttribute("data-value") === selected;
      button.setAttribute("aria-checked", String(on));
      button.tabIndex = on ? 0 : -1;
    }
    place(true);
  }

  group.addEventListener("keydown", (event) => {
    if (event.altKey || event.ctrlKey || event.metaKey) return;
    const enabled = buttons.filter((button) => !button.disabled);
    const current = enabled.indexOf(event.target);
    if (current < 0) return;
    const moves = {
      Home: 0,
      End: enabled.length - 1,
      ArrowRight: (current + 1) % enabled.length,
      ArrowDown: (current + 1) % enabled.length,
      ArrowLeft: (current - 1 + enabled.length) % enabled.length,
      ArrowUp: (current - 1 + enabled.length) % enabled.length,
    };
    const next = moves[event.key];
    if (next === undefined) return;
    event.preventDefault();
    enabled[next].focus();
    onSelect(enabled[next].getAttribute("data-value"));
    sync();
  });

  const observer = new ResizeObserver(() => place(false));
  observer.observe(group);
  for (const button of buttons) observer.observe(button);
  return { sync };
}

function statusClass(state) {
  return warningStates.includes(state)
    ? " warning"
    : dangerStates.includes(state)
      ? " danger"
      : state === "ready"
        ? ""
        : " neutral";
}

function renderAccountStatus(panel, result) {
  const previous = panel.account;
  panel.account = result || {};
  const identityChanged =
    (previous.id === panel.account.id &&
      (previous.account_revision ?? null) !== (panel.account.account_revision ?? null)) ||
    (panel.lastUsage && panel.shownRevision !== (panel.account.account_revision ?? null));
  if (identityChanged) {
    clearUsage(panel, "changed");
    invalidatePanel(panel);
  }
  const state = String(panel.account.status || "unknown");
  panel.accountStatus.textContent = t.states[state] || t.states.unknown;
  panel.accountStatus.setAttribute("title", t.details[state] || t.details.unknown);

  panel.elements["source-name"].textContent = providerName(panel.account);
  updateNotice(panel);
  return Boolean(identityChanged);
}

function isSaving(id) {
  return Boolean(pendingChanges.get(id)?.length);
}

function effective(provider) {
  const changes = pendingChanges.get(provider?.id);
  return changes?.length ? Object.assign({}, provider, ...changes) : provider;
}

// Sources saved before the switch existed migrate to enabled on the server.
function isEnabled(provider) {
  return provider?.enabled !== false;
}

function routingMode(provider) {
  return provider?.routing_mode === "auto" ? "auto" : "fixed";
}

function credentialMode(provider) {
  return provider?.credential_mode === "pat" ? "pat" : "device";
}

function showUsageMessage(panel, key) {
  panel.usageMessage = key;
  const busy = key === "loading" || key === "changed";
  const message = element("p", "muted");
  if (busy) {
    const dots = element("span", "quiet-dots");
    dots.setAttribute("aria-hidden", "true");
    dots.append(element("i", ""), element("i", ""), element("i", ""));
    message.append(element("span", "", t[key]), dots);
  } else {
    message.textContent = t[key];
  }
  panel.usageResult.replaceChildren(message);
  panel.elements["plan"].hidden = true;
  panel.quotaPolicy.hidden = true;
}

function clearUsage(panel, key) {
  panel.lastUsage = null;
  panel.shownRevision = null;
  showUsageMessage(panel, key);
  updateNotice(panel);
}

function usagePools(usage) {
  return Array.isArray(usage?.pools)
    ? usage.pools.filter((item) => item && typeof item === "object")
    : [];
}

function poolNumbers(pool) {
  const total = typeof pool.total === "number" && Number.isFinite(pool.total) ? pool.total : null;
  const used = typeof pool.used === "number" && Number.isFinite(pool.used) ? pool.used : null;
  const remaining =
    typeof pool.remaining === "number" && Number.isFinite(pool.remaining)
      ? pool.remaining
      : total !== null && used !== null
        ? Math.max(0, total - used)
        : null;
  const share =
    total !== null && total > 0 && remaining !== null
      ? Math.max(0, Math.min(100, (remaining / total) * 100))
      : null;
  const exhausted = share !== null && remaining !== null && remaining <= 0;
  return { total, used, remaining, share, exhausted };
}

// One cell per credit pool: the pool name and what is left of it on one line,
// the bar at the true ratio, then what was used and when the pool resets.
function poolRow(pool) {
  const { total, used, remaining, share, exhausted } = poolNumbers(pool);
  const label = String(pool.name || t.quotaLabel);
  const row = element(
    "div",
    "quota-row" +
      (share === null
        ? " unknown"
        : exhausted
          ? " exhausted"
          : share <= 15
            ? " low"
            : ""),
  );
  row.setAttribute("title", label);
  const track = element("span", "quota-bar");
  if (share !== null) {
    track.setAttribute("role", "progressbar");
    track.setAttribute("aria-label", `${label} ${t.remaining}`);
    track.setAttribute("aria-valuemin", "0");
    track.setAttribute("aria-valuemax", "100");
    track.setAttribute("aria-valuenow", String(Math.round(share)));
    const fill = element("span", "quota-fill");
    fill.style.width = `${share}%`;
    track.append(fill);
  }
  // A pool with no reported total has no ratio to state: a dash, no bar.
  const value = element(
    "strong",
    "quota-value",
    share === null ? "—" : `${formatAmount(remaining)} / ${formatAmount(total)}`,
  );
  value.append(element("small", "", String(pool.unit || "")));
  const reset = msToSeconds(pool.resets_at_ms);
  const when = [formatRelative(reset), formatAbsolute(reset)].filter(Boolean);
  const detail = [
    exhausted ? t.usedUp : share === null ? "" : `${t.used} ${formatAmount(used)}`,
    ...when,
  ].filter(Boolean);
  row.append(
    element("span", "quota-name", label),
    value,
    track,
    element("span", "quota-reset", detail.join(" · ")),
  );
  return row;
}

function renderUsage(panel, result) {
  if (result?.account?.id) renderAccountStatus(panel, result.account);
  if (result?.status !== "success" || !result.usage) {
    clearUsage(panel, result?.status === "account_changed" ? "changed" : "failed");
    if (["cooling", "reauth_required", "invalid"].includes(result?.status)) {
      const next = { ...panel.account, status: result.status };
      if (result.status === "cooling") {
        if (result.cooldown_until !== undefined) next.cooldown_until = result.cooldown_until;
        if (result.cooldown_reason !== undefined) next.cooldown_reason = result.cooldown_reason;
      }
      renderAccountStatus(panel, next);
    }
    return;
  }
  panel.lastUsage = result.usage;
  panel.shownRevision = panel.account.account_revision ?? null;
  const usage = result.usage;
  const pools = usagePools(usage);
  if (!pools.length) {
    showUsageMessage(panel, usage.enterprise ? "enterprise" : "noPools");
  } else {
    panel.usageResult.replaceChildren(...pools.map(poolRow));
  }
  const plan = String(usage.plan || "");
  panel.elements["plan"].textContent = plan;
  panel.elements["plan"].hidden = !plan;
  const envelope = msToSeconds(usage.until_ms);
  panel.quotaPolicy.hidden = envelope === null;
  panel.quotaPolicy.textContent = panel.quotaPolicy.hidden
    ? ""
    : t.envelopeResets(formatAbsolute(envelope));
  updateNotice(panel);
}

function updateNotice(panel) {
  const usage = panel.lastUsage;
  let message = "";
  if (usage?.exhausted) {
    const resets = usagePools(usage)
      .map((pool) => msToSeconds(pool.resets_at_ms))
      .filter((value) => value !== null);
    const envelope = msToSeconds(usage.until_ms);
    if (envelope !== null) resets.push(envelope);
    // The server may enforce a later cooldown than the reported pools.
    const cooldown = resetSeconds(panel.account.cooldown_until);
    if (cooldown !== null) resets.push(cooldown);
    message = resets.length
      ? t.exhaustedUntil(formatAbsolute(Math.max(...resets)))
      : t.exhausted;
    message += (["en", "ru"].includes(language) ? " " : "") + (routingMode(effective(panel.account)) === "auto" ? t.willFallback : t.noSwitch);
  } else if (panel.account.status === "cooling") {
    const until = formatAbsolute(resetSeconds(panel.account.cooldown_until));
    message = until ? t.coolingUntil(until) : t.details.cooling;
  } else if (["degraded", "reauth_required"].includes(panel.account.status)) {
    message = t.details[panel.account.status];
  }
  panel.notice.hidden = !message;
  panel.elements["notice-text"].textContent = message;
}

function renderUpdated() {
  if (!lastUpdated) return;
  byId("updated").textContent = `${t.updated} ${lastUpdated.toLocaleTimeString(
    dateLocale,
    { hour12: false },
  )}`;
}

function setRefreshing(busy) {
  usageButton.disabled = busy;
  usageButton.setAttribute("aria-busy", busy ? "true" : "false");
  usageButton.setAttribute("aria-label", busy ? t.refreshing : t.refresh);
}

function providerName(provider) {
  return provider?.name || provider?.id || "—";
}

// Each row owns its quota DOM, cached result and request generation.
function createPanel() {
  const key = `provider-panel-${++panelSequence}`;
  const elements = {};
  const make = (tag, name, className = "") => {
    const node = element(tag, className);
    node.id = `${key}-${name}`;
    elements[name] = node;
    return node;
  };
  const detail = make("section", "detail", "editor");
  detail.inert = true;
  detail.setAttribute("aria-labelledby", `${key}-source-name`);
  const heading = element("div", "sr-only");
  heading.append(make("h2", "source-name"), make("span", "account-status"));
  const head = element("div", "panel-head");
  head.append(make("span", "quota-label", "panel-label"), make("span", "plan", "row-tag"));
  const body = element("div", "editor-body");
  const list = element("div", "quota-list");
  list.setAttribute("aria-live", "polite");
  list.append(make("div", "usage-result", "quota-rows"), make("p", "quota-policy", "quota-note"));
  const notice = make("p", "notice", "notice");
  notice.setAttribute("role", "status");
  notice.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 9v4M12 17h.01"/><path d="M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z"/></svg>';
  notice.append(make("span", "notice-text"));
  body.append(head, list, notice);
  detail.append(heading, body);
  return {
    elements, detail, accountStatus: elements["account-status"],
    usageResult: elements["usage-result"], quotaPolicy: elements["quota-policy"], notice,
    account: {}, expanded: false, lastUsage: null, shownRevision: null,
    usageMessage: "loading", generation: 0, promise: null,
  };
}

function invalidatePanel(panel) {
  ++panel.generation;
  panel.promise = null;
  panel.detail.setAttribute("aria-busy", "false");
}

function providerRow(id) {
  let node = rowNodes.get(id);
  if (node) return node;
  // The row is a container of sibling buttons, never nested: the main button
  // expands the quota panel, the gear only opens the settings dialog and the
  // switch only sets `enabled`.
  const row = element("div", "provider-row");
  const main = element("button", "provider-main");
  main.type = "button";
  const panel = createPanel();
  main.setAttribute("aria-controls", panel.detail.id);
  const copy = element("span", "provider-copy");
  const title = element("span", "provider-title");
  const name = element("strong", "provider-name");
  const defaultTag = element("span", "row-tag default");
  const disabledTag = element("span", "row-tag");
  const autoTag = element("span", "row-tag auto");
  title.append(name, defaultTag, disabledTag, autoTag);
  const sub = element("span", "provider-sub");
  copy.append(title, sub);
  // Row summary: a status dot and the state; the state itself is the label.
  const meta = element("span", "provider-meta");
  const metaText = element("span", "provider-meta-text");
  meta.append(element("i", "status-dot"), metaText);
  const chevron = element("span", "chevron");
  chevron.setAttribute("aria-hidden", "true");
  chevron.innerHTML = chevronIcon;
  main.append(copy, meta, chevron);
  main.addEventListener("click", () => void selectProvider(id));
  const gear = element("button", "icon-button row-settings");
  gear.type = "button";
  gear.setAttribute("aria-haspopup", "dialog");
  gear.innerHTML = gearIcon;
  gear.addEventListener("click", () => openSettings(id));
  const toggle = element("button", "switch");
  toggle.type = "button";
  toggle.setAttribute("role", "switch");
  toggle.append(element("span", "switch-track"));
  toggle.addEventListener("click", () => void toggleEnabled(id));
  row.append(main, gear, toggle);
  node = { panel, row, main, name, defaultTag, disabledTag, autoTag, sub, meta, metaText, gear, toggle };
  rowNodes.set(id, node);
  return node;
}

function renderProviders() {
  const order = [];
  for (const confirmed of providers) {
    const provider = effective(confirmed);
    const node = providerRow(provider.id);
    const panel = node.panel;
    renderAccountStatus(panel, confirmed);
    panel.detail.className = panel.expanded ? "editor open" : "editor";
    panel.detail.inert = !panel.expanded;
    panel.elements["quota-label"].textContent = t.quotaLabel;
    const state = String(provider.status || "unknown");
    const enabled = isEnabled(provider);
    const busy = isSaving(provider.id);
    node.row.className =
      "provider-row" +
      (panel.expanded ? " open" : "") +
      (enabled ? "" : " disabled");
    node.main.setAttribute("aria-expanded", String(panel.expanded));
    node.name.textContent = providerName(provider);
    node.defaultTag.textContent = t.defaultAccountTitle;
    node.defaultTag.hidden = accountRouting?.default_account_id !== provider.id;
    node.defaultTag.setAttribute("title", t.defaultAccountActiveHelp);
    node.disabledTag.textContent = t.disabledTag;
    node.disabledTag.hidden = enabled;
    node.autoTag.textContent = t.autoTag;
    node.autoTag.hidden = routingMode(provider) !== "auto";
    node.gear.setAttribute("aria-label", t.settingsFor(providerName(provider)));
    node.gear.setAttribute("title", t.settingsFor(providerName(provider)));
    node.toggle.setAttribute("aria-checked", String(enabled));
    node.toggle.setAttribute("aria-label", t.enable(providerName(provider)));
    node.toggle.setAttribute("title", busy ? t.saving : t.enable(providerName(provider)));
    node.toggle.setAttribute("aria-busy", String(busy));
    node.toggle.disabled = busy;
    node.sub.textContent =
      provider.email || (credentialMode(provider) === "pat" ? t.patShort : t.deviceShort);
    node.metaText.textContent = t.states[state] || t.states.unknown;
    node.meta.className = "provider-meta" + statusClass(state);
    node.meta.setAttribute("title", t.details[state] || t.details.unknown);
    order.push(node.row);
    order.push(panel.detail);
  }
  for (const id of [...rowNodes.keys()])
    if (!providers.some((provider) => provider.id === id)) {
      invalidatePanel(rowNodes.get(id).panel);
      rowNodes.delete(id);
    }
  // Preserve row DOM and focus across background refreshes.
  const current = [...providerList.children];
  if (
    current.length !== order.length ||
    current.some((child, index) => child !== order[index])
  )
    providerList.replaceChildren(...order);
  // With no account the empty state carries the actions, so the heading's
  // own add button and the catalogue step aside, and the empty list frame
  // leaves no stray border above the empty state.
  const empty = !providers.length;
  providerList.hidden = empty;
  byId("empty-state").hidden = !empty;
  byId("add-provider").hidden = empty;
  byId("models-section").hidden = empty;
  renderBindings();
  renderModelsSection();
  // The login result card reads the saved provider from this list.
  if (login.phase === "success") renderLogin();
  syncSettings();
}

async function selectProvider(id) {
  const panel = rowNodes.get(id)?.panel;
  if (!panel) return;
  if (panel.expanded) {
    panel.expanded = false;
    invalidatePanel(panel);
    renderProviders();
  } else {
    await openProvider(id);
  }
}

async function openProvider(id) {
  const panel = rowNodes.get(id)?.panel;
  if (!panel) return;
  panel.expanded = true;
  renderProviders();
  await queryProvider(id);
}

// Bound concurrency across refreshes, expanding rows and identity changes.
async function usageSlot(task) {
  if (activeUsageRequests >= 3) await new Promise((resolve) => usageQueue.push(resolve));
  else ++activeUsageRequests;
  try { return await task(); }
  finally {
    const next = usageQueue.shift();
    if (next) next();
    else --activeUsageRequests;
  }
}

async function queryProvider(id) {
  const panel = rowNodes.get(id)?.panel;
  if (!panel?.expanded) return;
  if (panel.promise) return panel.promise;
  const latest = providers.find((p) => p.id === id);
  if (!latest) return;
  renderAccountStatus(panel, latest);
  if (signedOutStates.includes(latest.status)) {
    clearUsage(panel, "noHelp");
    return;
  }
  const generation = ++panel.generation;
  const current = () => rowNodes.get(id)?.panel === panel && panel.expanded && panel.generation === generation;
  panel.detail.setAttribute("aria-busy", "true");
  if (!panel.lastUsage) showUsageMessage(panel, "loading");
  const pending = usageSlot(async () => {
    if (!current()) return;
    const since = mutationSeq;
    try {
      const body = { source_id: id };
      let result = await bridge.apiPost("account/usage", body);
      if (!current()) return;
      if (result?.status === "account_changed") result = await bridge.apiPost("account/usage", body);
      if (!current()) return;
      // An empty account object means the lookup could not read the account;
      // keep the row's own identity and only adopt the reported status.
      if (result?.account?.id) {
        if (result.account.id !== id) throw new Error(t.failed);
        const kept = keepNewerEdits(result.account, since);
        if (kept.account_revision !== result.account.account_revision) return;
        result = { ...result, account: kept };
      }
      renderUsage(panel, result);
      providers = providers.map((p) => p.id === id ? panel.account : p);
      renderProviders();
      lastUpdated = new Date();
      renderUpdated();
    } catch {
      if (current()) clearUsage(panel, "failed");
    }
  });
  panel.promise = pending;
  try { await pending; }
  finally {
    if (panel.promise === pending) {
      panel.promise = null;
      panel.detail.setAttribute("aria-busy", "false");
    }
  }
}

async function loadProviders() {
  const since = mutationSeq;
  const listed = ++listRequestSeq;
  const list = await bridge.apiPost("providers/list", {});
  if (listed < listedSeq) return;
  if (!Array.isArray(list?.providers)) throw new Error();
  providers = list.providers.map((p) => keepNewerEdits(p, since));
  if (!defaultAccountBusy) accountRouting = list.routing || null;
  listedSeq = listed;
  showPageError("");
  renderProviders();
}

async function queryUsage(revealId = null) {
  if (refreshPromise) return refreshPromise;
  const pending = (async () => {
    setRefreshing(true);
    try {
      await loadProviders();
      const reveal = rowNodes.get(revealId)?.panel;
      if (reveal) {
        reveal.expanded = true;
        renderProviders();
      }
    } catch (reason) {
      showPageError(reason?.message || (() => t.listFailed));
    }
    await Promise.all(providers.map((p) => queryProvider(p.id)));
  })();
  refreshPromise = pending;
  try { await pending; }
  finally {
    if (refreshPromise === pending) {
      refreshPromise = null;
      setRefreshing(false);
    }
  }
}

function markMutation(id) {
  lastMutation.set(id, ++mutationSeq);
}

// Keep the confirmed editable fields when this response may predate a write.
function keepNewerEdits(next, since) {
  const id = next?.id;
  if (!isSaving(id) && (lastMutation.get(id) ?? 0) <= since) return next;
  const local = providers.find((p) => p.id === id);
  if (!local) return next;
  if (local.account_revision !== next.account_revision) return local;
  const kept = { ...next };
  for (const key of editableFields) if (key in local) kept[key] = local[key];
  return kept;
}

function runInChain(sourceId, task) {
  const previous = saveChains.get(sourceId) || Promise.resolve();
  const next = previous.then(task, task);
  const tail = next.catch(() => {});
  saveChains.set(sourceId, tail);
  void tail.then(() => {
    if (saveChains.get(sourceId) === tail) saveChains.delete(sourceId);
  });
  return next;
}

function renderSourceState(sourceId) {
  renderProviders();
  const panel = rowNodes.get(sourceId)?.panel;
  if (panel) updateNotice(panel);
}

function applyProvider(provider) {
  const index = providers.findIndex((p) => p.id === provider.id);
  if (index < 0) return;
  providers[index] = provider;
  const panel = rowNodes.get(provider.id)?.panel;
  if (panel) return renderAccountStatus(panel, provider);
  return false;
}

function showSaveError(message) {
  saveErrorMessage = message;
  saveError.textContent = messageText(message);
  saveError.hidden = !message;
}

// Send only the fields the user changed. The server's provider object is
// authoritative; a rejected or unclear outcome reloads the list. Resolves
// once the write settles with {status, message, followUp}, where `followUp`
// is the reload or quota refresh that the outcome started.
async function writeProvider(sourceId, changes, { report = true } = {}) {
  const queued = pendingChanges.get(sourceId) || [];
  queued.push(changes);
  pendingChanges.set(sourceId, queued);
  markMutation(sourceId);
  if (report) showSaveError("");
  renderSourceState(sourceId);
  let reconcile = false;
  let refreshIdentity = false;
  let outcome = { status: "success", message: "" };
  try {
    const result = await runInChain(sourceId, () =>
      bridge.apiPost("providers/update", { source_id: sourceId, ...changes }),
    );
    const provider = result?.provider;
    if (result?.status === "success" && provider?.id === sourceId) {
      refreshIdentity = applyProvider(provider);
    } else {
      reconcile = true;
      outcome = { status: "unknown", message: () => t.saveUnknown };
    }
  } catch (reason) {
    // The bridge reports HTTP rejections and transport failures alike, so
    // the write may or may not have landed. Keep the previous state and
    // reload it from the server.
    reconcile = true;
    const local = providers.find((p) => p.id === sourceId);
    outcome = {
      status: "failed",
      message: () => t.saveFailed(
        local ? providerName(local) : sourceId,
        messageText(reason?.message) || t.saveUnknown,
      ),
    };
  } finally {
    const left = (pendingChanges.get(sourceId) || []).filter((c) => c !== changes);
    if (left.length) pendingChanges.set(sourceId, left);
    else pendingChanges.delete(sourceId);
    markMutation(sourceId);
    if (report && outcome.status !== "success") showSaveError(outcome.message);
    renderSourceState(sourceId);
  }
  outcome.followUp = reconcile
    ? reloadProviders()
    : refreshIdentity
      ? queryProvider(sourceId)
      : Promise.resolve();
  return outcome;
}

async function saveProvider(sourceId, changes) {
  const outcome = await writeProvider(sourceId, changes);
  await outcome.followUp;
  return outcome;
}

async function refreshAccountUsage(revealId = null) {
  // A completed login may replace an identity while its lookup is pending.
  for (const { panel } of rowNodes.values()) invalidatePanel(panel);
  refreshPromise = null;
  await queryUsage(revealId);
}

async function reloadProviders() {
  try {
    await loadProviders();
    await Promise.all(providers.filter((p) => {
      const panel = rowNodes.get(p.id)?.panel;
      return panel?.expanded && !panel.lastUsage;
    }).map((p) => queryProvider(p.id)));
  } catch {
    // The save error stays visible; the next refresh retries the list.
  }
}

async function toggleEnabled(sourceId) {
  const provider = providers.find((p) => p.id === sourceId);
  if (!provider || isSaving(sourceId)) return;
  await saveProvider(sourceId, { enabled: !isEnabled(effective(provider)) });
}

// ---------- Model bindings and catalogue ----------

// Rebuild a select's options only when they change, so an open dropdown and
// the focus inside it survive a background refresh.
function fillAccountOptions(select, blankLabel) {
  const entries = providers.map((provider) => [provider.id, providerName(provider)]);
  const signature = JSON.stringify([blankLabel, entries]);
  if (optionSignatures.get(select) === signature) return;
  optionSignatures.set(select, signature);
  const options = [];
  if (blankLabel !== null) {
    const blank = element("option", "", blankLabel);
    blank.value = "";
    options.push(blank);
  }
  for (const [id, name] of entries) {
    const option = element("option", "", name);
    option.value = id;
    options.push(option);
  }
  select.replaceChildren(...options);
}

function bindingRow(modelId) {
  let node = bindingNodes.get(modelId);
  if (node) return node;
  const row = element("div", "binding-row");
  const id = element("span", "binding-id");
  const select = element("select", "select-input");
  select.addEventListener("change", () => void updateBinding(modelId, select.value || null));
  row.append(id, select);
  node = { row, id, select };
  bindingNodes.set(modelId, node);
  return node;
}

function routingModels() {
  return Array.isArray(accountRouting?.models)
    ? accountRouting.models.filter((model) => model && typeof model.id === "string")
    : [];
}

function renderBindings() {
  const models = routingModels();
  byId("bindings-section").hidden = !models.length || !providers.length;
  const order = [];
  for (const model of models) {
    const node = bindingRow(model.id);
    fillAccountOptions(node.select, t.bindingsUnbound);
    node.id.textContent = model.id;
    node.select.value = providers.some((p) => p.id === model.account_id)
      ? model.account_id
      : "";
    const busy = bindingsBusy === model.id;
    node.select.disabled = busy || !providers.length;
    node.select.setAttribute("aria-busy", String(busy));
    node.select.setAttribute("aria-label", `${model.id} ${t.modelsAccountLabel}`);
    order.push(node.row);
  }
  for (const id of [...bindingNodes.keys()])
    if (!models.some((model) => model.id === id)) bindingNodes.delete(id);
  const container = byId("bindings");
  const current = [...container.children];
  if (
    current.length !== order.length ||
    current.some((child, index) => child !== order[index])
  )
    container.replaceChildren(...order);
}

async function updateBinding(modelId, accountId) {
  if (bindingsBusy) {
    renderBindings();
    return;
  }
  bindingsBusy = modelId;
  showSaveError("");
  renderBindings();
  let reconcile = false;
  try {
    const result = await bridge.apiPost("routing/update", {
      account_id: accountId,
      model_id: modelId,
    });
    if (result?.status === "success" && result.routing) {
      accountRouting = result.routing;
    } else {
      reconcile = true;
      showSaveError(() => t.saveUnknown);
    }
  } catch (reason) {
    reconcile = true;
    showSaveError(() =>
      t.bindingFailed(modelId, messageText(reason?.message) || t.saveUnknown),
    );
  } finally {
    bindingsBusy = null;
    renderBindings();
  }
  if (reconcile) await reloadProviders();
}

function modelRow(model) {
  const row = element("tr");
  const idCell = element("td");
  const id = String(model.id || "");
  // The ID is the thing worth taking away, so it is itself the copy button.
  const copy = element("button", "model-id");
  copy.type = "button";
  copy.setAttribute("aria-label", `${t.copyId} ${id}`);
  copy.setAttribute("title", t.copyId);
  copy.innerHTML = copyIcon + copiedIcon;
  copy.append(element("code", "", id));
  copy.addEventListener("click", () => void copyModelId(model, copy));
  idCell.append(copy);
  const nameCell = element("td");
  nameCell.append(element("span", "", String(model.name || model.key || "")));
  const tags = [];
  if (model.is_default) tags.push(element("span", "row-tag default", t.modelsDefaultTag));
  if (model.is_reasoning) tags.push(element("span", "row-tag", t.modelsReasoningTag));
  if (tags.length) {
    const box = element("div", "model-tags");
    box.append(...tags);
    nameCell.append(box);
  }
  const priceCell = element("td", "", String(model.price || ""));
  const limitsCell = element(
    "td",
    "model-limits",
    `${formatTokens(model.max_input_tokens)} / ${formatTokens(model.max_output_tokens)}`,
  );
  limitsCell.setAttribute("data-label", t.modelsColLimits);
  row.append(idCell, nameCell, priceCell, limitsCell);
  return row;
}

function modelsTable(models) {
  const table = element("table", "models-table");
  const head = element("thead");
  const headRow = element("tr");
  for (const key of ["modelsColId", "modelsColName", "modelsColPrice", "modelsColLimits"])
    headRow.append(element("th", "", t[key]));
  head.append(headRow);
  const body = element("tbody");
  for (const model of models) body.append(modelRow(model));
  table.append(head, body);
  return table;
}

function busyMessage(text) {
  const message = element("p", "muted");
  const dots = element("span", "quiet-dots");
  dots.setAttribute("aria-hidden", "true");
  dots.append(element("i", ""), element("i", ""), element("i", ""));
  message.append(element("span", "", text), dots);
  return message;
}

function renderModelsSection() {
  fillAccountOptions(modelsAccountSelect, null);
  const preferred = modelsState.accountId;
  const fallback = accountRouting?.default_account_id;
  modelsAccountSelect.value =
    preferred && providers.some((p) => p.id === preferred)
      ? preferred
      : fallback && providers.some((p) => p.id === fallback)
        ? fallback
        : providers[0]?.id || "";
  modelsAccountSelect.disabled = modelsState.loading;
  modelsLoadButton.disabled = modelsState.loading;
  modelsLoadButton.setAttribute("aria-busy", String(modelsState.loading));
  modelsLoadButton.textContent = modelsState.loading ? t.modelsLoading : t.modelsLoad;
  const errorNode = byId("models-error");
  errorNode.textContent = messageText(modelsState.error);
  errorNode.hidden = !modelsState.error;
  const result = byId("models-result");
  if (modelsState.loading) {
    modelsRenderKey = null;
    result.replaceChildren(busyMessage(t.modelsLoading));
    return;
  }
  if (!modelsState.models) {
    modelsRenderKey = null;
    result.replaceChildren();
    return;
  }
  if (!modelsState.models.length) {
    modelsRenderKey = null;
    result.replaceChildren(element("p", "muted", t.modelsEmpty));
    return;
  }
  // Keep the rendered table while the catalogue is unchanged, so a "Copied"
  // label is not wiped by an unrelated background refresh.
  const key = JSON.stringify([language, modelsState.models]);
  if (key === modelsRenderKey) return;
  modelsRenderKey = key;
  result.replaceChildren(modelsTable(modelsState.models));
}

async function loadModels() {
  if (modelsState.loading) return;
  const accountId = modelsAccountSelect.value || null;
  const sequence = ++modelsSequence;
  modelsState = { loading: true, error: "", models: null, accountId };
  renderModelsSection();
  try {
    const result = await bridge.apiPost(
      "models/list",
      accountId ? { source_id: accountId } : {},
    );
    if (sequence !== modelsSequence) return;
    modelsState =
      result?.status === "success" && Array.isArray(result.models)
        ? { loading: false, error: "", models: result.models, accountId }
        : { loading: false, error: () => t.saveUnknown, models: null, accountId };
  } catch (reason) {
    if (sequence !== modelsSequence) return;
    modelsState = {
      loading: false,
      error: reason?.message || (() => t.modelsFailed),
      models: null,
      accountId,
    };
  }
  renderModelsSection();
}

// ---------- Settings dialog ----------

function settingsProvider() {
  return settings ? providers.find((p) => p.id === settings.sourceId) : undefined;
}

function openSettings(sourceId) {
  const provider = providers.find((p) => p.id === sourceId);
  if (!provider || settingsDialog.open || loginDialog.open) return;
  // Start from the latest effective state, including queued writes.
  const view = effective(provider);
  const base = {
    name: String(view.name || ""),
    routing_mode: routingMode(view),
  };
  settings = {
    sourceId,
    base,
    draft: { ...base },
    // null, "save" or "remove" while a request for this session runs.
    busy: null,
    error: "",
    // Removal needs a second, explicit confirmation.
    removeArmed: false,
    // Hidden while the login dialog renews this account.
    suspended: false,
  };
  settingsNameInput.value = base.name;
  renderSettings();
  settingsDialog.showModal();
  settingsNameInput.focus?.();
}

// The fields that differ from where the draft started, normalized the way
// the server stores them.
function settingsChanges(session = settings) {
  const changes = {};
  if (!session) return changes;
  const name = session.draft.name.trim();
  if (name !== session.base.name) changes.name = name;
  if (session.draft.routing_mode !== session.base.routing_mode)
    changes.routing_mode = session.draft.routing_mode;
  return changes;
}

async function setDefaultAccount() {
  const session = settings;
  if (!session || session.busy || defaultAccountBusy || providers.length < 2) return;
  const restoreFocus = document.activeElement === byId("settings-default");
  defaultAccountBusy = true;
  session.error = "";
  renderSettings();
  try {
    const result = await bridge.apiPost("routing/update", { account_id: session.sourceId });
    if (result?.status !== "success" || !result.routing) throw new Error(t.saveUnknown);
    accountRouting = result.routing;
    renderProviders();
  } catch (error) {
    session.error = messageText(error.message) || t.saveUnknown;
  } finally {
    listedSeq = ++listRequestSeq;
    defaultAccountBusy = false;
    renderSettings();
    if (settings === session && restoreFocus &&
        (document.activeElement === document.body || document.activeElement === byId("settings-default"))) {
      const target = accountRouting?.default_account_id === session.sourceId
        ? byId("settings-default-status") : byId("settings-default");
      if (target === byId("settings-default-status")) target.setAttribute("tabindex", "-1");
      target.focus();
    }
  }
}

function renderSettings() {
  withDialogHeight(settingsDialog, paintSettings);
}

function paintSettings() {
  const session = settings;
  if (!session) return;
  const provider = settingsProvider();
  if (provider) {
    const view = effective(provider);
    byId("settings-title").textContent = providerName(view);
  }
  const busy = Boolean(session.busy) || defaultAccountBusy;
  const defaultButton = byId("settings-default");
  byId("settings-default-section").hidden = providers.length < 2 || !accountRouting;
  const isDefault = accountRouting?.default_account_id === session.sourceId;
  byId("settings-default-title").textContent = t.defaultAccountTitle;
  byId("settings-default-help").textContent = isDefault ? t.defaultAccountActiveHelp : t.defaultAccountHelp;
  byId("settings-default-status").hidden = !isDefault;
  byId("settings-default-status-text").textContent = t.currentDefault;
  defaultButton.hidden = isDefault;
  defaultButton.textContent = t.setDefault;
  defaultButton.setAttribute("aria-busy", String(defaultAccountBusy));
  defaultButton.disabled = busy || isDefault || !provider;
  const nameMissing = !session.draft.name.trim();
  settingsNameInput.disabled = busy;
  settingsNameInput.setAttribute("aria-invalid", String(nameMissing));
  const nameHint = byId("settings-name-hint");
  nameHint.textContent = nameMissing ? t.nameRequired : "";
  nameHint.hidden = !nameMissing;
  const mode = session.draft.routing_mode;
  for (const button of Object.values(settingsRouting)) button.disabled = busy;
  routingSegments.sync();
  byId("settings-routing-help").textContent =
    mode === "auto" ? t.routingAutoHelp : t.routingFixedHelp;
  const dirty = Object.keys(settingsChanges(session)).length > 0;
  const saving = session.busy === "save";
  settingsSave.disabled = busy || !dirty || nameMissing || !provider;
  settingsSave.textContent = t.saveName;
  settingsSave.setAttribute("aria-busy", String(saving));
  settingsCancel.disabled = busy;
  closeSettingsButton.disabled = busy;
  const settingsError = byId("settings-error");
  settingsError.textContent = messageText(session.error);
  settingsError.hidden = !session.error;
  renderSettingsAccount(session, provider ? effective(provider) : null);
}

function renderSettingsAccount(session, view) {
  const state = String(view?.status || "unknown");
  byId("settings-account-text").textContent =
    view?.email || t.states[state] || t.states.unknown;
  const busy = Boolean(session.busy) || defaultAccountBusy;
  byId("settings-reauth").disabled = busy || !view;
  const armed = session.removeArmed;
  const remove = byId("settings-remove");
  remove.className = "button small danger" + (armed ? " armed" : "");
  remove.textContent = armed ? t.confirmRemove : t.remove;
  remove.disabled = busy || !view;
  remove.setAttribute("aria-busy", String(session.busy === "remove"));
  byId("settings-remove-keep").hidden = !armed;
  byId("settings-remove-keep").disabled = busy;
  byId("settings-remove-hint").textContent = armed
    ? t.confirmHint(providerName(view))
    : t.removeHint;
  byId("settings-danger").className = "settings-section danger-zone" + (armed ? " armed" : "");
}

// Where adding an account lives right now: the heading button, or the empty
// state's first method while the heading button is hidden.
function addAccountControl() {
  const heading = byId("add-provider");
  return heading.hidden ? byId("empty-pat") : heading;
}

// End the session and return focus to the row's gear, or to a stable control
// when that row is gone or about to go.
function endSettings(focusTarget = null) {
  const session = settings;
  settings = null;
  if (settingsDialog.open) settingsDialog.close();
  const gear = session && rowNodes.get(session.sourceId)?.gear;
  const target =
    focusTarget || (gear && gear.isConnected !== false ? gear : addAccountControl());
  target.focus?.();
}

// Cancel, the close button and Escape all discard the draft. A save in
// flight cannot be undone, so the dialog stays until it settles.
function closeSettings() {
  if (!settings || settings.busy || defaultAccountBusy) return;
  endSettings();
}

// A refresh may reveal that the edited account is gone. End the session
// rather than let a later save address another account.
function syncSettings() {
  if (!settings) return;
  if (settingsProvider()) {
    renderSettings();
    return;
  }
  endSettings(addAccountControl());
  showPageError(() => t.settingsGone);
}

function setSettingsRouting(mode) {
  if (!settings || settings.busy || defaultAccountBusy) return;
  settings.draft.routing_mode = mode;
  renderSettings();
}

async function saveSettings() {
  const session = settings;
  if (!session || session.busy || settingsSave.disabled) return;
  const changes = settingsChanges(session);
  if (!Object.keys(changes).length || !session.draft.name.trim()) return;
  session.busy = "save";
  session.error = "";
  session.removeArmed = false;
  renderSettings();
  // One request carries every changed field for the bound source.
  const outcome = await writeProvider(session.sourceId, changes, { report: false });
  if (settings === session && outcome.status === "success") {
    session.busy = null;
    endSettings();
  }
  await outcome.followUp;
  if (settings !== session || outcome.status === "success") return;
  // The outcome is unclear or the write was rejected. Keep the draft, but
  // adopt fields the reloaded server state shows did land, so the dialog
  // never re-sends or claims an unconfirmed result.
  const current = providers.find((p) => p.id === session.sourceId);
  if (current && "name" in changes && current.name === changes.name)
    session.base.name = changes.name;
  if (current && "routing_mode" in changes && routingMode(current) === changes.routing_mode)
    session.base.routing_mode = changes.routing_mode;
  session.busy = null;
  session.error = outcome.message;
  renderSettings();
}

// Renewing is independent of the draft: nothing is saved, and the login only
// sends this session's source ID, so a disabled account stays disabled. The
// settings dialog steps aside so only one modal is open, and comes back with
// the draft once the login dialog closes.
function reauthorizeFromSettings() {
  const session = settings;
  const provider = settingsProvider();
  if (!session || session.busy || !provider) return;
  session.removeArmed = false;
  session.suspended = true;
  settingsDialog.close();
  openLogin(session.sourceId);
}

function resumeSettings() {
  const session = settings;
  if (!session?.suspended) return;
  session.suspended = false;
  if (!settingsProvider()) {
    syncSettings();
    return;
  }
  renderSettings();
  settingsDialog.showModal();
  byId("settings-reauth").focus?.();
}

function disarmRemoval() {
  if (!settings?.removeArmed || settings.busy) return;
  settings.removeArmed = false;
  renderSettings();
  byId("settings-remove").focus?.();
}

// The first click arms removal and the second deletes. Removing never saves
// the draft, and keeping the account leaves the draft as it was.
async function removeFromSettings() {
  const session = settings;
  const provider = settingsProvider();
  if (!session || session.busy || !provider) return;
  if (!session.removeArmed) {
    session.removeArmed = true;
    session.error = "";
    renderSettings();
    return;
  }
  const sourceId = session.sourceId;
  const name = providerName(effective(provider));
  session.busy = "remove";
  session.error = "";
  renderSettings();
  try {
    await runInChain(sourceId, () =>
      bridge.apiPost("providers/delete", { source_id: sourceId }),
    );
  } catch (reason) {
    // The removal may still have landed; a reload that no longer lists the
    // account ends this session instead of showing a stale error.
    await reloadProviders();
    if (settings !== session) return;
    session.busy = null;
    session.removeArmed = false;
    session.error = () => t.removeFailed(name, messageText(reason?.message) || t.saveUnknown);
    renderSettings();
    return;
  }
  if (settings === session) {
    session.busy = null;
    endSettings(addAccountControl());
  }
  await refreshAccountUsage();
}

function rerender() {
  showPageError(pageErrorMessage);
  showSaveError(saveErrorMessage);
  renderProviders();
  for (const { panel } of rowNodes.values()) {
    if (panel.lastUsage) renderUsage(panel, { status: "success", usage: panel.lastUsage });
    else showUsageMessage(panel, panel.usageMessage);
  }
  renderUpdated();
  renderLogin();
  renderSettings();
}

bridge.onContext?.((next) => {
  const locale = next?.locale;
  if (!locale || resolveLanguage(locale) === language) return;
  applyLocale(locale);
  rerender();
});

// The authorization link comes from the plugin, which only ever builds it on
// Qoder's own site. Anything else is refused before a tab is opened.
function safeAuthorizeUrl(value) {
  try {
    const url = new URL(String(value || ""));
    return url.protocol === "https:" && url.hostname === AUTHORIZE_HOST
      ? url.href
      : "";
  } catch {
    return "";
  }
}

function loginStateView() {
  switch (login.phase) {
    case "requesting":
      return { tone: "busy", title: t.requesting };
    case "waiting":
      return { tone: "busy", title: login.retrying ? t.retrying : t.waiting };
    case "saving":
      return { tone: "busy", title: login.retrying ? t.retrying : t.savingLogin };
    case "success":
      return {
        tone: "ok",
        title: t.success,
        detail: loginSourceId ? t.renewedDetail : t.successDetail,
      };
    case "timeout":
      return { tone: "warn", title: t.expired };
    case "expired":
      return { tone: "warn", title: t.sessionExpired, detail: t.sessionExpiredDetail };
    case "cancelled":
      return { tone: "", title: t.cancelled };
    default:
      return { tone: "", title: "" };
  }
}

function savedLoginProvider() {
  if (login.phase !== "success" || listedSeq <= login.listAfter) return null;
  return providers.find((p) => p.id === login.savedId) || null;
}

// A dialog's top edge stays put and only its bottom edge travels when its
// content changes height, so the control the user is acting on does not move.
function withDialogHeight(dialog, paint) {
  const before = dialog.getBoundingClientRect().height;
  paint();
  const after = dialog.getBoundingClientRect().height;
  if (before === after || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  dialog.animate(
    [
      { height: `${before}px`, overflow: "hidden" },
      { height: `${after}px`, overflow: "hidden" },
    ],
    // String copy of --snap: WAAPI cannot read a custom property.
    { duration: 200, easing: "cubic-bezier(.32,.72,0,1)" },
  );
}

// Render the whole dialog from `login` and the session flags.
function renderLogin() {
  withDialogHeight(loginDialog, paintLogin);
}

function paintLogin() {
  const { phase, method } = login;
  const live = Boolean(activeSessionId);
  const renewing = Boolean(loginSourceId);
  const target = renewing ? providers.find((p) => p.id === loginSourceId) : null;
  byId("instructions-title").textContent = renewing ? t.renew : t.add;
  const showForm = !live && formPhases.includes(phase);
  loginIntro.hidden = !showForm;
  loginIntro.textContent = renewing
    ? t.introRenew(target ? providerName(target) : loginSourceId)
    : t.intro;
  byId("login-method-field").hidden = !showForm;
  for (const button of Object.values(methodButtons)) button.disabled = live || phase === "requesting";
  methodSegments.sync();
  byId("login-name-field").hidden = !showForm || renewing;
  loginNameInput.disabled = phase === "requesting";
  patPanel.hidden = !(showForm && method === "pat");
  patInput.disabled = phase === "requesting";

  // The authorization link stays visible after a recoverable failure: the
  // session may still be approved from a tab that is already open.
  const showDevice =
    method === "device" &&
    live &&
    !login.saving &&
    ["waiting", "failed"].includes(phase) &&
    Boolean(login.url);
  devicePanel.hidden = !showDevice;
  const url = showDevice ? safeAuthorizeUrl(login.url) : "";
  verifyUrl.value = url;
  byId("verify-row").hidden = !url;
  openVerify.hidden = !url;
  if (url) openVerify.setAttribute("href", url);
  else openVerify.removeAttribute("href");
  copyStatus.textContent = showDevice ? t[login.note] || "" : "";

  const state = loginStateView();
  loginState.className = "login-state" + (state.tone ? ` ${state.tone}` : "");
  status.textContent = state.title;
  statusDetail.textContent = state.detail || "";
  statusDetail.hidden = !state.detail;
  statusDots.hidden = state.tone !== "busy";
  stateIcon.innerHTML = stateIcons[state.tone] || "";
  stateIcon.hidden = !stateIcons[state.tone];

  const saved = savedLoginProvider();
  savedProvider.hidden = !saved;
  if (saved) {
    byId("saved-name").textContent = providerName(saved);
    const sub = saved.email || (credentialMode(saved) === "pat" ? t.patShort : t.deviceShort);
    byId("saved-sub").textContent = sub;
    byId("saved-sub").hidden = !sub;
  }

  error.textContent = messageText(login.error);
  error.hidden = !login.error;

  // A cancel is refused while the server saves, so it is not offered then.
  cancelButton.textContent = t.cancel;
  cancelButton.hidden = !live || login.saving;
  cancelButton.disabled = cancelling;
  startButton.textContent =
    method === "pat"
      ? t.patSubmit
      : phase === "idle" || phase === "requesting"
        ? t.start
        : live && login.saving
          ? t.retryStatus
          : t.restart;
  startButton.hidden = !formPhases.includes(phase);
  startButton.disabled = phase === "requesting" || cancelling;
  doneButton.textContent = t.done;
  doneButton.hidden = phase !== "success";
  closeButton.disabled = phase === "requesting" || phase === "saving";
  focusLoginAction();
}

// Keep keyboard focus inside the dialog when the focused control disappears.
function focusLoginAction() {
  if (!loginDialog.open) return;
  const active = document.activeElement;
  const unusable = (node) =>
    !node || node.hidden || node.disabled || Boolean(node.closest?.("[hidden]"));
  if (active && active !== document.body && !unusable(active)) return;
  const next = [
    !devicePanel.hidden && openVerify,
    !devicePanel.hidden && copyUrlButton,
    doneButton,
    startButton,
  ].find((node) => !unusable(node));
  next?.focus?.();
}

function resetLogin(phase) {
  // A token never outlives the submission that read it.
  patInput.value = "";
  Object.assign(login, {
    phase,
    url: "",
    error: "",
    note: "",
    retrying: false,
    saving: false,
  });
}

function setLoginMethod(method) {
  if (login.method === method) return;
  // Switching methods mid-session would abandon an authorization in flight.
  if (activeSessionId || login.phase === "requesting") return;
  login.method = method;
  login.error = "";
  renderLogin();
}

// A server-reported login failure ends the session; a transport failure
// (`terminal` false) keeps it so a cancel or a later poll can settle it.
function failLogin(message, terminal) {
  clearPollTimer();
  if (terminal) {
    activeSessionId = null;
    login.saving = false;
  }
  login.phase = "failed";
  login.retrying = false;
  login.error = message || (() => t.failedLogin);
  renderLogin();
}

function finishSuccess(sourceId) {
  clearPollTimer();
  activeSessionId = null;
  resetLogin("success");
  login.savedId = sourceId || loginSourceId || null;
  login.listAfter = listRequestSeq;
  renderLogin();
  void refreshAccountUsage(login.savedId);
}

function finishTimeout() {
  clearPollTimer();
  activeSessionId = null;
  resetLogin("timeout");
  renderLogin();
}

function finishExpiredSession() {
  clearPollTimer();
  activeSessionId = null;
  resetLogin("expired");
  renderLogin();
  // A lost terminal response may have followed a successful account save.
  void refreshAccountUsage();
}

async function poll(sessionId, intervalSeconds) {
  try {
    const result = await bridge.apiPost("device/poll", {
      session_id: sessionId,
    });
    if (activeSessionId !== sessionId) return;
    // A successful poll consumes the server result. Keep it even if a
    // concurrent cancellation is refused because saving already finished.
    if (cancelling && result.status !== "success") return;
    consecutivePollFailures = 0;
    if (result.status === "success") {
      finishSuccess(result.source_id);
      return;
    }
    if (result.status === "expired") {
      finishExpiredSession();
      return;
    }
    if (result.status === "timeout") {
      finishTimeout();
      return;
    }
    if (result.status === "error") {
      failLogin(result.error || (() => t.failedLogin), true);
      return;
    }
    if (result.status === "saving") login.saving = true;
    login.phase = login.saving ? "saving" : "waiting";
    login.retrying = false;
    login.error = "";
    renderLogin();
    schedulePoll(sessionId, intervalSeconds);
  } catch (reason) {
    if (activeSessionId !== sessionId || cancelling) return;
    consecutivePollFailures += 1;
    if (consecutivePollFailures >= maxConsecutivePollFailures) {
      failLogin(reason?.message || (() => t.failedLogin), false);
      return;
    }
    login.phase = login.saving ? "saving" : "waiting";
    login.retrying = true;
    renderLogin();
    schedulePoll(sessionId, intervalSeconds);
  }
}

// Qoder's device flow authorizes in a browser tab; there is no code to type.
function openAuthorize(value) {
  const url = safeAuthorizeUrl(value);
  if (!url) return false;
  try {
    return Boolean(window.open?.(url, "_blank", "noopener,noreferrer"));
  } catch {
    return false;
  }
}

async function startDeviceLogin() {
  if (login.phase === "requesting" || cancelling) return;
  if (activeSessionId && login.saving) {
    // Saving cannot be cancelled. Recover by checking the same session again.
    clearPollTimer();
    consecutivePollFailures = 0;
    login.phase = "saving";
    login.error = "";
    login.retrying = true;
    renderLogin();
    await poll(activeSessionId, devicePollSeconds);
    return;
  }
  if (activeSessionId) {
    await cancelLogin();
    if (activeSessionId) return;
  }
  clearPollTimer();
  consecutivePollFailures = 0;
  resetLogin("requesting");
  login.savedId = null;
  renderLogin();
  const name = loginNameInput.value.trim();
  try {
    // An empty name lets the server name the account after its email.
    const body = loginSourceId ? { source_id: loginSourceId } : name ? { name } : {};
    const result = await bridge.apiPost("device/start", body);
    if (result?.status !== "pending" || !result.session_id) {
      throw new Error(result?.message || "");
    }
    activeSessionId = result.session_id;
    Object.assign(login, {
      phase: "waiting",
      url: result.authorize_url,
    });
    renderLogin();
    openAuthorize(result.authorize_url);
    await poll(result.session_id, devicePollSeconds);
  } catch (reason) {
    failLogin(reason?.message || (() => t.failedLogin), false);
  }
}

async function startPatLogin() {
  if (login.phase === "requesting" || cancelling) return;
  // Read the token once and drop it from the field immediately: this page
  // never keeps a token in the DOM, in storage or in the console.
  const pat = String(patInput.value || "").trim();
  patInput.value = "";
  clearPollTimer();
  resetLogin("requesting");
  login.savedId = null;
  renderLogin();
  if (!pat.startsWith(PAT_PREFIX)) {
    failLogin("pat_refused", false);
    return;
  }
  const name = loginNameInput.value.trim();
  // An empty name lets the server name the account after its email, and a
  // renewal must not rename the account it refreshes.
  const body = loginSourceId ? { source_id: loginSourceId } : name ? { name } : {};
  body.personal_token = pat;
  try {
    const result = await bridge.apiPost("pat/login", body);
    if (result?.status !== "success" || !result.provider?.id) {
      throw new Error(result?.message || "");
    }
    finishSuccess(result.provider.id);
  } catch (reason) {
    failLogin(reason?.message || (() => t.failedLogin), false);
  }
}

function submitLogin() {
  return login.method === "device" ? startDeviceLogin() : startPatLogin();
}

async function cancelLogin() {
  if (!activeSessionId) {
    return;
  }
  cancelling = true;
  renderLogin();
  const sessionId = activeSessionId;
  try {
    const result = await bridge.apiPost("device/cancel", { session_id: sessionId });
    if (activeSessionId !== sessionId) return;
    if (result.status === "expired") {
      finishExpiredSession();
      return;
    }
    clearPollTimer();
    activeSessionId = null;
    resetLogin("cancelled");
  } catch (reason) {
    // Saving may already be under way (HTTP 409) or the request was lost:
    // keep the session and let polling report how it ends.
    if (activeSessionId !== sessionId) return;
    failLogin(reason?.message || (() => t.failedLogin), false);
    schedulePoll(activeSessionId, devicePollSeconds);
  } finally {
    cancelling = false;
    renderLogin();
  }
}

// Copy synchronously first: that keeps the click's user activation, which
// sandboxed plugin pages need, while the async Clipboard API is often
// blocked there by permissions policy.
async function copyText(field) {
  const value = field.value;
  if (!value) return false;
  const previous = document.activeElement;
  let copied = false;
  try {
    field.focus?.({ preventScroll: true });
    field.select?.();
    field.setSelectionRange?.(0, value.length);
    copied = document.execCommand?.("copy") === true;
  } catch {
    copied = false;
  } finally {
    if (previous && previous !== field) previous.focus?.({ preventScroll: true });
  }
  if (!copied && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      copied = true;
    } catch {
      copied = false;
    }
  }
  return copied;
}

// The same synchronous-first strategy for a value that has no input of its
// own, such as a model ID in the catalogue table.
async function copyString(value) {
  if (!value) return false;
  const previous = document.activeElement;
  const field = document.createElement("textarea");
  field.value = value;
  field.setAttribute("readonly", "");
  field.style.position = "fixed";
  field.style.top = "0";
  field.style.opacity = "0";
  document.body.append(field);
  let copied = false;
  try {
    field.focus?.({ preventScroll: true });
    field.select?.();
    field.setSelectionRange?.(0, value.length);
    copied = document.execCommand?.("copy") === true;
  } catch {
    copied = false;
  } finally {
    field.remove?.();
    if (previous && previous !== field) previous.focus?.({ preventScroll: true });
  }
  if (!copied && navigator.clipboard?.writeText) {
    try {
      await navigator.clipboard.writeText(value);
      copied = true;
    } catch {
      copied = false;
    }
  }
  return copied;
}

async function copyField(field) {
  const sessionId = activeSessionId;
  const copied = await copyText(field);
  // The session may have ended while the clipboard call was pending.
  if (activeSessionId !== sessionId || devicePanel.hidden) return;
  if (copied) {
    login.note = "copiedUrl";
  } else {
    login.note = "copyFailed";
    field.focus?.();
    field.select?.();
  }
  copyStatus.textContent = t[login.note] || "";
}

async function copyModelId(model, button) {
  const copied = await copyString(String(model?.id || ""));
  button.setAttribute("data-state", copied ? "copied" : "failed");
  button.setAttribute("title", copied ? t.copiedShort : t.copyIdFailed);
  window.clearTimeout(copyTimers.get(button));
  copyTimers.set(
    button,
    window.setTimeout(() => {
      button.removeAttribute("data-state");
      button.setAttribute("title", t.copyId);
    }, 2000),
  );
}

// Close after a successful login and reveal the saved account.
function completeLogin() {
  const id = login.phase === "success" ? login.savedId : null;
  resetLogin("idle");
  login.savedId = null;
  if (loginDialog.open) loginDialog.close();
  const saved = Boolean(id) && providers.some((p) => p.id === id);
  if (saved && !rowNodes.get(id)?.panel.expanded) void openProvider(id);
  // A renewal started from settings returns there; that dialog takes focus.
  if (settings?.suspended) {
    resumeSettings();
    return;
  }
  if (!saved) return;
  const node = rowNodes.get(id);
  node?.row.scrollIntoView?.({ block: "nearest" });
  node?.main.focus?.({ preventScroll: true });
}

function openLogin(sourceId = null, method = null) {
  // A session still in progress keeps its own target until it settles.
  if (!activeSessionId) {
    loginSourceId = sourceId;
    resetLogin("idle");
    login.savedId = null;
    loginNameInput.value = "";
    // A renewal starts with the method the account already uses; a new
    // account starts on the method the caller chose, or the shortest path.
    const target = sourceId ? providers.find((p) => p.id === sourceId) : null;
    login.method = target ? credentialMode(target) : method || "pat";
  }
  renderLogin();
  if (!loginDialog.open) loginDialog.showModal();
}

startButton.addEventListener("click", () => void submitLogin());
cancelButton.addEventListener("click", () => void cancelLogin());
doneButton.addEventListener("click", () => completeLogin());
usageButton.addEventListener("click", () => void queryUsage());
copyUrlButton.addEventListener(
  "click",
  () => void copyField(verifyUrl),
);
methodButtons.pat.addEventListener("click", () => setLoginMethod("pat"));
methodButtons.device.addEventListener("click", () => setLoginMethod("device"));
const submitOnEnter = (event) => {
  // Some browsers report the composition-ending Enter only as keyCode 229.
  if (event.isComposing || event.keyCode === 229) return;
  if (event.key !== "Enter" || startButton.hidden || startButton.disabled) return;
  event.preventDefault?.();
  void submitLogin();
};
loginNameInput.addEventListener("keydown", submitOnEnter);
patInput.addEventListener("keydown", submitOnEnter);
byId("add-provider").addEventListener("click", () => openLogin());
byId("empty-pat").addEventListener("click", () => openLogin(null, "pat"));
byId("empty-device").addEventListener("click", () => openLogin(null, "device"));
modelsLoadButton.addEventListener("click", () => void loadModels());
modelsAccountSelect.addEventListener("change", () => {
  modelsState = { ...modelsState, accountId: modelsAccountSelect.value || null };
});
settingsRouting.fixed.addEventListener("click", () => setSettingsRouting("fixed"));
settingsRouting.auto.addEventListener("click", () => setSettingsRouting("auto"));
settingsNameInput.addEventListener("input", () => {
  if (!settings || settings.busy || defaultAccountBusy) return;
  settings.draft.name = String(settingsNameInput.value || "");
  renderSettings();
});
settingsNameInput.addEventListener("keydown", (event) => {
  // Some browsers report the composition-ending Enter only as keyCode 229.
  if (event.isComposing || event.keyCode === 229) return;
  if (event.key === "Enter") void saveSettings();
});
byId("settings-default").addEventListener("click", () => void setDefaultAccount());
settingsSave.addEventListener("click", () => void saveSettings());
settingsCancel.addEventListener("click", closeSettings);
closeSettingsButton.addEventListener("click", closeSettings);
byId("settings-reauth").addEventListener("click", reauthorizeFromSettings);
byId("settings-remove").addEventListener("click", () => void removeFromSettings());
byId("settings-remove-keep").addEventListener("click", disarmRemoval);
// Escape backs out of an armed removal first, then closes the dialog.
settingsDialog.addEventListener("cancel", (event) => {
  event.preventDefault();
  if (settings?.removeArmed && !settings.busy) disarmRemoval();
  else closeSettings();
});
// Browsers may close a modal without a cancellable event. Keep a busy
// session on screen; otherwise treat it like Cancel.
settingsDialog.addEventListener("close", () => {
  // Native close events are queued and can arrive after a new session opens
  // or after a suspended session resumes from the login dialog.
  if (settingsDialog.open || !settings || settings.suspended) return;
  if (settings.busy || defaultAccountBusy) settingsDialog.showModal();
  else endSettings();
});
async function closeLogin() {
  if (closeButton.disabled || cancelling) return;
  if (login.phase === "success") {
    completeLogin();
    return;
  }
  if (activeSessionId) await cancelLogin();
  if (!activeSessionId) {
    loginDialog.close();
    resumeSettings();
  }
}
closeButton.addEventListener("click", () => void closeLogin());
loginDialog.addEventListener("cancel", (event) => {
  event.preventDefault();
  void closeLogin();
});
// The browser may still close the dialog itself (repeated Escape). Treat
// that like the close button so no session keeps running unseen.
loginDialog.addEventListener("close", async () => {
  // The close event is queued: it may arrive after the dialog was reopened.
  if (loginDialog.open) return;
  if (login.phase === "success") {
    completeLogin();
    return;
  }
  if (activeSessionId && !login.saving && !cancelling) await cancelLogin();
  // Browsers can force-close a dialog despite its cancel handler. Keep an
  // unresolved session visible, including a start request still in flight.
  if (!loginDialog.open && (activeSessionId || login.phase === "requesting")) {
    loginDialog.showModal();
    renderLogin();
  }
  if (!loginDialog.open) resumeSettings();
});
window.setInterval(() => {
  if (!document.hidden && !loginDialog.open) void queryUsage();
}, 30000);
document.addEventListener("visibilitychange", () => {
  if (!document.hidden) void queryUsage();
});
renderLogin();
void queryUsage();
