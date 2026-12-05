/* Phase 6: the chat page (ARCHITECTURE 5.6). No framework and no third-party code.

   What it does, in the order a visit goes:
   - loads /api/meta (the copy, the pages that may be linked, the personal-data patterns), then
     /api/health; an unhealthy server turns the page into a maintenance notice;
   - a question is first checked here against the server's own personal-data patterns: a match is
     blocked on the spot, with the server's words, and nothing is sent. The server checks again;
   - otherwise it is sent to /api/chat and the reply is shown as an answer card, a notice card
     (refusal, question back, "not found", personal data) or a short error message.

   Everything on the page is built with textContent, never innerHTML, and a source link is shown
   only if its URL is in the pages list from /api/meta. The functions at the top are pure and
   exported, so the browser tests can compare them with the server's.
*/

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const STALE_AFTER_DAYS = 30;
const REQUEST_TIMEOUT_MS = 30000;
const TOAST_MS = 7000;
const REDUCED_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)");
const NOTICE_TYPES = new Set(["refusal", "clarify", "not_found", "pii_blocked"]);
// Used only when /api/meta itself cannot be loaded, so there is no copy to read yet.
const FALLBACK_BROKEN = "The assistant couldn't be loaded. Please refresh the page.";
const FALLBACK_OFFLINE = "I couldn't reach the assistant. Please check your connection and try again.";

/* --- pure helpers ------------------------------------------------------------------------ */

const ISO_DATE = /^(\d{4})-(\d{2})-(\d{2})$/;

/** "2026-12-04" -> "04 Dec 2026"; "" for anything that is not a calendar date. */
export function formatDate(iso) {
  const match = ISO_DATE.exec(String(iso ?? ""));
  if (!match) return "";
  const month = Number(match[2]);
  if (month < 1 || month > 12) return "";
  return `${match[3]} ${MONTHS[month - 1]} ${match[1]}`;
}

/** Whole days from the date to today (UTC); null for anything that is not a date. */
export function daysSince(iso, now = new Date()) {
  const match = ISO_DATE.exec(String(iso ?? ""));
  if (!match) return null;
  const then = Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3]));
  const today = Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate());
  return Math.floor((today - then) / 86400000);
}

/** "a", "a and b", "a, b and c": the same joining the server uses for the kinds of data seen. */
export function joinWords(items) {
  if (items.length <= 1) return items[0] ?? "";
  return `${items.slice(0, -1).join(", ")} and ${items[items.length - 1]}`;
}

/** The server's patterns, compiled. One this browser cannot read is skipped: the server checks too. */
export function compilePatterns(patterns) {
  const compiled = [];
  for (const { kind, pattern, flags } of patterns) {
    try {
      compiled.push({ kind, regex: new RegExp(pattern, String(flags).replace(/[gy]/g, "")) });
    } catch {
      /* skipped */
    }
  }
  return compiled;
}

/**
 * The text as the patterns should read it: full-width digits and letters become plain ones, and
 * invisible format characters (zero-width spaces, soft hyphens, direction marks) are dropped, so
 * neither can break up a number. The server folds the same way. What is sent is never changed.
 */
export function fold(text) {
  return text.normalize("NFKC").replace(/\p{Cf}/gu, "");
}

/** Which kinds of personal data the text seems to hold, in the server's order. Never the values. */
export function findPii(text, compiled) {
  const folded = fold(text);
  const kinds = [];
  for (const { kind, regex } of compiled) {
    if (!kinds.includes(kind) && regex.test(folded)) kinds.push(kind);
  }
  return kinds;
}

/** The sentence the server gives for a message with personal data, filled in the same way. */
export function piiMessage(block, kinds) {
  const named = kinds.map((kind) => block.kinds[kind]).filter(Boolean);
  return block.message.replace("{kinds}", joinWords(named.length ? named : ["personal data"]));
}

/* --- state and elements ------------------------------------------------------------------ */

const state = {
  meta: null,
  patterns: [],
  allowed: new Set(),
  sending: false,
  halted: false, // the server cannot answer; the page only explains
  toastTimer: null,
};
let ui = null;

function pick() {
  return {
    thread: document.getElementById("thread"),
    welcome: document.getElementById("welcome"),
    welcomeLine: document.getElementById("welcome-line"),
    examples: document.getElementById("examples"),
    sourcesNote: document.getElementById("sources-note"),
    banner: document.getElementById("banner"),
    toast: document.getElementById("toast"),
    form: document.getElementById("composer"),
    input: document.getElementById("question"),
    send: document.getElementById("send"),
    counter: document.getElementById("counter"),
    disclaimer: document.querySelector(".disclaimer"),
  };
}

function make(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/* --- showing things ---------------------------------------------------------------------- */

function scrollToEnd() {
  ui.thread.scrollTo({ top: ui.thread.scrollHeight, behavior: REDUCED_MOTION.matches ? "auto" : "smooth" });
}

function showToast(text) {
  ui.toast.textContent = text;
  ui.toast.hidden = false;
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(hideToast, TOAST_MS);
}

function hideToast() {
  clearTimeout(state.toastTimer);
  ui.toast.hidden = true;
}

function showBanner(text) {
  ui.banner.textContent = text;
  ui.banner.hidden = false;
}

function setBusy(busy) {
  ui.input.disabled = busy || state.halted;
  ui.send.disabled = busy || state.halted;
  ui.examples.querySelectorAll("button").forEach((button) => {
    button.disabled = busy || state.halted;
  });
  ui.form.setAttribute("aria-busy", String(busy));
}

/** The server cannot answer (no usable index): say so, and stop offering to ask. */
function halt(text) {
  state.halted = true;
  showBanner(text);
  setBusy(false);
}

function hideWelcome() {
  ui.welcome.hidden = true;
}

function addUserBubble(text) {
  const row = make("div", "msg user");
  row.append(make("div", "bubble", text));
  ui.thread.append(row);
  scrollToEnd();
}

function addTyping() {
  const row = make("div", "msg assistant typing");
  const card = make("div", "card");
  const dots = make("span", "dots");
  dots.setAttribute("aria-hidden", "true");
  dots.append(make("span"), make("span"), make("span"));
  card.append(dots, make("span", "visually-hidden", "The assistant is typing"));
  row.append(card);
  ui.thread.append(row);
  scrollToEnd();
  return row;
}

function sourceChip(source) {
  if (!source || typeof source.url !== "string" || !state.allowed.has(source.url)) return null;
  const link = make("a", "source-chip", "Source");
  link.href = source.url;
  link.target = "_blank";
  link.rel = "noopener noreferrer";
  if (typeof source.title === "string" && source.title) {
    link.title = source.title;
    link.setAttribute("aria-label", `Source: ${source.title} (opens in a new tab)`);
  }
  return link;
}

function cardFooter(data) {
  const foot = make("footer", "card-foot");
  const chip = sourceChip(data.source);
  if (chip) foot.append(chip);
  const date = formatDate(data.last_updated);
  if (date) {
    foot.append(make("span", "updated", `${state.meta.last_updated_label} ${date}`));
    const age = daysSince(data.last_updated);
    if (age !== null && age > STALE_AFTER_DAYS) {
      foot.append(make("span", "stale", state.meta.texts.stale_note));
    }
  }
  return foot;
}

/** The reply to a question: an answer card, a notice card, or (for an error) a short message. */
export function renderResponse(data) {
  if (!data || typeof data.type !== "string" || typeof data.message !== "string") {
    showToast(state.meta.texts.network_error);
    return;
  }
  if (data.type === "error") {
    showToast(data.message);
    return;
  }
  const row = make("div", "msg assistant");
  row.dataset.type = data.type;
  const card = make("article", NOTICE_TYPES.has(data.type) ? "card card--notice" : "card");
  card.append(make("p", "card-text", data.message), cardFooter(data));
  row.append(card);
  ui.thread.append(row);
  scrollToEnd();
}

/* --- sending ----------------------------------------------------------------------------- */

function blockLocally(kinds) {
  hideWelcome();
  ui.thread.querySelectorAll('[data-local="pii"]').forEach((node) => node.remove());
  renderResponse({
    type: "pii_blocked",
    message: piiMessage(state.meta.pii_block, kinds),
    source: state.meta.pii_block.source,
    last_updated: state.meta.pii_block.last_updated,
  });
  ui.thread.lastElementChild.dataset.local = "pii"; // replaced, not repeated, if tried again
  ui.input.focus(); // what was typed stays in the box, to be edited; it is not shown or sent
}

async function postChat(text) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ message: text }),
      cache: "no-store",
      signal: controller.signal,
    });
    let data = null;
    try {
      data = await response.json();
    } catch {
      /* not JSON: treated as unreachable below */
    }
    return { status: response.status, data };
  } finally {
    clearTimeout(timer);
  }
}

export async function send(raw) {
  const text = String(raw ?? "").trim();
  if (!text || state.sending || state.halted || !state.meta) return;
  const kinds = findPii(text, state.patterns);
  if (kinds.length) {
    blockLocally(kinds);
    return;
  }
  state.sending = true;
  setBusy(true);
  hideWelcome();
  ui.thread.querySelectorAll('[data-local="pii"]').forEach((node) => node.remove());
  addUserBubble(text);
  ui.input.value = "";
  autosize();
  const typing = addTyping();
  try {
    const { status, data } = await postChat(text);
    typing.remove();
    if (status === 503) halt(state.meta.texts.maintenance);
    renderResponse(data);
  } catch {
    typing.remove();
    showToast(state.meta.texts.network_error);
  } finally {
    state.sending = false;
    setBusy(false);
    if (!state.halted) ui.input.focus();
    scrollToEnd();
  }
}

/* --- the box ----------------------------------------------------------------------------- */

function autosize() {
  ui.input.style.height = "auto";
  ui.input.style.height = `${Math.min(ui.input.scrollHeight, 168)}px`;
  const length = ui.input.value.length;
  const limit = ui.input.maxLength;
  const near = limit > 0 && length >= limit * 0.8;
  ui.counter.hidden = !near;
  if (near) ui.counter.textContent = `${length}/${limit}`;
}

function wireComposer() {
  ui.form.addEventListener("submit", (event) => {
    event.preventDefault();
    send(ui.input.value);
  });
  ui.input.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault(); // Enter sends; Shift+Enter adds a line
      ui.form.requestSubmit();
    }
  });
  ui.input.addEventListener("input", autosize);
  ui.toast.addEventListener("click", hideToast);
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") hideToast();
  });
  window.addEventListener("resize", autosize);
}

/* --- start-up ---------------------------------------------------------------------------- */

async function getJson(url) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  try {
    const response = await fetch(url, { cache: "no-store", signal: controller.signal });
    return { status: response.status, data: await response.json() };
  } finally {
    clearTimeout(timer);
  }
}

function renderWelcome() {
  const { meta } = state;
  ui.welcomeLine.textContent = meta.welcome;
  for (const example of meta.examples) {
    const item = make("li");
    const button = make("button", "chip", example);
    button.type = "button";
    button.addEventListener("click", () => send(example));
    item.append(button);
    ui.examples.append(item);
  }
  ui.sourcesNote.textContent = `Answers come from ${meta.corpus.length} public Groww pages.`;
  ui.disclaimer.textContent = meta.disclaimer;
  ui.input.maxLength = meta.max_query_chars;
}

async function checkHealth() {
  try {
    const { data } = await getJson("/api/health");
    if (data && data.status === "unhealthy") halt(state.meta.texts.maintenance);
  } catch {
    /* the page works without its health check */
  }
}

async function start() {
  ui = pick();
  wireComposer();
  try {
    const { data } = await getJson("/api/meta");
    state.meta = data;
    state.patterns = compilePatterns(data.pii_patterns);
    state.allowed = new Set(data.corpus.map((page) => page.url));
    renderWelcome();
  } catch {
    state.halted = true;
    setBusy(false);
    showBanner(navigator.onLine === false ? FALLBACK_OFFLINE : FALLBACK_BROKEN);
    return;
  }
  await checkHealth();
}

if (document.readyState === "loading") {
  document.addEventListener("DOMContentLoaded", start);
} else {
  start();
}
