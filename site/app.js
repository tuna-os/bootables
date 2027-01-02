// Bootables site: plain JavaScript, no dependencies. Reads v1/catalog.json.
// The page layout, featured carousel, screenshot gallery and top bar behaviour
// follow FlatPark (https://github.com/flatpark/flatpark), MIT License,
// Copyright (c) 2026 FlatPark; see THIRD-PARTY-NOTICES.txt. This file is a
// rewrite in plain JavaScript, not a copy of FlatPark's code.
(function () {
  "use strict";
  var REPO = "https://github.com/tuna-os/bootables";
  var EH_DOWNLOAD = "https://github.com/tuna-os/escape-hatch/releases/latest";
  // The release's stable asset names (escape-hatch helper/PROTOCOL.md, "Release
  // assets"), so a person gets the app for their computer in one click instead
  // of a release page with a dozen files.
  var EH_ASSETS = {
    windows: { name: "Windows", file: "TunaOS-Media-Writer-Windows-x64.msi",
      firstRun: "If Windows says it protected your PC, choose More info, then Run anyway." },
    macos: { name: "macOS", file: "TunaOS-Media-Writer-macOS.dmg",
      firstRun: "If macOS blocks it, open System Settings, Privacy & Security, and choose Open Anyway." },
    linux: { name: "Linux", file: "TunaOS-Media-Writer-Linux-x86_64.flatpak",
      firstRun: "Open the file to install it with your software center." }
  };
  function visitorOS() {
    var ua = (navigator.userAgent || "") + " " + (navigator.platform || "");
    if (/Windows/i.test(ua)) return "windows";
    if (/Mac/i.test(ua) && !/iPhone|iPad/i.test(ua)) return "macos";
    if (/Linux|X11|CrOS/i.test(ua) && !/Android/i.test(ua)) return "linux";
    return "";
  }
  // The Escape Hatch file for this visitor's computer, or null when the system
  // is unknown (a phone, say). ARM Linux gets the aarch64 Flatpak. `arch` is
  // the processor the visitor named in the picker; else it is guessed.
  function ehFile(os, arch) {
    var a = EH_ASSETS[os];
    if (!a) return null;
    var guess = (navigator.userAgent || "") + " " + (navigator.platform || "");
    if (os === "linux" && (arch ? arch === "arm64" : /aarch64|arm64/i.test(guess)))
      return "TunaOS-Media-Writer-Linux-aarch64.flatpak";
    return a.file;
  }
  // Every plain "Get Escape Hatch" link (data-eh-download) downloads the app
  // for this computer in one click. With no known system it opens the list of
  // downloads on start.html; with no JavaScript it stays the release page.
  function wireDownloads() {
    var os = visitorOS(), file = ehFile(os);
    Array.prototype.forEach.call(document.querySelectorAll("[data-eh-download]"), function (a) {
      if (file) {
        a.href = EH_DOWNLOAD + "/download/" + file;
        a.title = "Download Escape Hatch for " + EH_ASSETS[os].name;
      } else {
        a.href = "start.html#download";
      }
      var label = a.querySelector("[data-eh-label]");
      if (label && file) label.textContent = "Download for " + EH_ASSETS[os].name;
    });
    var mine = file && document.querySelector('[data-eh-os="' + (/aarch64/.test(file) ? "linux-arm" : os) + '"]');
    if (mine) mine.classList.add("mine");
  }

  // ------------------------------------------------------------ helpers
  function el(tag, attrs, kids) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      var v = attrs[k];
      if (v === null || v === undefined || v === false) return;
      if (k === "text") n.textContent = v;
      else if (k === "class") n.className = v;
      else n.setAttribute(k, v === true ? "" : v);
    });
    (kids || []).forEach(function (c) {
      if (c === null || c === undefined || c === false) return;
      n.appendChild(typeof c === "string" ? document.createTextNode(c) : c);
    });
    return n;
  }

  // Simple line icons drawn for this site (24px grid, stroked).
  var ICONS = {
    search: '<circle cx="11" cy="11" r="7"/><path d="m20 20-3.5-3.5"/>',
    menu: '<path d="M4 8h16M4 16h16"/>',
    x: '<path d="M6 6l12 12M18 6 6 18"/>',
    sun: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    moon: '<path d="M20.5 13.2A8.5 8.5 0 1 1 10.8 3.5a6.6 6.6 0 0 0 9.7 9.7z" fill="currentColor" stroke="none"/>',
    download: '<path d="M12 3v12M7 10l5 5 5-5M5 20h14"/>',
    "arrow-left": '<path d="M19 12H5M11 18l-6-6 6-6"/>',
    "arrow-up-right": '<path d="M7 17 17 7M8 7h9v9"/>',
    "chevron-left": '<path d="m15 18-6-6 6-6"/>',
    "chevron-right": '<path d="m9 18 6-6-6-6"/>',
    copy: '<rect x="9" y="9" width="11" height="11" rx="2"/><path d="M5 15H4.5A1.5 1.5 0 0 1 3 13.5v-9A1.5 1.5 0 0 1 4.5 3h9A1.5 1.5 0 0 1 15 4.5V5"/>',
    code: '<path d="m16 18 6-6-6-6M8 6l-6 6 6 6"/>',
    shield: '<path d="M12 21.5s7.5-3.6 7.5-9.5V5.2L12 2.5 4.5 5.2V12c0 5.9 7.5 9.5 7.5 9.5z"/><path d="m9 12 2 2 4-4"/>',
    alert: '<path d="M10.3 4 2.4 18a2 2 0 0 0 1.7 3h15.8a2 2 0 0 0 1.7-3L13.7 4a2 2 0 0 0-3.4 0z"/><path d="M12 9.5v4M12 17h.01"/>',
    info: '<circle cx="12" cy="12" r="9"/><path d="M12 11v5M12 8h.01"/>',
    laptop: '<rect x="4" y="5" width="16" height="11" rx="1.5"/><path d="M2 19h20"/>',
    terminal: '<path d="m5 17 5-5-5-5M12 18h7"/>',
    usb: '<path d="M12 3v13M9 6l3-3 3 3M7 10v2l5 3 5-3v-2"/><circle cx="12" cy="19" r="2"/><rect x="5.5" y="8" width="3" height="2" rx=".5"/><circle cx="17" cy="9" r="1.2"/>',
    compass: '<circle cx="12" cy="12" r="9"/><path d="m15.5 8.5-2 5-5 2 2-5z"/>',
    plus: '<path d="M12 5v14M5 12h14"/>',
    github: '<path fill="currentColor" stroke="none" d="M12 2a10 10 0 0 0-3.16 19.49c.5.09.68-.22.68-.48v-1.7c-2.78.6-3.37-1.34-3.37-1.34-.45-1.16-1.11-1.47-1.11-1.47-.91-.62.07-.6.07-.6 1 .07 1.53 1.03 1.53 1.03.9 1.52 2.34 1.08 2.91.83.09-.65.35-1.09.63-1.34-2.22-.25-4.55-1.11-4.55-4.94 0-1.09.39-1.98 1.03-2.68-.1-.25-.45-1.27.1-2.64 0 0 .84-.27 2.75 1.02a9.6 9.6 0 0 1 5 0c1.91-1.3 2.75-1.02 2.75-1.02.55 1.37.2 2.39.1 2.64.64.7 1.03 1.59 1.03 2.68 0 3.84-2.34 4.68-4.57 4.93.36.31.68.92.68 1.85v2.74c0 .27.18.58.69.48A10 10 0 0 0 12 2z"/>'
  };

  function fillIcon(span) {
    if (span.firstChild) return;
    var paths = ICONS[span.getAttribute("data-icon")];
    if (!paths) return;
    span.setAttribute("aria-hidden", "true");
    span.innerHTML = '<svg class="icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" ' +
      'stroke-linecap="round" stroke-linejoin="round" focusable="false">' + paths + "</svg>";
  }

  function icon(name) {
    var span = document.createElement("span");
    span.setAttribute("data-icon", name);
    fillIcon(span);
    return span;
  }

  function fillIcons(root) {
    Array.prototype.forEach.call((root || document).querySelectorAll("[data-icon]"), fillIcon);
  }

  var live;
  function announce(text) {
    if (!live) {
      live = el("div", { class: "visually-hidden", role: "status", "aria-live": "polite" });
      document.body.appendChild(live);
    }
    live.textContent = "";
    setTimeout(function () { live.textContent = text; }, 30);
  }

  function copyText(text, btn) {
    function done() {
      var label = btn.querySelector("[data-label]");
      var old = label ? label.textContent : null;
      if (label) label.textContent = "Copied";
      announce("Copied to the clipboard");
      setTimeout(function () { if (label) label.textContent = old; }, 1800);
    }
    function fallback() {
      var t = el("textarea", { readonly: true, style: "position:fixed;top:-100px;opacity:0" });
      t.value = text;
      document.body.appendChild(t);
      t.select();
      var ok = false;
      try { ok = document.execCommand("copy"); } catch (err) { ok = false; }
      document.body.removeChild(t);
      if (ok) done(); else announce("Could not copy. Select the text and copy it yourself.");
    }
    if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(text).then(done, fallback);
    else fallback();
  }

  function copyButton(text, label) {
    var b = el("button", { type: "button", class: "copy", "aria-label": label ? "Copy " + label : "Copy" },
      [icon("copy"), el("span", { "data-label": true, text: "Copy" })]);
    b.addEventListener("click", function () { copyText(text, b); });
    return b;
  }

  function cmdBlock(text, label) {
    return el("div", { class: "cmd" }, [el("code", { text: text, tabindex: "0" }), copyButton(text, label)]);
  }

  // Anonymous, opt-in step counts; see funnel.js.
  function tally(name) { if (window.Funnel) window.Funnel.send(name); }

  function load() {
    return fetch("v1/catalog.json", { cache: "no-cache" }).then(function (r) {
      if (!r.ok) throw new Error("catalog " + r.status);
      return r.json();
    });
  }

  function title(e) { return e.variant ? e.name + " " + e.variant : e.name; }
  function page(e) { return "image.html?id=" + encodeURIComponent(e.id); }
  function familyId(f) { return "family-" + f.id; }
  // Listings that share a family and a name are one product; its other listings are variants.
  function productKey(e) { return (e.family ? e.family.id : e.owner) + "/" + e.name; }
  function lead(list) { return list.filter(function (e) { return !e.variant; })[0] || list[0]; }
  function firstShot(list) {
    for (var i = 0; i < list.length; i++) if (list[i].screenshots && list[i].screenshots.length) return list[i].screenshots[0];
    return null;
  }
  // The variant a newcomer should start with: an explicit "recommended": true
  // in the listing wins; otherwise the plain (no-variant) listing, else the
  // first non-experimental one. Listing authors can override the default.
  function recommended(list) {
    return list.filter(function (e) { return e.recommended; })[0] ||
      list.filter(function (e) { return !e.variant && !e.experimental; })[0] ||
      list.filter(function (e) { return !e.experimental; })[0] || lead(list);
  }
  // One-sentence glosses for variant terms a newcomer meets at the point of choice.
  var VARIANT_GLOSS = [
    [/nvidia.*open|open.*nvidia/i, "For NVIDIA graphics cards (RTX 20-series, GTX 16-series and newer), using NVIDIA's open driver."],
    [/nvidia.*legacy|legacy.*nvidia/i, "For older NVIDIA graphics cards that the open driver no longer supports."],
    [/nvidia/i, "For computers with an NVIDIA graphics card."],
    [/\bdx\b|developer/i, "Adds developer tools. Most people do not need this."],
    [/\bgdx\b/i, "Adds AI and GPU developer tools. Most people do not need this."],
    [/\blts\b|long.term/i, "Long-term support: updates change less often, for a steadier system."],
    [/deck|handheld/i, "For handheld gaming PCs such as the Steam Deck."],
    [/\barm\b/i, "For ARM computers, not ordinary Intel/AMD PCs."],
    [/gnome/i, "The GNOME desktop: a clean, touch-friendly layout."],
    [/kde|plasma/i, "The KDE Plasma desktop: a familiar layout, especially from Windows."]
  ];
  // A variant often combines terms ("Developer, GNOME, NVIDIA"), so for a
  // variant every matching gloss is shown, but only the first of the three
  // NVIDIA entries, which go from most to least specific. A listing with no
  // variant falls back to its summary, where only the first match counts,
  // because summaries mention terms in passing.
  function variantGloss(e) {
    if (e.variantNote) return e.variantNote;
    var s = e.variant || e.summary || "", all = !!e.variant;
    var out = [], nvidia = false;
    for (var i = 0; i < VARIANT_GLOSS.length; i++) {
      if (!VARIANT_GLOSS[i][0].test(s)) continue;
      if (i < 3) { if (nvidia) continue; nvidia = true; }
      out.push(VARIANT_GLOSS[i][1]);
      if (!all) break;
    }
    return out.join(" ");
  }
  // Sibling listings sometimes share one summary (secureblue, wayblue). When a
  // card's summary is identical to a sibling product's in the same family, lead
  // with what actually differs: the desktop it shows.
  function cardSummary(list, familySummaries) {
    var main = recommended(list);
    var s = main.summary || "";
    if (s && familySummaries && familySummaries[s] > 1 && main.desktopName &&
        s.toLowerCase().indexOf(main.desktopName.toLowerCase()) < 0)
      return main.desktopName + " desktop. " + s;
    return s;
  }
  function initials(name) {
    var words = (name || "?").split(/[^A-Za-z0-9]+/).filter(Boolean);
    if (words.length > 1) return (words[0][0] + words[1][0]).toUpperCase();
    var w = words[0] || "?";
    return w[0].toUpperCase() + (w[1] || "").toLowerCase();
  }
  // How Escape Hatch can install a listing: "move" (a deep link opens the app on
  // "Move this computer" with it marked: no USB stick), "link" (a deep link opens
  // the app ready to write a USB stick), "custom" (the app's custom image
  // option) or "none". The stick is an installer only for a build?target= link
  // (a TunaOS image). From a listing or a custom image it starts the system to
  // try it, and may have no installer (escape-hatch helper/PROTOCOL.md).
  // `forOS` is the system the visitor named in the picker; else it is guessed.
  function ehInfo(e, forOS) {
    var eh = e.escapeHatch || {};
    var os = forOS || visitorOS();
    // The button that works on this visitor's computer: a move where the
    // migrate catalog offers this system, and a USB stick everywhere,
    // except that Escape Hatch for Mac opens no Bootables listing yet.
    var moveHere = !!eh.migrateLink && (!os || (eh.migratePlatforms || []).indexOf(os) >= 0) ? eh.migrateLink : null;
    var buildHere = eh.link && !(os === "macos" && eh.link.indexOf("bootables=") >= 0) ? eh.link : null;
    return { eh: eh, os: os, moveHere: moveHere, buildHere: buildHere,
      installer: !!eh.link && eh.link.indexOf("bootables=") < 0,
      mode: eh.migrateLink ? "move" : eh.link ? "link" : eh.available ? "custom" : "none",
      download: eh.download || EH_DOWNLOAD };
  }
  function trustLink() { return el("a", { href: "trust.html", text: "Is this download safe?" }); }
  // "Get Escape Hatch" for this visitor's computer: the file itself, and what to
  // do the first time it opens. The release page when the system is unknown.
  function downloadHint(x) {
    var a = EH_ASSETS[x.os];
    if (!a) return ["Don't have Escape Hatch? ", el("a", { href: x.download, text: "Download it" }),
      x.installer ? " for Windows or Linux to install on this computer, or for macOS to write a USB installer only (macOS cannot install on the computer itself), then press the button again. "
        : " for Windows or Linux" + (x.eh.migrateLink ? " to install on this computer" : "") + ", then press the button again. ", trustLink()];
    return ["Don't have Escape Hatch? ", el("a", { href: x.download.replace(/\/?$/, "/download/") + ehFile(x.os), text: "Download it for " + a.name }),
      ", open it once, then press the button again. " + a.firstRun + " ",
      el("a", { href: x.download, text: "Other systems" }), " \u00b7 ", trustLink()];
  }
  function downloadStep(x, arch) {
    var a = EH_ASSETS[x.os];
    if (!a) return ["Download Escape Hatch for your computer from ", el("a", { href: x.download, text: "its release page" }), ". ", trustLink()];
    return [el("a", { href: x.download.replace(/\/?$/, "/download/") + ehFile(x.os, arch), text: "Download Escape Hatch for " + a.name }),
      " and open it once. " + a.firstRun + " ", trustLink()];
  }
  // A custom-scheme link does nothing when the app is missing, and a page can't
  // tell whether it opened, so every click shows what to do next. `slot` is an
  // empty status region after the link's row: filling it is announced without
  // moving focus. The click is left alone, so an installed app still opens.
  // `arch` is the processor the visitor named in the picker; else it is guessed.
  function retrySlot() { return el("div", { class: "ehretry", role: "status" }); }
  function appLink(slot, x, attrs, kids, arch) {
    var a = el("a", attrs, kids);
    a.addEventListener("click", function () {
      if (slot.shownFor === attrs.href) return;
      slot.shownFor = attrs.href;
      slot.textContent = "";
      slot.appendChild(el("p", {}, [el("strong", { text: "Nothing happened?" }), " Escape Hatch may not be on this computer yet."]));
      slot.appendChild(el("ol", {}, [
        el("li", {}, downloadStep(x, arch)),
        EH_ASSETS[x.os] ? null : el("li", { text: "Open it once." }),
        el("li", {}, [el("a", { href: attrs.href, text: "Then try again" })])
      ]));
    });
    return a;
  }
  function stickLabel(x) { return x.installer ? "Write a USB installer" : "Make a USB stick"; }
  function platformNames(list) {
    return (list || []).map(function (p) { return (EH_ASSETS[p] || { name: p }).name; }).join(" and ");
  }
  function cap(s) { return s ? s.charAt(0).toUpperCase() + s.slice(1) : s; }
  var GLOW = { gnome: "#4a86e8", kde: "#3daee9", niri: "#9a6ae0", cosmic: "#48b9c7", xfce: "#2ea078", gamescope: "#e0526a",
    sway: "#e0a03c", hyprland: "#5ac8e0", tuna: "#2f7fe0" };

  // A screenshot thumbnail where FlatPark shows an app icon; initials when there is none.
  function thumb(shot, name, cls) {
    return el("div", { class: "thumb" + (cls ? " " + cls : ""), "aria-hidden": "true" },
      [shot ? el("img", { src: shot.url, alt: "", loading: "lazy", decoding: "async" }) : initials(name)]);
  }

  function flags(e) {
    var f = [];
    if (e.experimental) f.push(el("span", { class: "flag warn", text: "Experimental" }));
    if (e.stale) f.push(el("span", { class: "flag warn", text: "Not updated in 120 days" }));
    if (e.check && !e.check.ok) f.push(el("span", { class: "flag warn", text: "Failing checks" }));
    return f.length ? el("div", { class: "flags" }, f) : null;
  }

  function scrollToHash() {
    var t = location.hash && document.getElementById(decodeURIComponent(location.hash.slice(1)));
    if (t) t.scrollIntoView();
  }

  // ---------------------------------------------------- page chrome
  function chrome() {
    fillIcons();
    wireDownloads();
    var bar = document.querySelector("[data-topbar]");
    var root = document.documentElement;
    var mq = window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
    function isDark() { return root.classList.contains("dark") || (!root.classList.contains("light") && !!(mq && mq.matches)); }
    // The toggle remembers a choice only when it differs from the system's.
    Array.prototype.forEach.call(document.querySelectorAll("[data-theme-toggle]"), function (b) {
      b.addEventListener("click", function () {
        var dark = !isDark(), osDark = !!(mq && mq.matches);
        root.classList.remove("dark", "light");
        if (dark !== osDark) root.classList.add(dark ? "dark" : "light");
        try {
          if (dark === osDark) localStorage.removeItem("theme");
          else localStorage.setItem("theme", dark ? "dark" : "light");
        } catch (err) { /* storage blocked: the choice lasts for this page only */ }
      });
    });
    if (!bar) return;
    var menuBtn = bar.querySelector("[data-menu-toggle]");
    function setMenu(open) {
      if (open) bar.setAttribute("data-menu-open", ""); else bar.removeAttribute("data-menu-open");
      if (menuBtn) menuBtn.setAttribute("aria-expanded", open ? "true" : "false");
    }
    if (menuBtn) menuBtn.addEventListener("click", function () { setMenu(!bar.hasAttribute("data-menu-open")); });
    var input = bar.querySelector("[data-search]");
    var openBtn = bar.querySelector("[data-search-open]");
    var closeBtn = bar.querySelector("[data-search-close]");
    function mobileSearch() { return openBtn && getComputedStyle(openBtn).display !== "none"; }
    if (openBtn) openBtn.addEventListener("click", function () { setMenu(false); bar.setAttribute("data-search-open", ""); input.focus(); });
    if (closeBtn) closeBtn.addEventListener("click", function () { bar.removeAttribute("data-search-open"); openBtn.focus(); });
    document.addEventListener("keydown", function (ev) {
      if (ev.key === "Escape") {
        if (bar.hasAttribute("data-menu-open")) { setMenu(false); menuBtn.focus(); }
        if (bar.hasAttribute("data-search-open") && mobileSearch()) { bar.removeAttribute("data-search-open"); openBtn.focus(); }
      }
      if (ev.key === "/" && !ev.ctrlKey && !ev.metaKey && !ev.altKey) {
        var t = ev.target;
        if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable)) return;
        ev.preventDefault();
        if (mobileSearch()) bar.setAttribute("data-search-open", "");
        input.focus();
      }
    });
    Array.prototype.forEach.call(document.querySelectorAll("#drawer a"), function (a) {
      a.addEventListener("click", function () { setMenu(false); });
    });
  }

  // Slides stacked in one grid cell with dots and arrows; used by the home
  // page's featured area and the listing's screenshots.
  function slider(host, slides, opts) {
    var n = slides.length, cur = 0, dots = [];
    function go(i) {
      cur = (i + n) % n;
      slides.forEach(function (s, j) {
        s.classList.toggle("is-active", j === cur);
        if (j === cur) s.removeAttribute("aria-hidden"); else s.setAttribute("aria-hidden", "true");
        Array.prototype.forEach.call(s.querySelectorAll("a,button"), function (f) { f.tabIndex = j === cur ? 0 : -1; });
      });
      dots.forEach(function (d, j) { d.setAttribute("aria-current", j === cur ? "true" : "false"); });
      if (opts.onchange) opts.onchange(cur);
    }
    if (n > 1) {
      var dotBox = el("div", { class: opts.dotClass, role: "group", "aria-label": opts.label });
      slides.forEach(function (s, i) {
        var d = el("button", { type: "button", "aria-label": opts.dotLabel(i) }, opts.dotClass === "dots" ? [el("span")] : []);
        d.addEventListener("click", function () { go(i); });
        dots.push(d);
        dotBox.appendChild(d);
      });
      var prev = el("button", { type: "button", class: "arrow prev", "aria-label": "Previous" }, [icon("chevron-left")]);
      var next = el("button", { type: "button", class: "arrow next", "aria-label": "Next" }, [icon("chevron-right")]);
      prev.addEventListener("click", function () { go(cur - 1); });
      next.addEventListener("click", function () { go(cur + 1); });
      var arrows = opts.arrowHost || host;
      arrows.appendChild(prev);
      arrows.appendChild(next);
      (opts.dotHost || host).appendChild(dotBox);
      (opts.keyHost || host).addEventListener("keydown", function (ev) {
        if (ev.key !== "ArrowLeft" && ev.key !== "ArrowRight") return;
        var inSlide = slides.some(function (s) { return s.contains(document.activeElement); });
        go(cur + (ev.key === "ArrowLeft" ? -1 : 1));
        ev.preventDefault();
        // Keep focus on the slide that is now showing.
        var f = inSlide && slides[cur].querySelector("a,button");
        if (f) f.focus();
      });
      // A horizontal swipe on a touch screen moves one slide.
      var x0 = null;
      host.addEventListener("touchstart", function (ev) { x0 = ev.touches[0].clientX; }, { passive: true });
      host.addEventListener("touchend", function (ev) {
        if (x0 === null) return;
        var dx = ev.changedTouches[0].clientX - x0;
        x0 = null;
        if (Math.abs(dx) > 40) go(cur + (dx < 0 ? 1 : -1));
      });
    }
    go(0);
  }

  // ------------------------------------------------------------ browse
  // A listing we may point a first-time visitor at: stable, maintained,
  // passing its checks, not quarantined after failed boot tests, and not
  // pitched at experienced users. It decides what
  // is featured and which variant is pointed to — never an experimental,
  // pre-alpha, stale or experienced-user desktop. It says nothing about
  // real-hardware tests; testedRecords does.
  function firstPickEligible(e) {
    return !e.experimental && !e.stale && !e.quarantine && !(e.check && !e.check.ok) &&
      !/pre-alpha|experimental|experienced users/i.test(e.summary || "");
  }
  // The real-hardware records that cover this visitor's starting system. The
  // catalog publishes newcomerSafe false for stale, blocked or failing records,
  // so only a true one may back recommending words.
  function testedRecords(e) {
    var os = visitorOS();
    if (!os) return [];
    return (e.gating || []).filter(function (r) { return r.newcomerSafe === true && r.startingOS === os; });
  }
  var TESTED_PATH = { "try": "trying it", keep: "keeping it", replace: "replacing it", usb: "from a USB stick" };
  var GPU_NAME = { intel: "Intel", amd: "AMD", nvidia: "NVIDIA", apple: "Apple" };
  function testedCombo(r) {
    return [EH_ASSETS[r.startingOS].name, TESTED_PATH[r.path], r.architecture, GPU_NAME[r.gpu] + " graphics",
      "Secure Boot " + (r.secureBoot ? "on" : "off")].join(", ") + rebuiltText(r);
  }
  // The catalog sets bootedDigest when the image was rebuilt after the test.
  function rebuiltText(r) {
    return r.bootedDigest ? " (the hardware test was on an earlier build; the current one was only booted in a virtual machine)" : "";
  }
  function testedText(records) {
    return "Tested as safe on: " + records.map(testedCombo).join("; ") + ". This says nothing about other setups.";
  }
  // No record covers this visitor. One may exist for another system, or be
  // stale or blocked, so this never says that nobody tested the desktop.
  function notTestedText() {
    var a = EH_ASSETS[visitorOS()];
    return "Not tested as safe " + (a ? "to start from " + a.name : "for your computer");
  }
  // The detail page's line by the install button, with each record's evidence.
  function testedNote(e) {
    var records = testedRecords(e);
    if (!records.length) return el("p", { class: "note", text: notTestedText() + "." });
    return el("div", { class: "note" }, [el("p", { text: "Tested as safe on real hardware for these setups. This says nothing about other setups." }),
      el("ul", {}, records.map(function (r) {
        return el("li", {}, [testedCombo(r) + ". ", el("a", { href: r.evidence.url, text: "Test report" })]);
      }))]);
  }
  function productCard(list, familySummaries) {
    var main = recommended(list);
    var meta = [main.desktopName, main.base].filter(Boolean).join(" · ");
    var kids = [
      el("h4", {}, [el("a", { href: page(main), text: main.name })]),
      cardSummary(list, familySummaries) ? el("p", { class: "sum", text: cardSummary(list, familySummaries) }) : null,
      meta ? el("p", { class: "meta", text: meta }) : null,
      flags(main)
    ];
    if (list.length > 1) {
      var safe = firstPickEligible(main), tested = testedRecords(main);
      var pick = main.variant || "the standard version";
      if (safe) kids.push(el("p", { class: "starthere", text: tested.length
        ? "New here? Start with " + pick + ". " + testedText(tested)
        : "Usual first pick: " + pick + ". " + notTestedText() + "." }));
      kids.push(el("div", { class: "variants", role: "group", "aria-label": "Variants of " + main.name }, list.map(function (e) {
        var start = safe && e.id === main.id;
        return el("a", { class: "variant" + (start ? " start" : ""), href: page(e),
          text: (e.variant || "Standard") + (start ? (tested.length ? " \u00b7 start here" : " \u00b7 usual pick") : ""),
          "aria-label": title(e) + (start ? (tested.length ? " (recommended starting point. " + testedText(tested) + ")" : " (usual pick)") : "") });
      })));
    }
    return el("div", { class: "card" }, [thumb(firstShot([main].concat(list)), main.name), el("div", { class: "body" }, kids)]);
  }

  function groupProducts(entries) {
    var products = {}, order = [];
    entries.forEach(function (e) {
      var k = productKey(e);
      if (!products[k]) { products[k] = []; order.push(k); }
      products[k].push(e);
    });
    return order.map(function (k) { return products[k]; });
  }

  // Featured curation, for first-time visitors: a desktop is eligible only if
  // it is not experimental/pre-alpha, not stale, passing its checks, marked
  // featurable by the catalog (a recent check and boot test, no quarantine),
  // has a screenshot, and opens in Escape Hatch from a button on its page (a
  // desktop that needs a pasted custom image reference is not a first pick).
  // Among eligible desktops we prefer the no-USB install. FEATURED_BOOST is
  // the one hand-picked input: it ranks a few well-known, broadly compatible
  // projects higher among eligible desktops. It never makes a desktop
  // eligible, so a boosted desktop still loses featuring the night it stops
  // meeting the bar. CONTRIBUTING.md documents it; keep the two in step.
  var FEATURED_BOOST = { bazzite: 6, bluefin: 6, aurora: 4 };
  function featuredEligible(e) {
    var mode = ehInfo(e).mode;
    return firstPickEligible(e) && e.featurable === true && (mode === "move" || mode === "link");
  }
  // The version of a product to feature: the recommended one if it is eligible,
  // else the first that is; none when no version is.
  function featuredPick(group) {
    var ok = group.filter(featuredEligible), id = recommended(group).id;
    return ok.filter(function (e) { return e.id === id; })[0] || ok[0];
  }
  function featuredArea(host, groups) {
    var cands = groups.filter(function (g) { return firstShot(g); }).map(function (g) {
      var m = featuredPick(g);
      if (!m) return null;
      var score = (ehInfo(m).mode === "move" ? 4 : 2) + Math.min(3, (m.screenshots || []).length) +
        (FEATURED_BOOST[m.id] || 0);
      return { list: g, main: m, score: score };
    }).filter(Boolean).sort(function (a, b) { return b.score - a.score; });
    var picked = [], fams = {};
    cands.forEach(function (c) {
      var f = c.main.family ? c.main.family.id : c.main.owner;
      if (!fams[f] && picked.length < 5) { fams[f] = 1; picked.push(c); }
    });
    cands.forEach(function (c) { if (picked.length < 5 && picked.indexOf(c) < 0) picked.push(c); });
    host.textContent = "";
    if (!picked.length) {
      host.classList.add("none");
      host.appendChild(el("p", { text: "Nothing is featured right now. Desktops show here once they have screenshots and pass their nightly check and boot test." }));
      return [];
    }
    var slides = picked.map(function (c, i) {
      var e = c.main, shot = firstShot([e].concat(c.list)), tested = testedRecords(e);
      return el("div", { class: "slide", role: "group", "aria-roledescription": "slide", "aria-label": (i + 1) + " of " + picked.length,
        style: "--glow:" + (GLOW[e.desktop] || "#4a7cf0") }, [
        el("a", { class: "cover", href: page(e), "aria-label": title(e) }),
        el("div", {}, [
          el("span", { class: "eyebrow", text: e.family ? e.family.name : "Featured" }),
          el("h2", { text: title(e) }),
          e.summary ? el("p", { text: e.summary }) : null,
          el("div", { class: "fmeta" }, [
            e.desktopName ? el("span", { text: e.desktopName }) : null,
            e.base ? el("span", { text: e.base }) : null,
            el("span", { class: "eh", text: (tested.length ? "Good first desktop. " + testedText(tested) : notTestedText()) + " \u00b7 " +
              (ehInfo(e).mode === "move" || ehInfo(e).installer ? "installs with" : "try it with") + " Escape Hatch" })
          ])
        ]),
        el("div", { class: "frame" }, [el("img", { src: shot.url, alt: "", loading: i ? "lazy" : "eager", decoding: "async" })])
      ]);
    });
    host.appendChild(el("div", { class: "slides" }, slides));
    slider(host, slides, { dotClass: "dots", label: "Choose a featured image", dotLabel: function (i) { return "Show " + title(picked[i].main); } });
    return picked.map(function (c) { return c.list; });
  }

  // catalog.html lists desktop images; servers.html lists the images with no
  // desktop. The front page has no list, only the catalog's numbers.
  function browse(opts) {
    var servers = !!(opts && opts.view === "servers");
    chrome();
    var grid = document.getElementById("grid"), q = document.getElementById("q"), chips = document.getElementById("chips"),
        jump = document.getElementById("families"), count = document.getElementById("count");
    if (grid) tally("catalog_view");
    var form = document.querySelector("[data-search-form]");
    var start = new URLSearchParams(location.search).get("q");
    if (start) q.value = start;
    load().then(function (cat) {
      var entries = cat.entries.filter(function (e) { return !e.hidden && (e.desktop === "none") === servers; });
      var families = (cat.families || []).filter(function (f) {
        return entries.some(function (e) { return e.family && e.family.id === f.id; });
      });
      var groups = groupProducts(entries);

      var featured = document.getElementById("featured");
      var used = featured ? featuredArea(featured, groups) : [];
      var wall = document.getElementById("ehwall");
      if (wall) groups.filter(function (g) { return firstShot(g); }).slice(0, 9).forEach(function (g) {
        wall.appendChild(el("img", { src: firstShot(g).url, alt: "", loading: "lazy", decoding: "async" }));
      });
      var spots = document.getElementById("spots") || el("div", {});
      groups.filter(function (g) { return used.indexOf(g) < 0 && featuredPick(g); })
        .sort(function (a, b) { return (firstShot(b) ? 1 : 0) - (firstShot(a) ? 1 : 0); }).slice(0, 2).forEach(function (g) {
          var m = featuredPick(g);
          spots.appendChild(el("a", { class: "spot", href: page(m) }, [
            thumb(firstShot([m].concat(g)), m.name),
            el("div", {}, [el("div", { class: "name", text: title(m) }), el("div", { class: "sub", text: m.summary || m.desktopName })])
          ]));
        });
      if (!spots.children.length) spots.hidden = true;

      var stats = document.getElementById("stats") || el("div", {});
      var ehCount = entries.filter(function (e) { return ehInfo(e).mode !== "none"; }).length;
      [[entries.length, servers ? "server and base images" : "desktop images"],
        [families.length, families.length === 1 ? "family" : "families"],
        [ehCount, "work with Escape Hatch"]].forEach(function (s) {
        stats.appendChild(el("div", { class: "stat" }, [el("div", {}, [el("b", { text: String(s[0]) }), el("span", { text: s[1] })])]));
      });

      // With no list, the header search goes to catalog.html.
      if (!grid) { scrollToHash(); return; }

      var HW = { nvidia: "NVIDIA graphics", handheld: "Handhelds", apple: "Apple Macs", aurora: "Aurora on Apple Silicon", asahi: "Asahi Linux on Apple Silicon", arm: "ARM (arm64)", server: "Servers and headless" };
      function baseFamily(e) {
        var b = e.base || "";
        var known = ["Fedora", "AlmaLinux", "CentOS Stream", "Arch Linux", "Debian", "Ubuntu", "openSUSE", "GNOME OS", "Freedesktop SDK"];
        for (var i = 0; i < known.length; i++) if (b.indexOf(known[i]) === 0) return known[i];
        return b || "Other";
      }
      var facets = [
        servers ? null : { key: "desktop", label: "Desktop", any: "Any desktop", value: function (e) { return [e.desktop]; },
          name: function (v) { var m = entries.filter(function (e) { return e.desktop === v; })[0];
            return v === "other" ? "Other" : (m && m.desktopName) || v; } },
        { key: "base", label: "Base", any: "Any base", value: function (e) { return [baseFamily(e)]; },
          name: function (v) { return v; } },
        { key: "hardware", label: "Hardware", any: "Any hardware", value: function (e) { return e.hardware || []; },
          name: function (v) { return HW[v] || v; }, order: Object.keys(HW) }
      ].filter(Boolean);
      var params = new URLSearchParams(location.search);
      var picked = {};
      var ehOnly = params.get("eh") === "1";
      facets.forEach(function (f) {
        var vals = {};
        entries.forEach(function (e) { f.value(e).forEach(function (v) { vals[v] = true; }); });
        f.values = Object.keys(vals).sort(function (a, b) {
          if (f.order) return f.order.indexOf(a) - f.order.indexOf(b);
          return f.name(a).localeCompare(f.name(b));
        });
        picked[f.key] = f.values.indexOf(params.get(f.key)) >= 0 ? params.get(f.key) : "";
      });

      // Does an entry pass every filter, leaving one facet out so its own menu can count what it would show?
      function passes(e, skip) {
        if (skip !== "eh" && ehOnly && ehInfo(e).mode === "none") return false;
        return facets.every(function (f) {
          return f.key === skip || !picked[f.key] || f.value(e).indexOf(picked[f.key]) >= 0;
        });
      }
      function saveUrl() {
        var u = new URL(location.href);
        if (q.value.trim()) u.searchParams.set("q", q.value.trim()); else u.searchParams.delete("q");
        facets.forEach(function (f) { if (picked[f.key]) u.searchParams.set(f.key, picked[f.key]); else u.searchParams.delete(f.key); });
        if (ehOnly) u.searchParams.set("eh", "1"); else u.searchParams.delete("eh");
        history.replaceState(null, "", u.pathname + u.search + u.hash);
      }

      function hits(e) {
        var term = q.value.trim().toLowerCase();
        if (!term) return true;
        return [e.name, e.variant, e.summary, e.desktopName, e.base, e.owner, e.family && e.family.name].concat(e.keywords || [])
          .join(" ").toLowerCase().indexOf(term) >= 0;
      }

      function render() {
        var shown = entries.filter(function (e) { return passes(e) && hits(e); });
        grid.textContent = "";
        jump.textContent = "";
        count.textContent = shown.length + (servers ? (shown.length === 1 ? " image" : " images")
          : (shown.length === 1 ? " desktop" : " desktops"));
        var bento = document.querySelector(".bento");
        if (bento) bento.hidden = !shown.length;
        if (!shown.length) {
          grid.appendChild(el("div", { class: "empty" }, [el("strong", { text: "No images match." }), "Try another word or filter."]));
        }
        var allFams = families.slice();
        shown.forEach(function (e) {
          if (e.family && !allFams.some(function (f) { return f.id === e.family.id; })) allFams.push(e.family);
        });
        allFams.forEach(function (f) {
          var mine = shown.filter(function (e) { return e.family && e.family.id === f.id; });
          if (!mine.length) return;
          var prods = groupProducts(mine);
          // Products with the most variants first, then by name.
          prods.sort(function (a, b) { return b.length - a.length || (a[0].name < b[0].name ? -1 : 1); });
          jump.appendChild(el("a", { class: "chiplink", href: "#" + familyId(f), text: f.name }));
          var head = [el("h3", { text: f.name })];
          if (f.summary) head.push(el("p", { text: f.summary }));
          if (f.homepage) head.push(el("a", { href: f.homepage }, ["Project site", icon("arrow-up-right")]));
          grid.appendChild(el("section", { class: "family", id: familyId(f), "aria-label": f.name }, [
            el("div", { class: "familyhead" }, head),
            el("div", { class: "cards" }, prods.map(function (g) {
              var sums = {};
              mine.forEach(function (e) { if (e.summary) sums[e.summary] = (sums[e.summary] || 0) + 1; });
              return productCard(g, sums);
            }))
          ]));
        });
        grid.appendChild(el("section", { class: "family", "aria-label": "Add an image" }, [el("div", { class: "cards" }, [
          el("div", { class: "card add" }, [
            el("div", { class: "thumb", "aria-hidden": "true", text: "+" }),
            el("div", { class: "body" }, [
              el("h4", {}, [el("a", { href: REPO + "/blob/main/CONTRIBUTING.md", text: "List your image" })]),
              el("p", { class: "sum", text: "Open a pull request with an image.yml and a few screenshots." })
            ])
          ])
        ])]));
      }
      var selects = {};
      facets.forEach(function (f) {
        var sel = el("select", { class: "facet", id: "f-" + f.key, "aria-label": f.label });
        sel.addEventListener("change", function () { picked[f.key] = sel.value; update(); });
        selects[f.key] = sel;
        chips.appendChild(el("label", { class: "facetwrap" }, [el("span", { class: "facetlabel", text: f.label }), sel]));
      });
      var ehBtn = null;
      if (!servers && ehCount && ehCount < entries.length) {
        ehBtn = el("button", { class: "seg toggle", type: "button", "aria-pressed": ehOnly ? "true" : "false",
          title: "Filter the list to desktops that work with Escape Hatch" },
          [icon("download"), "Only images that work with Escape Hatch"]);
        ehBtn.addEventListener("click", function () { ehOnly = !ehOnly; update(); });
        chips.appendChild(ehBtn);
      }
      var clear = el("button", { class: "clearbtn", type: "button", text: "Clear filters" });
      clear.addEventListener("click", function () {
        facets.forEach(function (f) { picked[f.key] = ""; });
        ehOnly = false;
        q.value = "";
        update();
      });
      chips.appendChild(clear);
      function menus() {
        facets.forEach(function (f) {
          var sel = selects[f.key];
          sel.textContent = "";
          var pool = entries.filter(function (e) { return passes(e, f.key) && hits(e); });
          sel.appendChild(el("option", { value: "", text: f.any + " (" + pool.length + ")" }));
          f.values.forEach(function (v) {
            var n = pool.filter(function (e) { return f.value(e).indexOf(v) >= 0; }).length;
            var o = el("option", { value: v, text: f.name(v) + " (" + n + ")" });
            if (!n && picked[f.key] !== v) o.disabled = true;
            sel.appendChild(o);
          });
          sel.value = picked[f.key];
          sel.classList.toggle("on", !!picked[f.key]);
        });
        if (ehBtn) ehBtn.setAttribute("aria-pressed", ehOnly ? "true" : "false");
        clear.hidden = !(ehOnly || q.value.trim() || facets.some(function (f) { return picked[f.key]; }));
      }
      function update() { menus(); render(); saveUrl(); }
      q.addEventListener("input", update);
      if (form) form.addEventListener("submit", function (ev) {
        ev.preventDefault();
        document.getElementById("images").scrollIntoView({ behavior: "smooth", block: "start" });
      });
      menus();
      render();
      if (start || facets.some(function (f) { return picked[f.key]; }) || ehOnly) document.getElementById("images").scrollIntoView();
      else scrollToHash();
    }).catch(function (err) {
      if (window.console) console.error(err);
      if (!grid) return;
      grid.textContent = "";
      grid.appendChild(el("div", { class: "empty" }, [el("strong", { text: "The catalog could not be loaded." }), "Try again in a minute."]));
    });
  }

  // ------------------------------------------------------------ listing
  function fmtDate(s) {
    if (!s) return "unknown";
    var d = new Date(s);
    return isNaN(d) ? s : d.toLocaleDateString(undefined, { year: "numeric", month: "short", day: "numeric" });
  }

  function signerText(e) {
    if (e.signature.key) return "Signed with the key published in " + e.source +
      (e.signature.transparencyLog === false ? " (not recorded in the public transparency log)" : "");
    return "Signed by a GitHub Actions workflow in " + e.source.split("/")[0];
  }

  function shellQuote(s) {
    var str = String(s);
    if (/^[A-Za-z0-9._:/@-]+$/.test(str)) return str;
    return "'" + str.replace(/'/g, "'\\''") + "'";
  }

  function verifyCmd(e) {
    var ref = shellQuote(e.check && e.check.digest ? e.image + "@" + e.check.digest : e.ref);
    if (e.signature.key) return "cosign verify --key " + shellQuote(e.signature.key) +
      (e.signature.transparencyLog === false ? " --insecure-ignore-tlog=true " : " ") + ref;
    return "cosign verify --certificate-oidc-issuer " + shellQuote(e.signature.keyless.issuer || "https://token.actions.githubusercontent.com") +
      " --certificate-identity-regexp " + shellQuote(e.signature.keyless.identityRegexp) + " " + ref;
  }

  // Caption, credit and, for borrowed screenshots, the sibling they were taken on.
  function shotNote(e, s) {
    var kids = [];
    if (s.caption) kids.push(s.caption);
    var small = [];
    if (s.credit) small.push(s.credit + ".");
    if (e.screenshotsFrom) {
      small.push((small.length ? " " : "") + "Taken on ");
      small.push(el("a", { href: "image.html?id=" + encodeURIComponent(e.screenshotsFrom), text: e.screenshotsFromName || "a sibling image" }));
      small.push(", which has the same desktop.");
    }
    if (small.length) kids.push(el("span", { class: "credit" }, small));
    return kids;
  }

  function fill(node, kids) {
    node.textContent = "";
    kids.forEach(function (k) { node.appendChild(typeof k === "string" ? document.createTextNode(k) : k); });
  }

  function gallery(e) {
    var list = e.screenshots || [];
    var box = el("div", { class: "gallery has-arrows" });
    var stage = el("div", { style: "position:relative" });
    var view = el("div", { class: "viewport" });
    stage.appendChild(view);
    box.appendChild(stage);
    if (!list.length) {
      view.appendChild(el("div", { class: "none", text: e.desktop === "none" ? "No desktop: this image is for servers or building on." : "No screenshots yet." }));
      return box;
    }
    var caption = el("p", { class: "caption" });
    var lb = lightbox(e, list);
    var figs = list.map(function (s, i) {
      var open = el("button", { type: "button", class: "open", "aria-label": "View screenshot " + (i + 1) + " larger" + (s.caption ? ": " + s.caption : "") },
        [el("img", { src: s.url, alt: s.caption || "Screenshot " + (i + 1) + " of " + title(e), loading: i ? "lazy" : "eager", decoding: "async" })]);
      open.addEventListener("click", function () { lb.open(i); });
      return el("figure", {}, [open]);
    });
    figs.forEach(function (f) { view.appendChild(f); });
    var dotHost = el("div");
    box.appendChild(dotHost);
    box.appendChild(caption);
    slider(view, figs, {
      dotClass: "shotdots", dotHost: dotHost, arrowHost: stage, keyHost: box, label: "Choose a screenshot",
      dotLabel: function (i) { return "Screenshot " + (i + 1); },
      onchange: function (i) { fill(caption, shotNote(e, list[i])); }
    });
    box.appendChild(lb.node);
    return box;
  }

  function lightbox(e, list) {
    var img = el("img", { alt: "" }), cap2 = el("figcaption"), counter = el("span", { class: "count" });
    var cur = 0;
    var close = el("button", { type: "button", class: "lbbtn close", "aria-label": "Close" }, [icon("x")]);
    var prev = el("button", { type: "button", class: "lbbtn lbprev", "aria-label": "Previous screenshot" }, [icon("chevron-left")]);
    var next = el("button", { type: "button", class: "lbbtn lbnext", "aria-label": "Next screenshot" }, [icon("chevron-right")]);
    var d = el("dialog", { class: "lightbox", "aria-label": "Screenshots of " + title(e) }, [
      el("div", { class: "lbbar" }, [counter, close]), list.length > 1 ? prev : null, list.length > 1 ? next : null,
      el("figure", {}, [img, cap2])
    ]);
    function show(i) {
      cur = (i + list.length) % list.length;
      img.src = list[cur].url;
      img.alt = list[cur].caption || "Screenshot " + (cur + 1) + " of " + title(e);
      fill(cap2, shotNote(e, list[cur]));
      counter.textContent = (cur + 1) + " / " + list.length;
    }
    close.addEventListener("click", function () { d.close(); });
    prev.addEventListener("click", function () { show(cur - 1); });
    next.addEventListener("click", function () { show(cur + 1); });
    d.addEventListener("click", function (ev) { if (ev.target === d) d.close(); });
    d.addEventListener("keydown", function (ev) {
      if (ev.key === "ArrowLeft") show(cur - 1);
      if (ev.key === "ArrowRight") show(cur + 1);
    });
    return {
      node: d,
      open: function (i) {
        if (!d.showModal) { window.open(list[i].url, "_blank"); return; }
        show(i);
        d.showModal();
      }
    };
  }

  function notices(e) {
    var n = [];
    function add(cls, ic, text) { n.push(el("div", { class: "notice" + (cls ? " " + cls : "") }, [icon(ic), el("p", { text: text })])); }
    if (e.hidden) add("", "alert", e.check ? "This image is hidden from the catalog because its checks have failed for 30 days or more. It may no longer exist, or its signature may no longer match its listing."
      : "This image is hidden from the catalog until its first nightly check passes.");
    if (e.stale) add("", "alert", "Not updated in 120 days: the newest build of this image is more than 120 days old.");
    if (e.experimental) add("info", "info", "Experimental: its maintainers say this image is still being worked on and may break.");
    return n.length ? el("div", { class: "notices" }, n) : null;
  }

  // The header's main button, FlatPark-style: Escape Hatch first, with the
  // download link always beside it because a custom-scheme link does nothing
  // when the app is not installed.
  function installHero(e, x) {
    var cmd = "sudo bootc switch " + e.ref;
    var row = el("div", { class: "actionrow" });
    var hint;
    var retry = x.moveHere || x.buildHere ? retrySlot() : null;
    if (x.moveHere) {
      row.appendChild(appLink(retry, x, { class: "install", href: x.moveHere }, [icon("laptop"), "Install on this computer"]));
      if (x.buildHere) row.appendChild(appLink(retry, x, { class: "textlink", href: x.buildHere }, [icon("usb"), stickLabel(x)]));
      hint = el("p", { class: "ehhint" }, ["Escape Hatch installs " + title(e) + " on this computer: no USB stick, no BIOS settings. You check every step before anything changes. "]
        .concat(downloadHint(x)));
    } else if (x.buildHere) {
      row.appendChild(appLink(retry, x, { class: "install", href: x.buildHere }, [icon("usb"), x.installer ? "Install with Escape Hatch" : stickLabel(x)]));
      hint = el("p", { class: "ehhint" }, [(x.installer ? "Escape Hatch writes a USB installer for " + title(e) + ". "
        : "Escape Hatch writes a USB stick that starts " + title(e) + " so you can try it. It may have no installer. ")].concat(downloadHint(x)));
    } else if (x.mode === "move" || x.mode === "link") {
      row.appendChild(el("a", { class: "install", href: x.download }, [icon("download"), "Get Escape Hatch"]));
      hint = el("p", { class: "ehhint" }, [(x.eh.migrateLink
        ? "Escape Hatch installs " + title(e) + " from " + platformNames(x.eh.migratePlatforms) + ". Open this page there."
        : "Escape Hatch for Mac can't open this image yet. Open this page on Windows or Linux.") + " ", trustLink()]);
    } else if (x.mode === "custom") {
      row.appendChild(el("a", { class: "install", href: x.download }, [icon("usb"), "Get Escape Hatch"]));
      hint = el("p", { class: "ehhint" }, ["Download Escape Hatch, then add this desktop as a custom image. On Windows or Linux it can install on this computer. A USB stick made from it starts the desktop so you can try it, and may have no installer. ",
        el("a", { href: "#install", text: "See how" }), " \u00b7 ", trustLink()]);
    } else {
      var b = el("button", { type: "button", class: "install" }, [icon("copy"), el("span", { "data-label": true, text: "Copy install command" })]);
      b.addEventListener("click", function () { copyText(cmd, b); });
      row.appendChild(b);
      hint = el("p", { class: "ehhint" }, ["This desktop does not work with Escape Hatch yet, so there is no guided install for it. ",
        x.eh.reason ? cap(x.eh.reason) + ". " : "",
        "New to Linux? ", el("a", { href: "catalog.html?eh=1#images", text: "Pick a desktop that works with Escape Hatch" }),
        " instead. The command below is for computers that already run a system like this. ",
        el("a", { href: "#switch", text: "See the command" })]);
    }
    row.appendChild(el("a", { class: "textlink", href: "https://github.com/" + e.source }, [icon("code"), "Source"]));
    if (e.homepage) row.appendChild(el("a", { class: "textlink", href: e.homepage }, [icon("arrow-up-right"), "Homepage"]));
    var stickOffer = x.installer ? "a USB installer from Windows or Linux, or from macOS (USB installer only)"
      : "a USB stick to try it" + (x.eh.link ? " from Windows or Linux" : "");
    var context = el("div", { class: "context" }, x.mode === "none" ? [
      el("span", {}, [icon("laptop"), (e.architectures || []).join(", ")]),
      el("a", { href: "#verify" }, [icon("shield"), "Check the signature"])
    ] : [
      el("span", {}, [icon("laptop"), x.mode === "custom" ? "Installs from Windows or Linux, or writes " + stickOffer
        : x.mode === "link" ? "Writes " + stickOffer
        : "Installs from " + platformNames(x.eh.migratePlatforms) + (x.eh.link ? ", or writes " + stickOffer : "")]),
      el("a", { href: "#switch" }, [icon("terminal"), "Already running Linux like this?"])
    ]);
    return [row, retry, hint, context].filter(Boolean);
  }

  function installSection(e, x, similar) {
    var cmd = "sudo bootc switch " + e.ref;
    // A custom image has no button for it, but installs on this computer too.
    var installs = !!x.eh.migrateLink || x.installer || x.mode === "custom" || x.mode === "none";
    var kids = [el("h2", { id: "install", text: installs ? "Install" : "Try it" })];
    function refs() {
      return el("div", { class: "refs" }, [
        el("div", {}, [el("div", { class: "reflabel", text: "Image reference" }), cmdBlock(x.eh.imageRef, "image reference")]),
        el("div", {}, [el("div", { class: "reflabel", text: "Signer" }), cmdBlock(x.eh.signedBy, "signer")])
      ]);
    }
    var mark = el("span", { class: "mark" }, [icon("usb")]);
    if (x.mode === "move" || x.mode === "link") {
      var steps = [];
      if (x.eh.migrateLink) steps.push(el("p", { text: "On " + platformNames(x.eh.migratePlatforms) + ", Escape Hatch installs " + title(e) +
        " on the computer itself: no USB stick and no BIOS settings. It shows what will happen and asks before it changes anything." }));
      if (x.eh.link) steps.push(el("p", { text: (x.eh.migrateLink ? "It can also write " : "Escape Hatch writes ") + (x.installer
        ? "a USB installer for " + title(e) + " from Windows or Linux, or from macOS, where a USB installer is the only option."
        : "a USB stick from Windows or Linux that starts " + title(e) + " so you can try it. The stick may have no installer.") }));
      var usable = x.moveHere || x.buildHere;
      var retry = usable ? retrySlot() : null;
      kids.push(el("div", { class: "installbox" }, [
        el("div", { class: "ehtitle" }, [mark, installs ? "Install with Escape Hatch" : "Try it with Escape Hatch"])].concat(steps, [
        usable ? el("ol", {}, [
          el("li", {}, downloadStep(x)),
          el("li", { text: "Press a button below. Your browser asks to open Escape Hatch; allow it." }),
          el("li", { text: "Escape Hatch opens on " + title(e) + ". Follow its steps." })
        ]) : null,
        el("div", { class: "actions" }, [
          x.moveHere ? appLink(retry, x, { class: "btn", href: x.moveHere }, [icon("laptop"), "Install on this computer"]) : null,
          x.buildHere ? appLink(retry, x, { class: x.moveHere ? "btn ghost" : "btn", href: x.buildHere }, [icon("usb"), stickLabel(x)]) : null,
          el("a", { class: usable ? "btn ghost" : "btn", href: x.download }, [icon("download"), "All downloads"])
        ]),
        retry,
        // With a button that works here, the download step above has the link.
        el("p", { class: "note" }, ["Escape Hatch checks this catalog's signature and the image's signature before it " + (installs ? "installs" : "writes") + " anything.",
          usable ? null : " ", usable ? null : trustLink()])
      ])));
    } else if (x.mode === "custom") {
      kids.push(el("div", { class: "installbox" }, [
        el("div", { class: "ehtitle" }, [mark, "Install with Escape Hatch"]),
        el("p", { text: "Open Escape Hatch and choose a custom image. Paste this image reference, and enter " + x.eh.signedBy + " as the signer." }),
        refs(),
        el("div", { class: "actions" }, [el("a", { class: "btn", href: x.download }, [icon("download"), "Download Escape Hatch"])]),
        el("p", { class: "note" }, ["On Windows or Linux, Escape Hatch can install on this computer with no USB stick. A USB stick made from a custom image starts the desktop so you can try it, and may have no installer. ", trustLink()])
      ]));
    }
    if (x.mode === "none") {
      kids.push(el("div", { class: "installbox" }, [
        el("div", { class: "ehtitle" }, [mark, "No Escape Hatch support yet"]),
        el("p", { text: "This desktop does not work with Escape Hatch, so installing it means typing commands on a computer that already runs a system like this. If this is your first Linux desktop, pick one that works with Escape Hatch instead." }),
        similar ? el("p", {}, ["A similar desktop that works with Escape Hatch: ", el("a", { href: page(similar), text: title(similar) }), "."]) : null,
        el("div", { class: "actions" }, [el("a", { class: "btn", href: "catalog.html?eh=1#images" }, [icon("compass"), "Desktops that work with Escape Hatch"])])
      ]));
    } else {
      var stick = !!x.eh.link || x.mode === "custom";
      var moving = "Install on this computer keeps your current system, but it is early software. ";
      kids.push(el("p", { class: "note beforeinstall" }, [
        !x.installer
          // A move-only listing has no stick to warn about.
          ? (stick ? "Before you start" : "Before you install") + ": back up files you care about. " +
            (stick ? "Writing a USB stick erases what is on it. If the stick has its own installer and you run it, it can replace the system you have now. " : "") +
            (x.eh.migrateLink ? moving + "The computer restarts during that install. "
              : x.mode === "custom" ? "Installing on this computer instead changes the system you have now. It is early software, and the computer restarts during that install. " : "")
          : x.eh.migrateLink
            ? "Before you install: back up files you care about. " + moving + "A USB install usually replaces the system you have now. The computer restarts during either install. "
            : "Before you install: back up files you care about. A USB install usually replaces the system you have now, and the computer restarts during the install. ",
        el("a", { href: "start.html", text: "Trying Linux for the first time? Read this first" }), ". ",
        "Files, backup and going back, coming from ",
        el("a", { href: "switch.html#windows", text: "Windows" }), ", ",
        el("a", { href: "switch.html#mac", text: "a Mac" }), " or ",
        el("a", { href: "switch.html#linux", text: "Linux" }), "."]));
    }
    kids.push(el("details", { class: "advanced" }, [
      el("summary", { text: "Already running Linux? Commands for experienced users" }),
      el("div", { class: "sub" }, [
        el("h3", { id: "switch", text: "Switch from a system like this" }),
        el("p", { text: "Skip this unless you already use Linux. It needs: a computer that already runs a bootc system (a system delivered as one signed package, like this one), a terminal, and a reboot, because the switch takes effect when the computer restarts:" }),
        cmdBlock(cmd, "switch command")
      ]),
      el("div", { class: "sub" }, [
        el("h3", { id: "verify", text: "Check the signature yourself" }),
        el("p", { text: "Optional: check the signature with cosign, using the identity or key shown here. Escape Hatch already does this for you." }),
        cmdBlock(verifyCmd(e), "cosign command")
      ])
    ]));
    return el("section", { "aria-labelledby": "install" }, kids);
  }

  function rail(e, related) {
    var ok = e.check && e.check.ok;
    var sig = el("div", { class: "sig" + (ok ? "" : " bad") }, [icon(ok ? "shield" : "alert"), el("div", {}, [
      el("strong", { text: ok ? signerText(e) : "The latest check did not pass" }),
      ok ? "Last checked " + fmtDate(e.check.checkedAt) + "." : ((e.check && e.check.problems && e.check.problems.join(" ")) || "Not checked yet.")
    ])]);
    var facts = [["Image", e.image], ["Tag", e.tag]];
    (e.otherTags || []).forEach(function (t) { facts.push([t.label, e.image + ":" + t.tag]); });
    facts.push(["Desktop", e.desktopName], ["Base", e.base], ["Backend", e.backend], ["Arch", (e.architectures || []).join(", ")]);
    if (e.check && e.check.created) facts.push(["Last build", fmtDate(e.check.created)]);
    if (e.license) facts.push(["License", e.license]);
    facts.push(["Maintainers", e.maintainers && e.maintainers.length ? e.maintainers.map(function (m) { return "@" + m; }).join(", ") : "Listed by the catalog team"]);
    var dl = el("dl", { class: "facts" }, facts.filter(function (f) { return f[1]; }).map(function (f) {
      return el("div", {}, [el("dt", { text: f[0] }), el("dd", { text: f[1] })]);
    }));
    var links = el("div", { class: "links" }, [
      el("a", { href: "https://github.com/" + e.source }, ["Source repository", icon("arrow-up-right")]),
      e.homepage ? el("a", { href: e.homepage }, ["Homepage", icon("arrow-up-right")]) : null,
      el("a", { href: REPO + "/tree/main/images/" + e.owner + "/" + e.id }, ["Edit this listing", icon("arrow-up-right")]),
      el("a", { href: REPO + "/issues/new?template=report-image.yml&title=" + encodeURIComponent("Report: " + e.id) }, ["Report this image", icon("arrow-up-right")])
    ]);
    var kids = [sig, el("div", { class: "panel2" }, [el("h2", { text: "Details" }), dl, links]),
      el("p", { class: "note", text: "Built and hosted by its maintainers. This catalog checks who signed it, not what is inside it." })];
    if (related.length) {
      kids.push(el("div", { class: "related" }, [
        el("h2", { text: "More from " + e.family.name }),
        el("div", { class: "list" }, related.map(function (g) {
          var m = lead(g);
          return el("a", { href: page(m) }, [thumb(firstShot(g), m.name, "small"),
            el("div", { class: "rtext" }, [el("div", { class: "rname", text: m.name }), el("div", { class: "rsub", text: m.summary || m.desktopName })])]);
        }))
      ]));
    }
    return el("aside", { "aria-label": "Details" }, kids);
  }

  // Plain-language variant guidance on the detail page: which one to start
  // with, the hardware question that actually decides it, and a gloss per term.
  function variantHelp(e, siblings) {
    if (siblings.length < 2) return null;
    var rec = recommended(siblings);
    var safe = firstPickEligible(rec), tested = testedRecords(rec);
    tally(safe ? "recommendation_shown" : "recommendation_none");
    var kids = [el("h2", { text: "Which version should I pick?" })];
    if (!safe) {
      kids.push(el("p", { text: "None of these versions is a recommended first desktop yet. The descriptions below say what each one is for." }));
    } else if (!tested.length) {
      kids.push(el("p", {}, e.id === rec.id
        ? ["This is the usual first pick. " + notTestedText() + ". The other versions below are for specific hardware or needs."]
        : ["The usual first pick is ", el("a", { href: page(rec), text: title(rec) }),
          ". " + notTestedText() + ". Pick this version only if its description below matches your computer."]));
    } else if (e.id === rec.id) {
      kids.push(el("p", { text: "This is the recommended starting point for most people. The other versions below are for specific hardware or needs. " + testedText(tested) }));
    } else {
      kids.push(el("p", {}, ["Most people should start with ", el("a", { href: page(rec), text: title(rec) }),
        ". Pick this version only if its description below matches your computer. " + testedText(tested)]));
    }
    var hasNvidia = siblings.some(function (s) { return /nvidia/i.test(s.variant || ""); });
    var otherwise = !safe ? "If no, pick a version without NVIDIA in its name."
      : "If no, or you are not sure, " + (tested.length ? "the recommended version above is the safe choice on the tested setups named above." : "take the usual pick.");
    if (hasNvidia) kids.push(el("p", { text: "Do you have an NVIDIA graphics card? If yes, pick a version with NVIDIA in its name. " + otherwise }));
    var rows = siblings.map(function (s) {
      var gloss = variantGloss(s);
      return el("li", {}, [
        s.id === e.id ? el("strong", { text: title(s) }) : el("a", { href: page(s), text: title(s) }),
        safe && s.id === rec.id ? (tested.length ? " \u2014 start here. " : " \u2014 usual pick. ") : " \u2014 ",
        gloss || s.summary || ""
      ]);
    });
    kids.push(el("ul", { class: "variantlist" }, rows));
    return el("section", { class: "varianthelp", "aria-label": "Which version should I pick?" }, kids);
  }

  function detail() {
    chrome();
    var main = document.getElementById("detail");
    var id = new URLSearchParams(location.search).get("id");
    load().then(function (cat) {
      var e = cat.entries.filter(function (x) { return x.id === id; })[0];
      main.textContent = "";
      main.appendChild(el("a", { class: "back", href: e && e.family ? "catalog.html#" + familyId(e.family) : "catalog.html" },
        [icon("arrow-left"), e && e.family ? "Back to " + e.family.name : "Back to all images"]));
      if (!e) {
        main.appendChild(el("div", { class: "empty" }, [el("strong", { text: "This image is not in the catalog." }), el("a", { href: "catalog.html", text: "Browse all images" })]));
        return;
      }
      document.title = title(e) + " - Bootables";
      tally("desktop_view");
      var x = ehInfo(e);
      var siblings = cat.entries.filter(function (s) { return (!s.hidden || s.id === e.id) && productKey(s) === productKey(e); });
      var related = groupProducts(cat.entries.filter(function (s) {
        return !s.hidden && e.family && s.family && s.family.id === e.family.id && productKey(s) !== productKey(e);
      })).slice(0, 4);
      var n = notices(e);
      if (n) main.appendChild(n);

      var ok = e.check && e.check.ok;
      var by = el("div", { class: "by" }, [
        e.family ? el("a", { href: "catalog.html#" + familyId(e.family), text: e.family.name }) : el("span", { text: e.owner }),
        ok ? el("span", { class: "badge", title: "The nightly check found a valid signature" }, [icon("shield"), "Signature checked"])
          : el("span", { class: "badge warn" }, [icon("alert"), e.check ? "Failing checks" : "Not checked yet"])
      ]);
      var quiet = [];
      if (e.experimental) quiet.push("Experimental");
      if (e.stale) quiet.push("Not updated in 120 days");
      if (e.hidden) quiet.push("Hidden from the catalog");
      var stats = [["Desktop", e.desktopName], ["Base", e.base], ["Architectures", (e.architectures || []).join(", ")]];
      if (e.check && e.check.created) stats.push(["Last build", fmtDate(e.check.created)]);
      function tile(cls) {
        return el("div", { class: "tile" + (cls ? " " + cls : ""), "aria-hidden": "true" }, [e.icon ? el("img", { src: e.icon, alt: "" }) : initials(e.name)]);
      }
      var left = el("div", { class: "left" }, [
        el("div", { class: "titlerow" }, [tile("smallicon"), el("div", {}, [
          el("h1", { text: title(e) }),
          by,
          quiet.length ? el("div", { class: "quiet" }, [quiet.join(" · ")]) : null
        ])]),
        // Plain-language one-liner before any install button or command:
        // a newcomer should know what this is before being asked to install it.
        e.summary ? el("p", { class: "lead", text: e.summary }) : null,
        siblings.length > 1 ? el("div", { class: "variants", role: "group", "aria-label": "Variants" }, siblings.map(function (s) {
          var start = firstPickEligible(s) && s.id === recommended(siblings).id, tested = testedRecords(s);
          var label = (s.variant || "Standard") + (start ? (tested.length ? " \u00b7 start here" : " \u00b7 usual pick") : "");
          return s.id === e.id ? el("span", { class: "variant current", "aria-current": "page", text: label })
            : el("a", { class: "variant" + (start ? " start" : ""), href: page(s), text: label,
                "aria-label": title(s) + (start ? (tested.length ? " (recommended starting point. " + testedText(tested) + ")" : " (usual pick)") : "") });
        })) : null,
        el("div", { class: "statstrip" }, stats.filter(function (s) { return s[1]; }).map(function (s) {
          return el("div", {}, [el("div", { title: s[1] }, [el("b", { text: s[1] }), el("span", { text: s[0] })])]);
        })),
        testedNote(e)
      ].concat(installHero(e, x)));
      main.appendChild(el("section", { class: "hero", "aria-label": "Overview" }, [left, el("div", { class: "bigicon" }, [tile("")])]));

      var about = [el("h2", { text: "About this image" })];
      var desc = (e.description || "").trim();
      // The summary already leads the hero above; About carries the longer text.
      about.push(el("p", { class: "prose", text: desc && desc !== e.summary ? desc : (e.summary || title(e)) }));
      var similar = null;
      if (x.mode === "none") {
        var pool = cat.entries.filter(function (s) {
          return !s.hidden && s.id !== e.id && s.desktop !== "none" && !s.experimental && ehInfo(s).mode !== "none";
        });
        similar = pool.filter(function (s) { return s.desktop === e.desktop; })[0] || pool[0] || null;
      }
      var body = el("div", { class: "main" }, [gallery(e), el("section", { "aria-label": "About this image" }, about),
        variantHelp(e, siblings), installSection(e, x, similar)]);
      main.appendChild(el("div", { class: "body2" }, [body, rail(e, related)]));
      scrollToHash();
    }).catch(function (err) {
      if (window.console) console.error(err);
      main.textContent = "";
      main.appendChild(el("div", { class: "empty" }, [el("strong", { text: "The catalog could not be loaded." }), "Try again in a minute."]));
    });
  }

  // Systems that are not bootc images (catalog.json's `systems`): each links to
  // its project's own download, with the project's own words for the three
  // rules it had to meet to be here. One with an `installer` also opens Escape
  // Hatch, which writes that file to a USB stick.
  function systemLink(s) { return "tunaos-media-writer://build?system=" + encodeURIComponent(s.id); }
  function usbNote(i) {
    var size = typeof i.bytes === "number" && i.bytes > 0 ? "a " + (i.bytes / 1e9).toFixed(1) + " GB download " : "";
    return "The USB installer is " + size + "for Intel and AMD computers." + (i.note ? " " + i.note : "");
  }
  // Said once above the cards: the buttons do nothing without the app.
  function systemsHint() {
    var x = { os: visitorOS(), download: EH_DOWNLOAD };
    return el("p", { class: "ehhint" }, ["\"Write a USB installer\" opens Escape Hatch, which downloads the project's own installer and checks that it arrived intact. "]
      .concat(EH_ASSETS[x.os] ? downloadHint(x) : ["Don't have Escape Hatch? ",
        el("a", { href: x.download, text: "Download it" }), " for your computer, open it once, then press the button again. ", trustLink()]));
  }
  function systems() {
    chrome();
    tally("catalog_view");
    var grid = document.getElementById("grid"), count = document.getElementById("count");
    load().then(function (cat) {
      var list = (cat.systems || []).slice().sort(function (a, b) { return a.name.toLowerCase() < b.name.toLowerCase() ? -1 : 1; });
      count.textContent = list.length + (list.length === 1 ? " desktop" : " desktops");
      grid.textContent = "";
      if (list.some(function (s) { return s.installer; })) grid.appendChild(systemsHint());
      grid.appendChild(el("div", { class: "cards systems" }, list.map(systemCard)));
    }).catch(function () {
      grid.textContent = "The catalog could not be loaded. Reload the page to try again.";
    });
  }
  function systemCard(s) {
    var x = { os: visitorOS(), download: EH_DOWNLOAD }, retry = s.installer ? retrySlot() : null;
    var shot = firstShot([s]);
    var name = s.desktopName || SYSTEM_DESKTOPS[s.desktop] || cap(s.desktop);
    var rules = [["Read-only system", s.readOnlyRoot], ["Updates in one piece", s.imageBased], ["Sandboxed apps", s.sandboxedApps]];
    return el("article", { class: "card system" }, [
      shot ? el("img", { class: "systemshot", src: shot.url, alt: s.name + " in a virtual machine", loading: "lazy", decoding: "async" }) : null,
      el("div", { class: "body" }, [
        el("h3", { text: s.name }),
        el("p", { class: "about", text: s.summary }),
        el("p", { class: "meta", text: name + " \u00b7 " + s.base }),
        s.experimental ? el("div", { class: "flags" }, [el("span", { class: "flag warn", text: "Preview or testing version" })]) : null,
        el("p", { class: "meta", text: shot ? "Its download started in our virtual machine; we did not install it. " + shot.credit + "."
          : "We have not seen its desktop running ourselves." }),
        el("ul", { class: "rules" }, rules.map(function (r) {
          return el("li", {}, [el("strong", { text: r[0] + ". " }), r[1].how + " ",
            el("a", { href: r[1].evidence, text: "Source", "aria-label": "Source for " + s.name + ": " + r[0] })]);
        })),
        s.installer ? el("p", { class: "meta", text: usbNote(s.installer) }) : null,
        el("div", { class: "actions" }, [
          s.installer ? appLink(retry, x, { class: "btn", href: systemLink(s), "aria-label": "Write a USB installer for " + s.name + " with Escape Hatch" }, [icon("usb"), "Write a USB installer"]) : null,
          el("a", { class: s.installer ? "btn soft" : "btn", href: s.download, "aria-label": "Download " + s.name + " from its project" }, [icon("download"), "Go to download"]),
          el("a", { class: "btn soft", href: s.homepage, text: "Project site", "aria-label": s.name + " project site" })].filter(Boolean)),
        retry
      ].filter(Boolean))
    ].filter(Boolean));
  }
  var SYSTEM_DESKTOPS = { gnome: "GNOME", kde: "KDE Plasma", xfce: "XFCE", cosmic: "COSMIC", lxqt: "LXQt", mate: "MATE" };

  window.Bootables = { browse: browse, detail: detail, systems: systems, chrome: chrome,
    // For picker.js.
    el: el, load: load, title: title, page: page, firstPickEligible: firstPickEligible, ehInfo: ehInfo, downloadStep: downloadStep,
    appLink: appLink, retrySlot: retrySlot };
})();
