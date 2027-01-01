// Opt-in, anonymous step counts (issue #151). See privacy.html: keep it true.
(function () {
  "use strict";
  // GoatCounter count URL (issue #158). Still opt-in: nothing is sent
  // unless the visitor turns sharing on, and DNT/GPC always win.
  var ENDPOINT = "https://bootables.goatcounter.com/count";
  // Names shared with Escape Hatch. deeplink_success and deeplink_failure are
  // reserved: a web page can't tell whether the app opened.
  var EVENTS = ["catalog_view", "desktop_view", "picker_start", "picker_complete", "recommendation_shown", "recommendation_none",
    "backup_checklist_view", "download_click", "deeplink_attempt"];

  function refused() { return !!navigator.globalPrivacyControl || navigator.doNotTrack === "1"; }
  function optedIn() {
    try { return !refused() && localStorage.getItem("funnel") === "yes"; } catch (err) { return false; }
  }
  function choose(yes) {
    try { if (yes) localStorage.setItem("funnel", "yes"); else localStorage.removeItem("funnel"); } catch (err) { /* stays off */ }
  }
  // Only the event's name leaves the page: no address, desktop, search or id.
  function send(name) {
    if (!ENDPOINT || EVENTS.indexOf(name) < 0 || !optedIn()) return;
    fetch(ENDPOINT + "?p=funnel/" + name + "&e=true",
      { mode: "no-cors", credentials: "omit", referrerPolicy: "no-referrer", cache: "no-store", keepalive: true })
      .catch(function () { /* counting never gets in the visitor's way */ });
  }
  window.Funnel = { send: send, choose: choose };

  document.addEventListener("click", function (ev) {
    var a = ev.target.closest && ev.target.closest("a[href]");
    if (!a) return;
    if (/^tunaos-media-writer:/.test(a.href)) send("deeplink_attempt");
    // The checksum and signing lists on the trust page are not downloads of the app.
    else if (/github\.com\/tuna-os\/escape-hatch\/releases(?=[\/?#]|$)/.test(a.href) &&
      !/\/(SHA256SUMS|signing\.json)$/.test(a.href)) send("download_click");
  });

  var backup = document.querySelector("[data-funnel-backup]");
  if (backup && window.IntersectionObserver) new IntersectionObserver(function (seen, observer) {
    if (seen[0].isIntersecting) { send("backup_checklist_view"); observer.disconnect(); }
  }).observe(backup);

  // The switch on privacy.html.
  var button = document.querySelector("[data-funnel-toggle]");
  if (!button) return;
  var state = document.querySelector("[data-funnel-state]");
  function show() {
    button.hidden = !ENDPOINT || refused();
    button.textContent = optedIn() ? "Stop sharing" : "Share anonymous counts";
    state.textContent = !ENDPOINT ? "Counting is not switched on yet: nothing is sent."
      : refused() ? "Your browser asks sites not to track you, so nothing is sent."
      : optedIn() ? "You are sharing anonymous counts." : "You are not sharing anything.";
  }
  button.addEventListener("click", function () { choose(!optedIn()); show(); });
  show();
})();
