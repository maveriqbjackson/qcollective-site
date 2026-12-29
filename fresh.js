/* New versions put themselves in (Mav, Dec 29, 2026: "make sure when we do updates everyone gets them").
   An app left open checks now and then whether its own page has changed. If it has, it loads the new one, but never while someone is typing, recording,
   listening, sending, picking a file or has something open, and never twice in ten minutes. With data-ask it shows a small button instead, for apps with a drawing open.
   It only ever asks our own site for this same page. Built by maveriQ B Jackson */
(function () {
  if (window.top !== window || window.__fresh || !/^https?:$/.test(location.protocol)) return; window.__fresh = 1;
  var me = document.currentScript, ask = !!me && me.hasAttribute("data-ask"), old = null, due = false, last = 0, touch = Date.now(), sending = 0, played = new Set(), mics = new Set(), typed = 0, picking = 0, KEY = "fresh-at";
  var M = window.HTMLMediaElement && HTMLMediaElement.prototype; if (M) { var play = M.play; M.play = function () { played.add(this); return play.apply(this, arguments); }; }
  var D = navigator.mediaDevices; if (D && D.getUserMedia) { var gum = D.getUserMedia.bind(D); D.getUserMedia = function (c) { return gum(c).then(function (s) { mics.add(s); return s; }); }; }
  var f0 = window.fetch; window.fetch = function (u, o) { var m = ((o && o.method) || (u && u.method) || "GET").toUpperCase(), p = f0.apply(this, arguments); if (m === "GET" || m === "HEAD") return p; sending++; var done = function () { sending--; }; p.then(done, done); return p; };
  var X = window.XMLHttpRequest && XMLHttpRequest.prototype; if (X) { var send = X.send; X.send = function () { sending++; this.addEventListener("loadend", function () { sending--; }); return send.apply(this, arguments); }; }
  /* Half an hour after the last thing typed. That covers leaving to read a sign-in code, too. Picking a file or a photo also hides the page for a moment. */
  document.addEventListener("input", function (e) { typed = Date.now(); if (e.target.type === "file") picking = 0; }, true);
  document.addEventListener("click", function (e) { var t = e.target; if (t && t.type === "file") picking = Date.now(); }, true);
  var ck = HTMLInputElement.prototype.click; HTMLInputElement.prototype.click = function () { if (this.type === "file") picking = Date.now(); return ck.apply(this, arguments); };
  ["pointerdown", "keydown", "wheel", "touchmove"].forEach(function (k) { addEventListener(k, function () { touch = Date.now(); }, { passive: true, capture: true }); });
  var seen = function (e) { return !!(e.offsetWidth || e.offsetHeight || e.getClientRects().length); };
  function busy() {
    if (sending > 0 || window.freshBusy && window.freshBusy()) return true;
    if (Date.now() - typed < 18e5 || Date.now() - picking < 6e5) return true; var b = false;
    played.forEach(function (e) { if (!e.paused && !e.ended && !e.muted) b = true; }); mics.forEach(function (s) { if (s.getTracks().some(function (t) { return t.readyState === "live"; })) b = true; }); if (b) return true;
    var l = document.querySelectorAll("dialog[open],[role=dialog],[aria-modal=true]"); for (var i = 0; i < l.length; i++) if (seen(l[i])) return true;
    try { var ev = new Event("beforeunload", { cancelable: true }); window.dispatchEvent(ev); if (ev.defaultPrevented) return true; } catch (e) { return true; }   // a page that would ask "leave?" has something unsaved
    return false;
  }
  /* What the page is, without the bits that change on every visit. */
  var bare = function (t) { return t.replace(/data-cfemail="[^"]*"|\/cdn-cgi\/[^"'\s>]*|data-cf-[a-z]+=(?:"[^"]*"|'[^']*')|nonce="[^"]*"/g, "").replace(/<script[^>]*>[^<]*__CF\$cv[\s\S]*?<\/script>/g, ""); };
  function look() { return f0.call(window, location.pathname, { cache: "no-cache", credentials: "same-origin", headers: { accept: "text/html" } }).then(function (r) { return r.ok && !r.redirected && /html/.test(r.headers.get("content-type") || "") ? r.text() : null; }).then(function (t) { return t && bare(t); }).catch(function () { return null; }); }
  /* If this window came from a saved copy, its scripts won't match what the site hands out now. */
  function behind(t) { var l = t.match(/<script[^>]+src="[^"]+"/g) || [], on = {}; document.querySelectorAll("script[src]").forEach(function (s) { on[s.getAttribute("src")] = 1; }); return l.some(function (x) { var s = /src="([^"]+)"/.exec(x)[1].replace(/&amp;/g, "&"); return /[?&]v=/.test(s) && !on[s]; }); }
  function check() {
    if (due || navigator.onLine === false || Date.now() - last < 3e5) return; last = Date.now();
    look().then(function (t) { if (!t) return; if (old === null) { old = t; if (!behind(t)) return; } else if (t === old) return;
      return look().then(function (u) { if (u === t) { due = true; go(); } }); });   // the same new page twice running, so it's a real change
  }
  function tried() { try { var a = +sessionStorage.getItem(KEY) || 0; if (Date.now() - a < 6e5) return true; sessionStorage.setItem(KEY, Date.now()); return false; } catch (e) { return true; } }
  function go() { if (!due) return; if (ask) return offer(); if (!(document.hidden || Date.now() - touch > 18e5) || busy() || navigator.onLine === false || tried()) return; location.reload(); }
  function offer() {
    if (document.getElementById("freshup")) return; var b = document.createElement("div"); b.id = "freshup"; b.setAttribute("role", "status"); b.style.cssText = "position:fixed;left:12px;bottom:calc(12px + env(safe-area-inset-bottom));z-index:2147483000;display:flex;align-items:center;gap:6px;padding:6px 6px 6px 16px;border-radius:999px;background:#1c1b19;color:#fff;font:500 15px/1.3 system-ui,sans-serif;box-shadow:0 6px 24px rgba(0,0,0,.3);max-width:calc(100vw - 24px)";
    b.innerHTML = '<span>A newer version is ready.</span><button type="button" style="min-height:44px;padding:0 16px;border:0;border-radius:999px;background:#fff;color:#1c1b19;font:inherit;font-weight:700;cursor:pointer">Update</button><button type="button" aria-label="Not now" style="min-width:44px;min-height:44px;border:0;background:none;color:#fff;font:inherit;font-size:20px;cursor:pointer">\u00d7</button>';
    var k = b.querySelectorAll("button"); k[0].onclick = function () { location.reload(); }; k[1].onclick = function () { b.remove(); due = false; look().then(function (t) { if (t) old = t; }); }; document.body.appendChild(b);
  }
  setTimeout(check, 6000); setInterval(function () { if (!document.hidden) check(); }, 9e5); setInterval(go, 20000);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) check(); go(); }); addEventListener("online", check);
})();
