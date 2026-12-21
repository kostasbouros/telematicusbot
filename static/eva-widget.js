/*
 * MatiX website chat widget. Add one line to any page, just before </body>:
 *
 *   <script src="https://YOUR-EVA-HOST/app/static/eva-widget.js" defer
 *           data-lang="el" data-color="#2563EB" data-position="right"></script>
 *
 * Options (all optional, as data- attributes on the script tag):
 *   data-eva-url        Where MatiX runs. Default: the host the script was loaded from.
 *   data-lang           "el" (default) or "en": the panel's text and MatiX's starting language.
 *   data-color          Launcher and header colour. Default #2563EB. Text and icons turn dark when white
 *                       would be below 4.5:1 contrast on it (WCAG AA).
 *   data-position       "right" (default) or "left".
 *   data-teaser         "on" (default) or "off": the greeting bubble beside the launcher.
 *   data-teaser-delay   Milliseconds before the greeting shows. Default 4000.
 *   data-product        A product id from Admin > Settings > PRODUCTS (e.g. "product-a"): the chat starts on that
 *                       product and skips the picker. Leave it out on pages that are not about one product.
 *
 * MatiX runs inside the panel (an iframe), loaded on the first click only, and stays loaded while the
 * visitor is on the page, so closing and reopening keeps the conversation.
 */
(function () {
  "use strict";
  if (window.__evaWidget) return;
  window.__evaWidget = true;

  var script = document.currentScript || document.querySelector('script[src*="eva-widget.js"]');
  var data = (script && script.dataset) || {};
  var scriptOrigin = script && script.src ? new URL(script.src, location.href).origin : location.origin;
  var evaUrl = new URL(data.evaUrl || "/", scriptOrigin + "/");
  var lang = data.lang === "en" ? "en" : "el";
  var color = /^#([0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$/.test(data.color || "") ? data.color : "#2563EB";
  var fg = contrastWithWhite(color) >= 4.5 ? "#fff" : "#0F172A";  // A6: dark text on a light brand colour
  var side = data.position === "left" ? "left" : "right";
  var teaserOn = data.teaser !== "off";
  // Only an id's shape is checked here; MatiX ignores an id that is not in its product list (the picker shows).
  var product = /^[a-z0-9](?:[a-z0-9-]{0,38}[a-z0-9])?$/.test(data.product || "") ? data.product : "";
  var teaserDelay = parseInt(data.teaserDelay, 10);
  if (isNaN(teaserDelay)) teaserDelay = 4000;

  function contrastWithWhite(hex) {
    var h = hex.slice(1);
    if (h.length < 6) h = h.replace(/./g, "$&$&");
    var lum = [0, 2, 4].map(function (i) {
      var c = parseInt(h.substr(i, 2), 16) / 255;
      return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
    });
    return 1.05 / (0.2126 * lum[0] + 0.7152 * lum[1] + 0.0722 * lum[2] + 0.05);
  }

  var TEXT = {
    el: {
      open: "Συνομιλία με το MatiX", close: "Κλείσιμο", expand: "Άνοιγμα σε νέα καρτέλα",
      name: "MatiX", status: "Ψηφιακός βοηθός · Online",
      teaser: "Γεια σας! 👋 Είμαι το MatiX. Χρειάζεστε βοήθεια με τη συσκευή ή την πλατφόρμα;",
      dismiss: "Απόκρυψη μηνύματος", footer: "Το MatiX είναι ψηφιακός βοηθός (AI) και μπορεί να κάνει λάθη.",
      title: "Συνομιλία υποστήριξης με το MatiX"
    },
    en: {
      open: "Chat with MatiX", close: "Close", expand: "Open in a new tab",
      name: "MatiX", status: "Virtual assistant · Online",
      teaser: "Hi! 👋 I'm MatiX. Need help with your tracker or the platform?",
      dismiss: "Hide message", footer: "MatiX is an AI assistant and can make mistakes.",
      title: "Support chat with MatiX"
    }
  }[lang];

  var ICONS = {
    chat: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 4h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H8l-4 4V6a2 2 0 0 1 2-2z" fill="currentColor"/><circle cx="8.5" cy="11" r="1.3" fill="var(--eva-color)"/><circle cx="12" cy="11" r="1.3" fill="var(--eva-color)"/><circle cx="15.5" cy="11" r="1.3" fill="var(--eva-color)"/></svg>',
    close: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18" stroke="currentColor" stroke-width="2.2" stroke-linecap="round"/></svg>',
    expand: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 4h6v6M20 4l-8 8M10 6H6a2 2 0 0 0-2 2v10a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-4" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    agent: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3a7 7 0 0 0-7 7v3a2 2 0 0 0 2 2h1v-6H7a5 5 0 0 1 10 0h-1v6h1.2A4 4 0 0 1 13 18.9V18h-2v3h2a6 6 0 0 0 5.9-5H19a2 2 0 0 0 2-2v-4a7 7 0 0 0-7-7h-2z" fill="currentColor"/></svg>'
  };

  var CSS = [
    ":host{all:initial;--eva-color:" + color + ";--eva-fg:" + fg + ";font-family:system-ui,-apple-system,'Segoe UI',Roboto,'Noto Sans',sans-serif}",
    "*{box-sizing:border-box}",
    ".launcher{position:fixed;bottom:20px;" + side + ":20px;width:60px;height:60px;border-radius:50%;border:0;cursor:pointer;",
    "background:var(--eva-color);color:var(--eva-fg);box-shadow:0 8px 24px rgba(15,23,42,.25);display:grid;place-items:center;",
    "z-index:2147483000;transition:transform .2s ease,box-shadow .2s ease}",
    ".launcher:hover{transform:scale(1.06);box-shadow:0 10px 28px rgba(15,23,42,.3)}",
    ".launcher:focus-visible,.teaser button:focus-visible{outline:3px solid #1E293B;outline-offset:2px;box-shadow:0 0 0 7px #fff}",
    ".icon-btn:focus-visible{outline:3px solid var(--eva-fg);outline-offset:-3px}",
    ".launcher svg{width:28px;height:28px;transition:transform .2s ease}",
    ".launcher .i-close{display:none}.open .launcher .i-chat{display:none}.open .launcher .i-close{display:block}",
    ".open .launcher svg{transform:rotate(90deg)}",
    ".teaser{position:fixed;bottom:92px;" + side + ":20px;max-width:280px;background:#fff;color:#0F172A;border-radius:16px;",
    "padding:14px 36px 14px 14px;box-shadow:0 10px 30px rgba(15,23,42,.18);font-size:14px;line-height:1.45;",
    "z-index:2147483000;cursor:pointer;display:flex;gap:10px;align-items:flex-start;opacity:0;transform:translateY(8px);",
    "pointer-events:none;visibility:hidden;transition:opacity .25s ease,transform .25s ease,visibility 0s linear .25s;",
    "border:1px solid #E2E8F0}",
    ".teaser.show{opacity:1;transform:none;pointer-events:auto;visibility:visible;transition:opacity .25s ease,transform .25s ease}",
    ".teaser .msg{border:0;background:none;padding:0;margin:0;font:inherit;color:inherit;text-align:left;cursor:pointer}",
    ".teaser .x{position:absolute;top:6px;right:6px;width:24px;height:24px;border:0;background:transparent;color:#64748B;",
    "cursor:pointer;border-radius:50%;display:grid;place-items:center}.teaser .x:hover{background:#F1F5F9}",
    ".teaser .x svg{width:14px;height:14px}",
    ".avatar{flex:none;width:36px;height:36px;border-radius:50%;background:var(--eva-color);display:grid;",
    "place-items:center;position:relative;color:var(--eva-fg)}.avatar svg{width:20px;height:20px}",
    ".avatar .dot{position:absolute;right:-1px;bottom:-1px;width:11px;height:11px;border-radius:50%;background:#22C55E;",
    "border:2px solid #fff}",
    ".panel{position:fixed;bottom:92px;" + side + ":20px;width:400px;height:min(660px,calc(100vh - 112px));background:#F8FAFC;",
    "border-radius:18px;overflow:hidden;box-shadow:0 18px 50px rgba(15,23,42,.28);z-index:2147483001;display:flex;",
    "flex-direction:column;opacity:0;transform:translateY(12px) scale(.98);transform-origin:bottom " + side + ";",
    "pointer-events:none;visibility:hidden;transition:opacity .2s ease,transform .2s ease,visibility 0s linear .2s}",
    ".open .panel{opacity:1;transform:none;pointer-events:auto;visibility:visible;transition:opacity .2s ease,transform .2s ease}",
    ".header{background:var(--eva-color);color:var(--eva-fg);padding:14px 12px 14px 16px;display:flex;align-items:center;gap:12px}",
    ".header .avatar{background:rgba(255,255,255,.18);width:40px;height:40px}.header .avatar .dot{border-color:var(--eva-color)}",
    ".who{flex:1;min-width:0}.who b{display:block;font-size:16px;font-weight:700;letter-spacing:-.01em}",
    ".who span{display:block;font-size:12.5px;opacity:.9;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}",
    ".icon-btn{width:34px;height:34px;border:0;border-radius:10px;background:transparent;color:var(--eva-fg);cursor:pointer;",
    "display:grid;place-items:center}.icon-btn:hover{background:rgba(255,255,255,.16)}.icon-btn svg{width:18px;height:18px}",
    ".body{flex:1;position:relative;background:#F8FAFC}",
    ".body iframe{position:absolute;inset:0;width:100%;height:100%;border:0}",
    ".loading{position:absolute;inset:0;display:grid;place-items:center;color:#64748B;font-size:14px}",
    ".loading i{width:28px;height:28px;border:3px solid #E2E8F0;border-top-color:var(--eva-color);border-radius:50%;",
    "animation:spin .8s linear infinite}@keyframes spin{to{transform:rotate(360deg)}}",
    ".footer{font-size:11.5px;color:#64748B;text-align:center;padding:7px 12px;background:#fff;border-top:1px solid #E2E8F0}",
    "@media (max-width:520px){.panel{inset:0;width:100%;height:100%;border-radius:0;bottom:0}",
    ".open .launcher{display:none}.teaser{max-width:calc(100vw - 40px)}}",
    "@media (prefers-reduced-motion:reduce){*{transition:none!important;animation:none!important}}"
  ].join("");

  var host = document.createElement("div");
  host.id = "eva-widget";
  var root = host.attachShadow({ mode: "open" });
  root.innerHTML =
    "<style>" + CSS + "</style>" +
    '<div class="wrap">' +
    '<div class="teaser">' +
    '<div class="avatar">' + ICONS.agent + '<span class="dot"></span></div>' +
    '<button class="msg" type="button">' + TEXT.teaser + "</button>" +
    '<button class="x" type="button" aria-label="' + TEXT.dismiss + '">' + ICONS.close + "</button></div>" +
    '<section class="panel" role="dialog" aria-label="' + TEXT.title + '" aria-hidden="true">' +
    '<header class="header"><div class="avatar">' + ICONS.agent + '<span class="dot"></span></div>' +
    '<div class="who"><b>' + TEXT.name + "</b><span>" + TEXT.status + "</span></div>" +
    '<button class="icon-btn expand" type="button" aria-label="' + TEXT.expand + '" title="' + TEXT.expand + '">' + ICONS.expand + "</button>" +
    '<button class="icon-btn close" type="button" aria-label="' + TEXT.close + '" title="' + TEXT.close + '">' + ICONS.close + "</button>" +
    "</header>" +
    '<div class="body"><div class="loading"><i></i></div></div>' +
    '<div class="footer">' + TEXT.footer + "</div>" +
    "</section>" +
    '<button class="launcher" type="button" aria-label="' + TEXT.open + '" aria-expanded="false">' +
    '<span class="i-chat">' + ICONS.chat + '</span><span class="i-close">' + ICONS.close + "</span></button>" +
    "</div>";

  var wrap = root.querySelector(".wrap");
  var panel = root.querySelector(".panel");
  var body = root.querySelector(".body");
  var launcher = root.querySelector(".launcher");
  var teaser = root.querySelector(".teaser");
  var frame = null;

  function chatUrl() {
    var url = new URL(evaUrl.href);
    url.searchParams.set("embed", "true");
    url.searchParams.set("embed_options", "light_theme");
    url.searchParams.set("widget", "1");
    url.searchParams.set("lang", lang);
    if (product) url.searchParams.set("product", product);
    return url.href;
  }

  function hideTeaser(remember) {
    teaser.classList.remove("show");
    if (remember) {
      try { sessionStorage.setItem("eva-teaser-dismissed", "1"); } catch (e) { /* storage blocked */ }
    }
  }

  function setOpen(open) {
    wrap.classList.toggle("open", open);
    panel.setAttribute("aria-hidden", String(!open));
    launcher.setAttribute("aria-expanded", String(open));
    launcher.setAttribute("aria-label", open ? TEXT.close : TEXT.open);
    if (open) {
      hideTeaser(true);
      if (!frame) {
        frame = document.createElement("iframe");
        frame.title = TEXT.title;
        frame.src = chatUrl();
        frame.allow = "clipboard-write";
        frame.addEventListener("load", function () {
          var spinner = body.querySelector(".loading");
          if (spinner) spinner.remove();
        });
        body.appendChild(frame);
      }
      setTimeout(function () { frame.focus(); }, 250);
    } else {
      launcher.focus();
    }
  }

  launcher.addEventListener("click", function () { setOpen(!wrap.classList.contains("open")); });
  root.querySelector(".close").addEventListener("click", function () { setOpen(false); });
  root.querySelector(".expand").addEventListener("click", function () {
    var url = new URL(evaUrl.href);
    url.searchParams.set("lang", lang);
    if (product) url.searchParams.set("product", product);
    window.open(url.href, "_blank", "noopener");
  });
  teaser.addEventListener("click", function (event) {
    if (event.target.closest(".x")) { event.stopPropagation(); hideTeaser(true); return; }
    setOpen(true);
  });
  document.addEventListener("keydown", function (event) {
    if (event.key === "Escape" && wrap.classList.contains("open")) setOpen(false);
  });

  function mount() {
    document.body.appendChild(host);
    var dismissed = false;
    try { dismissed = sessionStorage.getItem("eva-teaser-dismissed") === "1"; } catch (e) { /* storage blocked */ }
    if (teaserOn && !dismissed) {
      setTimeout(function () {
        if (!wrap.classList.contains("open")) teaser.classList.add("show");
      }, teaserDelay);
    }
  }
  if (document.body) mount(); else document.addEventListener("DOMContentLoaded", mount);
})();
