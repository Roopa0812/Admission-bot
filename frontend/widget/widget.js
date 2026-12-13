/*! Admission Bot website widget.
 *  Add ONE line before </body> on your website:
 *    <script src="https://YOUR-BOT-HOST/widget.js" data-key="pk_..." defer></script>
 *  Optional attributes: data-position="left|right"  data-color="#2f5bea"  data-label="Chat with us"
 *                       data-open="true" (open when the page loads)
 *  The chat itself runs in an iframe from your bot host, so your site's CSS and scripts cannot
 *  touch it (and it cannot touch your page). Browser API: AdmissionBot.open() / close() / toggle().
 */
(function () {
  "use strict";
  if (window.AdmissionBot && window.AdmissionBot.loaded) return;

  var script = document.currentScript;
  if (!script) {
    var all = document.querySelectorAll("script[data-key]");
    script = all[all.length - 1] || null;
  }
  if (!script) return;

  var key = script.getAttribute("data-key") || "";
  if (!/^pk_[A-Za-z0-9_-]{8,}$/.test(key)) {
    console.warn("[AdmissionBot] missing or invalid data-key; the chat widget was not added.");
    return;
  }
  var origin;
  try { origin = new URL(script.src, location.href).origin; } catch (e) { return; }

  var side = script.getAttribute("data-position") === "left" ? "left" : "right";
  var color = script.getAttribute("data-color") || "#2f5bea";
  if (!/^#[0-9a-fA-F]{6}$/.test(color)) color = "#2f5bea";
  var label = (script.getAttribute("data-label") || "Chat with us").slice(0, 40);

  function css(el, styles) {
    for (var k in styles) el.style.setProperty(k, styles[k]); // CSSOM: allowed by strict site CSPs
  }

  var root = document.createElement("div");
  root.setAttribute("data-admission-bot", "");
  css(root, { position: "fixed", bottom: "20px", "z-index": "2147483000", "font-family": "system-ui, sans-serif" });
  root.style.setProperty(side, "20px");

  var frame = document.createElement("iframe");
  frame.title = "Admission assistant chat";
  frame.setAttribute("sandbox", "allow-scripts allow-same-origin allow-forms allow-popups allow-popups-to-escape-sandbox");
  frame.setAttribute("referrerpolicy", "no-referrer");
  css(frame, { display: "none", border: "0", background: "#fff", "box-shadow": "0 8px 30px rgba(0,0,0,.25)", "border-radius": "14px" });

  var btn = document.createElement("button");
  btn.type = "button";
  btn.setAttribute("aria-label", label);
  btn.setAttribute("aria-expanded", "false");
  btn.title = label;
  css(btn, { width: "56px", height: "56px", "border-radius": "50%", border: "0", cursor: "pointer", background: color, color: "#fff", "box-shadow": "0 4px 14px rgba(0,0,0,.3)", padding: "0", display: "flex", "align-items": "center", "justify-content": "center" });
  var svgNS = "http://www.w3.org/2000/svg";
  var svg = document.createElementNS(svgNS, "svg");
  svg.setAttribute("viewBox", "0 0 24 24"); svg.setAttribute("width", "26"); svg.setAttribute("height", "26"); svg.setAttribute("aria-hidden", "true");
  var path = document.createElementNS(svgNS, "path");
  path.setAttribute("d", "M4 4h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-5 4V6a2 2 0 0 1 2-2z");
  path.setAttribute("fill", "currentColor");
  svg.appendChild(path); btn.appendChild(svg);

  var isOpen = false;
  function layout() {
    var small = window.innerWidth <= 520;
    if (small) {
      css(frame, { position: "fixed", top: "0", left: "0", right: "auto", bottom: "auto", width: "100%", height: "100%", "border-radius": "0" });
    } else {
      css(frame, { position: "absolute", top: "auto", left: "auto", right: "auto", bottom: "72px", width: "380px", height: Math.min(640, Math.max(320, window.innerHeight - 110)) + "px", "border-radius": "14px" });
      frame.style.setProperty(side, "0");
    }
    btn.style.setProperty("display", isOpen && small ? "none" : "flex");
  }
  function open() {
    if (isOpen) return;
    if (!frame.getAttribute("src")) {
      var url = origin + "/chat?key=" + encodeURIComponent(key) + "&embed=1";
      if (color !== "#2f5bea") url += "&accent=" + color.slice(1);
      frame.setAttribute("src", url); // loaded lazily: no cost for visitors who never open it
    }
    isOpen = true;
    frame.style.setProperty("display", "block");
    btn.setAttribute("aria-expanded", "true");
    layout();
    frame.focus();
  }
  function close() {
    if (!isOpen) return;
    isOpen = false;
    frame.style.setProperty("display", "none");
    btn.setAttribute("aria-expanded", "false");
    layout();
    btn.focus();
  }
  function toggle() { if (isOpen) close(); else open(); }

  btn.addEventListener("click", toggle);
  window.addEventListener("resize", layout);
  document.addEventListener("keydown", function (e) { if (e.key === "Escape") close(); });
  window.addEventListener("message", function (e) {
    // only the chat iframe of OUR bot host may ask us to close
    if (e.origin !== origin || e.source !== frame.contentWindow) return;
    if (e.data && e.data.type === "abw:close") close();
  });

  root.appendChild(frame);
  root.appendChild(btn);
  function mount() {
    document.body.appendChild(root);
    layout();
    if (script.getAttribute("data-open") === "true") open();
  }
  if (document.body) mount(); else document.addEventListener("DOMContentLoaded", mount);

  window.AdmissionBot = { loaded: true, open: open, close: close, toggle: toggle };
})();
