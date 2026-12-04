// Exercise the production page with a minimal DOM and a controlled bridge.
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import vm from "node:vm";

const repoRoot = fileURLToPath(new URL("..", import.meta.url));
const read = (relative) => readFileSync(join(repoRoot, relative), "utf8");

class Element {
  constructor(tag = "div") {
    this.tag = tag;
    this.children = [];
    this.attributes = {};
    this.style = {};
    this.hidden = false;
    this.disabled = false;
    this.value = "";
    this._text = "";
    this.rect = { left: 0, top: 0, width: 0, height: 0 };
  }
  set textContent(value) {
    this._text = String(value);
    this.children = [];
  }
  get textContent() {
    return this._text + this.children.map((child) => child.textContent).join(" ");
  }
  append(...children) {
    this.children.push(...children);
  }
  replaceChildren(...children) {
    this._text = "";
    this.children = children;
  }
  setAttribute(key, value) {
    this.attributes[key] = value;
  }
  getAttribute(key) {
    return key in this.attributes ? this.attributes[key] : null;
  }
  removeAttribute(key) {
    delete this.attributes[key];
  }
  getBoundingClientRect() {
    const { left, top, width, height } = this.rect;
    return { left, top, width, height, right: left + width, bottom: top + height };
  }
  animate(keyframes, options) {
    this.animation = { keyframes, options };
    return { cancel() {} };
  }
  focus() {
    document.activeElement = this;
    this.focusCount = (this.focusCount || 0) + 1;
  }
  select() {
    this.selected = true;
  }
  setSelectionRange() {}
  addEventListener(name, handler) {
    (this.handlers ||= {})[name] = handler;
  }
  showModal() {
    this.open = true;
  }
  close() {
    this.open = false;
  }
  remove() {
    this.removed = true;
  }
  scrollIntoView() {}
  get isConnected() {
    return !this.removed;
  }
}

function expectedStamp(date) {
  return (
    date.toLocaleDateString("zh-CN", { month: "short", day: "numeric" }) +
    " " +
    date.toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit", hour12: false })
  );
}

// ---------- Static contract ----------

const html = read("pages/providers/index.html");
const appSource = read("pages/providers/app.js");
const stringsSource = read("pages/providers/strings.js");

// Only relative asset paths: the page is served from
// /api/plugin/astrbot_plugin_qoder_oauth/pages/providers/index.html.
const assetRefs = [...html.matchAll(/(?:src|href)="([^"]+)"/g)].map((match) => match[1]);
for (const ref of assetRefs) {
  assert.ok(
    ref.startsWith("./") || ref.startsWith("https://") || ref === "/api/plugin/page/bridge-sdk.js",
    `${ref} is a relative asset path, an external URL or the dashboard bridge`,
  );
}
assert.ok(assetRefs.includes("./style.css"));
assert.ok(assetRefs.includes("./app.js"));

// Qoder's mark in the heading comes from lobe-icons: the light and dark
// variants differ only in the root fill, so the page swaps files with the
// theme, and the green half keeps the brand colour.
const lightIcon = read("pages/providers/icons/qoder-color.svg");
const darkIcon = read("pages/providers/icons/qoder-color-dark.svg");
assert.match(lightIcon, /^<svg fill="#000000"/);
assert.match(lightIcon, /<path d="M23\.376 14\.458[^"]*" fill="#2ADB5C"/);
assert.match(darkIcon, /^<svg fill="#FFFFFF"/);
assert.equal(
  lightIcon.replace('fill="#000000"', 'fill="#FFFFFF"'),
  darkIcon,
  "the dark icon differs from the light icon only in the root fill",
);
assert.match(
  html,
  /<img class="brand-mark brand-light" src="\.\/icons\/qoder-color\.svg" alt="" width="24" height="24">/,
);
assert.match(
  html,
  /<img class="brand-mark brand-dark" src="\.\/icons\/qoder-color-dark\.svg" alt="" width="24" height="24">/,
);
const css = read("pages/providers/style.css");
assert.match(
  css,
  /\.brand-dark,\s*:root\[data-theme="dark"\] \.brand-light \{\s*display: none;/,
);
assert.match(css, /:root\[data-theme="dark"\] \.brand-dark \{\s*display: block;/);

// None of the template's Codex/OpenAI-only UI.
for (const [label, text] of [
  ["index.html", html],
  ["app.js", appSource],
  ["strings.js", stringsSource],
]) {
  assert.doesNotMatch(text, /openai|chatgpt|codex/i, `${label} carries no OpenAI branding`);
}
assert.doesNotMatch(html, /web-search|image-setting|settings-speed|device-code|user-code/i);
assert.doesNotMatch(appSource, /service_tier|native_web_search|image_enabled|local_codex/i);
assert.doesNotMatch(appSource, /user_code|verify_url/);
assert.doesNotMatch(stringsSource, /response speed|service tier|web search|image generation|local codex/i);
assert.doesNotMatch(stringsSource, /^\s*(?:speed|webSearch|imageEnabled|imageGeneration|localCodex)\w*:/m);

// A Personal Access Token is never persisted and never logged.
assert.doesNotMatch(appSource, /localStorage|sessionStorage|indexedDB|document\.cookie/);
assert.doesNotMatch(appSource, /console\.(?:log|info|warn|error|debug|trace)\b/);
assert.match(html, /id="pat-input"[^>]*type="password"/);
assert.match(html, /id="pat-input"[^>]*autocomplete="off"/);

// The token-management link must match the backend constant exactly.
const constants = read("src/qoder/constants.py");
const webHost = constants.match(/^WEB_HOST = "([^"]+)"/m)?.[1];
const patPath = constants.match(/^PAT_MANAGE_URL = f"\{WEB_HOST\}([^"]+)"/m)?.[1];
assert.ok(webHost && patPath, "constants.py defines WEB_HOST and PAT_MANAGE_URL");
assert.match(html, new RegExp(`id="pat-manage"[\\s\\S]*?href="${webHost}${patPath}"`));
assert.match(html, /id="pat-manage"[\s\S]*?target="_blank"[\s\S]*?rel="noopener noreferrer"/);

// Every element app.js looks up by ID must exist in the markup.
const ids = new Map(
  [...html.matchAll(/id="([^"]+)"/g)].map((match) => [match[1], new Element()]),
);
for (const id of new Set([...appSource.matchAll(/byId\("([^"]+)"\)/g)].map((m) => m[1])))
  assert.ok(ids.has(id), `index.html defines #${id}`);

// The harness builds elements by ID, so the segmented groups get their
// children from the markup: each option keeps its own tag and attributes.
// Their layout is flat, with the options side by side.
for (const id of ["login-methods", "settings-routing"]) {
  const group = ids.get(id);
  const inner = html.match(new RegExp(`<div id="${id}"[^>]*>([\\s\\S]*?)</div>`))[1];
  group.children = [...inner.matchAll(/<(\w+)([^>]*)>/g)].map(([, tag, attrs]) => {
    const childId = attrs.match(/\bid="([^"]+)"/)?.[1];
    const node = childId && ids.has(childId) ? ids.get(childId) : new Element(tag);
    node.tag = tag;
    for (const [, key, value] of attrs.matchAll(/([\w-]+)="([^"]*)"/g)) node.setAttribute(key, value);
    node.className = node.getAttribute("class") || "";
    return node;
  });
  const options = group.children.filter((child) => child.tag === "button");
  group.rect = { left: 0, top: 0, width: options.length * 120 + 2, height: 32 };
  options.forEach((option, index) => {
    option.rect = { left: 1 + index * 120, top: 1, width: 120, height: 30 };
  });
}

// ---------- Harness ----------

const accounts = [
  {
    id: "qoder-pat",
    name: "PAT account",
    status: "ready",
    credential_mode: "pat",
    enabled: true,
    routing_mode: "fixed",
    email: "pat@example.com",
    account_revision: "pat-1",
  },
  {
    id: "qoder-dev",
    name: "Device account",
    status: "ready",
    credential_mode: "device",
    enabled: true,
    routing_mode: "fixed",
    email: "dev@example.com",
    account_revision: "dev-1",
  },
];
let routing = {
  default_account_id: "qoder-pat",
  models: [{ id: "qoder/qmodel_a", account_id: "qoder-dev" }],
};
const usageFor = {
  "qoder-pat": () => ({
    status: "success",
    usage: {
      plan: "Pro",
      enterprise: false,
      exhausted: false,
      until_ms: 0,
      pools: [
        {
          name: "Monthly",
          used: 40,
          total: 100,
          remaining: 60,
          unit: "credits",
          resets_at_ms: Date.now() + 7200_000,
        },
      ],
    },
  }),
  "qoder-dev": () => ({
    status: "success",
    usage: { plan: "Free", enterprise: false, exhausted: false, until_ms: 0, pools: [] },
  }),
};

const calls = [];
const updateBodies = [];
const deleteBodies = [];
const routingBodies = [];
const patBodies = [];
const startBodies = [];
const pollBodies = [];
const cancelBodies = [];
const modelsBodies = [];
const usageBodies = [];
const hooks = {};
let contextHandler = null;
let initialLocale = "zh-CN";
let revision = 0;
let pollResolve = null;
let pollReject = null;
let cancelResponse = null;
const opened = [];

const defaults = {
  "providers/list": () => ({
    providers: accounts.map((account) => ({ ...account })),
    routing: structuredClone(routing),
  }),
  "providers/update": (body) => {
    updateBodies.push(body);
    const target = accounts.find((account) => account.id === body.source_id);
    for (const key of ["name", "enabled", "routing_mode"]) if (key in body) target[key] = body[key];
    return { status: "success", provider: { ...target } };
  },
  "providers/delete": (body) => {
    deleteBodies.push(body);
    const index = accounts.findIndex((account) => account.id === body.source_id);
    if (index >= 0) accounts.splice(index, 1);
    return { status: "success" };
  },
  "routing/update": (body) => {
    routingBodies.push(body);
    if ("model_id" in body) {
      const model = routing.models.find((entry) => entry.id === body.model_id);
      if (model) model.account_id = body.account_id;
    } else {
      routing.default_account_id = body.account_id;
    }
    return { status: "success", routing: structuredClone(routing) };
  },
  "account/usage": (body) => {
    usageBodies.push(body);
    const target = accounts.find((account) => account.id === body.source_id);
    const entry = (usageFor[body.source_id] ?? usageFor["qoder-dev"])();
    const payload = { ...entry };
    if (["success", "account_changed", "reauth_required"].includes(entry.status))
      payload.account = target ? { ...target } : {};
    return payload;
  },
  "pat/login": (body) => {
    patBodies.push(body);
    const id = body.source_id || "qoder-new";
    let target = accounts.find((account) => account.id === id);
    if (!target) {
      target = {
        id,
        name: body.name || "new@example.com",
        status: "ready",
        credential_mode: "pat",
        enabled: true,
        routing_mode: "fixed",
        email: "new@example.com",
        account_revision: "new-1",
      };
      accounts.push(target);
    } else {
      target.account_revision = `rev-${++revision}`;
    }
    return { status: "success", provider: { ...target } };
  },
  "device/start": (body) => {
    startBodies.push(body);
    return {
      status: "pending",
      session_id: "session-1",
      authorize_url: "https://qoder.com/device?nonce=abc",
    };
  },
  "device/poll": (body) => {
    pollBodies.push(body);
    return new Promise((resolve, reject) => {
      pollResolve = resolve;
      pollReject = reject;
    });
  },
  "device/cancel": (body) => {
    cancelBodies.push(body);
    return cancelResponse ?? { status: "cancelled" };
  },
  "models/list": (body) => {
    modelsBodies.push(body);
    return {
      status: "success",
      models: [
        {
          id: "qoder/qmodel_a",
          key: "qmodel_a",
          name: "Qoder A",
          is_default: true,
          is_reasoning: false,
          price_factor: 1,
          price: "x1.00 credits",
          max_input_tokens: 200000,
          max_output_tokens: 8192,
        },
        {
          id: "qoder/qmodel_b",
          key: "qmodel_b",
          name: "Qoder B",
          is_default: false,
          is_reasoning: true,
          price_factor: 2.5,
          price: "x2.50 credits",
          max_input_tokens: 128000,
          max_output_tokens: 4096,
        },
      ],
    };
  },
};

const bridge = {
  ready: async () => ({ locale: initialLocale }),
  onContext: (handler) => {
    contextHandler = handler;
  },
  getLocale: () => "zh-CN",
  apiPost: async (endpoint, body) => {
    calls.push({ endpoint, body });
    if (hooks[endpoint]) return hooks[endpoint](body);
    const handler = defaults[endpoint];
    assert.ok(handler, `unexpected endpoint ${endpoint}`);
    return handler(body);
  },
};

const copyCommands = [];
let execCopyResult = true;
const clipboardWrites = [];
let clipboardResult = "reject";
const document = {
  getElementById: (id) => {
    assert.ok(ids.has(id), `missing element ${id}`);
    return ids.get(id);
  },
  createElement: (tag) => new Element(tag),
  documentElement: new Element(),
  body: new Element("body"),
  activeElement: null,
  addEventListener() {},
  // Records what a synchronous copy would place on the clipboard.
  execCommand(command) {
    if (command !== "copy") return false;
    copyCommands.push(document.activeElement?.value);
    return execCopyResult;
  },
};
const navigator = {
  clipboard: {
    writeText: async (value) => {
      clipboardWrites.push(value);
      if (clipboardResult === "reject") throw new Error("Blocked by permissions policy");
    },
  },
};
// The segmented controls re-measure their options when the layout changes.
class ResizeObserver {
  observe() {}
  disconnect() {}
}
const window = {
  AstrBotPluginPage: bridge,
  devicePixelRatio: 1,
  matchMedia: () => ({ matches: false }),
  setInterval() {},
  setTimeout() {
    return 1;
  },
  clearTimeout() {},
  open: (url, target, features) => {
    opened.push({ url, target, features });
    return {};
  },
};

// The page is an ES module importing its translations. The harness evaluates
// it as one function body, so inline the dictionary in place of the import.
const STRINGS_IMPORT = 'import { strings } from "./strings.js";\n';
assert.ok(appSource.startsWith(STRINGS_IMPORT), "app.js imports its translations");
assert.match(stringsSource, /^export const strings = \{$/m);
const source =
  stringsSource.replace(/^export const strings = /m, "const strings = ") +
  appSource.slice(STRINGS_IMPORT.length);

const EXPORTS = `{
  queryUsage, loadProviders, queryProvider, selectProvider, openProvider,
  startPatLogin, startDeviceLogin, submitLogin, cancelLogin, closeLogin, poll, openLogin,
  openSettings, loadModels, updateBinding,
  rowNodes, bindingNodes, strings, resolveLanguage, formatAbsolute, formatRelative,
  get login() { return login; },
  get modelsState() { return modelsState; },
  get providers() { return providers; },
  get accountRouting() { return accountRouting; },
}`;
const boot = (globals = {}) =>
  vm.runInNewContext(
    `(async () => {${source}\n await queryUsage(); return ${EXPORTS};})()`,
    { window, document, navigator, console, URL, ResizeObserver, ...globals },
  );

const page = await boot();

// Existing scenarios inspect one named account's panel at a time.
let inspectedProvider = "qoder-pat";
const panelElement = (key, sourceId = inspectedProvider) =>
  page.rowNodes.get(sourceId).panel.elements[key];
const originalGet = ids.get.bind(ids);
ids.get = (id) => originalGet(id) || panelElement(id);
const text = (id) => ids.get(id).textContent;
const shown = (id) => !ids.get(id).hidden;
const visibleText = (node) =>
  node.hidden ? "" : [node._text, ...node.children.map(visibleText)].join(" ");
const tick = () => new Promise((resolve) => setImmediate(resolve));
const settle = async () => {
  await page.queryUsage();
  await tick();
  await tick();
};
const inspectProvider = async (id) => {
  inspectedProvider = id;
  await page.loadProviders();
  await page.openProvider(id);
};
const listCalls = () => calls.filter((call) => call.endpoint === "providers/list").length;
const rowFor = (name) =>
  ids.get("providers").children.find(
    (child) =>
      String(child.className).startsWith("provider-row") &&
      child.children[0].textContent.includes(name),
  );
const partOf = (name, className) =>
  rowFor(name).children.find((child) =>
    String(child.className).split(" ").includes(className),
  );
const switchFor = (name) => partOf(name, "switch");
const gearFor = (name) => partOf(name, "row-settings");
const mainFor = (name) => partOf(name, "provider-main");
const click = async (node) => {
  node.handlers.click();
  await tick();
};
const deferred = () => {
  let resolve, reject;
  const promise = new Promise((ok, fail) => {
    resolve = ok;
    reject = fail;
  });
  return { promise, resolve, reject };
};
const resetHooks = () => {
  for (const key of Object.keys(hooks)) delete hooks[key];
};
const settingsBox = ids.get("settings-dialog");
const nameInput = ids.get("settings-name");
const saveButton = ids.get("settings-save");
const typeName = (value) => {
  nameInput.value = value;
  nameInput.handlers.input();
};
const openSettingsFor = async (name) => {
  await click(gearFor(name));
  assert.equal(settingsBox.open, true);
};
const escape = () => settingsBox.handlers.cancel({ preventDefault() {} });

// ---------- Account list and quota ----------

assert.match(text("providers"), /PAT account.*Device account/);
assert.equal(text("title"), "Qoder 账号");
assert.equal(ids.get("providers").getAttribute("aria-label"), "Qoder 账号");
assert.equal(mainFor("PAT account").getAttribute("aria-expanded"), "false");
assert.equal(page.rowNodes.get("qoder-pat").defaultTag.hidden, false);
assert.equal(page.rowNodes.get("qoder-dev").defaultTag.hidden, true);
assert.equal(page.rowNodes.get("qoder-pat").sub.textContent, "pat@example.com");
assert.deepEqual(usageBodies, [], "collapsed accounts do not fetch quota on load");

const savedDeviceEmail = accounts[1].email;
delete accounts[1].email;
await page.queryUsage();
assert.equal(page.rowNodes.get("qoder-dev").sub.textContent, "浏览器授权");
accounts[1].email = savedDeviceEmail;
await page.queryUsage();

await page.openProvider("qoder-pat");
assert.equal(usageBodies.at(-1).source_id, "qoder-pat");
assert.equal(ids.get("usage-result").children.length, 1);
assert.match(text("usage-result"), /Monthly/);
assert.match(text("usage-result"), /40 \/ 100/);
assert.match(text("usage-result"), /credits/);
assert.match(text("usage-result"), /剩余 60/);
assert.match(text("usage-result"), /小时后重置/);
assert.equal(text("plan"), "Pro");
assert.equal(ids.get("plan").hidden, false);
assert.equal(ids.get("quota-policy").hidden, true);
assert.equal(text("account-status"), "已登录");
assert.equal(ids.get("notice").hidden, true);

// An exhausted pool and an exhausted envelope drive the notice and the reset.
const laterReset = new Date(Date.now() + 2 * 86400000);
usageFor["qoder-pat"] = () => ({
  status: "success",
  usage: {
    plan: "Pro",
    enterprise: false,
    exhausted: true,
    until_ms: laterReset.getTime(),
    pools: [
      { name: "Monthly", used: 100, total: 100, remaining: 0, unit: "credits", resets_at_ms: 0 },
      { name: "Bonus", used: 5, total: 20, remaining: 15, unit: "credits", resets_at_ms: Date.now() + 60_000 },
    ],
  },
});
await page.queryUsage();
assert.equal(ids.get("usage-result").children.length, 2);
assert.match(text("usage-result"), /已用尽/);
assert.match(ids.get("usage-result").children[0].className, /exhausted/);
assert.equal(
  text("quota-policy"),
  `整个额度包将于 ${expectedStamp(laterReset)} 重置。`,
);
assert.ok(text("notice-text").includes(expectedStamp(laterReset)), "the envelope reset drives the notice");
assert.match(text("notice-text"), /绑定模型不会自动切换账号/);

// A server-enforced cooldown must not be shortened by a quota-window hint.
const cooldownSeconds = Math.round(laterReset.getTime() / 1000) + 3600;
const cooldownStamp = expectedStamp(new Date(cooldownSeconds * 1000));
accounts[0].status = "cooling";
accounts[0].cooldown_until = cooldownSeconds;
usageFor["qoder-pat"] = () => ({
  status: "success",
  usage: {
    plan: "Pro",
    enterprise: false,
    exhausted: true,
    until_ms: 0,
    pools: [
      { name: "Monthly", used: 100, total: 100, remaining: 0, unit: "credits", resets_at_ms: Date.now() + 60_000 },
    ],
  },
});
await page.queryUsage();
assert.match(text("notice-text"), /额度已用尽/);
assert.ok(text("notice-text").includes(cooldownStamp), "the server cooldown wins over a pool hint");

// A cooling account with usable quota still says when it recovers.
usageFor["qoder-pat"] = () => ({
  status: "success",
  usage: {
    plan: "Pro",
    enterprise: false,
    exhausted: false,
    until_ms: 0,
    pools: [{ name: "Monthly", used: 10, total: 100, remaining: 90, unit: "credits", resets_at_ms: 0 }],
  },
});
await page.queryUsage();
assert.equal(text("account-status"), "冷却中");
assert.match(text("notice-text"), /额度冷却中/);
assert.ok(text("notice-text").includes(cooldownStamp));
delete accounts[0].cooldown_until;
accounts[0].status = "ready";

// An account with no pools and an enterprise envelope read differently.
await inspectProvider("qoder-dev");
assert.match(text("usage-result"), /暂无额度池数据/);
usageFor["qoder-dev"] = () => ({
  status: "success",
  usage: { plan: "Enterprise", enterprise: true, exhausted: false, until_ms: 0, pools: [] },
});
await page.queryUsage();
assert.match(text("usage-result"), /企业版额度/);
assert.equal(text("plan"), "Enterprise");

// A quota request rejected by the backend stays scoped to its own panel.
await inspectProvider("qoder-pat");
hooks["account/usage"] = (body) => {
  usageBodies.push(body);
  if (body.source_id === "qoder-pat") throw new Error("usage_failed");
  return defaults["account/usage"](body);
};
await page.queryUsage();
assert.match(text("usage-result"), /暂时无法获取额度/);
assert.equal(ids.get("page-error").hidden, true, "a quota failure is scoped to its own panel");
resetHooks();

// The statuses account/usage reports as payload data drive the badge.
hooks["account/usage"] = (body) => {
  usageBodies.push(body);
  if (body.source_id !== "qoder-pat") return defaults["account/usage"](body);
  return {
    status: "cooling",
    cooldown_until: cooldownSeconds,
    cooldown_reason: "rate_limited",
  };
};
await page.queryUsage();
assert.equal(text("account-status"), "冷却中");
assert.ok(text("notice-text").includes(cooldownStamp));

hooks["account/usage"] = (body) => {
  usageBodies.push(body);
  if (body.source_id !== "qoder-pat") return defaults["account/usage"](body);
  return { status: "reauth_required", account: {} };
};
await page.queryUsage();
assert.equal(text("account-status"), "需重新登录");
assert.match(text("notice-text"), /登录已过期/);
assert.match(text("providers"), /PAT account/, "an empty account object never blanks the row");

hooks["account/usage"] = (body) => {
  usageBodies.push(body);
  if (body.source_id !== "qoder-pat") return defaults["account/usage"](body);
  return { status: "invalid" };
};
await page.queryUsage();
assert.equal(text("account-status"), "凭据无效");
resetHooks();

// An identity change mid-lookup is refetched once, never painted stale.
let changedOnce = true;
hooks["account/usage"] = (body) => {
  if (body.source_id !== "qoder-pat") return defaults["account/usage"](body);
  usageBodies.push(body);
  if (changedOnce) {
    changedOnce = false;
    return { status: "account_changed", account: { ...accounts[0], account_revision: "pat-2" } };
  }
  return {
    status: "success",
    account: { ...accounts[0], account_revision: "pat-2" },
    usage: {
      plan: "Pro",
      enterprise: false,
      exhausted: false,
      until_ms: 0,
      pools: [{ name: "Monthly", used: 1, total: 100, remaining: 99, unit: "credits", resets_at_ms: 0 }],
    },
  };
};
const usageBeforeChanged = usageBodies.length;
await page.queryUsage();
assert.equal(usageBodies.length - usageBeforeChanged, 3, "the changed account is asked twice");
assert.match(text("usage-result"), /剩余 99/);
assert.equal(page.rowNodes.get("qoder-pat").panel.account.account_revision, "pat-2");
resetHooks();

// A signed-out account never spends a quota request.
accounts[0].status = "not_logged_in";
await page.queryUsage();
assert.match(text("usage-result"), /登录后可查看额度/);
accounts[0].status = "ready";

// ---------- PAT sign-in ----------

assert.equal(text("pat-manage"), "前往 qoder.com 创建或吊销令牌");
assert.match(text("pat-notice"), /删除任何包含令牌的聊天消息/);

page.openLogin();
assert.equal(text("instructions-title"), "新增账号");
assert.equal(ids.get("method-pat").getAttribute("aria-checked"), "true");
assert.equal(ids.get("method-device").getAttribute("aria-checked"), "false");
assert.ok(shown("pat-panel") && shown("login-name-field") && shown("login-method-field"));
assert.equal(shown("device-panel"), false);
assert.equal(text("start"), "登录");
assert.equal(ids.get("pat-input").value, "");

ids.get("login-name").value = "Work";
ids.get("pat-input").value = "pt-secret-token";
const patLogin = page.startPatLogin();
await tick();
assert.deepEqual({ ...patBodies.at(-1) }, { name: "Work", personal_token: "pt-secret-token" });
assert.equal(ids.get("pat-input").value, "", "the token leaves the field on submit");
await patLogin;
await settle();
assert.equal(text("status"), "账号已保存");
assert.match(text("status-detail"), /模型配置/);
assert.ok(shown("saved-provider"));
assert.equal(text("saved-name"), "Work");
assert.equal(text("saved-sub"), "new@example.com");
assert.equal(ids.get("error").hidden, true);
await click(ids.get("done"));
assert.equal(ids.get("login-dialog").open, false);

// A token that is not shaped like a Qoder PAT never reaches the server.
page.openLogin();
ids.get("pat-input").value = "not-a-token";
const patCallsBefore = patBodies.length;
await page.startPatLogin();
assert.equal(patBodies.length, patCallsBefore, "a malformed token is refused locally");
assert.match(text("error"), /Qoder 拒绝了该令牌/);
assert.equal(ids.get("pat-input").value, "");
assert.ok(shown("pat-panel"), "the form stays available for another try");

// A server code is translated; an unknown code is shown verbatim.
hooks["pat/login"] = () => {
  throw new Error("pat_refused");
};
page.openLogin();
ids.get("pat-input").value = "pt-refused";
await page.startPatLogin();
assert.match(text("error"), /Qoder 拒绝了该令牌/);
hooks["pat/login"] = () => {
  throw new Error("identity_unavailable");
};
page.openLogin();
ids.get("pat-input").value = "pt-unknown-identity";
await page.startPatLogin();
assert.match(text("error"), /Qoder 未返回该令牌对应的账号/);
hooks["pat/login"] = () => {
  throw new Error("Gateway unavailable");
};
page.openLogin();
ids.get("pat-input").value = "pt-gateway";
await page.startPatLogin();
assert.equal(text("error"), "Gateway unavailable");
resetHooks();
await page.closeLogin();
assert.equal(ids.get("login-dialog").open, false);

// Re-signing in an existing account sends only its ID and the token.
page.openLogin("qoder-pat");
assert.equal(text("instructions-title"), "重新登录");
assert.equal(ids.get("login-name-field").hidden, true, "a renewal never renames the account");
assert.equal(ids.get("method-pat").getAttribute("aria-checked"), "true");
ids.get("pat-input").value = "pt-renew";
const patRenewal = page.startPatLogin();
await tick();
assert.deepEqual({ ...patBodies.at(-1) }, { source_id: "qoder-pat", personal_token: "pt-renew" });
await patRenewal;
await settle();
assert.equal(text("status-detail"), "登录凭据已更新。");
await page.closeLogin();
assert.equal(ids.get("login-dialog").open, false);

// ---------- Device sign-in ----------

page.openLogin();
assert.equal(ids.get("method-pat").getAttribute("aria-checked"), "true");
const methodThumb = ids.get("login-methods").children[0];
assert.equal(methodThumb.style.transform, "translate(1px, 1px)");
const methodKey = (target, key) =>
  ids.get("login-methods").handlers.keydown({ key, target, preventDefault() {} });
methodKey(ids.get("method-pat"), "ArrowLeft");
assert.equal(ids.get("method-device").getAttribute("aria-checked"), "true");
assert.equal(document.activeElement, ids.get("method-device"), "the arrows select and wrap");
methodKey(ids.get("method-device"), "ArrowRight");
assert.equal(ids.get("method-pat").getAttribute("aria-checked"), "true");
await click(ids.get("method-device"));
assert.equal(ids.get("method-device").getAttribute("aria-checked"), "true");
assert.equal(methodThumb.style.transform, "translate(121px, 1px)", "the thumb follows the checked option");
assert.equal(shown("pat-panel"), false);
assert.equal(text("start"), "开始浏览器登录");
ids.get("login-name").value = "   ";
const deviceLogin = page.startDeviceLogin();
await tick();
assert.deepEqual({ ...startBodies.at(-1) }, {}, "an empty name lets the server choose one");
assert.equal(opened.at(-1).url, "https://qoder.com/device?nonce=abc");
assert.equal(opened.at(-1).target, "_blank");
assert.match(opened.at(-1).features, /noopener/);
assert.ok(shown("device-panel"));
assert.equal(ids.get("verify-url").value, "https://qoder.com/device?nonce=abc");
assert.equal(ids.get("open-verify").getAttribute("href"), "https://qoder.com/device?nonce=abc");
assert.equal(text("open-verify"), "打开授权页面");
assert.equal(text("device-hint"), "在新标签页打开链接并确认授权，本页会自动等待 Qoder 返回结果。");
assert.match(text("status"), /等待授权/);
assert.equal(ids.get("status-dots").hidden, false);
assert.ok(shown("cancel") && !shown("start") && !shown("done"));
assert.equal(ids.get("method-pat").disabled, true, "the method cannot change mid-session");
assert.deepEqual({ ...pollBodies.at(-1) }, { session_id: "session-1" });

// Copying the authorization link reports what was copied.
await ids.get("copy-url").handlers.click();
await tick();
assert.equal(copyCommands.at(-1), "https://qoder.com/device?nonce=abc");
assert.equal(text("copy-url"), "已复制");
assert.equal(text("copy-status"), "授权链接已复制。");
execCopyResult = false;
clipboardResult = "resolve";
await ids.get("copy-url").handlers.click();
await tick();
assert.equal(clipboardWrites.at(-1), "https://qoder.com/device?nonce=abc");
clipboardResult = "reject";
await ids.get("copy-url").handlers.click();
await tick();
assert.match(text("copy-status"), /复制失败/);
assert.equal(ids.get("verify-url").selected, true);
execCopyResult = true;

// A `starting` status from the server keeps the dialog waiting.
pollResolve({ status: "starting" });
await deviceLogin;
assert.match(text("status"), /等待授权/);
let poll = page.poll("session-1", 2);
pollResolve({ status: "pending" });
await poll;
assert.match(text("status"), /等待授权/);

// A transient transport failure keeps the session and says it is retrying.
poll = page.poll("session-1", 2);
pollReject(new Error("Network unavailable"));
await poll;
assert.ok(shown("device-panel"));
assert.match(text("status"), /连接中断，正在重试/);

// Saving removes the link and the cancel action and holds the dialog open.
poll = page.poll("session-1", 2);
pollResolve({ status: "saving" });
await poll;
assert.match(text("status"), /已授权，正在保存账号/);
assert.equal(shown("device-panel"), false);
assert.equal(shown("cancel") || shown("start") || shown("done"), false);
assert.equal(ids.get("close-login").disabled, true);
const cancelsBeforeSaving = cancelBodies.length;
await page.closeLogin();
assert.equal(ids.get("login-dialog").open, true);
assert.equal(cancelBodies.length, cancelsBeforeSaving, "a known saving session is never cancelled");

// Repeated failures while saving offer a status retry on the same session.
for (let attempt = 0; attempt < 5; attempt += 1) {
  poll = page.poll("session-1", 2);
  pollReject(new Error("Network unavailable"));
  await poll;
}
assert.match(text("error"), /Network unavailable/);
assert.equal(shown("device-panel") || shown("cancel"), false);
assert.equal(shown("start"), true);
assert.equal(text("start"), "重试查询");
cancelResponse = Promise.reject(new Error("login_saving"));
await page.closeLogin();
assert.equal(ids.get("login-dialog").open, true);
assert.match(text("error"), /已授权，正在保存账号，请稍候/);
const startsBeforeRetry = startBodies.length;
const cancelsBeforeRetry = cancelBodies.length;
const statusRetry = page.submitLogin();
await tick();
assert.equal(startBodies.length, startsBeforeRetry, "a retry never starts a new login");
assert.equal(cancelBodies.length, cancelsBeforeRetry, "a retry never cancels");
pollReject(new Error("Still offline"));
await statusRetry;
assert.equal(ids.get("error").hidden, true, "a retry resets the poll failure budget");
cancelResponse = null;

// Success refreshes the list and shows the saved account from that list.
poll = page.poll("session-1", 2);
pollResolve({ status: "success", source_id: "qoder-dev" });
await poll;
await settle();
assert.equal(text("status"), "账号已保存");
assert.ok(shown("done") && !shown("start") && !shown("cancel"));
assert.equal(ids.get("close-login").disabled, false);
assert.ok(shown("saved-provider"));
assert.equal(text("saved-name"), "Device account");
await click(ids.get("done"));
assert.equal(ids.get("login-dialog").open, false);

// An expired authorization offers another attempt; a server error is translated.
page.openLogin();
await click(ids.get("method-device"));
let waiting = page.startDeviceLogin();
await tick();
pollResolve({ status: "timeout" });
await waiting;
assert.equal(text("status"), "授权请求已过期");
assert.equal(text("start"), "重新登录");
assert.ok(shown("start") && !shown("cancel") && !shown("device-panel"));
assert.equal(ids.get("error").hidden, true);

waiting = page.startDeviceLogin();
await tick();
pollResolve({ status: "error", error: "network_error" });
await waiting;
assert.match(text("error"), /无法连接 Qoder/);
assert.equal(text("start"), "重新登录");

// A missing session is terminal and refreshes the list.
const listsBeforeExpiry = listCalls();
page.openLogin();
await click(ids.get("method-device"));
waiting = page.startDeviceLogin();
await tick();
pollResolve({ status: "expired" });
await waiting;
await settle();
assert.match(text("status"), /登录会话已失效/);
assert.equal(ids.get("error").hidden, true, "an expired session is not reported as a failure");
assert.ok(listCalls() > listsBeforeExpiry, "an expired session refreshes the account list");
await page.closeLogin();
assert.equal(ids.get("login-dialog").open, false);

// Cancelling ends the session.
page.openLogin();
await click(ids.get("method-device"));
waiting = page.startDeviceLogin();
await tick();
cancelResponse = { status: "cancelled" };
await page.cancelLogin();
assert.equal(text("status"), "已取消登录");
assert.equal(shown("cancel"), false);
cancelResponse = null;
await page.closeLogin();
assert.equal(ids.get("login-dialog").open, false);

// An unsafe authorization URL is never displayed, linked or opened.
for (const unsafe of [
  "javascript:alert(1)",
  "https://evil.example/device?nonce=abc",
  "https://qoder.com.evil.example/device",
  "http://qoder.com/device",
]) {
  hooks["device/start"] = (body) => {
    startBodies.push(body);
    return { status: "pending", session_id: "session-2", authorize_url: unsafe };
  };
  page.openLogin();
  await click(ids.get("method-device"));
  waiting = page.startDeviceLogin();
  await tick();
  assert.equal(ids.get("verify-url").value, "", unsafe);
  assert.equal(shown("verify-row"), false, unsafe);
  assert.equal(ids.get("open-verify").hidden, true, unsafe);
  assert.equal(ids.get("open-verify").getAttribute("href"), null, unsafe);
  assert.equal(
    opened.at(-1).url,
    "https://qoder.com/device?nonce=abc",
    `no unsafe tab is opened for ${unsafe}`,
  );
  cancelResponse = { status: "cancelled" };
  await page.cancelLogin();
  cancelResponse = null;
  resetHooks();
  await page.closeLogin();
}

// A rejected start request is recoverable from the same form.
hooks["device/start"] = () => ({ status: "error", message: "login_sessions_full" });
page.openLogin();
await click(ids.get("method-device"));
await page.startDeviceLogin();
assert.match(text("error"), /同时进行的登录过多/);
assert.equal(ids.get("start").disabled, false);
resetHooks();
await page.closeLogin();
assert.equal(ids.get("login-dialog").open, false);

// ---------- Settings dialog ----------

await page.queryUsage();
assert.equal(gearFor("PAT account").getAttribute("aria-label"), "设置 PAT account");
assert.equal(gearFor("Device account").getAttribute("aria-haspopup"), "dialog");
assert.ok(
  rowFor("Device account").children.every((child) => child.tag === "button"),
  "row controls are sibling buttons",
);

await openSettingsFor("Device account");
assert.equal(text("settings-title"), "Device account");
assert.equal(nameInput.value, "Device account");
assert.equal(document.activeElement, nameInput, "the name field takes initial focus");
assert.equal(saveButton.disabled, true, "an untouched draft cannot be saved");
assert.equal(text("settings-kicker"), "账号设置");

// Confirming an IME candidate must not save an unfinished account name.
typeName("gongzuo");
nameInput.handlers.keydown({ key: "Enter", isComposing: true, keyCode: 13 });
nameInput.handlers.keydown({ key: "Enter", isComposing: false, keyCode: 229 });
assert.equal(updateBodies.length, 0);
typeName("  工作  ");
nameInput.handlers.keydown({ key: "Enter", isComposing: false, keyCode: 13 });
await tick();
await tick();
assert.deepEqual({ ...updateBodies.at(-1) }, { source_id: "qoder-dev", name: "工作" });
assert.equal(settingsBox.open, false);
assert.equal(document.activeElement, gearFor("工作"), "focus returns to the row's gear");
document.activeElement = null;

// Routing mode is per account and only the changed field is sent.
await openSettingsFor("工作");
await click(ids.get("settings-routing-auto"));
assert.equal(ids.get("settings-routing-auto").getAttribute("aria-checked"), "true");
assert.match(text("settings-routing-help"), /优先使用此账号.*其他可用账号.*开始输出后不再切换/);
await click(ids.get("settings-routing-fixed"));
assert.equal(saveButton.disabled, true, "returning to the starting values is not a change");
await click(ids.get("settings-routing-auto"));
await click(saveButton);
assert.deepEqual({ ...updateBodies.at(-1) }, { source_id: "qoder-dev", routing_mode: "auto" });
assert.equal(settingsBox.open, false);
assert.match(visibleText(rowFor("工作")), /自动回退/);
assert.doesNotMatch(visibleText(rowFor("PAT account")), /自动回退/);

// The exhausted notice follows the confirmed routing mode.
usageFor["qoder-dev"] = () => ({
  status: "success",
  usage: {
    plan: "Free",
    enterprise: false,
    exhausted: true,
    until_ms: laterReset.getTime(),
    pools: [{ name: "Daily", used: 10, total: 10, remaining: 0, unit: "credits", resets_at_ms: 0 }],
  },
});
await inspectProvider("qoder-dev");
assert.match(text("notice-text"), /已开启自动回退/);

// The enable switch sends only `enabled` and locks while saving.
const held = deferred();
hooks["providers/update"] = (body) => {
  updateBodies.push(body);
  return held.promise;
};
await click(switchFor("工作"));
await click(switchFor("工作"));
assert.deepEqual({ ...updateBodies.at(-1) }, { source_id: "qoder-dev", enabled: false });
assert.equal(switchFor("工作").disabled, true);
assert.equal(switchFor("工作").getAttribute("aria-busy"), "true");
assert.equal(switchFor("工作").getAttribute("aria-checked"), "false");
assert.equal(switchFor("PAT account").disabled, false, "other accounts stay independent");
accounts[1].enabled = false;
held.resolve({ status: "success", provider: { ...accounts[1] } });
await tick();
await tick();
assert.equal(switchFor("工作").getAttribute("aria-checked"), "false");
assert.equal(switchFor("工作").disabled, false);
resetHooks();

// A rejected save keeps the previous state, translates the code and reloads.
hooks["providers/update"] = () => {
  throw new Error("invalid_name");
};
const listsBeforeFailure = listCalls();
await click(switchFor("工作"));
await tick();
await tick();
assert.equal(ids.get("save-error").hidden, false);
assert.match(text("save-error"), /保存「工作」失败.*名称需为 1–80 个字符/);
assert.equal(listCalls(), listsBeforeFailure + 1, "a failed save reloads the list");
resetHooks();
await click(switchFor("工作"));
assert.equal(ids.get("save-error").hidden, true, "a later success clears the error");

// Removing needs a second click, and the backend's codes stay readable.
const removeButton = ids.get("settings-remove");
await openSettingsFor("工作");
typeName("Kept draft");
await click(removeButton);
assert.equal(deleteBodies.length, 0);
assert.match(text("settings-remove"), /确认移除/);
assert.match(text("settings-remove-hint"), /再次点击即永久删除/);
await click(ids.get("settings-remove-keep"));
assert.match(text("settings-remove"), /^移除$/);
assert.equal(nameInput.value, "Kept draft");
hooks["providers/delete"] = (body) => {
  deleteBodies.push(body);
  throw new Error("account_in_use");
};
await click(removeButton);
await click(removeButton);
await tick();
await tick();
assert.deepEqual({ ...deleteBodies.at(-1) }, { source_id: "qoder-dev" });
assert.equal(settingsBox.open, true);
assert.match(text("settings-error"), /移除「工作」失败.*请先更换默认账号/);
assert.equal(nameInput.value, "Kept draft", "a failed removal keeps the draft");
assert.ok(rowFor("工作"));
hooks["providers/delete"] = (body) => {
  deleteBodies.push(body);
  throw new Error("account_has_models");
};
await click(removeButton);
await click(removeButton);
await tick();
await tick();
assert.match(text("settings-error"), /移除「工作」失败.*请先解除此账号的模型绑定/);
resetHooks();
await click(removeButton);
assert.match(text("settings-remove"), /确认移除/);
escape();
await tick();
assert.equal(settingsBox.open, true, "Escape first backs out of an armed removal");
assert.match(text("settings-remove"), /^移除$/);
await click(ids.get("settings-cancel"));
assert.equal(settingsBox.open, false);

// The default account is an immediate action with its own failure recovery.
await openSettingsFor("工作");
assert.equal(shown("settings-default-section"), true);
assert.equal(ids.get("settings-default").disabled, false);
hooks["routing/update"] = () => {
  throw new Error("default rejected");
};
await click(ids.get("settings-default"));
assert.match(text("settings-error"), /default rejected/);
assert.equal(routing.default_account_id, "qoder-pat");
resetHooks();
await click(ids.get("settings-default"));
assert.equal(routing.default_account_id, "qoder-dev");
assert.equal(page.rowNodes.get("qoder-dev").defaultTag.hidden, false);
assert.equal(page.rowNodes.get("qoder-pat").defaultTag.hidden, true);
assert.equal(shown("settings-default"), false);
assert.equal(shown("settings-default-status"), true);
assert.equal(text("settings-default-status-text"), "当前默认账号");

// Re-signing in from settings suspends the dialog, targets its account,
// keeps a disabled account disabled and brings the draft back.
await click(ids.get("settings-cancel"));
// Disable the account first: a renewal must not silently re-enable it.
await click(switchFor("工作"));
await tick();
await tick();
assert.equal(switchFor("工作").getAttribute("aria-checked"), "false");
await openSettingsFor("工作");
typeName("Unsaved draft");
await click(ids.get("settings-routing-fixed"));
const updatesBeforeRenew = updateBodies.length;
await click(ids.get("settings-reauth"));
assert.equal(settingsBox.open, false, "only one modal is open at a time");
assert.equal(ids.get("login-dialog").open, true);
assert.equal(text("instructions-title"), "重新登录");
assert.equal(
  ids.get("method-device").getAttribute("aria-checked"),
  "true",
  "a renewal reuses the account's method",
);
const deviceRenewal = page.startDeviceLogin();
await tick();
assert.deepEqual({ ...startBodies.at(-1) }, { source_id: "qoder-dev" });
pollResolve({ status: "success", source_id: "qoder-dev" });
await deviceRenewal;
await settle();
await page.closeLogin();
assert.equal(ids.get("login-dialog").open, false);
assert.equal(settingsBox.open, true, "settings return after the login dialog closes");
assert.equal(text("settings-title"), "工作");
assert.equal(nameInput.value, "Unsaved draft");
assert.equal(ids.get("settings-routing-fixed").getAttribute("aria-checked"), "true");
assert.equal(saveButton.disabled, false);
assert.equal(document.activeElement, ids.get("settings-reauth"));
assert.equal(updateBodies.length, updatesBeforeRenew, "renewing never saves the draft");
assert.equal(
  switchFor("工作").getAttribute("aria-checked"),
  "false",
  "renewing never enables a disabled account",
);
await click(ids.get("settings-cancel"));

// An account that disappears while edited ends the session without a write.
let hideDevice = true;
hooks["providers/list"] = () => ({
  providers: accounts
    .filter((account) => account.id !== "qoder-dev" || !hideDevice)
    .map((account) => ({ ...account })),
  routing: structuredClone(routing),
});
const updatesBeforeGone = updateBodies.length;
await openSettingsFor("工作");
typeName("Orphan");
await page.queryUsage();
assert.equal(settingsBox.open, false);
assert.match(text("page-error"), /该账号已不存在/);
assert.equal(document.activeElement, ids.get("add-provider"));
assert.equal(updateBodies.length, updatesBeforeGone);
hideDevice = false;
resetHooks();
await page.queryUsage();

// ---------- Per-model account bindings ----------

assert.equal(shown("bindings-section"), true);
assert.match(text("bindings-title"), /模型账号绑定/);
const binding = page.bindingNodes.get("qoder/qmodel_a");
assert.equal(binding.id.textContent, "qoder/qmodel_a");
assert.equal(binding.select.value, "qoder-dev");
assert.equal(binding.select.children.length, accounts.length + 1, "one blank option plus every account");

binding.select.value = "qoder-pat";
binding.select.handlers.change();
await tick();
await tick();
assert.deepEqual({ ...routingBodies.at(-1) }, { account_id: "qoder-pat", model_id: "qoder/qmodel_a" });
assert.equal(binding.select.value, "qoder-pat");

binding.select.value = "";
binding.select.handlers.change();
await tick();
await tick();
assert.deepEqual({ ...routingBodies.at(-1) }, { account_id: null, model_id: "qoder/qmodel_a" });
assert.equal(binding.select.value, "", "an unbound model uses the default account");

// A rejected binding translates the code and reloads the server state.
hooks["routing/update"] = () => {
  throw new Error("model_not_found");
};
const listsBeforeBinding = listCalls();
binding.select.value = "qoder-dev";
binding.select.handlers.change();
await tick();
await tick();
assert.match(text("save-error"), /绑定「qoder\/qmodel_a」失败.*该模型不存在/);
assert.equal(listCalls(), listsBeforeBinding + 1);
assert.equal(binding.select.value, "", "an ambiguous outcome snaps back to the server state");
resetHooks();

// ---------- Model catalogue ----------

assert.equal(ids.get("models-load").disabled, false);
assert.equal(text("models-load"), "获取模型");

ids.get("models-account").value = "qoder-dev";
await page.loadModels();
assert.deepEqual({ ...modelsBodies.at(-1) }, { source_id: "qoder-dev" });
const table = ids.get("models-result").children[0];
assert.equal(table.tag, "table");
assert.deepEqual(
  table.children[0].children[0].children.map((cell) => cell.textContent),
  ["模型 ID", "名称", "价格", "输入 / 输出 Token"],
);
const modelRows = table.children[1].children;
assert.equal(modelRows.length, 2);
assert.match(modelRows[0].textContent, /qoder\/qmodel_a/);
assert.match(modelRows[0].textContent, /Qoder A/);
assert.match(modelRows[0].textContent, /x1\.00 credits/);
assert.match(modelRows[0].textContent, /200,000 \/ 8,192/);
assert.match(modelRows[0].textContent, /默认/);
assert.match(modelRows[1].textContent, /推理/);
assert.doesNotMatch(modelRows[1].textContent, /默认/);

const copyIdButton = modelRows[0].children[0].children[0];
assert.equal(copyIdButton.getAttribute("aria-label"), "复制 ID qoder/qmodel_a");
await copyIdButton.handlers.click();
await tick();
assert.equal(copyCommands.at(-1), "qoder/qmodel_a");
assert.equal(copyIdButton.getAttribute("data-state"), "copied");

// An unrelated background refresh must not wipe the catalogue or its labels.
await page.queryUsage();
assert.equal(ids.get("models-result").children[0], table, "the catalogue table is preserved");
assert.equal(copyIdButton.getAttribute("data-state"), "copied");

hooks["models/list"] = (body) => {
  modelsBodies.push(body);
  throw new Error("models_failed");
};
await page.loadModels();
assert.equal(ids.get("models-error").hidden, false);
assert.match(text("models-error"), /无法获取 Qoder 模型列表/);
assert.equal(ids.get("models-result").children.length, 0);
hooks["models/list"] = (body) => {
  modelsBodies.push(body);
  return { status: "success", models: [] };
};
await page.loadModels();
assert.equal(ids.get("models-error").hidden, true);
assert.match(text("models-result"), /Qoder 未返回该账号可用的模型/);
resetHooks();

// With no accounts at all the page is the empty state and its two methods.
const savedAccounts = accounts.splice(0, accounts.length);
routing = { default_account_id: "", models: [] };
await page.queryUsage();
assert.equal(shown("empty-state"), true);
assert.equal(shown("add-provider"), false);
assert.equal(shown("models-section"), false);
assert.equal(shown("bindings-section"), false);
await click(ids.get("empty-device"));
assert.equal(ids.get("login-dialog").open, true);
assert.equal(ids.get("method-device").getAttribute("aria-checked"), "true");
await page.closeLogin();
accounts.push(...savedAccounts);
routing = { default_account_id: "qoder-pat", models: [{ id: "qoder/qmodel_a", account_id: null }] };
await page.queryUsage();
assert.equal(shown("empty-state"), false);
assert.equal(shown("add-provider"), true);

// ---------- Locale handling ----------

contextHandler({ locale: "en-US" });
assert.equal(document.documentElement.lang, "en-US");
assert.equal(document.title, "Qoder accounts");
assert.equal(text("title"), "Qoder accounts");
assert.equal(text("models-load"), "Load models");
assert.equal(ids.get("usage").getAttribute("aria-label"), "Refresh status");
assert.equal(ids.get("providers").getAttribute("aria-label"), "Qoder accounts");
contextHandler({ locale: "ru-RU" });
assert.equal(document.documentElement.lang, "ru-RU");
assert.equal(text("title"), "Аккаунты Qoder");
assert.equal(text("models-load"), "Загрузить модели");
contextHandler({ locale: "ja-JP" });
assert.equal(document.documentElement.lang, "ja-JP");
assert.equal(text("title"), "Qoder アカウント");
assert.equal(text("models-load"), "モデルを取得");
contextHandler({ locale: "zh-CN" });
assert.equal(document.documentElement.lang, "zh-CN");
assert.equal(text("title"), "Qoder 账号");

for (const [locale, key, title] of [
  ["zh-CN", "zh", "Qoder 账号"],
  ["en-US", "en", "Qoder accounts"],
  ["ru-RU", "ru", "Аккаунты Qoder"],
  ["ja-JP", "ja", "Qoder アカウント"],
]) {
  initialLocale = locale;
  const localized = await boot();
  assert.equal(document.documentElement.lang, locale);
  assert.equal(document.title, localized.strings[key].title);
  assert.equal(text("title"), title);
  assert.equal(text("empty-title"), localized.strings[key].emptyTitle);
  assert.equal(text("pat-notice"), localized.strings[key].patNotice);
  assert.equal(ids.get("models-load").getAttribute("aria-busy"), "false");
  assert.equal(ids.get("usage").getAttribute("aria-label"), localized.strings[key].refresh);
  const date = new Date(2030, 9, 22, 14, 13);
  assert.equal(
    localized.formatAbsolute(date.getTime() / 1000),
    date.toLocaleDateString(locale, { month: "short", day: "numeric" }) +
      " " +
      date.toLocaleTimeString(locale, { hour: "2-digit", minute: "2-digit", hour12: false }),
  );
  assert.equal(
    localized.formatRelative(Date.now() / 1000 + 7200),
    localized.strings[key].resetIn(2, "h"),
  );
}
initialLocale = "zh-CN";
assert.equal(page.resolveLanguage("RU_ru"), "ru");
assert.equal(page.resolveLanguage("ja"), "ja");
assert.equal(page.resolveLanguage("en-GB"), "en");
assert.equal(page.resolveLanguage("fr-FR"), "en");
assert.equal(page.resolveLanguage("__proto__"), "en");

// ---------- AstrBot plugin translations ----------

// AstrBot shows these in the plugin list and settings; the dashboard locale
// picks the file. Keep them in step with metadata.yaml, the settings schema
// and the page dictionary.
const schema = JSON.parse(read("_conf_schema.json"));
const metadata = Object.fromEntries(
  read("metadata.yaml")
    .split("\n")
    .map((line) => line.match(/^([a-z_]+):\s*(.*?)\s*(?:#.*)?$/))
    .filter(Boolean)
    .map((match) => [match[1], match[2]]),
);
const pageLocales = { "zh-CN": "zh", "en-US": "en", "ru-RU": "ru", "ja-JP": "ja" };
for (const [locale, key] of Object.entries(pageLocales)) {
  const native = JSON.parse(read(`.astrbot-plugin/i18n/${locale}.json`));
  assert.equal(native.pages.providers.title, page.strings[key].title, `${locale} page title`);
  assert.ok(native.pages.providers.description, `${locale} page description`);
  for (const field of ["display_name", "short_desc", "desc"]) {
    assert.ok(native.metadata[field], `${locale} metadata.${field}`);
  }
  assert.ok(native.config.chat_language.description, `${locale} chat_language description`);
  assert.ok(native.config.chat_language.hint, `${locale} chat_language hint`);
  assert.equal(
    native.config.chat_language.labels.length,
    schema.chat_language.options.length,
    `${locale} chat_language labels match schema option count`,
  );
  if (locale === "zh-CN") {
    // The default locale must not drift from the untranslated sources.
    assert.deepEqual(native.metadata, {
      display_name: metadata.display_name,
      short_desc: metadata.short_desc,
      desc: metadata.desc,
    });
    assert.equal(native.config.chat_language.description, schema.chat_language.description);
    assert.equal(native.config.chat_language.hint, schema.chat_language.hint);
    assert.deepEqual(native.config.chat_language.labels, schema.chat_language.labels);
  }
}

// ---------- Independent panels and the bounded queue ----------

const many = Array.from({ length: 6 }, (_, index) => ({
  id: `p${index}`,
  name: `Provider ${index}`,
  status: "ready",
  credential_mode: index % 2 ? "device" : "pat",
  enabled: true,
  routing_mode: "fixed",
  account_revision: `revision-${index}`,
}));
let fixtures = many;
let quotaGate = null;
let liveRequests = 0;
let peakRequests = 0;
const quotaCalls = [];
hooks["providers/list"] = () => ({
  providers: fixtures.map((fixture) => ({ ...fixture })),
  routing: { default_account_id: fixtures[0].id, models: [] },
});
hooks["account/usage"] = async (body) => {
  quotaCalls.push(body.source_id);
  const snapshot = { ...fixtures.find((fixture) => fixture.id === body.source_id) };
  const gate = quotaGate;
  const used = Number(body.source_id.slice(1)) * 10;
  ++liveRequests;
  peakRequests = Math.max(peakRequests, liveRequests);
  try {
    if (gate) await gate.promise;
    return {
      status: "success",
      account: snapshot,
      usage: {
        plan: "Pro",
        enterprise: false,
        exhausted: false,
        until_ms: 0,
        pools: [
          {
            name: "Monthly",
            used,
            total: 100,
            remaining: 100 - used,
            unit: "credits",
            resets_at_ms: 0,
          },
        ],
      },
    };
  } finally {
    --liveRequests;
  }
};
const multi = await boot();
const panelFor = (id) => multi.rowNodes.get(id).panel;
const rowMain = (id) => multi.rowNodes.get(id).main;
assert.deepEqual(quotaCalls, [], "collapsed accounts do not fetch quota on page load");
const controlIds = [...multi.rowNodes.values()].map(({ main }) =>
  main.getAttribute("aria-controls"),
);
assert.equal(new Set(controlIds).size, 6, "each row controls a distinct panel");
await click(rowMain("p1"));
assert.deepEqual(quotaCalls, ["p1"]);
await click(rowMain("p0"));
assert.equal(panelFor("p0").detail.hidden, false);
assert.equal(panelFor("p1").detail.hidden, false);
assert.match(panelFor("p0").usageResult.textContent, /剩余 100/);
assert.match(panelFor("p1").usageResult.textContent, /剩余 90/);
await click(rowMain("p0"));
quotaCalls.length = 0;
await multi.queryUsage();
assert.deepEqual(quotaCalls, ["p1"], "a refresh skips collapsed accounts");
assert.equal(panelFor("p0").detail.hidden, true);

quotaGate = deferred();
peakRequests = 0;
quotaCalls.length = 0;
const refreshMany = multi.queryUsage();
await tick();
const openings = ["p2", "p3", "p4", "p5"].map((id) => multi.selectProvider(id));
await tick();
assert.equal(liveRequests, 3, "overlapping refreshes and row clicks stay bounded");
const manyGate = quotaGate;
quotaGate = null;
await multi.selectProvider("p4");
manyGate.resolve();
await Promise.all([refreshMany, ...openings]);
assert.equal(peakRequests, 3);
assert.ok(!quotaCalls.includes("p4"), "a collapsed queued panel does not fetch");
assert.equal(panelFor("p4").detail.hidden, true);

// A late reply cannot resurrect an account removed in the meantime.
quotaGate = deferred();
const beforeRemoval = multi.queryUsage();
await tick();
fixtures = fixtures.filter((fixture) => fixture.id !== "p1");
const removalGate = quotaGate;
quotaGate = null;
await multi.loadProviders();
assert.equal(multi.rowNodes.has("p1"), false);
removalGate.resolve();
await beforeRemoval;
assert.equal(multi.rowNodes.has("p1"), false, "a late result cannot resurrect a removed account");
assert.equal(panelFor("p5").detail.hidden, false);
resetHooks();
fixtures = many;

// ---------- Translation completeness ----------

const shape = (object) =>
  Object.fromEntries(
    Object.entries(object)
      .sort()
      .map(([key, value]) => [key, typeof value === "object" ? shape(value) : typeof value]),
  );
for (const [key, dictionary] of Object.entries(page.strings)) {
  assert.deepEqual(shape(dictionary), shape(page.strings.en), `${key} matches the English shape`);
  const checkText = (object) => {
    for (const value of Object.values(object)) {
      if (typeof value === "object") checkText(value);
      else if (typeof value === "string") assert.ok(value.trim(), `${key} has no blank string`);
      else assert.equal(typeof value("Example", "h"), "string");
    }
  };
  checkText(dictionary);
}

// ---------- Backend contract coverage ----------

const pyFiles = [];
const walk = (directory) => {
  for (const entry of readdirSync(directory, { withFileTypes: true })) {
    if (entry.name === "__pycache__") continue;
    const path = join(directory, entry.name);
    if (entry.isDirectory()) walk(path);
    else if (entry.name.endsWith(".py")) pyFiles.push(path);
  }
};
walk(join(repoRoot, "src"));

const codePatterns = [
  /\bcode\s*=\s*"([a-z][a-z0-9_]*)"/g,
  /_error_response\(\s*"([a-z][a-z0-9_]*)"/g,
  /return\s+"([a-z][a-z0-9_]*)",\s*\d{3}/g,
  /session\.error\s*=\s*"([a-z][a-z0-9_]*)"/g,
];
// Helpers that report a bare code instead of an HTTP response.
const functionBody = (relative, name) => {
  const contents = read(relative);
  const start = contents.indexOf(`def ${name}(`);
  assert.ok(start > 0, `${relative} defines ${name}`);
  const end = contents.indexOf("\ndef ", start + 10);
  return contents.slice(start, end > 0 ? end : contents.length);
};
const codes = new Set();
for (const file of pyFiles) {
  const contents = readFileSync(file, "utf8");
  for (const pattern of codePatterns)
    for (const match of contents.matchAll(pattern)) codes.add(match[1]);
}
for (const [relative, name] of [
  ["src/web_api.py", "_login_request_error"],
  ["src/web_api.py", "_login_failure_code"],
  ["src/login.py", "login_error_code"],
]) {
  const body = functionBody(relative, name);
  for (const match of body.matchAll(/return\s+"([a-z][a-z0-9_]*)"/g)) codes.add(match[1]);
  for (const match of body.matchAll(/return\s+\(\s*"([a-z][a-z0-9_]*)"/g)) codes.add(match[1]);
}

for (const expected of [
  "session_identity_unavailable",
  "api_key_not_allowed",
  "incompatible_astrbot",
  "invalid_request",
  "invalid_name",
  "invalid_source",
  "invalid_credentials",
  "credential_error",
  "not_logged_in",
  "reauth_required",
  "refresh_failed",
  "cooling",
  "provider_not_found",
  "provider_exists",
  "provider_disabled",
  "model_not_found",
  "migration_pending",
  "account_in_use",
  "account_has_models",
  "save_failed",
  "configuration_unavailable",
  "pat_refused",
  "identity_unavailable",
  "network_error",
  "login_failed",
  "login_expired",
  "login_saving",
  "login_starting",
  "login_in_use",
  "login_sessions_full",
  "login_sessions_full_user",
  "usage_failed",
  "models_failed",
])
  assert.ok(codes.has(expected), `the backend can return ${expected}`);
for (const code of codes)
  for (const [key, dictionary] of Object.entries(page.strings)) {
    assert.ok(Object.hasOwn(dictionary.errors, code), `${key} translates the error code ${code}`);
    assert.ok(dictionary.errors[code].trim());
  }

const states = new Set();
for (const file of pyFiles)
  for (const match of readFileSync(file, "utf8").matchAll(/CredentialStatus\(\s*"([a-z][a-z0-9_]*)"/g))
    states.add(match[1]);
for (const expected of [
  "ready",
  "refreshing",
  "cooling",
  "degraded",
  "reauth_required",
  "not_logged_in",
  "invalid",
])
  assert.ok(states.has(expected), `the coordinator can report ${expected}`);
for (const state of states)
  for (const [key, dictionary] of Object.entries(page.strings)) {
    assert.ok(Object.hasOwn(dictionary.states, state), `${key} names the ${state} state`);
    assert.ok(Object.hasOwn(dictionary.details, state), `${key} explains the ${state} state`);
  }

// Statuses the endpoints report as payload data, not as HTTP errors.
for (const value of [
  "pending",
  "saving",
  "success",
  "error",
  "timeout",
  "expired",
  "cancelled",
  "account_changed",
  "cooling",
  "reauth_required",
  "invalid",
])
  assert.ok(appSource.includes(`"${value}"`), `app.js handles the ${value} status`);

// The bridge global the dashboard actually injects.
const viewBridgeWindow = {
  AstrBotPluginView: bridge,
  devicePixelRatio: 1,
  matchMedia: () => ({ matches: false }),
  setInterval() {},
  setTimeout() {
    return 1;
  },
  clearTimeout() {},
  open: () => ({}),
};
const viewBridgePage = await boot({ window: viewBridgeWindow });
assert.equal(viewBridgePage.rowNodes.size, accounts.length);

console.log(
  "View regressions passed: account list and quota pools, PAT and device sign-in, " +
    "settings dialog drafts, default account, per-model bindings, model catalogue, " +
    "locales, independent panels, translation completeness and backend code coverage.",
);
