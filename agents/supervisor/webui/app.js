/* ArkClaw Test Console — single-page UI driving every adapter. */

const BASE = (window.CONSOLE_BASE || "").replace(/\/+$/, "");
const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));

// Debug toggle: ?debug=1 in the URL OR localStorage.console_debug === "1"
// reveals the composer mode-select + capability-name fields so devs can
// hit /api/adapter/run directly. End-user view stays a single chat input.
(function applyDebugMode() {
  try {
    const url = new URLSearchParams(window.location.search);
    const debug =
      url.has("debug") ||
      window.localStorage?.getItem("console_debug") === "1";
    if (debug) document.body.classList.add("debug-mode");
  } catch (_e) { /* localStorage may be blocked; ignore */ }
})();

// ---------- identity ----------

const Identity = {
  get account() { return $("#account-input").value.trim() || "acct-demo"; },
  get user() { return $("#user-input").value.trim() || "alice"; },
  get session() { return $("#session-input").value.trim() || "default-session"; },
  headers() {
    return {
      "X-Acct-Id": this.account,
      "X-User-Id": this.user,
      "X-Session-Id": this.session,
    };
  },
  // Snapshot variant — captures the current values OR honours an override.
  // Callers that start a long-running operation (streaming, polling,
  // persistence after a slow LLM) MUST take a snapshot at request start
  // so the in-flight call keeps using the same X-Session-Id even after
  // the user types a different value into the topbar (which happens
  // synchronously inside loadThread). Without this, in-flight requests
  // get the new thread's session header, fail the backend 4-tuple
  // check, and crash with 409/403.
  snapshot(sessionOverride) {
    return {
      "X-Acct-Id": this.account,
      "X-User-Id": this.user,
      "X-Session-Id": sessionOverride || this.session,
    };
  },
  queryString(sessionOverride) {
    const p = new URLSearchParams({
      accountId: this.account,
      userId: this.user,
      sessionId: sessionOverride || this.session,
    });
    return p.toString();
  },
};

// ---------- API ----------

// All helpers accept an optional `opts.headers` (merged on top of the
// live Identity headers so callers can pin a snapshotted X-Session-Id
// for in-flight requests that must outlast a thread switch) and
// `opts.signal` (AbortSignal to cancel the fetch when the user switches
// threads mid-request).
const api = {
  async getJSON(path, opts = {}) {
    const res = await fetch(`${BASE}${path}`, {
      headers: { ...Identity.headers(), ...(opts.headers || {}) },
      signal: opts.signal,
    });
    if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
    return res.json();
  },
  async postJSON(path, body, opts = {}) {
    const res = await fetch(`${BASE}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json", ...Identity.headers(), ...(opts.headers || {}) },
      body: JSON.stringify(body || {}),
      signal: opts.signal,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `${res.status}`);
    return data;
  },
  async patchJSON(path, body, opts = {}) {
    const res = await fetch(`${BASE}${path}`, {
      method: "PATCH",
      headers: { "Content-Type": "application/json", ...Identity.headers(), ...(opts.headers || {}) },
      body: JSON.stringify(body || {}),
      signal: opts.signal,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `${res.status}`);
    return data;
  },
  async deleteJSON(path, opts = {}) {
    const res = await fetch(`${BASE}${path}`, {
      method: "DELETE",
      headers: { ...Identity.headers(), ...(opts.headers || {}) },
      signal: opts.signal,
    });
    if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
    return res.json();
  },
  async uploadFile(file, opts = {}) {
    const form = new FormData();
    form.append("file", file);
    const res = await fetch(`${BASE}/api/files/upload`, {
      method: "POST",
      headers: { ...Identity.headers(), ...(opts.headers || {}) },  // do NOT set content-type; fetch handles boundary
      body: form,
      signal: opts.signal,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.detail || `${res.status}`);
    return data;
  },
};

// ---------- thread rendering ----------

const Thread = {
  el: $("#thread"),
  pushBubble(role, content, opts = {}) {
    const wrap = document.createElement("div");
    wrap.className = `bubble ${role} ${opts.error ? "error" : ""}`;
    // Tag the DOM node with its owning thread so async writers (SSE
    // chunks, pollers, persistence callbacks) can verify ownership
    // before mutating. Callers in streaming paths pass `opts.threadId`
    // explicitly (the thread that was active at request-start), so the
    // bubble carries its origin even after the user has switched away.
    wrap.dataset.threadId = opts.threadId || currentThreadId || "";

    if (opts.meta) {
      const meta = document.createElement("div");
      meta.className = "bubble-meta";
      // Split on " · " so the renderer can insert visually distinct
      // separator spans (lower opacity middle-dots) instead of relying
      // on a single text node. Falls back to the raw string when there
      // are no dots.
      const parts = String(opts.meta).split(/\s*·\s*/).filter(Boolean);
      // Prepend role unless caller already led with one of user/assistant/system
      const lead = (role === "assistant" || role === "user" || role === "system")
        ? role
        : null;
      if (lead && parts[0] !== lead && !parts[0]?.startsWith(lead)) {
        parts.unshift(lead);
      }
      parts.forEach((segment, i) => {
        if (i > 0) {
          const sep = document.createElement("span");
          sep.className = "bubble-meta-sep";
          sep.textContent = "·";
          meta.appendChild(sep);
        }
        const span = document.createElement("span");
        span.textContent = segment;
        meta.appendChild(span);
      });
      wrap.appendChild(meta);
    }
    const isError = !!(opts.error || opts.isError);
    const citations = Array.isArray(opts.citations) ? opts.citations : [];
    const body = document.createElement("div");
    body.className = "bubble-body";
    if (typeof content === "string") {
      // Phase 1 markdown rendering: only assistant non-error bubbles get
      // marked + DOMPurify. user / system / error bubbles stay plain text
      // (1) to avoid prompt-injection-as-HTML for anything the user typed,
      // (2) so failure dumps and diagnostics stay verbatim & readable.
      const shouldRenderMarkdown =
        role === "assistant" && !isError &&
        typeof window.marked !== "undefined" &&
        typeof window.DOMPurify !== "undefined";

      // File-QA raw-dump suppression: when the assistant content is the
      // file_qa adapter's plaintext fallback ("问题：…命中片段：…") AND we
      // already have structured citations, drop the body text — the
      // sources drawer renders the same info, just cleaner.
      const isFileQaRawDump =
        shouldRenderMarkdown &&
        citations.length > 0 &&
        content.startsWith("问题：") &&
        content.includes("命中片段：");

      if (isFileQaRawDump) {
        body.classList.add("bubble-body-suppressed");
        // Intentionally empty body — citations drawer renders below.
      } else if (shouldRenderMarkdown) {
        const html = window.DOMPurify.sanitize(window.marked.parse(content, {
          breaks: true,  // single newline → <br>, matches chat-paragraph feel
          gfm: true,     // tables, strikethrough, autolinks
        }));
        body.innerHTML = html;
        enhanceCodeBlocks(body);
        renderMath(body);
      } else {
        body.textContent = content;
      }
    } else {
      body.appendChild(content);
    }
    wrap.appendChild(body);

    if (citations.length) {
      const drawer = renderSourcesDrawer(citations);
      wrap.appendChild(drawer);
      // After both body + drawer are in the DOM, wire any inline
      // [1]/[2]/... refs the LLM wrote into the prose so they scroll
      // to and highlight the matching source on click.
      if (typeof content === "string" && body.innerHTML) {
        linkifyInlineCitations(body, drawer, citations.length);
      }
    }
    attachBubbleActions(wrap, role, opts);
    this.el.appendChild(wrap);
    this.scrollDown();
    return wrap;
  },
  pushTimeline(taskId, opts = {}) {
    const tl = document.createElement("div");
    tl.className = "timeline";
    tl.dataset.taskId = taskId;
    tl.dataset.startedAt = Date.now();
    tl.dataset.threadId = opts.threadId || currentThreadId || "";
    this.el.appendChild(tl);
    this.scrollDown();
    return tl;
  },
  appendTimelineRow(timeline, status, label) {
    const row = document.createElement("div");
    row.className = "timeline-row";
    const dot = document.createElement("span");
    dot.className = `dot ${status}`;
    row.appendChild(dot);
    const elapsed = Math.max(0, Math.floor((Date.now() - Number(timeline.dataset.startedAt)) / 100) / 10);
    row.appendChild(Object.assign(document.createElement("span"), {
      textContent: `${elapsed.toFixed(1)}s  ${label}`,
    }));
    timeline.appendChild(row);
    this.scrollDown();
  },
  scrollDown() { this.el.scrollTop = this.el.scrollHeight; },
};

// ---------- markdown enhancers (Phase 1: code-block headers + citations) ----------

// Wrap every <pre><code> inside `body` with a header bar carrying the
// language label + a "复制" button. `marked` annotates fenced blocks with
// `language-xxx` on the inner <code>; if absent we fall back to "code".
//
// Phase 2: after wrapping, run highlight.js on the inner <code>. We pick
// the language from the existing `language-xxx` token when present; when
// missing, `hljs.highlightAuto` guesses and we apply its detected language
// to both the class list and the header label. Gracefully falls back when
// `window.hljs` is unavailable (CDN blocked / offline).
function enhanceCodeBlocks(body) {
  const pres = body.querySelectorAll("pre");
  pres.forEach((pre) => {
    if (pre.parentElement?.classList.contains("code-block-wrapper")) return;
    const code = pre.querySelector("code");
    let lang = "code";
    let hadExplicitLang = false;
    if (code && code.className) {
      const match = /(?:^|\s)language-([\w+-]+)/.exec(code.className);
      if (match) { lang = match[1]; hadExplicitLang = true; }
    }

    // Run highlight.js BEFORE building the header so the detected
    // language (when no fence label was given) is reflected in the label.
    if (code && typeof window.hljs !== "undefined") {
      try {
        if (hadExplicitLang) {
          // Trust the markdown `language-xxx` hint and let hljs render it.
          window.hljs.highlightElement(code);
        } else {
          // No fence label: ask hljs to guess. We feed it the raw text
          // because highlightElement wouldn't auto-detect without a
          // class, and we want a label for the header.
          const auto = window.hljs.highlightAuto(code.textContent || "");
          if (auto && auto.value) {
            code.innerHTML = auto.value;
            if (auto.language) {
              lang = auto.language;
              code.className = (code.className ? code.className + " " : "")
                + "language-" + auto.language;
            }
            code.classList.add("hljs");
          }
        }
      } catch (_e) { /* silent: leave the block un-highlighted */ }
    }

    const wrapper = document.createElement("div");
    wrapper.className = "code-block-wrapper";

    const header = document.createElement("div");
    header.className = "code-block-header";
    const label = document.createElement("span");
    label.className = "code-block-lang";
    label.textContent = lang;
    header.appendChild(label);

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "code-copy-btn";
    btn.textContent = "复制";
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      const text = (code ? code.textContent : pre.textContent) || "";
      const restore = () => { btn.textContent = "复制"; };
      // Optimistic UI: flash "已复制" for ~1 s on success, "复制失败" on fail.
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(text).then(
          () => { btn.textContent = "已复制"; setTimeout(restore, 1000); },
          () => { btn.textContent = "复制失败"; setTimeout(restore, 1200); },
        );
      } else {
        btn.textContent = "复制失败"; setTimeout(restore, 1200);
      }
    });
    header.appendChild(btn);

    pre.parentNode.insertBefore(wrapper, pre);
    wrapper.appendChild(header);
    wrapper.appendChild(pre);
  });
}

// Phase 2 math rendering. Called after marked + DOMPurify + enhanceCodeBlocks
// so KaTeX walks the sanitised DOM and skips inside <pre>/<code>. Wrapped in
// try/catch because partial TeX mid-stream (e.g. "$x^") can otherwise throw
// even with throwOnError:false (auto-render parses delimiters separately).
function renderMath(body) {
  if (typeof window.renderMathInElement !== "function") return;
  try {
    window.renderMathInElement(body, {
      delimiters: [
        { left: "$$", right: "$$", display: true },
        { left: "$", right: "$", display: false },
        { left: "\\(", right: "\\)", display: false },
        { left: "\\[", right: "\\]", display: true },
      ],
      // Don't reinterpret code as TeX; also skip script/noscript/style/textarea/option.
      ignoredTags: ["script", "noscript", "style", "textarea", "pre", "code", "option"],
      throwOnError: false,
    });
  } catch (_e) { /* swallow partial-TeX errors so the bubble still renders */ }
}

function _sourceFileName(cit) {
  const meta = cit && cit.metadata ? cit.metadata : {};
  if (meta.file_name) return String(meta.file_name);
  if (meta.file && meta.file.name) return String(meta.file.name);
  const sid = String(cit.file_id || cit.source_id || "");
  if (sid) return sid.slice(0, 8);
  return "(unknown file)";
}

// Build the collapsible <details class="sources"> drawer that lists every
// citation with its full snippet — no hover-on-chip, no truncation.
// Each <li class="source-item"> carries data-source-index so the inline
// [N] chips (see linkifyInlineCitations) can scroll into view, and the
// inner <a class="source-anchor-link" id="source-N"> is the named anchor
// targeted by `href="#source-N"`.
function renderSourcesDrawer(citations) {
  const drawer = document.createElement("details");
  drawer.className = "sources";
  const summary = document.createElement("summary");
  summary.textContent = `Sources (${citations.length})`;
  drawer.appendChild(summary);
  const ol = document.createElement("ol");
  ol.className = "sources-list";
  citations.forEach((cit, i) => {
    const idx = i + 1;
    const li = document.createElement("li");
    li.className = "source-item";
    li.dataset.sourceIndex = String(idx);
    const meta = document.createElement("span");
    meta.className = "source-meta";
    const anchor = document.createElement("a");
    anchor.className = "source-anchor-link";
    anchor.id = `source-${idx}`;
    anchor.textContent = `[${idx}]`;
    meta.appendChild(anchor);
    const name = document.createElement("span");
    name.className = "source-name";
    name.textContent = _sourceFileName(cit);
    meta.appendChild(name);
    if (cit.page != null && cit.page !== "") {
      const loc = document.createElement("span");
      loc.className = "source-loc";
      loc.textContent = `p${cit.page}`;
      meta.appendChild(loc);
    }
    li.appendChild(meta);
    if (cit.snippet) {
      const p = document.createElement("p");
      p.className = "source-snippet";
      p.textContent = cit.snippet;
      li.appendChild(p);
    }
    ol.appendChild(li);
  });
  drawer.appendChild(ol);
  return drawer;
}

// Find `[N]` patterns inside text nodes of `body` and replace each with a
// <sup><a class="cite-ref">[N]</a></sup>. Clicking the link opens the
// drawer and momentarily highlights the matching <li>. Skips text inside
// <pre> / <code> so example code with `[1]` stays untouched.
function linkifyInlineCitations(body, drawer, maxIndex) {
  if (!maxIndex) return;
  const re = /\[(\d+)\]/g;
  const walker = document.createTreeWalker(body, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      // Skip anything inside code/pre — code samples should keep `[1]` literal.
      let p = node.parentNode;
      while (p && p !== body) {
        const tag = p.nodeName;
        if (tag === "PRE" || tag === "CODE" || tag === "A") return NodeFilter.FILTER_REJECT;
        p = p.parentNode;
      }
      return re.test(node.nodeValue) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_SKIP;
    },
  });
  const targets = [];
  let n;
  while ((n = walker.nextNode())) targets.push(n);

  for (const textNode of targets) {
    const text = textNode.nodeValue;
    re.lastIndex = 0;
    let match;
    let lastIndex = 0;
    const frag = document.createDocumentFragment();
    let didReplace = false;
    while ((match = re.exec(text)) !== null) {
      const idx = parseInt(match[1], 10);
      if (idx < 1 || idx > maxIndex) continue;
      didReplace = true;
      if (match.index > lastIndex) {
        frag.appendChild(document.createTextNode(text.slice(lastIndex, match.index)));
      }
      const sup = document.createElement("sup");
      const a = document.createElement("a");
      a.className = "cite-ref";
      a.href = `#source-${idx}`;
      a.textContent = `[${idx}]`;
      a.addEventListener("click", (e) => {
        e.preventDefault();
        drawer.open = true;
        const item = drawer.querySelector(`.source-item[data-source-index="${idx}"]`);
        if (!item) return;
        item.classList.add("highlighted");
        item.scrollIntoView({ behavior: "smooth", block: "nearest" });
        setTimeout(() => item.classList.remove("highlighted"), 1500);
      });
      sup.appendChild(a);
      frag.appendChild(sup);
      lastIndex = match.index + match[0].length;
    }
    if (!didReplace) continue;
    if (lastIndex < text.length) {
      frag.appendChild(document.createTextNode(text.slice(lastIndex)));
    }
    textNode.parentNode.replaceChild(frag, textNode);
  }
}

// ---------- bubble actions (line SVG icons + elapsed) ----------

// @deprecated — was used by the in-SPA share viewer (bootSharedViewer
// below). The share page is now served as a standalone document at
// `webui/share.html`, so SHARED_TOKEN is always empty when this file
// runs. The flag is kept (false in practice) so the existing
// `if (READ_ONLY) ...` guards stay structurally inert and easy to grep.
const READ_ONLY = !!window.SHARED_TOKEN;

// Outline icons matching the Doubao / reference design — kept inline so
// the SPA doesn't take on a font icon dependency. 14×14 viewBox.
const ICON_SVG = {
  like:
    '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">' +
    '<path d="M5.5 14V7l3-5c.7 0 1.5.6 1.5 1.5V6h3.4c.7 0 1.2.6 1 1.2l-1.3 5.6c-.1.7-.7 1.2-1.4 1.2H5.5z"/>' +
    '<path d="M5.5 7H3v7h2.5"/></svg>',
  dislike:
    '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">' +
    '<path d="M10.5 2v7l-3 5c-.7 0-1.5-.6-1.5-1.5V10H2.6c-.7 0-1.2-.6-1-1.2L2.9 3.2C3 2.5 3.6 2 4.3 2h6.2z"/>' +
    '<path d="M10.5 9H13V2h-2.5"/></svg>',
  copy:
    '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">' +
    '<rect x="5" y="5" width="8.5" height="8.5" rx="1.5"/>' +
    '<path d="M11 5V3.5A1.5 1.5 0 0 0 9.5 2h-6A1.5 1.5 0 0 0 2 3.5v6A1.5 1.5 0 0 0 3.5 11H5"/></svg>',
  trace:
    '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">' +
    '<circle cx="4" cy="3.5" r="1.4"/><circle cx="4" cy="12.5" r="1.4"/><circle cx="12" cy="8" r="1.4"/>' +
    '<path d="M4 5v6"/><path d="M5.4 3.5h2.4A3 3 0 0 1 10.6 6.5"/><path d="M5.4 12.5h2.4A3 3 0 0 0 10.6 9.5"/></svg>',
};

function attachBubbleActions(wrap, role, opts) {
  if (READ_ONLY) return;
  // System / standalone notice bubbles (no role we care about) get no actions.
  if (role !== "assistant" && role !== "user") return;

  const bar = document.createElement("div");
  bar.className = "bubble-actions";

  if (opts.tookMs != null) {
    wrap.dataset.tookMs = String(opts.tookMs);
  }
  if (opts.messageId) {
    wrap.dataset.messageId = opts.messageId;
  }
  const initialFeedback = opts.feedback || "";

  // Assistant: 👍 👎 trace copy time. User: copy time.
  if (role === "assistant") {
    const like = makeActionButton("like", ICON_SVG.like, "标记为有帮助", (btn) =>
      toggleFeedback(wrap, "up", btn, bar),
    { ariaLabel: "Mark as helpful" });
    const dislike = makeActionButton("dislike", ICON_SVG.dislike, "标记为有问题", (btn) =>
      toggleFeedback(wrap, "down", btn, bar),
    { ariaLabel: "Mark as unhelpful" });
    bar.appendChild(like);
    bar.appendChild(dislike);
    if (initialFeedback === "up") like.classList.add("active");
    if (initialFeedback === "down") dislike.classList.add("active");
    bar.appendChild(makeActionButton("trace", ICON_SVG.trace, "查看执行轨迹", (btn) => {
      const trail = wrap.querySelector(".routing-card, .task-tile");
      if (!trail) {
        flashButton(btn, "无轨迹");
        return;
      }
      const collapsed = trail.style.display === "none";
      trail.style.display = collapsed ? "" : "none";
      btn.classList.toggle("active", !collapsed);
    }, { ariaLabel: "Toggle execution trace" }));
  }

  bar.appendChild(makeActionButton("copy", ICON_SVG.copy, "复制到剪贴板", (btn) => {
    const body = wrap.querySelector(".bubble-body, .routing-answer, .task-answer");
    const text = (body ? body.innerText : wrap.innerText).trim();
    navigator.clipboard?.writeText(text).then(
      () => flashButton(btn, "✓"),
      () => flashButton(btn, "✗"),
    );
  }, { ariaLabel: "Copy message to clipboard" }));

  const time = document.createElement("span");
  time.className = "bubble-time";
  time.textContent = formatElapsed(wrap.dataset.tookMs);
  // Non-interactive: title is enough; screen readers will read the
  // adjacent duration text.
  time.title = "模型生成耗时";
  bar.appendChild(time);

  wrap.appendChild(bar);
}

function makeActionButton(act, iconSvg, title, onClick, opts) {
  const btn = document.createElement("button");
  btn.className = "bubble-action";
  btn.dataset.act = act;
  btn.title = title;
  // Allow a separate aria-label so the native tooltip can stay in the
  // UI locale (zh) while the SR label remains canonical English.
  const ariaLabel = opts && opts.ariaLabel ? opts.ariaLabel : title;
  btn.setAttribute("aria-label", ariaLabel);
  btn.innerHTML = iconSvg;
  btn.addEventListener("click", (e) => {
    e.stopPropagation();
    onClick(btn);
  });
  return btn;
}

function flashButton(btn, text) {
  // Save the icon, swap to a short character flash, then restore.
  const originalHtml = btn.innerHTML;
  btn.textContent = text;
  btn.classList.add("flash");
  setTimeout(() => {
    btn.innerHTML = originalHtml;
    btn.classList.remove("flash");
  }, 900);
}

function formatElapsed(tookMs) {
  if (tookMs == null || tookMs === "") return "";
  const ms = Number(tookMs);
  if (!Number.isFinite(ms) || ms < 0) return "";
  if (ms < 1000) return `${Math.round(ms)} ms`;
  return `${(ms / 1000).toFixed(1)} s`;
}

async function toggleFeedback(wrap, rating, btn, bar) {
  if (!currentThreadId || !wrap.dataset.messageId) {
    flashButton(btn, "未保存");
    return;
  }
  const newRating = btn.classList.contains("active") ? "" : rating;
  // Reflect optimistically; backend roll-back on error.
  bar.querySelectorAll(".bubble-action[data-act='like'], .bubble-action[data-act='dislike']")
    .forEach((b) => b.classList.remove("active"));
  if (newRating) btn.classList.add("active");
  try {
    await api.patchJSON(
      `/api/threads/${encodeURIComponent(currentThreadId)}/messages/${encodeURIComponent(wrap.dataset.messageId)}/feedback`,
      { rating: newRating },
    );
  } catch (err) {
    btn.classList.toggle("active");
    flashButton(btn, "保存失败");
  }
}

// ---------- side pane: tabs ----------

$$(".tab").forEach((t) =>
  t.addEventListener("click", () => {
    $$(".tab").forEach((x) => x.classList.toggle("active", x === t));
    $$(".tab-body").forEach((x) => x.classList.toggle("hidden", x.id !== `tab-${t.dataset.tab}`));
  }),
);

// ---------- capabilities pane ----------

// "chat" is the default mode and is not a real adapter type; selecting it
// routes to /api/chat/send (LLM or echo fallback), bypassing the executor.
const CHAT_MODE = "chat";
let CAPABILITIES = [];
let WIRED_TYPES = new Set(["mcp", "skills_sandbox", "file_qa", "multimodal"]);
async function refreshCapabilities() {
  try {
    const data = await api.getJSON("/api/capabilities");
    CAPABILITIES = data.capabilities || [];
    if (Array.isArray(data.wired_types) && data.wired_types.length) {
      WIRED_TYPES = new Set(data.wired_types);
    }
  } catch (err) {
    CAPABILITIES = [];
  }
  renderCapabilityList();
  renderModeSelect();
}

function renderCapabilityList() {
  const ul = $("#capability-list");
  ul.innerHTML = "";
  for (const cap of CAPABILITIES) {
    const li = document.createElement("li");
    const available = cap.available !== false && WIRED_TYPES.has(cap.type);
    li.className = "capability-item" + (available ? "" : " disabled");
    li.innerHTML = `
      <div>
        <span class="cap-name">${escapeHtml(cap.name)}</span>
        <span class="cap-type">${escapeHtml(cap.type)}</span>
        ${available ? "" : `<span class="cap-todo" title="adapter 尚未接入">未接入</span>`}
      </div>
      <div class="cap-desc">${escapeHtml(cap.description || "—")}</div>
    `;
    li.addEventListener("click", () => {
      if (!available) {
        $("#composer-hint").textContent = `${cap.type} adapter 还没接入；目前可用：${[...WIRED_TYPES].join(", ")}`;
        return;
      }
      // Debug mode (?debug=1) keeps the legacy direct-adapter path:
      // sets mode + capability-name so the next send goes through
      // /api/adapter/run. End-user mode treats the click as a hint —
      // we don't fight the hidden dropdown; just focus the input so
      // the user can phrase a prompt that the router can classify.
      if (document.body.classList.contains("debug-mode")) {
        $("#mode-select").value = cap.type;
        $("#capability-name").value = cap.name;
        $("#composer-hint").textContent = `debug: 直接调 ${cap.type} · ${cap.name}`;
      } else {
        $("#composer-hint").textContent = `提示：直接告诉 chat 你想用 ${cap.name}（${cap.type}）做什么，router 会自动路由。`;
      }
      $("#prompt-input").focus();
    });
    ul.appendChild(li);
  }
}

function renderModeSelect() {
  const select = $("#mode-select");
  // "chat" first so it is the default; then only the wired adapter types.
  const types = [CHAT_MODE, ...WIRED_TYPES];
  select.innerHTML = "";
  for (const t of types) {
    const opt = document.createElement("option");
    opt.value = t;
    opt.textContent = t === CHAT_MODE ? "chat (默认 · 直发)" : t;
    select.appendChild(opt);
  }
  select.value = CHAT_MODE;
  applyModeDefaults();
}

const MODE_DEFAULTS = {
  chat: {
    capability_name: "",
    placeholder: "随便问什么 — 涉及文件 / 图片 / 工具会自动路由对应能力",
    hint: "router 会按提示词自动判断走 LLM / RAG / vision / sandbox 等；右侧能力列表只是参考",
  },
  mcp: {
    capability_name: "demo.echo",
    placeholder: "回显文本；可输入纯文字（→ arguments.text）或 JSON 对象（→ arguments）",
    hint: "MCP capability_name 必须是 <server>.<tool>；当前默认 demo.echo / demo.now / demo.fail",
  },
  skills_sandbox: {
    capability_name: "echo",
    placeholder: "Sandbox skill 输入；纯文字 → inputs.text，JSON → 整个 inputs",
    hint: "已注册 skill：echo / report_generator",
  },
  file_qa: {
    capability_name: "file_qa",
    placeholder: "想问的问题（先在右侧文件面板上传 / 点「问」绑定文件）",
    hint: "未绑定文件 → session_recent；绑定后 → explicit_files",
  },
  multimodal: {
    capability_name: "multimodal",
    placeholder: "想问图像里什么（先在右侧上传一张 image）",
    hint: "⚠ 默认 describer 是 StubDescriber（演示用，固定返回 OCR demo / 图表描述）；接真实模型见 multimodal/adapter.py 的 MultimodalDescriber 接口",
  },
};

function applyModeDefaults() {
  const type = $("#mode-select").value;
  const conf = MODE_DEFAULTS[type];
  if (!conf) return;
  const nameInput = $("#capability-name");
  // Always overwrite — switching mode means the previous capability_name
  // (e.g. demo.echo for MCP) no longer matches the new adapter's skill
  // namespace, and a stale name trips SandboxPermissionDenied / similar.
  if (!nameInput.value || !isQualifiedFor(type, nameInput.value)) {
    nameInput.value = conf.capability_name;
  }
  $("#prompt-input").placeholder = conf.placeholder;
  $("#composer-hint").textContent = updateHintWithFile(conf.hint);
}

function isQualifiedFor(type, name) {
  if (!name) return false;
  if (type === "mcp") return name.includes(".");
  if (type === "skills_sandbox") {
    if (name.includes(".")) return false;  // MCP-style namespace, not a skill_id
    // Require the name be a registered sandbox skill — otherwise mode-switch
    // will reset to the default ("echo"), saving the user from a 403.
    return CAPABILITIES.some(
      (c) => c.type === "skills_sandbox" && c.name === name,
    );
  }
  if (type === "file_qa" || type === "multimodal") return name === type;
  return true;
}

function updateHintWithFile(baseHint) {
  if (!pendingFileId) return baseHint;
  return `${baseHint}  ·  已绑定 file=${pendingFileId.slice(0, 8)}…`;
}

$("#mode-select").addEventListener("change", applyModeDefaults);

// ---------- textarea auto-grow + send-button enable state ----------

(function wireComposerInputAutogrow() {
  const ta = $("#prompt-input");
  const send = $("#send-btn");
  if (!ta) return;
  const grow = () => {
    ta.style.height = "auto";
    ta.style.height = Math.min(180, ta.scrollHeight) + "px";
    if (send) send.disabled = ta.value.trim().length === 0;
  };
  ta.addEventListener("input", grow);
  ta.addEventListener("change", grow);
  // Apply once on boot so the placeholder-sized textarea looks tight.
  grow();
})();

// ---------- + menu ----------

(function wirePlusMenu() {
  const trigger = $("#plus-btn");
  const menu = $("#plus-menu");
  if (!trigger || !menu) return;
  const open = (yes) => {
    menu.hidden = !yes;
    trigger.setAttribute("aria-expanded", String(!!yes));
  };
  trigger.addEventListener("click", (e) => {
    e.stopPropagation();
    open(menu.hidden);
  });
  document.addEventListener("click", (e) => {
    if (menu.hidden) return;
    if (menu.contains(e.target) || e.target === trigger) return;
    open(false);
  });
  menu.addEventListener("click", (e) => {
    const item = e.target.closest(".plus-menu-item");
    if (!item) return;
    open(false);
    const act = item.dataset.act;
    if (act === "upload") {
      $("#file-input").click();
    } else if (act === "open-files") {
      const tab = $('.tab[data-tab="files"]');
      tab?.click();
    } else if (act === "open-capabilities") {
      const tab = $('.tab[data-tab="capabilities"]');
      tab?.click();
    }
  });
})();

// ---------- files pane ----------

// Pure paint — takes the data shape returned by `/api/files`. Split off
// from `refreshFiles` so `loadThread` can run the fetch in parallel and
// paint when ready without a second round-trip.
function _renderFilesData(data) {
  const ul = $("#file-list");
  ul.innerHTML = "";
  const files = (data && data.files) || [];
  if (!files.length) {
    ul.innerHTML = `<li class="muted small">还没有上传文件。</li>`;
    return;
  }
  for (const f of files) {
    const li = document.createElement("li");
    li.className = "file-item";
    const state = (f.lifecycle?.state || "").toLowerCase();
    li.innerHTML = `
      <span class="file-name" title="${escapeHtml(f.idriver_path || "")}">${escapeHtml(f.name)}</span>
      <span class="file-state ${state}">${escapeHtml(state)}</span>
      <div class="file-actions">
        <button data-act="use">问</button>
        <button data-act="del">×</button>
      </div>
    `;
    li.querySelector('[data-act="use"]').addEventListener("click", () => {
      // Always route through the chat path — /api/submit's intent router
      // picks file_qa / multimodal based on the prompt's keywords
      // (图片/截图/识别 → multimodal, 文档/文件/总结 → file_qa) and the
      // orchestrator auto-binds the most-recent compatible file. The
      // pre-filled prompt simply nudges the router into the right branch
      // for this file's mime type; the user is free to overwrite it
      // before sending.
      const isImage = (f.mime_type || "").startsWith("image/");
      const seedPrompt = isImage
        ? `识别这张图片：${f.name}`
        : `关于 ${f.name} 这个文档你有什么发现？`;
      $("#mode-select").value = CHAT_MODE;
      $("#prompt-input").value = $("#prompt-input").value || seedPrompt;
      pendingFileId = f.file_id;
      applyModeDefaults();
      $("#composer-hint").textContent = `已绑定 ${f.name} · 直接发送即可`;
      $("#prompt-input").focus();
    });
    li.querySelector('[data-act="del"]').addEventListener("click", async () => {
      try {
        await api.deleteJSON(`/api/files/${f.file_id}`);
      } catch (e) { console.error(e); }
      refreshFiles();
    });
    ul.appendChild(li);
  }
}

async function refreshFiles() {
  let data;
  try {
    data = await api.getJSON("/api/files");
  } catch (err) {
    data = { files: [] };
  }
  _renderFilesData(data);
}

let pendingFileId = "";

// ---------- events pane ----------

function pushEventRow(event) {
  const ul = $("#event-list");
  const li = document.createElement("li");
  li.className = `event-item ${event.status === "failed" ? "failed" : ""}`;
  const ts = new Date((event.timestamp || Date.now() / 1000) * 1000)
    .toISOString().slice(11, 19);
  li.innerHTML = `
    <span class="event-type">${escapeHtml(event.event_type)}</span>
    <span class="event-body">${ts} ${escapeHtml(event.status || "")} ${escapeHtml(
      event.step_id || "",
    )} ${escapeHtml(event.capability_name || "")} ${escapeHtml(
      JSON.stringify(event.payload || {}),
    )}</span>
  `;
  ul.appendChild(li);
  // keep last 200
  while (ul.children.length > 200) ul.removeChild(ul.firstChild);
  ul.scrollTop = ul.scrollHeight;
}

$("#events-clear").addEventListener("click", () => {
  $("#event-list").innerHTML = "";
});

// ---------- file upload ----------

$("#file-input").addEventListener("change", async (e) => {
  const file = e.target.files[0];
  if (!file) return;
  await ensureThread().catch(() => "");
  Thread.pushBubble("assistant", `上传中 ${file.name} ...`, { meta: "console" });
  try {
    const data = await api.uploadFile(file);
    const f = data.file;
    pendingFileId = f.file_id;
    $("#composer-hint").textContent =
      `已上传 file_id=${f.file_id.slice(0, 8)}… state=${f.lifecycle.state}`;
    const okText = `✓ ${f.name}  →  ${f.lifecycle.state}\n${f.idriver_path}`;
    const okBubble = Thread.pushBubble("assistant", okText);
    await persistAssistantBubble(okBubble, okText, "upload");
    await refreshFiles();
  } catch (err) {
    const failText = `✗ 上传失败: ${err.message}`;
    const failBubble = Thread.pushBubble("assistant", failText, { error: true });
    await persistAssistantBubble(failBubble, failText, "upload error");
  } finally {
    e.target.value = "";
  }
});

// ---------- send ----------

// @deprecated — initial click/keydown bindings to `sendCurrent` (no
// persistence). The persisted variant `sendCurrentPersisted` is rebound
// to the same DOM nodes near the bottom of this file (search for
// `// Re-bind send button + Enter to the persisted variant`).
//
// Why these stay neutered instead of deleted: the click rebind works
// because `removeEventListener` can resolve the named `sendCurrent`
// reference, but the keydown handler used an inline lambda — the later
// `removeEventListener(() => {})` cannot match it, so without this
// no-op replacement the original handler kept firing alongside the
// persisted one and double-routed every Enter. Both are kept as
// no-ops so diff-grep still finds the migrated symbols; delete in the
// next cleanup pass.
$("#send-btn").addEventListener("click", sendCurrent);
$("#prompt-input").addEventListener("keydown", (_event) => {
  /* @deprecated: original behaviour moved to the persisted rebind below. */
});

async function sendCurrent(ctx) {
  // Returns a result object describing what was sent so the caller can
  // persist deterministically — DOM scraping after an await is unsafe
  // because the user may have switched threads in between.
  // `ctx` carries the per-request snapshot (threadId / sessionId / signal)
  // from sendCurrentPersisted. When called directly without ctx (older
  // callers), fall back to live identity.
  ctx = ctx || {};
  const prompt = $("#prompt-input").value.trim();
  const type = $("#mode-select").value;
  const name = $("#capability-name").value.trim() || type;
  if (!prompt) {
    flashHint("先输入 prompt");
    return null;
  }
  // Pre-flight validation — surface obvious misuse before hitting backend.
  if (type === "mcp" && !name.includes(".")) {
    flashHint(`MCP 需要 capability_name=<server>.<tool>，比如 demo.echo / demo.now`);
    return null;
  }
  if (type === "multimodal" && !pendingFileId) {
    flashHint("multimodal 需要先在右侧上传一张图片并点「问」绑定");
    return null;
  }
  if (type === "file_qa" && !pendingFileId) {
    const filesCount = $("#file-list").querySelectorAll(".file-item").length;
    if (filesCount === 0) {
      flashHint("file_qa 需要先上传至少一个文件（拖到右侧或点「上传文件」）");
      return null;
    }
    // No bound file but session has uploads → fall through to session_recent.
  }

  const userBubble = Thread.pushBubble("user", prompt, {
    meta: type === CHAT_MODE ? "chat" : `${type} · ${name}`,
    threadId: ctx.threadId,
  });
  $("#prompt-input").value = "";

  const taskId = randomId();
  const timeline = Thread.pushTimeline(taskId, { threadId: ctx.threadId });

  // Loading placeholder — bridges the visual gap between "user clicked
  // send" and "first chunk / final answer lands". Removed below right
  // before the real assistant bubble is pushed by a renderXxx call.
  // The pulsing dots fire from the moment the user clicks, so the LLM
  // round-trip latency (which can be 1-30s on a real model) feels
  // alive rather than frozen.
  const thinkingBubble = Thread.pushBubble("assistant", _makeThinkingDots(), {
    meta: "思考中…",
    threadId: ctx.threadId,
  });
  thinkingBubble.classList.add("thinking");
  const removeThinking = () => {
    if (thinkingBubble && thinkingBubble.parentNode) {
      thinkingBubble.parentNode.removeChild(thinkingBubble);
    }
  };
  const subscription = subscribe(taskId, (event) => {
    if (event.event_type === "task.started") {
      Thread.appendTimelineRow(timeline, "running", `task started · ${event.payload?.capability_name || event.payload?.mode || ""}`);
    } else if (event.event_type === "step.transition") {
      Thread.appendTimelineRow(timeline, event.status, `${event.capability_name || event.step_id} → ${event.status}`);
    } else if (event.event_type === "task.completed") {
      Thread.appendTimelineRow(timeline, event.status, `task ${event.status}`);
    }
  });

  const result = {
    prompt, userBubble, timeline,
    assistantBubble: null, assistantText: "", assistantMeta: "",
    isError: false, citations: [],
  };
  const headers = Identity.snapshot(ctx.sessionId);
  try {
    if (type === CHAT_MODE) {
      // /api/submit replaces the old /api/chat/send so we exercise the
      // full router → mode-decision → (sync|task|confirm|clarify|
      // unsupported) flow. The eventual real task system swaps in
      // without any SPA change.
      //
      // NOTE: NO `signal` here on purpose. If the user switches threads
      // mid-request we let the POST complete so the backend answer is
      // captured for persistence into the original thread (else the
      // user comes back to that thread and finds their question with
      // no reply — the "丢消息" bug). Persistence headers are pinned
      // to the original session via `headers`, so the backend's
      // session check still validates correctly.
      const data = await api.postJSON(
        "/api/submit",
        { prompt, thread_id: ctx.threadId || currentThreadId },
        { headers },
      );
      removeThinking();
      const rendered = await renderSubmitResult(data, {
        account_id: Identity.account,
        sessionId: ctx.sessionId,
        threadId: ctx.threadId,
        signal: ctx.signal,
      });
      result.assistantBubble = rendered.bubble;
      result.assistantText = rendered.text;
      result.assistantMeta = rendered.meta;
      result.isError = rendered.isError;
      result.citations = rendered.citations;
    } else {
      const metadata = buildMetadata(type, prompt);
      const data = await api.postJSON(
        "/api/adapter/run",
        {
          capability_type: type,
          capability_name: name,
          prompt,
          task_id: taskId,
          metadata,
        },
        { headers },
      );
      removeThinking();
      const rendered = renderAdapterResult(data.result, { threadId: ctx.threadId });
      result.assistantBubble = rendered.bubble;
      result.assistantText = rendered.text;
      result.assistantMeta = rendered.meta;
      result.isError = rendered.isError;
      result.citations = rendered.citations;
    }
  } catch (err) {
    removeThinking();
    if (err && (err.name === "AbortError" || /AbortError|aborted/.test(String(err.message || "")))) {
      // Aborted because of a thread switch — don't push a red bubble; the
      // sendCurrentPersisted caller will clean up the existing user
      // bubble + timeline via the switchedAway branch.
      result.aborted = true;
    } else {
      const errText = `✗ ${err.message}`;
      result.assistantBubble = Thread.pushBubble("assistant", errText, { error: true, threadId: ctx.threadId });
      result.assistantText = errText;
      result.assistantMeta = "error";
      result.isError = true;
    }
  } finally {
    subscription.close();
  }
  return result;
}

function buildMetadata(type, prompt) {
  if (type === "file_qa") {
    if (!pendingFileId) {
      return { mode: "session_recent", question: prompt };
    }
    return { mode: "explicit_files", file_ids: [pendingFileId], question: prompt };
  }
  if (type === "multimodal") {
    return { file_id: pendingFileId, question: prompt };
  }
  if (type === "mcp") {
    // best-effort: try to JSON-parse the prompt first
    try {
      const parsed = JSON.parse(prompt);
      if (parsed && typeof parsed === "object") return { arguments: parsed };
    } catch (_) {}
    // Otherwise consult the tool's input_schema (shipped from the backend
    // in capability.metadata.input_schema). Tools like `demo.now` set
    // additionalProperties=false with no string-typed slot — sending
    // `{text: prompt}` there trips "Additional properties not allowed".
    const capName = $("#capability-name").value.trim();
    const cap = CAPABILITIES.find((c) => c.type === "mcp" && c.name === capName);
    const schema = cap?.metadata?.input_schema;
    const slot = pickStringSlot(schema);
    if (slot) return { arguments: { [slot]: prompt } };
    if (schema && schema.additionalProperties === false) {
      // No string slot AND schema rejects extras → safest is to send empty
      // args; user prompt was effectively a comment for a no-arg tool.
      if (prompt) $("#composer-hint").textContent =
        `ℹ️ ${capName} 不接受 text 参数；本次以空 arguments 发送`;
      return { arguments: {} };
    }
    return { arguments: { text: prompt } };
  }
  if (type === "skills_sandbox") {
    const trimmed = prompt.trim();
    let inputs = { text: trimmed };
    try {
      const parsed = JSON.parse(trimmed);
      if (typeof parsed === "object") inputs = parsed;
    } catch (_) {}
    return { skill_id: $("#capability-name").value.trim(), inputs };
  }
  return {};
}

function renderAdapterResult(result, opts = {}) {
  if (!result) {
    const bubble = Thread.pushBubble("assistant", "(adapter 返回空)", { error: true, threadId: opts.threadId });
    return { bubble, text: "(adapter 返回空)", meta: "adapter empty", isError: true, citations: [] };
  }
  const isError = result.state === "failed";
  const citations = result.metadata?.citations || [];
  const text = result.result || "(no result)";
  const meta = result.metadata || {};

  const fragment = document.createDocumentFragment();
  // Give a one-line "why" before the raw payload when result is empty / 0 hits.
  const explanation = explainResult(meta, result.state, text);
  if (explanation) {
    const hint = document.createElement("div");
    hint.style.cssText = "background:var(--surface-2);border-radius:6px;padding:8px 10px;margin-bottom:8px;font-size:12px;color:var(--muted);";
    hint.textContent = explanation;
    fragment.appendChild(hint);
  }
  fragment.appendChild(document.createTextNode(text));
  // Captured separately so the persistence path has the full text (the
  // DOM bubble might be removed if the user switched threads mid-send).
  let preText = "";
  if (result.metadata) {
    const pre = document.createElement("pre");
    preText = JSON.stringify(
      { state: result.state, artifact_id: result.artifact_id, metadata: result.metadata },
      null, 2,
    );
    pre.textContent = preText;
    fragment.appendChild(pre);
  }
  const metaLabel = `state=${result.state}`;
  const bubble = Thread.pushBubble("assistant", fragment, {
    meta: metaLabel, error: isError, citations, threadId: opts.threadId,
  });
  const flatText = preText
    ? `${explanation ? explanation + "\n\n" : ""}${text}\n\n${preText}`
    : `${explanation ? explanation + "\n\n" : ""}${text}`;
  return { bubble, text: flatText, meta: metaLabel, isError, citations };
}

// Capability types the console currently has wired adapters for.
// Used to decide whether `/api/chat/send` actually executed an adapter
// or silently fell through to LLM/echo for an unwired intent.
const CHAT_WIRED_TYPES = new Set(["mcp", "skills_sandbox", "file_qa", "multimodal"]);

function _intentLabel(intentType) {
  // Friendly labels for the routing badge. Unknown values get echoed.
  return ({
    direct_answer: "💬 直接回答",
    clarification: "❓ 需澄清",
    plan: "🛠 PLAN（编排）",
    search: "🔍 AI 搜索",
    enterprise_knowledge: "📚 企业知识",
    file_qa: "📄 文件问答",
    multimodal: "🖼 多模态",
    personal_task: "📅 个人任务",
  })[intentType || ""] || `· ${intentType || "unknown"}`;
}

function _groundingLabel(status) {
  return ({
    allowed: "✓ allowed",
    clarify: "❓ 需澄清",
    unsupported: "⛔ 当前租户未启用",
    need_confirmation: "⚠ 高风险，待确认",
  })[status || ""] || status || "";
}

function buildChatMetaLine(data) {
  // Header shown above the bubble. The Thread.pushBubble renderer splits
  // on " · " and inserts dim separator dots, so the parts read like
  // "assistant · chat · adapter:file_qa · 📄 file_qa · task=completed".
  const parts = ["chat"];
  if (data.backend) parts.push(String(data.backend));
  if (data.capability_type) parts.push(`adapter:${data.capability_type}`);
  if (data.intent_type) parts.push(_intentLabel(data.intent_type));
  if (typeof data.took_ms === "number") parts.push(`${data.took_ms.toFixed(0)} ms`);
  return parts.join(" · ");
}

function buildChatBubbleContent(data, answerText) {
  // Routing trail rendered as a terminal-log block (one `[router] …`
  // line per signal) above the answer, matching the design reference.
  // The block uses the legacy `.routing-card` class so existing tests
  // and the `查看执行轨迹` toggle still find it, but the look is now
  // monospace text rather than a labelled grid card.
  const fragment = document.createDocumentFragment();
  const card = document.createElement("div");
  card.className = "routing-card";

  const intentLine = document.createElement("span");
  intentLine.className = "routing-row";
  intentLine.innerHTML =
    `<span class="routing-key">router</span>` +
    `<span class="routing-value">意图=<code>${escapeHtml(data.intent_type || "?")}</code>  ` +
    `门禁=<code>${escapeHtml(data.grounding_status || "?")}</code></span>`;
  card.appendChild(intentLine);

  const capName = data.capability_name || "—";
  const capType = data.capability_type || "—";
  const wired = capType !== "—" && CHAT_WIRED_TYPES.has(capType);
  const adapterMark = capType === "—"
    ? "无 adapter（纯 LLM）"
    : wired
      ? "已接入"
      : "未接入 · 回落 LLM";
  const capLine = document.createElement("span");
  capLine.className = "routing-row";
  capLine.innerHTML =
    `<span class="routing-key">router</span>` +
    `<span class="routing-value">能力=<code>${escapeHtml(capName)}</code> · ` +
    `<code>${escapeHtml(capType)}</code>  ` +
    `<span class="${wired ? "" : "routing-warn"}">${escapeHtml(adapterMark)}</span></span>`;
  card.appendChild(capLine);

  if (Array.isArray(data.notes) && data.notes.length) {
    const notesLine = document.createElement("span");
    notesLine.className = "routing-row";
    notesLine.innerHTML =
      `<span class="routing-key">notes</span>` +
      `<span class="routing-notes">${escapeHtml(data.notes.join(" · "))}</span>`;
    card.appendChild(notesLine);
  }
  fragment.appendChild(card);

  const answer = document.createElement("div");
  answer.className = "routing-answer";
  answer.textContent = answerText;
  fragment.appendChild(answer);
  return fragment;
}

// ---------- /api/submit rendering (mode = sync | task | confirm | clarify | unsupported) ----------

async function renderSubmitResult(data, ctx) {
  // Single entry point — picks the right render path off `data.mode` and
  // returns the same {bubble, text, meta, isError, citations} shape the
  // adapter path uses, so sendCurrentPersisted can persist deterministically.
  // `ctx` carries the per-request snapshot (signal, sessionId, threadId)
  // captured at the start of sendCurrentPersisted so all downstream
  // long-running renderers (SSE, poller) stay pinned to the originating
  // thread even when the user has since switched away.
  ctx = ctx || {};
  const mode = (data && data.mode) || "sync";
  if (mode === "sync") {
    if (data.stream_url) {
      return await renderSyncStream(data, ctx);
    }
    const text = data.answer || "(no response)";
    const bubble = Thread.pushBubble("assistant", buildChatBubbleContent(data, text), {
      meta: buildChatMetaLine(data),
      error: data.ok === false,
      citations: data.citations || [],
      threadId: ctx.threadId,
    });
    return {
      bubble,
      text: buildChatPersistText(data, text),
      meta: buildChatMetaLine(data),
      isError: data.ok === false,
      citations: data.citations || [],
    };
  }
  if (mode === "task") {
    return await renderTaskBubble(data, ctx);
  }
  if (mode === "confirm") {
    return renderAdvisoryBubble(data, "confirm", ctx);
  }
  if (mode === "clarify") {
    return renderAdvisoryBubble(data, "clarify", ctx);
  }
  if (mode === "unsupported") {
    return renderAdvisoryBubble(data, "unsupported", ctx);
  }
  // Unknown mode — fall back to rendering the raw payload as text.
  const bubble = Thread.pushBubble("assistant", JSON.stringify(data, null, 2), {
    meta: `mode=${mode}`, error: true, threadId: ctx.threadId,
  });
  return { bubble, text: JSON.stringify(data), meta: `mode=${mode}`, isError: true, citations: [] };
}

async function renderSyncStream(data, ctx) {
  // Push the bubble immediately with an empty answer body, then open an
  // EventSource and append each `event: chunk` payload to the body so
  // the user sees a ChatGPT-style progressive render. Resolves once the
  // stream emits `event: done` so sendCurrentPersisted gets a stable
  // text snapshot to persist.
  ctx = ctx || {};
  const fragment = buildChatBubbleContent(data, "");
  const bubble = Thread.pushBubble("assistant", fragment, {
    meta: `${buildChatMetaLine(data)}  ·  streaming…`,
    error: false,
    citations: data.citations || [],
    threadId: ctx.threadId,
  });
  const answerEl = bubble.querySelector(".routing-answer");
  const metaEl = bubble.querySelector(".bubble-meta");
  let accumulated = "";

  // Phase 2 streaming markdown: re-render the entire accumulated text on
  // every chunk so headings / lists / fenced code / math materialise
  // progressively (ChatGPT-style) instead of showing raw `## heading` text
  // until the stream finishes. This is O(n) per chunk in accumulated
  // length — fine up to ~20 KB answers; debounce via rAF if profiling
  // shows DOM thrash on very long replies. The render is idempotent
  // because marked + DOMPurify + enhanceCodeBlocks are pure functions of
  // `accumulated`, and we replace innerHTML wholesale each time.
  const canRenderMd =
    typeof window.marked !== "undefined" &&
    typeof window.DOMPurify !== "undefined" &&
    answerEl;
  // Initial paint: thinking dots until the first chunk lands. The SSE
  // can take seconds for a slow LLM, so an empty bubble is the worst
  // experience. Cleared by `rerender()` on the first chunk.
  if (answerEl) {
    answerEl.innerHTML = "";
    answerEl.appendChild(_makeThinkingDots());
  }
  const rerender = () => {
    if (!answerEl) return;
    if (!accumulated) {
      // Still waiting — keep dots, don't blank the bubble.
      return;
    }
    if (!canRenderMd) { answerEl.textContent = accumulated; return; }
    try {
      const html = window.DOMPurify.sanitize(window.marked.parse(accumulated, {
        breaks: true, gfm: true,
      }));
      answerEl.innerHTML = html;
      enhanceCodeBlocks(answerEl);
      renderMath(answerEl);
    } catch (_e) {
      // If marked/DOMPurify throws on partial-stream input, degrade to
      // plain text rather than breaking the bubble.
      answerEl.textContent = accumulated;
    }
  };

  await new Promise((resolve) => {
    // Build the URL with the snapshotted session — `Identity.queryString()`
    // without an override would read the live #session-input which may
    // already point at a different thread by the time the SSE opens.
    const url = `${BASE}${data.stream_url}?${Identity.queryString(ctx.sessionId)}`;
    const es = new EventSource(url);
    let renderAborted = false;
    // Abort signal from the per-thread-switch controller. When the user
    // switches threads we STOP rendering chunks (DOM writes), but we
    // intentionally leave the EventSource open so `accumulated` keeps
    // filling — the final answer must still land in `result.text` so
    // `sendCurrentPersisted` can write it to the ORIGINAL thread. If we
    // close()'d here, a fast switch right after send would lose the
    // assistant reply entirely (user comes back to thread A and finds
    // their question stranded with no answer).
    const onAbort = () => {
      renderAborted = true;
    };
    if (ctx.signal) {
      if (ctx.signal.aborted) {
        renderAborted = true;
      } else {
        ctx.signal.addEventListener("abort", onAbort, { once: true });
      }
    }
    const finish = () => {
      try { es.close(); } catch (_e) {}
      if (ctx.signal) ctx.signal.removeEventListener("abort", onAbort);
      if (metaEl && !renderAborted) {
        metaEl.textContent = buildChatMetaLine(data);
      }
      // Final re-render to apply any state added in the done payload —
      // skip if aborted, the bubble may already be torn down.
      if (!renderAborted) {
        rerender();
        Thread.scrollDown();
      }
      resolve();
    };
    es.addEventListener("ready", () => { /* connection live */ });
    es.addEventListener("chunk", (e) => {
      try {
        const payload = JSON.parse(e.data);
        const piece = String(payload.text || "");
        accumulated += piece;
        if (renderAborted) return;  // keep accumulating, just don't touch DOM
        rerender();
        Thread.scrollDown();
      } catch (_e) { /* ignore malformed chunks */ }
    });
    es.addEventListener("done", (e) => {
      try {
        const payload = JSON.parse(e.data);
        // Always capture the final text for persistence, even when
        // render is aborted — we still want the answer saved to the
        // original thread.
        if (payload.text) accumulated = String(payload.text);
      } catch (_e) {}
      finish();
    });
    es.onerror = () => {
      // EventSource fires onerror on natural close (readyState 2) too;
      // only treat it as failure if we never got any text AND we never
      // saw a done event. Honour `data.answer` (the eager pre-computed
      // answer the backend hands back at /api/submit time) as the
      // fallback — that's always available even when streaming dies.
      if (!accumulated && es.readyState !== EventSource.CLOSED) {
        accumulated = data.answer || "(stream connection failed)";
      }
      // finish() runs rerender() so the failure fallback also renders
      // as markdown — no need to set textContent here.
      finish();
    };
  });

  return {
    bubble,
    text: buildChatPersistText(data, accumulated || data.answer || ""),
    meta: buildChatMetaLine(data),
    isError: false,
    citations: data.citations || [],
  };
}

function renderAdvisoryBubble(data, kind, ctx) {
  // confirm / clarify / unsupported — no execution, just an advisory card
  // with an action button (only `confirm` actually resumes the task).
  ctx = ctx || {};
  const fragment = document.createDocumentFragment();
  fragment.appendChild(buildChatBubbleContent(data, ""));
  const card = document.createElement("div");
  card.className = `advisory advisory-${kind}`;
  const head = document.createElement("div");
  head.className = "advisory-head";
  head.textContent = {
    confirm: "⚠ 等待你确认",
    clarify: "❓ 需要澄清",
    unsupported: "⛔ 当前租户未启用该能力",
  }[kind] || kind;
  card.appendChild(head);
  const body = document.createElement("div");
  body.className = "advisory-body";
  body.textContent = data.guidance || "";
  card.appendChild(body);
  if (kind === "confirm" && data.task_id) {
    const actions = document.createElement("div");
    actions.className = "advisory-actions";
    const yes = document.createElement("button");
    yes.className = "primary";
    yes.textContent = "确认执行";
    const no = document.createElement("button");
    no.className = "ghost";
    no.textContent = "取消";
    const status = document.createElement("span");
    status.className = "advisory-status";
    actions.appendChild(yes);
    actions.appendChild(no);
    actions.appendChild(status);
    card.appendChild(actions);
    // Snapshot the session header at confirm-button-render time. If the
    // user lingers in the bubble and switches threads before clicking,
    // the POST still goes out with this thread's session, which is what
    // the backend session check requires.
    const sessionHeaders = Identity.snapshot(ctx.sessionId);
    yes.addEventListener("click", async () => {
      yes.disabled = true; no.disabled = true;
      status.textContent = "确认中…";
      try {
        await api.postJSON(
          `/api/tasks/${encodeURIComponent(data.task_id)}/confirm`,
          {},
          { headers: sessionHeaders },
        );
        status.textContent = "已确认，task 已恢复执行（查看面包屑日志）";
        // Start polling the same task and append results in a new tile
        // inside this bubble so the user sees the lifecycle continue.
        const tile = createTaskTile(data, { threadId: ctx.threadId });
        card.parentNode?.appendChild(tile.root);
        pollTaskUntilTerminal(data.task_id, tile, card.parentNode, ctx).catch(() => {});
      } catch (err) {
        status.textContent = `确认失败：${err.message}`;
        yes.disabled = false; no.disabled = false;
      }
    });
    no.addEventListener("click", async () => {
      yes.disabled = true; no.disabled = true;
      status.textContent = "取消中…";
      try {
        await api.postJSON(
          `/api/tasks/${encodeURIComponent(data.task_id)}/cancel`,
          {},
          { headers: sessionHeaders },
        );
        status.textContent = "已取消。";
      } catch (err) {
        status.textContent = `取消失败：${err.message}`;
      }
    });
  }
  fragment.appendChild(card);
  const bubble = Thread.pushBubble("assistant", fragment, {
    meta: `${buildChatMetaLine(data)}  ·  mode=${kind}`,
    error: kind === "unsupported",
    threadId: ctx.threadId,
  });
  return {
    bubble,
    text: `${buildChatPersistText(data, "")}\n\n[${kind}] ${data.guidance || ""}`,
    meta: `mode=${kind}`,
    isError: kind === "unsupported",
    citations: [],
  };
}

function createTaskTile(data, opts = {}) {
  // Renders as a terminal-log block (matching design Image 4): a single
  // header line `[task] id=… state=…`, then one log line per event,
  // then the final answer below as normal sans-serif text. The poller
  // mutates statusEl + eventsEl in place.
  const root = document.createElement("div");
  root.className = "task-tile";
  // Tag with thread of origin so the poller can refuse to mutate a
  // tile whose thread is no longer active.
  root.dataset.threadId = opts.threadId || currentThreadId || "";
  const head = document.createElement("div");
  head.className = "task-tile-head";
  const idEl = document.createElement("span");
  idEl.className = "task-tile-id";
  idEl.textContent = `[task] id=${data.task_id || "?"}`;
  const statusEl = document.createElement("span");
  statusEl.className = "task-status status-submitted";
  statusEl.textContent = "submitted";
  head.appendChild(idEl);
  head.appendChild(statusEl);
  root.appendChild(head);
  const eventsEl = document.createElement("ul");
  eventsEl.className = "task-events";
  root.appendChild(eventsEl);
  const answerEl = document.createElement("div");
  answerEl.className = "task-answer";
  root.appendChild(answerEl);
  return { root, statusEl, eventsEl, answerEl };
}

async function renderTaskBubble(data, ctx) {
  // Live-updating task tile. Polls /api/tasks/{tid}/status until terminal
  // and resolves the final {text, meta, ...} so persistence is correct.
  ctx = ctx || {};
  const fragment = document.createDocumentFragment();
  fragment.appendChild(buildChatBubbleContent(data, ""));
  const tile = createTaskTile(data, { threadId: ctx.threadId });
  fragment.appendChild(tile.root);
  const bubble = Thread.pushBubble("assistant", fragment, {
    meta: `${buildChatMetaLine(data)}  ·  mode=task`,
    threadId: ctx.threadId,
  });
  const finalTask = await pollTaskUntilTerminal(data.task_id, tile, bubble, ctx);
  const finalAnswer = finalTask?.answer || data.answer || "(task 完成但无答复)";
  const isError = (finalTask?.status === "failed") || (finalTask?.status === "canceled");
  return {
    bubble,
    text: buildTaskPersistText(data, finalTask, finalAnswer),
    meta: `${buildChatMetaLine(data)}  ·  task=${finalTask?.status || "?"}`,
    isError,
    citations: finalTask?.citations || [],
  };
}

function buildTaskPersistText(data, task, answer) {
  // Plain-text breadcrumbs that survive a thread reload.
  const lines = [
    `[router] 意图=${data.intent_type || "?"}  门禁=${data.grounding_status || "?"}`,
    `[router] 能力=${data.capability_name || "—"} · ${data.capability_type || "—"}`,
    `[task] id=${data.task_id || "?"}  state=${task?.status || "?"}`,
  ];
  for (const ev of (task?.events || [])) {
    lines.push(`[task] ${ev.ts?.slice(11, 19) || ""} ${ev.status} — ${ev.message}`);
  }
  lines.push("", answer);
  return lines.join("\n");
}

async function pollTaskUntilTerminal(taskId, tile, scrollAnchor, ctx) {
  // Polls /api/tasks/{taskId}/status until a terminal state. Updates the
  // tile incrementally; renders the answer below the event list when done.
  // `ctx` carries the snapshot — when its signal aborts (thread switch),
  // the loop exits cleanly so we stop mutating a tile whose thread is
  // no longer active.
  ctx = ctx || {};
  const seen = new Set();
  const headers = Identity.snapshot(ctx.sessionId);
  while (true) {
    if (ctx.signal && ctx.signal.aborted) return null;
    let data;
    try {
      data = await api.getJSON(`/api/tasks/${encodeURIComponent(taskId)}/status`, {
        headers,
        signal: ctx.signal,
      });
    } catch (err) {
      if (err && (err.name === "AbortError" || /AbortError|aborted/.test(String(err.message || "")))) {
        return null;
      }
      const li = document.createElement("li");
      li.textContent = `polling failed: ${err.message}`;
      li.className = "task-event task-event-error";
      tile.eventsEl.appendChild(li);
      return null;
    }
    if (ctx.signal && ctx.signal.aborted) return null;
    const task = data.task;
    tile.statusEl.textContent = task.status;
    tile.statusEl.className = `task-status status-${task.status}`;
    for (const ev of task.events || []) {
      const key = `${ev.ts}|${ev.status}|${ev.message}`;
      if (seen.has(key)) continue;
      seen.add(key);
      const li = document.createElement("li");
      li.className = `task-event task-event-${ev.status}`;
      li.textContent = `[task] ${(ev.ts || "").slice(11, 19)} ${ev.status} — ${ev.message}`;
      tile.eventsEl.appendChild(li);
    }
    if (task.is_terminal) {
      tile.answerEl.textContent = task.answer || "(no answer)";
      Thread.scrollDown();
      return task;
    }
    if (scrollAnchor) Thread.scrollDown();
    await new Promise((r) => setTimeout(r, 700));
  }
}

function buildChatPersistText(data, answerText) {
  // Flat text fallback persisted into chat_messages so reloading a thread
  // shows the routing breadcrumbs even though the DOM card is rebuilt.
  const lines = [
    `[router] 意图=${data.intent_type || "?"}  门禁=${data.grounding_status || "?"}`,
    `[router] 能力=${data.capability_name || "—"} · ${data.capability_type || "—"}`,
  ];
  if (Array.isArray(data.notes) && data.notes.length) {
    lines.push(`[router] notes: ${data.notes.join(" · ")}`);
  }
  lines.push("", answerText);
  return lines.join("\n");
}

function explainResult(meta, state, resultText) {
  if (state === "failed") {
    const cls = meta.error_class || "Error";
    const code = meta.error_code ? ` (${meta.error_code})` : "";
    // Prefer the structured message; fall back to the adapter's result text;
    // truncate so a noisy stack trace doesn't blow up the bubble.
    const raw = (meta.error_message || resultText || "").trim();
    const reason = raw ? raw.split(/\r?\n/)[0].slice(0, 240) : "无错误描述";
    return `❌ ${cls}${code} — ${reason}`;
  }
  // Successful session_recent that broadened scope to user-wide — surface
  // it so the user knows their file was found even though it was uploaded
  // under a previous chat thread's session.
  if (meta.mode === "session_recent" && meta.scope_fallback === "user_wide") {
    const tail = meta.hit_count === 0 ? "但 query 未命中任何 chunk" : `命中 ${meta.hit_count} 条`;
    return `ℹ️ 当前 session 没有文件，已自动扩展到该用户的近期文件 — ${tail}。`;
  }
  if ("hit_count" in meta && meta.hit_count === 0) {
    if (meta.mode === "session_recent" && meta.scope_fallback === "none") {
      return "ℹ️ 你的工作区里还没有任何文件。请先上传或在文件面板点「问」绑定具体文件。";
    }
    if (meta.mode === "session_recent" && (!meta.file_ids || meta.file_ids.length === 0)) {
      return "ℹ️ session_recent 模式没找到当前 session 的文件。先上传 / 点文件面板的「问」绑定具体文件。";
    }
    return "ℹ️ 查询命中 0 条；试着换更短的关键词，或确认文件已 indexed（右侧文件面板状态）。";
  }
  if (meta.descriptions && meta.descriptions.length && meta.citations && meta.citations.length === 0) {
    return "ℹ️ 多模态描述生成了，但问题没有命中描述里的关键词。提示：默认 describer 是 StubDescriber，返回固定演示内容。";
  }
  return "";
}

function flashHint(msg) {
  const hint = $("#composer-hint");
  hint.textContent = msg;
  hint.style.color = "var(--bad)";
  setTimeout(() => { hint.style.color = ""; }, 3000);
}

// ---------- SSE ----------

function subscribe(taskId, onEvent) {
  const url = `${BASE}/api/stream/task/${encodeURIComponent(taskId)}?${Identity.queryString()}`;
  const es = new EventSource(url);
  $("#stream-status").textContent = "连接中…";
  ["stream.ready", "task.started", "step.transition", "task.completed"].forEach((name) => {
    es.addEventListener(name, (e) => {
      let evt = { event_type: name };
      try { evt = JSON.parse(e.data); } catch (_) {}
      pushEventRow(evt);
      onEvent(evt);
      if (name === "task.completed") {
        es.close();
        $("#stream-status").textContent = "已断开";
      }
    });
  });
  es.onerror = () => {
    $("#stream-status").textContent = "连接错误";
  };
  $("#stream-status").textContent = "已连接";
  return { close: () => es.close() };
}

// ---------- misc ----------

function randomId() {
  return Math.random().toString(36).slice(2) + Date.now().toString(36);
}

function pickStringSlot(schema) {
  // Look for a string-typed property in the input_schema we can stuff the
  // raw user prompt into. Prefers conventional names (text/prompt/query/
  // input/message) when present so demo.echo still works.
  if (!schema || typeof schema !== "object") return null;
  const props = schema.properties;
  if (!props || typeof props !== "object") return null;
  const preferred = ["text", "prompt", "query", "input", "message"];
  for (const key of preferred) {
    if (props[key] && props[key].type === "string") return key;
  }
  for (const [key, val] of Object.entries(props)) {
    if (val && val.type === "string") return key;
  }
  return null;
}

function escapeHtml(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

// ---------- health probe ----------

async function pingHealth() {
  const pill = $("#health-pill");
  try {
    await api.getJSON("/api/health");
    pill.classList.add("online");
    pill.classList.remove("offline");
    pill.textContent = "online";
  } catch (err) {
    pill.classList.add("offline");
    pill.classList.remove("online");
    pill.textContent = "offline";
  }
}

// ---------- demo seed + smoke ----------

$("#seed-btn").addEventListener("click", async () => {
  const btn = $("#seed-btn");
  btn.disabled = true;
  const oldText = btn.textContent;
  btn.textContent = "灌入中…";
  try {
    await ensureThread().catch(() => "");  // anchor to a real session
    const data = await api.postJSON("/api/demo/seed", {});
    const names = (data.created || []).map((f) => `${f.name} (${f.lifecycle?.state})`).join(", ");
    const errLines = (data.errors || []).map(
      (e) => `⚠ ${e.name} @ ${e.stage}: ${e.error}`,
    ).join("\n");
    const root = data.idriver_root ? `\n\nidriver_root=${data.idriver_root}` : "";
    const seedText =
      `✓ 灌入 ${data.created.length} 个文件：${names}` +
      (errLines ? `\n\n${errLines}` : "") +
      root;
    const seedBubble = Thread.pushBubble("assistant", seedText, {
      meta: "demo seed", error: (data.errors || []).length > 0,
    });
    await persistAssistantBubble(seedBubble, seedText, "demo seed");
    await refreshFiles();
    // Auto-bind the latest text file so the next file_qa send works without
    // the user having to click anything.
    // startsWith — the old `startswith` typo always returned undefined,
    // forcing the fallback path. Both lines now line up so the seed binds
    // the first non-image file as expected.
    const textFile = data.created.find((f) => f.mime_type && !f.mime_type.startsWith?.("image/"))
                  || data.created.find((f) => (f.mime_type || "").indexOf("image/") === -1);
    if (textFile) {
      pendingFileId = textFile.file_id;
      $("#composer-hint").textContent = `已绑定 file=${textFile.file_id.slice(0, 8)}…  现在直接发 file_qa 就能问`;
    }
  } catch (err) {
    Thread.pushBubble("assistant", `✗ 灌入失败：${err.message}`, { error: true });
  } finally {
    btn.disabled = false;
    btn.textContent = oldText;
  }
});

$("#smoke-btn").addEventListener("click", async () => {
  const btn = $("#smoke-btn");
  btn.disabled = true;
  const oldText = btn.textContent;
  btn.textContent = "跑 smoke…";
  await ensureThread().catch(() => "");
  const threadId = currentThreadId;
  // Snapshot session header alongside threadId so a thread switch
  // mid-smoke doesn't cause the side-channel POSTs to land with the
  // wrong X-Session-Id and get 409'd.
  const headers = Identity.snapshot();
  const userPrompt = "运行 smoke：每个 wired adapter 各跑一次";
  const userBubble = Thread.pushBubble("user", userPrompt, { meta: "demo smoke", threadId });
  if (threadId) {
    api.postJSON(
      `/api/threads/${threadId}/messages`,
      {
        role: "user", content: userPrompt,
        metadata: { side_channel: true, backend: "demo smoke" },
      },
      { headers },
    ).then((r) => {
      const mid = r?.message?.message_id;
      if (mid) userBubble.dataset.messageId = mid;
    }).catch(() => {});
  }
  try {
    const data = await api.postJSON("/api/demo/smoke", {});
    for (const r of data.results || []) {
      if (r.skipped) {
        const sk = `⏭ ${r.label} — ${r.skipped}`;
        const skBubble = Thread.pushBubble("assistant", sk, { meta: "skipped" });
        await persistAssistantBubble(skBubble, sk, `smoke skipped · ${r.label}`);
        continue;
      }
      const isError = r.state === "failed";
      const resultText = r.result || "(no result)";
      const metaText = r.metadata ? `\n\n${JSON.stringify(r.metadata, null, 2)}` : "";
      const fragment = document.createDocumentFragment();
      fragment.appendChild(document.createTextNode(resultText));
      if (r.metadata) {
        const pre = document.createElement("pre");
        pre.textContent = JSON.stringify(r.metadata, null, 2);
        fragment.appendChild(pre);
      }
      const bubble = Thread.pushBubble("assistant", fragment, {
        meta: `${r.label} · state=${r.state}`,
        error: isError,
        citations: r.metadata?.citations || [],
      });
      await persistAssistantBubble(bubble, `${resultText}${metaText}`, `${r.label} · state=${r.state}`);
    }
  } catch (err) {
    const failText = `✗ smoke 失败：${err.message}`;
    const failBubble = Thread.pushBubble("assistant", failText, { error: true });
    await persistAssistantBubble(failBubble, failText, "demo smoke error");
  } finally {
    btn.disabled = false;
    btn.textContent = oldText;
  }
});

// ---------- identity apply ----------

$("#identity-apply").addEventListener("click", async () => {
  pendingFileId = "";
  $("#composer-hint").textContent = "identity 切换；文件绑定已清空";
  await Promise.all([pingHealth(), refreshFiles(), refreshCapabilities()]);
});

// ---------- boot ----------

// ---------- thread persistence + sidebar ----------

let currentThreadId = "";

// Per-thread-switch AbortController. Every long-running async path
// captures the current `signal` at start; on a thread switch we abort
// the previous controller and mint a new one, which both cancels any
// pending fetch (signal-aware) AND fires the EventSource cleanup we
// register via `signal.addEventListener('abort', () => es.close())`.
// Without this, an SSE stream started in thread A keeps writing tokens
// into a DOM node that was moved/wiped by `loadThread(B)`, producing
// the "cross-thread bubble" bleed bug.
let _threadSwitchAbort = new AbortController();

function _resetThreadScope() {
  _threadSwitchAbort.abort();
  _threadSwitchAbort = new AbortController();
  return _threadSwitchAbort.signal;
}

// Silence AbortError specifically; rethrow anything else. Used by the
// non-blocking branches of `loadThread` that we don't want to flash a
// hint for when the user just navigated away.
function _silenceAbort(err) {
  if (err && (err.name === "AbortError" || /AbortError|aborted/.test(String(err.message || "")))) {
    return;
  }
  throw err;
}

// Threads with an in-flight chat round-trip (user message persisted,
// assistant streaming + assistant-message persistence pending). Used by
// `loadThread` to render a "正在生成回答..." placeholder when the user
// navigates back to a thread whose assistant reply hasn't landed in the
// DB yet — without this they'd see only the user message and assume the
// reply was lost.
const _activeStreams = new Map();

function _markStreamActive(threadId, prompt) {
  if (!threadId) return;
  _activeStreams.set(threadId, { prompt, startedAt: Date.now() });
}

function _clearStreamActive(threadId) {
  if (threadId) _activeStreams.delete(threadId);
}

// Three pulsing dots. Used (a) as a placeholder assistant bubble during
// /api/submit and (b) inside the streaming bubble's answer area before
// the first chunk lands. CSS keyframe lives in styles.css → .thinking-dots.
function _makeThinkingDots() {
  const wrap = document.createElement("div");
  wrap.className = "thinking-dots";
  wrap.setAttribute("aria-label", "正在思考中");
  wrap.innerHTML = "<span></span><span></span><span></span>";
  return wrap;
}

function _pad2(n) { return n < 10 ? `0${n}` : `${n}`; }

function formatRelativeTime(iso) {
  // Sidebar needs to distinguish multiple "新对话" rows; show whichever of
  // (today HH:MM / yesterday HH:MM / Mon DD) is least ambiguous.
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const now = new Date();
  const sameDay =
    d.getFullYear() === now.getFullYear() &&
    d.getMonth() === now.getMonth() &&
    d.getDate() === now.getDate();
  const hhmm = `${_pad2(d.getHours())}:${_pad2(d.getMinutes())}`;
  if (sameDay) return `今天 ${hhmm}`;
  const yesterday = new Date(now);
  yesterday.setDate(yesterday.getDate() - 1);
  if (
    d.getFullYear() === yesterday.getFullYear() &&
    d.getMonth() === yesterday.getMonth() &&
    d.getDate() === yesterday.getDate()
  ) return `昨天 ${hhmm}`;
  const sameYear = d.getFullYear() === now.getFullYear();
  return sameYear
    ? `${d.getMonth() + 1}/${d.getDate()} ${hhmm}`
    : `${d.getFullYear()}/${d.getMonth() + 1}/${d.getDate()}`;
}

// Pure paint — accepts the `/api/threads` response. Split off so
// `loadThread` can paint sidebar without a duplicate fetch.
function _renderThreadsData(data) {
  closeThreadMenu();
  const threads = (data && data.threads) || [];
  const ul = $("#thread-list");
  ul.innerHTML = "";
  if (!threads.length) {
    ul.innerHTML = `<li class="muted small" style="padding:8px">还没有对话历史。点击「＋ 新对话」开始。</li>`;
    return threads;
  }
  for (const t of threads) {
    const li = document.createElement("li");
    li.className = "thread-item" + (t.thread_id === currentThreadId ? " active" : "");
    const stamp = formatRelativeTime(t.last_message_at || t.updated_at || t.created_at);
    const sessionSuffix = (t.session_id || t.thread_id || "").slice(0, 10);
    li.innerHTML = `
      <div class="thread-item-body">
        <span class="thread-item-title" title="${escapeHtml(t.title)}">${escapeHtml(t.title)}</span>
        <span class="thread-item-meta" title="session=${escapeHtml(t.session_id || "")}">${escapeHtml(stamp)} · ${escapeHtml(sessionSuffix)}</span>
      </div>
      <button class="thread-item-menu" title="更多" aria-label="更多" type="button">⋯</button>
    `;
    li.addEventListener("click", (e) => {
      if (e.target.closest(".thread-item-menu")) return;
      loadThread(t.thread_id);
    });
    li.querySelector(".thread-item-menu").addEventListener("click", (e) => {
      e.stopPropagation();
      openThreadMenu(e.currentTarget, t);
    });
    ul.appendChild(li);
  }
  return threads;
}

async function refreshThreads() {
  let data;
  try {
    data = await api.getJSON("/api/threads");
  } catch (_err) {
    data = { threads: [] };
  }
  return _renderThreadsData(data);
}

// ---------- per-thread context menu (rename / share / copy id / clear / delete) ----------

let _threadMenuEl = null;
let _threadMenuOutsideHandler = null;

function closeThreadMenu() {
  if (_threadMenuEl) {
    _threadMenuEl.remove();
    _threadMenuEl = null;
  }
  if (_threadMenuOutsideHandler) {
    document.removeEventListener("click", _threadMenuOutsideHandler);
    document.removeEventListener("keydown", _threadMenuOutsideHandler);
    _threadMenuOutsideHandler = null;
  }
}

function openThreadMenu(anchorBtn, thread) {
  closeThreadMenu();
  const menu = document.createElement("div");
  menu.className = "thread-menu";
  menu.setAttribute("role", "menu");
  const items = [
    { act: "rename", label: "重命名", danger: false },
    { act: "share",  label: "分享会话", danger: false },
    { act: "copy",   label: "复制会话 ID", danger: false },
    { act: "clear",  label: "清除历史记录", danger: true },
    { act: "delete", label: "删除", danger: true },
  ];
  for (const item of items) {
    const btn = document.createElement("button");
    btn.className = "thread-menu-item" + (item.danger ? " danger" : "");
    btn.dataset.act = item.act;
    btn.type = "button";
    btn.setAttribute("role", "menuitem");
    btn.textContent = item.label;
    btn.addEventListener("click", (e) => {
      e.stopPropagation();
      closeThreadMenu();
      handleThreadMenuAction(item.act, thread);
    });
    menu.appendChild(btn);
  }
  // Position next to the trigger button. Append first so we can measure
  // the menu's own size, then clamp into the viewport.
  document.body.appendChild(menu);
  menu.style.position = "fixed";
  menu.style.visibility = "hidden";
  const rect = anchorBtn.getBoundingClientRect();
  const margin = 8;
  const menuW = menu.offsetWidth;
  const menuH = menu.offsetHeight;
  let left = rect.right + 6;
  let top = rect.top;
  if (left + menuW + margin > window.innerWidth) {
    // Flip to the left of the trigger if there's no room on the right.
    left = Math.max(margin, rect.left - menuW - 6);
  }
  if (top + menuH + margin > window.innerHeight) {
    top = Math.max(margin, window.innerHeight - menuH - margin);
  }
  menu.style.top = `${Math.round(top)}px`;
  menu.style.left = `${Math.round(left)}px`;
  menu.style.visibility = "";
  _threadMenuEl = menu;
  // Click outside / Escape closes. `.contains()` instead of `===` so a
  // click on the `⋯` glyph text node (the button's child) still counts
  // as clicking the trigger and won't immediately close the menu.
  _threadMenuOutsideHandler = (e) => {
    if (e.type === "keydown") {
      if (e.key === "Escape") closeThreadMenu();
      return;
    }
    if (!menu.contains(e.target) && !anchorBtn.contains(e.target)) closeThreadMenu();
  };
  // Defer so the click that opened it doesn't immediately close it.
  setTimeout(() => {
    document.addEventListener("click", _threadMenuOutsideHandler);
    document.addEventListener("keydown", _threadMenuOutsideHandler);
  }, 0);
}

async function handleThreadMenuAction(act, thread) {
  if (act === "rename") {
    const next = window.prompt("重命名会话", thread.title || "");
    if (next == null) return;  // cancelled
    const trimmed = next.trim();
    if (!trimmed || trimmed === thread.title) return;
    try {
      await api.patchJSON(`/api/threads/${encodeURIComponent(thread.thread_id)}`, {
        title: trimmed,
      });
      await refreshThreads();
    } catch (err) {
      flashHint(`重命名失败：${err.message}`);
    }
    return;
  }
  if (act === "share") {
    // Open the existing share modal but target THIS thread regardless
    // of the currently active one. We stash the picked thread_id on the
    // modal so the "复制 Markdown" button knows which thread to dump
    // (without this, it would walk the visible DOM = current thread).
    try {
      const data = await api.postJSON(
        `/api/threads/${encodeURIComponent(thread.thread_id)}/share`, {},
      );
      const modal = $("#share-modal");
      const input = $("#share-link-input");
      input.value = data.share_url || `/share/${data.share_token}`;
      input.dataset.shareToken = data.share_token || "";
      modal.dataset.sourceThreadId = thread.thread_id;
      setShareFeedback("");
      modal.classList.remove("hidden");
    } catch (err) {
      flashHint(`生成分享链接失败：${err.message}`);
    }
    return;
  }
  if (act === "copy") {
    try {
      await navigator.clipboard?.writeText(thread.thread_id);
      flashHint("✓ 会话 ID 已复制");
    } catch (_e) {
      flashHint("剪贴板不可用；ID = " + thread.thread_id.slice(0, 12) + "…");
    }
    return;
  }
  if (act === "clear") {
    if (!window.confirm(`确定清除「${thread.title || thread.thread_id.slice(0, 8)}」的全部历史消息？此操作不可撤销。`)) return;
    try {
      await api.postJSON(`/api/threads/${encodeURIComponent(thread.thread_id)}/clear`, {});
      if (thread.thread_id === currentThreadId) {
        // Switch-trigger #4: clearing the active thread is effectively
        // a swap to "empty". Anything still streaming into that bubble
        // container must stop now.
        _resetThreadScope();
        Thread.el.innerHTML = "";
      }
      await refreshThreads();
    } catch (err) {
      flashHint(`清除失败：${err.message}`);
    }
    return;
  }
  if (act === "delete") {
    if (!window.confirm(`确定删除「${thread.title || thread.thread_id.slice(0, 8)}」？删除后无法恢复。`)) return;
    try {
      await api.deleteJSON(`/api/threads/${encodeURIComponent(thread.thread_id)}`);
    } catch (err) {
      flashHint(`删除失败：${err.message}`);
      return;
    }
    if (thread.thread_id === currentThreadId) {
      // Switch-trigger #5: same reasoning as clear — kill any in-flight
      // work attached to the now-deleted thread.
      _resetThreadScope();
      currentThreadId = "";
      Thread.el.innerHTML = "";
    }
    await refreshThreads();
    return;
  }
}

function applyThreadSession(thread) {
  // Each thread carries a unique session_id minted on the server. Mirror it
  // into the topbar input so X-Session-Id on every request stays scoped to
  // the conversation, and so the user can see which session they're in.
  if (!thread || !thread.session_id) return;
  const input = $("#session-input");
  if (input && input.value !== thread.session_id) {
    input.value = thread.session_id;
  }
}

let _ensureThreadInFlight = null;

async function ensureThread() {
  if (currentThreadId) return currentThreadId;
  // Concurrency guard: two near-simultaneous callers (e.g. send + upload
  // racing on a fresh console) used to mint two threads, then the second
  // one would overwrite currentThreadId and the first batch of messages
  // would land in the now-orphaned first thread → "session 不全".
  if (_ensureThreadInFlight) return _ensureThreadInFlight;
  _ensureThreadInFlight = (async () => {
    try {
      // Switch-trigger #2: minting a new thread is a session swap. Kill
      // anything still tied to whatever the user had before.
      _resetThreadScope();
      const data = await api.postJSON("/api/threads", {});
      currentThreadId = data.thread.thread_id;
      applyThreadSession(data.thread);
      await refreshThreads();
      // New thread → new session → previous session's files don't apply.
      pendingFileId = "";
      await refreshFiles();
      return currentThreadId;
    } finally {
      _ensureThreadInFlight = null;
    }
  })();
  return _ensureThreadInFlight;
}

async function persistAssistantBubble(bubble, content, meta) {
  // Most assistant bubbles (chat / adapter results) flow through
  // sendCurrentPersisted and get persisted there. The side-channel
  // bubbles produced by seed / smoke / upload used to be ephemeral —
  // they showed in the chat box, vanished on thread switch, and made
  // the saved session look "missing data". Persist them too whenever a
  // thread is active so the conversation transcript is whole.
  const threadId = currentThreadId;
  if (!threadId || !bubble || !content) return;
  // Snapshot the session header now — if the user switches threads
  // while this POST is in flight, we still want it to land in the
  // correct (= still current at call time) thread, which means the
  // X-Session-Id header must match THIS thread's session even if the
  // topbar input has since flipped.
  const headers = Identity.snapshot();
  try {
    const res = await api.postJSON(
      `/api/threads/${threadId}/messages`,
      {
        role: "assistant",
        content,
        metadata: {
          backend: meta || "",
          error: bubble.classList.contains("error"),
          side_channel: true,
        },
      },
      { headers },
    );
    const mid = res?.message?.message_id;
    if (mid) bubble.dataset.messageId = mid;
  } catch (err) {
    console.warn("ephemeral bubble persistence failed:", err);
    flashHint(`⚠ 该消息未存档: ${err.message}`);
  }
}

async function loadThread(threadId) {
  // Switch-trigger #1: kill any work tied to the previous thread (SSE,
  // pollers, in-flight fetches) BEFORE we touch any global state.
  const signal = _resetThreadScope();
  // Kick off all three reads in parallel. We render messages as soon as
  // the thread fetch lands; the file / sidebar reads paint into the
  // panels independently. This trims the perceived switch latency from
  // 3*RTT to ~1*RTT.
  const threadP = api.getJSON(`/api/threads/${encodeURIComponent(threadId)}`, { signal });
  const filesP = api.getJSON("/api/files", { signal });
  const threadsP = api.getJSON("/api/threads", { signal });

  let data;
  try {
    data = await threadP;
  } catch (err) {
    if (err && (err.name === "AbortError" || /AbortError|aborted/.test(String(err.message || "")))) return;
    flashHint(`加载会话失败：${err.message}`);
    return;
  }
  // The user clicked yet another thread before this load resolved.
  if (signal.aborted) return;
  currentThreadId = threadId;
  applyThreadSession(data.thread);
  // Send button reflects the NEW thread's busy state — e.g. if you
  // jump into a thread whose stream is still running in background,
  // the button should still pulse so you know you'd be queueing.
  _updateSendButtonBusy();
  // Files are scoped per session; switching threads ⇒ drop the stale
  // pendingFileId from the previous thread.
  pendingFileId = "";
  Thread.el.innerHTML = "";
  for (const m of data.messages || []) {
    const meta = m.role === "assistant"
      ? (m.metadata?.backend ? `assistant · ${m.metadata.backend}` : "assistant")
      : m.role;
    Thread.pushBubble(m.role, m.content, {
      meta,
      citations: m.citations || [],
      error: m.metadata?.error === true,
      messageId: m.message_id,
      feedback: m.metadata?.feedback?.rating || "",
      tookMs: m.metadata?.took_ms,
      threadId,
    });
  }
  // If we navigated back to a thread whose round-trip is still
  // streaming (user clicked away mid-LLM call and clicked back),
  // surface a "正在生成回答..." placeholder so they understand the
  // reply isn't lost — it's still being computed in a background
  // EventSource. When the assistant-message persistence lands, the
  // sidebar refresh will move that thread to the top; clicking again
  // will reload and show the persisted reply (placeholder gone).
  const active = _activeStreams.get(threadId);
  if (active) {
    const placeholder = Thread.pushBubble("assistant", _makeThinkingDots(), {
      meta: "正在生成回答…（已切回，回答仍在后台生成）",
      threadId,
    });
    placeholder.classList.add("thinking");
  }
  // Non-blocking: files panel + sidebar update in background. The
  // canvas is already painted at this point, so a slow file-list fetch
  // doesn't stall the perceived switch.
  filesP
    .then((files) => {
      if (signal.aborted) return;
      _renderFilesData(files);
    })
    .catch(_silenceAbort);
  threadsP
    .then((threads) => {
      if (signal.aborted) return;
      _renderThreadsData(threads);
    })
    .catch(_silenceAbort);
}

$("#new-thread-btn").addEventListener("click", async () => {
  // Switch-trigger #3: explicit "新对话". Abort anything tied to the
  // outgoing thread so its in-flight SSE / pollers don't write into
  // the fresh blank canvas.
  _resetThreadScope();
  Thread.el.innerHTML = "";
  currentThreadId = "";
  await ensureThread();
});

// ---------- share modal ----------

function setShareFeedback(text) {
  const el = $("#share-feedback");
  if (!el) return;
  el.textContent = text;
  if (!text) return;
  setTimeout(() => { if (el.textContent === text) el.textContent = ""; }, 2000);
}

function threadToMarkdown() {
  const lines = [];
  for (const wrap of Thread.el.children) {
    if (!wrap.classList?.contains("bubble")) continue;
    const role = wrap.classList.contains("user") ? "**user**"
              : wrap.classList.contains("assistant") ? "**assistant**"
              : "**system**";
    const body = wrap.querySelector(".bubble-body");
    const text = (body ? body.innerText : wrap.innerText).trim();
    if (!text) continue;
    lines.push(`${role}:\n\n${text}\n`);
  }
  return lines.join("\n---\n\n");
}

async function openShareModal() {
  const modal = $("#share-modal");
  const input = $("#share-link-input");
  setShareFeedback("");
  // Clear any sourceThreadId left over from a per-thread-menu open;
  // the toolbar button shares the CURRENT thread by definition.
  delete modal.dataset.sourceThreadId;
  modal.classList.remove("hidden");

  if (!currentThreadId) {
    input.value = "(还没有会话；先发一条消息)";
    return;
  }
  if (Thread.el.children.length === 0) {
    input.value = "(会话为空，没什么可分享)";
    return;
  }
  input.value = "生成中…";
  try {
    const data = await api.postJSON(
      `/api/threads/${encodeURIComponent(currentThreadId)}/share`,
      {},
    );
    input.value = data.share_url || `/share/${data.share_token}`;
    input.dataset.shareToken = data.share_token || "";
  } catch (err) {
    input.value = `生成失败：${err.message}`;
  }
}

function closeShareModal() {
  $("#share-modal").classList.add("hidden");
}

if ($("#share-thread-btn")) {
  $("#share-thread-btn").addEventListener("click", openShareModal);
}
if ($("#share-modal-close")) {
  $("#share-modal-close").addEventListener("click", closeShareModal);
}
if ($("#share-copy-link")) {
  $("#share-copy-link").addEventListener("click", async () => {
    const input = $("#share-link-input");
    const url = (input.value || "").trim();
    if (!url || url.startsWith("(") || url.startsWith("生成")) return;
    try {
      await navigator.clipboard?.writeText(url);
      setShareFeedback("✓ 链接已复制");
    } catch (_e) {
      input.select();
      setShareFeedback("已选中，按 ⌘C / Ctrl+C 复制");
    }
  });
}
if ($("#share-copy-md")) {
  $("#share-copy-md").addEventListener("click", async () => {
    // If the modal was opened from the per-thread `⋯` menu for a thread
    // that isn't the currently active one, walking Thread.el (visible
    // DOM) gives us the WRONG conversation's text. Fetch the source
    // thread's messages from the API in that case.
    const modal = $("#share-modal");
    const sourceThreadId = modal.dataset.sourceThreadId;
    let md = "";
    setShareFeedback("生成中…");
    if (sourceThreadId && sourceThreadId !== currentThreadId) {
      try {
        const data = await api.getJSON(`/api/threads/${encodeURIComponent(sourceThreadId)}`);
        md = (data.messages || []).map((m) => {
          const role = m.role === "user" ? "**user**"
                    : m.role === "assistant" ? "**assistant**"
                    : `**${m.role}**`;
          const text = String(m.content || "").trim();
          return text ? `${role}:\n\n${text}\n` : "";
        }).filter(Boolean).join("\n---\n\n");
      } catch (err) {
        setShareFeedback(`抓取消息失败：${err.message}`);
        return;
      }
    } else {
      md = threadToMarkdown();
    }
    if (!md) {
      setShareFeedback("会话为空");
      return;
    }
    try {
      await navigator.clipboard?.writeText(md);
      setShareFeedback("✓ Markdown 已复制");
    } catch (_e) {
      setShareFeedback("剪贴板不可用");
    }
  });
}
if ($("#share-modal")) {
  $("#share-modal").addEventListener("click", (e) => {
    if (e.target === $("#share-modal")) closeShareModal();
  });
}

// Per-thread queue of prompts waiting for the current in-flight send to
// finish. When a user hits send while the same thread is already busy
// (`_activeStreams.has(threadId)`), we push to this queue instead of
// firing concurrently — concurrent streams interleave their SSE chunks
// into both bubbles and produce a scrambled conversation. The first
// caller for a given thread is responsible for draining the queue in
// its finally block.
//
// Two operations:
//   * push (default Enter) — appends to back of queue (FIFO).
//   * unshift (Cmd/Ctrl+Enter) — inserts at FRONT, like a "BTW" / queue-
//     jump, so urgent corrections land before any older pending prompts.
const _pendingPrompts = new Map();

function _enqueuePrompt(threadId, prompt, { jumpQueue = false } = {}) {
  const q = _pendingPrompts.get(threadId) || [];
  if (jumpQueue) q.unshift(prompt);
  else q.push(prompt);
  _pendingPrompts.set(threadId, q);
  return q.length;
}

function _shiftPrompt(threadId) {
  const q = _pendingPrompts.get(threadId);
  if (!q || !q.length) return null;
  const next = q.shift();
  if (!q.length) _pendingPrompts.delete(threadId);
  return next;
}

function _updateSendButtonBusy() {
  const btn = $("#send-btn");
  if (!btn) return;
  const tid = currentThreadId;
  const busy = tid && _activeStreams.has(tid);
  const depth = (tid && (_pendingPrompts.get(tid) || []).length) || 0;
  if (busy) {
    btn.classList.add("busy");
    btn.title = depth > 0
      ? `处理中 · 已排队 ${depth} 条 (回车继续排队,Cmd+Enter 插队)`
      : "处理中… 回车排队下一条";
  } else {
    btn.classList.remove("busy");
    btn.title = "";
  }
}

// The actual per-message send pipeline. Sequential when called from the
// dispatcher below; concurrent calls would re-enter _activeStreams and
// scramble bubbles — only the dispatcher should call this.
const _originalSend = sendCurrent;
async function _doSendOnce(prompt, threadId) {
  // Snapshot taken AT request start. From this point on, every downstream
  // async writer (renderSubmitResult / renderSyncStream / pollTaskUntilTerminal
  // / persistAssistantBubble / the two POST /messages calls below) MUST
  // use these snapshots rather than reading Identity.session / currentThreadId
  // live. Otherwise a thread switch mid-flight would:
  //   1. Re-target the SSE bubble into the new thread's DOM (visible bleed)
  //   2. Send the persist POST with the new thread's X-Session-Id (409 reject)
  // The signal here is the per-switch AbortController; when the user
  // switches we abort it, which closes the SSE and cancels the in-flight
  // fetches that consume it.
  const ctx = {
    threadId,
    sessionId: $("#session-input").value.trim() || "default-session",
    signal: _threadSwitchAbort.signal,
  };
  const persistHeaders = Identity.snapshot(ctx.sessionId);

  // Register the in-flight stream so `loadThread` can show a "still
  // generating" placeholder if the user navigates back here before the
  // assistant persistence completes. Cleared in the finally below.
  _markStreamActive(threadId, prompt);
  _updateSendButtonBusy();

  // Fire user-message persistence in parallel with /api/submit. Before
  // this change persistence ran AFTER the whole _originalSend() chain
  // resolved (including the SSE done event), which for slow LLMs is
  // 30-180 s. Anyone who switched threads and clicked back in that
  // window saw "blank canvas" because the GET /api/threads/{tid}
  // returned an empty messages array. Now the user message hits the
  // DB within ~100 ms of clicking send, so a thread reload sees it
  // even mid-stream.
  const persistErrors = [];
  const userPersistP = api
    .postJSON(
      `/api/threads/${threadId}/messages`,
      { role: "user", content: prompt },
      { headers: persistHeaders },
    )
    .catch((err) => {
      persistErrors.push(`user: ${err.message}`);
      return null;
    });

  try {
    const startedAt = Date.now();
    // _originalSend reads prompt from #prompt-input, but the dispatcher
    // has already cleared the input and is passing prompt explicitly.
    // Stuff the queued prompt back into the input briefly so sendCurrent
    // picks it up. This is the smallest possible change to sendCurrent
    // — alternative would be to refactor sendCurrent to take a prompt
    // arg, which touches many more callers.
    const inputEl = $("#prompt-input");
    const restoreInput = inputEl ? inputEl.value : "";
    if (inputEl) inputEl.value = prompt;
    const result = await _originalSend(ctx);
    if (inputEl && inputEl.value === "") inputEl.value = restoreInput;

    // Null result = validation failure (no bubbles pushed); no persistence.
    if (!result || !result.userBubble) {
      await userPersistP;
      return;
    }

    // Elapsed time on the assistant bubble (skip if no assistant — pure
    // validation/early-return path already handled above).
    if (result.assistantBubble) {
      const tookMs = Date.now() - startedAt;
      result.assistantBubble.dataset.tookMs = String(tookMs);
      const timeEl = result.assistantBubble.querySelector(".bubble-time");
      if (timeEl) timeEl.textContent = formatElapsed(tookMs);
    }

    // Thread switched while _originalSend was awaiting the LLM/adapter?
    const switchedAway = currentThreadId !== threadId;
    if (switchedAway) {
      for (const node of [result.userBubble, result.timeline, result.assistantBubble]) {
        if (node && node.parentNode) node.parentNode.removeChild(node);
      }
      flashHint("⚠ 你切换了对话，本次回答已保存到原对话");
    }

    // Resolve the early-fired user-persist so we can stamp the
    // message_id onto the bubble.
    const userRes = await userPersistP;
    const userMid = userRes?.message?.message_id;
    if (userMid && result.userBubble) result.userBubble.dataset.messageId = userMid;
    if (result.assistantText) {
      try {
        const aiRes = await api.postJSON(
          `/api/threads/${threadId}/messages`,
          {
            role: "assistant",
            content: result.assistantText,
            citations: result.citations || [],
            metadata: {
              backend: result.assistantMeta || "",
              error: !!result.isError,
              took_ms: Number(result.assistantBubble?.dataset.tookMs) || 0,
            },
          },
          { headers: persistHeaders },
        );
        const aiMid = aiRes?.message?.message_id;
        if (aiMid && result.assistantBubble) result.assistantBubble.dataset.messageId = aiMid;
      } catch (err) {
        persistErrors.push(`assistant: ${err.message}`);
      }
    }
    // Placeholder swap (see commentary inline).
    if (
      currentThreadId === threadId
      && result.assistantBubble
      && !result.assistantBubble.parentNode
    ) {
      loadThread(threadId).catch(() => {});
    }
    await refreshThreads().catch(() => {});
    if (persistErrors.length) {
      console.warn("thread persistence failed:", persistErrors);
      flashHint(`⚠ 消息未存档: ${persistErrors[0]}`);
    }
  } finally {
    _clearStreamActive(threadId);
    _updateSendButtonBusy();
  }
}

// Public dispatcher — the one wired to the send button. Reads the input,
// validates, then either runs immediately (when the thread is idle) or
// appends to that thread's queue (when busy). The first-in-line caller
// is responsible for draining the queue after their _doSendOnce resolves.
async function sendCurrentPersisted(opts = {}) {
  const inputEl = $("#prompt-input");
  const prompt = inputEl ? inputEl.value.trim() : "";
  if (!prompt) return flashHint("先输入 prompt");
  const threadId = await ensureThread().catch(() => "");
  if (!threadId) return;
  if (inputEl) inputEl.value = "";

  // Thread already busy → queue. The active call will pick this up.
  if (_activeStreams.has(threadId)) {
    const depth = _enqueuePrompt(threadId, prompt, { jumpQueue: !!opts.jumpQueue });
    flashHint(
      opts.jumpQueue
        ? `⚡ 已插队 — 当前完成后立即处理`
        : `已排队 #${depth} — 当前完成后自动发送`,
    );
    _updateSendButtonBusy();
    return;
  }

  // Idle — run this prompt now, then drain anything queued meanwhile.
  try {
    await _doSendOnce(prompt, threadId);
    while (true) {
      const next = _shiftPrompt(threadId);
      if (next == null) break;
      _updateSendButtonBusy();
      try {
        await _doSendOnce(next, threadId);
      } catch (err) {
        console.warn("queued send failed:", err);
        flashHint(`队列里一条失败：${err.message || err}`);
      }
    }
  } finally {
    _updateSendButtonBusy();
  }
}

// Re-bind send button + Enter to the persisted variant.
$("#send-btn").removeEventListener("click", sendCurrent);
$("#send-btn").addEventListener("click", sendCurrentPersisted);
// @deprecated — the original keydown handler bound near the top of the
// file was an anonymous lambda, so this `removeEventListener(() => {})`
// can never resolve it. The upstream lambda was neutered to a no-op
// (see the // ---------- send ---------- block) so we can keep this line
// here as a deprecation marker until the matching addEventListener above
// is dropped.
$("#prompt-input").removeEventListener("keydown", () => {});
$("#prompt-input").addEventListener("keydown", (e) => {
  if (e.isComposing || e.keyCode === 229) return;
  if (e.key === "Enter" && !e.shiftKey) {
    e.preventDefault();
    // Cmd+Enter (mac) / Ctrl+Enter (win/linux) → "BTW" / queue jump.
    // The thread's current send keeps running, but this prompt is
    // inserted at the FRONT of the queue so it runs next instead of
    // waiting behind older pending entries. Plain Enter pushes to the
    // back like a normal FIFO.
    const jumpQueue = e.metaKey || e.ctrlKey;
    sendCurrentPersisted({ jumpQueue });
  }
});

async function bootActiveThread() {
  // Console should never sit in a "no thread, no session" limbo — that's
  // where messages would silently land on the legacy default-session and
  // get orphaned. If the user has any thread, jump to the most recent;
  // otherwise mint a fresh one so a unique session_id is in scope from
  // the very first keystroke.
  let threads = [];
  try {
    const data = await api.getJSON("/api/threads");
    threads = data.threads || [];
  } catch (_err) {
    threads = [];
  }
  if (threads.length > 0) {
    await loadThread(threads[0].thread_id);
    return;
  }
  await ensureThread();
}

/**
 * @deprecated Standalone share viewer (`webui/share.html` + `share.js`)
 * is served at `GET /share/{token}` and replaces this code path entirely.
 * The in-SPA boot only ever called this when `window.SHARED_TOKEN` was
 * truthy, and SHARED_TOKEN is now always empty (see index.html). Kept
 * as a marker until the matching `READ_ONLY` check + boot guard below
 * are dropped together.
 */
async function bootSharedViewer(token) {
  document.body.classList.add("shared-viewer");
  Thread.el.innerHTML = "";
  Thread.pushBubble("assistant", "加载只读分享…", { meta: "share viewer" });
  try {
    const data = await fetch(`${BASE}/api/share/${encodeURIComponent(token)}`).then((r) => {
      if (!r.ok) throw new Error(`${r.status}`);
      return r.json();
    });
    const snap = data.snapshot;
    Thread.el.innerHTML = "";
    document.title = `${snap.thread.title || "shared"} · ArkClaw`;
    for (const m of snap.messages || []) {
      const meta = m.role === "assistant"
        ? (m.metadata?.backend ? `assistant · ${m.metadata.backend}` : "assistant")
        : m.role;
      Thread.pushBubble(m.role, m.content, {
        meta,
        citations: m.citations || [],
        error: m.metadata?.error === true,
        tookMs: m.metadata?.took_ms,
      });
    }
  } catch (err) {
    Thread.el.innerHTML = "";
    Thread.pushBubble("assistant", `✗ 加载失败：${err.message}`, { error: true, meta: "share viewer" });
  }
}

(async function boot() {
  if (READ_ONLY) {
    await bootSharedViewer(window.SHARED_TOKEN);
    return;
  }
  await pingHealth();
  await refreshCapabilities();
  await refreshFiles();
  await refreshThreads();
  // Pull the user into an active session right away so the very first
  // upload / send is scoped correctly — no more orphaned messages on
  // default-session before the user thinks to click "+ 新对话".
  await bootActiveThread();
  applyModeDefaults();
  setInterval(pingHealth, 15000);
})();
