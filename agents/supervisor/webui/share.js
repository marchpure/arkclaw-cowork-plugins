/* Standalone share-viewer logic.
 *
 * No dependency on app.js. The page is served by `GET /share/{token}` and
 * fetches exactly one endpoint — `GET /api/share/{token}` — which already
 * returns an identity-stripped snapshot. We render bubbles into the
 * pre-built shell in share.html.
 */

(function () {
  "use strict";

  var BASE = (window.SHARE_BASE || "").replace(/\/+$/, "");
  var TOKEN = window.SHARE_TOKEN || "";
  var titleEl = document.getElementById("share-title");
  var metaEl = document.getElementById("share-meta");
  var threadEl = document.getElementById("share-thread");
  var errorEl = document.getElementById("share-error");

  function escapeHtml(value) {
    return String(value == null ? "" : value).replace(/[&<>"']/g, function (c) {
      return ({"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"})[c];
    });
  }

  function formatDate(iso) {
    if (!iso) return "";
    var d = new Date(iso);
    if (isNaN(d.getTime())) return iso;
    var y = d.getFullYear();
    var m = String(d.getMonth() + 1).padStart(2, "0");
    var day = String(d.getDate()).padStart(2, "0");
    var hh = String(d.getHours()).padStart(2, "0");
    var mm = String(d.getMinutes()).padStart(2, "0");
    return y + "-" + m + "-" + day + " " + hh + ":" + mm;
  }

  // Phase 2: wrap every <pre><code> with a header (language label only;
  // no copy button in the read-only viewer) and run highlight.js when
  // available. Mirrors enhanceCodeBlocks() in app.js but produces the
  // same DOM the live console emits so the CSS selectors align.
  function enhanceCodeBlocks(body) {
    var pres = body.querySelectorAll("pre");
    for (var i = 0; i < pres.length; i++) {
      var pre = pres[i];
      if (pre.parentElement && pre.parentElement.classList.contains("code-block-wrapper")) continue;
      var code = pre.querySelector("code");
      var lang = "code";
      var hadExplicitLang = false;
      if (code && code.className) {
        var m = /(?:^|\s)language-([\w+-]+)/.exec(code.className);
        if (m) { lang = m[1]; hadExplicitLang = true; }
      }
      if (code && typeof window.hljs !== "undefined") {
        try {
          if (hadExplicitLang) {
            window.hljs.highlightElement(code);
          } else {
            var auto = window.hljs.highlightAuto(code.textContent || "");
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
        } catch (_e) { /* silent */ }
      }
      var wrapper = document.createElement("div");
      wrapper.className = "code-block-wrapper";
      var header = document.createElement("div");
      header.className = "code-block-header";
      var label = document.createElement("span");
      label.className = "code-block-lang";
      label.textContent = lang;
      header.appendChild(label);
      pre.parentNode.insertBefore(wrapper, pre);
      wrapper.appendChild(header);
      wrapper.appendChild(pre);
    }
  }

  // Phase 2: KaTeX auto-render after marked + DOMPurify + enhanceCodeBlocks.
  // throwOnError:false handles partial / malformed TeX gracefully; the
  // outer try/catch is defense in depth for any thrown errors from the
  // delimiter walker itself.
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
        ignoredTags: ["script", "noscript", "style", "textarea", "pre", "code", "option"],
        throwOnError: false,
      });
    } catch (_e) { /* silent */ }
  }

  function sourceFileName(c) {
    var meta = c && c.metadata ? c.metadata : {};
    if (meta.file_name) return String(meta.file_name);
    if (meta.file && meta.file.name) return String(meta.file.name);
    var sid = String(c.file_id || c.source_id || "");
    if (sid) return sid.slice(0, 8);
    return "(unknown file)";
  }

  function renderSourcesDrawer(citations) {
    var drawer = document.createElement("details");
    drawer.className = "sources";
    var summary = document.createElement("summary");
    summary.textContent = "Sources (" + citations.length + ")";
    drawer.appendChild(summary);
    var ol = document.createElement("ol");
    ol.className = "sources-list";
    for (var i = 0; i < citations.length; i++) {
      var c = citations[i] || {};
      var idx = i + 1;
      var li = document.createElement("li");
      li.className = "source-item";
      li.setAttribute("data-source-index", String(idx));
      var meta = document.createElement("span");
      meta.className = "source-meta";
      var anchor = document.createElement("a");
      anchor.className = "source-anchor-link";
      anchor.id = "source-" + idx;
      anchor.textContent = "[" + idx + "]";
      meta.appendChild(anchor);
      var name = document.createElement("span");
      name.className = "source-name";
      name.textContent = sourceFileName(c);
      meta.appendChild(name);
      if (c.page != null && c.page !== "") {
        var loc = document.createElement("span");
        loc.className = "source-loc";
        loc.textContent = "p" + c.page;
        meta.appendChild(loc);
      }
      li.appendChild(meta);
      if (c.snippet) {
        var p = document.createElement("p");
        p.className = "source-snippet";
        p.textContent = c.snippet;
        li.appendChild(p);
      }
      ol.appendChild(li);
    }
    drawer.appendChild(ol);
    return drawer;
  }

  function renderBubble(message) {
    var role = message.role || "assistant";
    var wrap = document.createElement("article");
    wrap.className = "share-bubble " + role + (message.metadata && message.metadata.error ? " error" : "");

    var meta = document.createElement("div");
    meta.className = "share-bubble-meta";
    var metaParts = [role];
    if (message.metadata && message.metadata.backend) {
      metaParts.push(String(message.metadata.backend));
    }
    if (message.created_at) {
      metaParts.push(formatDate(message.created_at));
    }
    meta.textContent = metaParts.join(" · ");
    wrap.appendChild(meta);

    var content = message.content || "";
    var citations = Array.isArray(message.citations) ? message.citations : [];
    var isError = !!(message.metadata && message.metadata.error);
    var canMarkdown = role === "assistant" && !isError
      && typeof window.marked !== "undefined"
      && typeof window.DOMPurify !== "undefined";

    // Same file_qa raw-dump suppression as the live console: when the
    // assistant body is the plaintext fallback and we already have
    // structured citations, hide the dump and let the drawer carry the
    // answer.
    var isFileQaRawDump = canMarkdown
      && citations.length > 0
      && content.indexOf("问题：") === 0
      && content.indexOf("命中片段：") !== -1;

    var body = document.createElement("div");
    body.className = "share-bubble-body";
    if (isFileQaRawDump) {
      body.style.display = "none";
    } else if (canMarkdown) {
      body.innerHTML = window.DOMPurify.sanitize(window.marked.parse(content, {
        breaks: true,
        gfm: true,
      }));
      enhanceCodeBlocks(body);
      renderMath(body);
    } else {
      body.textContent = content;
    }
    wrap.appendChild(body);

    if (citations.length) {
      wrap.appendChild(renderSourcesDrawer(citations));
    }
    return wrap;
  }

  function showError(text) {
    titleEl.textContent = "无法加载分享";
    metaEl.textContent = "";
    errorEl.hidden = false;
    errorEl.textContent = text;
  }

  if (!TOKEN || TOKEN === "__SHARED_TOKEN__") {
    showError("分享链接缺少 token；请确认 URL 完整。");
    return;
  }

  fetch(BASE + "/api/share/" + encodeURIComponent(TOKEN), {
    headers: { "Accept": "application/json" },
  }).then(function (res) {
    if (!res.ok) {
      throw new Error(res.status + " " + res.statusText);
    }
    return res.json();
  }).then(function (payload) {
    var snap = payload.snapshot || payload;
    var thread = snap.thread || {};
    var messages = snap.messages || [];
    titleEl.textContent = thread.title || "(未命名对话)";
    var stamps = [];
    if (thread.created_at)      stamps.push("创建 " + formatDate(thread.created_at));
    if (thread.last_message_at) stamps.push("最近 " + formatDate(thread.last_message_at));
    stamps.push(messages.length + " 条消息");
    metaEl.textContent = stamps.join("  ·  ");

    threadEl.innerHTML = "";
    if (messages.length === 0) {
      var empty = document.createElement("p");
      empty.className = "share-bubble system";
      empty.textContent = "（这个对话还没有消息内容）";
      threadEl.appendChild(empty);
      return;
    }
    for (var i = 0; i < messages.length; i++) {
      threadEl.appendChild(renderBubble(messages[i]));
    }
  }).catch(function (err) {
    showError("加载失败：" + (err && err.message ? err.message : err));
  });
})();
