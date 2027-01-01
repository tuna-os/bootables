// The front door: starting system -> one desktop -> try, keep or replace ->
// backup -> install. A desktop is recommended only when the catalog's "gating"
// records (real-hardware tests, see CONTRIBUTING.md) mark that path
// newcomer-safe for a computer like the one described. An answer of "not sure"
// needs a record for every possibility. Anything missing: no recommendation.
(function () {
  "use strict";
  var B = window.Bootables, el = B.el;
  var OS = { windows: "Windows", macos: "Mac", linux: "Linux" };
  var QUESTIONS = [
    ["os", "What is on your computer now?", [["windows", "I have Windows"], ["macos", "I have a Mac"], ["linux", "I have Linux"]]],
    ["arch", "What kind of processor does it have?", [["amd64", "Intel or AMD (most PCs, older Macs)"],
      ["arm64", "ARM or Apple silicon (M1 and newer)"], ["unsure", "I am not sure"]]],
    ["graphics", "What graphics does it have?", [["nvidia", "NVIDIA (alone or with another)"], ["intel", "Intel only"],
      ["amd", "AMD only"], ["apple", "Apple (M1 and newer)"], ["unsure", "I am not sure"]]],
    ["ram", "How much memory (RAM) does it have?", [["0", "Under 4 GB, or not sure"], ["4", "4 to 7 GB"],
      ["8", "8 to 15 GB"], ["16", "16 GB or more"]]],
    ["disk", "How much free disk space does it have?", [["0", "Under 50 GB, or not sure"], ["50", "50 to 100 GB"], ["100", "Over 100 GB"]]],
    ["secureBoot", "Is Secure Boot turned on? It is a startup check on many computers.",
      [["on", "Yes"], ["off", "No"], ["unsure", "I am not sure"]]]
  ];
  var GRAPHICS = { intel: "Intel", amd: "AMD", nvidia: "NVIDIA", apple: "Apple" };
  var PATHS = {
    try: ["Try it from a USB stick", "Your files stay where they are unless you run an installer from the stick. Writing the stick erases the stick.",
      "To go back: shut down, remove the stick and start the computer again."],
    keep: ["Keep your system and add this one", "Your current system and files stay. This is early software, so back up anyway.",
      "To go back: choose your old system on the menu when the computer starts."],
    replace: ["Replace your system", "The disk is erased, including your files.",
      "To go back: reinstall your old system with its maker's installer, then restore your backup. There is no undo button."]
  };
  var BACKUP = ["I copied my photos and documents to an external drive or cloud storage.",
    "I saved my browser passwords and bookmarks.",
    "I opened some files from the backup to check that they work."];

  // The button for this path on this system and processor, or null.
  function action(e, a, path) {
    var x = B.ehInfo(e, a.os);
    // Escape Hatch's Windows move is for Intel and AMD only (windows-x86_64).
    if (path === "keep") return a.os === "windows" && a.arch !== "amd64" ? null : x.moveHere;
    if ((path === "replace" && !x.installer) || !x.buildHere) return null;
    // The Windows app refuses a Bootables listing on an ARM PC
    // (escape-hatch helper/PROTOCOL.md, "A Bootables listing").
    if (a.os === "windows" && a.arch !== "amd64" && /[?&]bootables=/.test(x.buildHere)) return null;
    // A build?target= link names the one processor its stick is for.
    var target = /[?&]target=([^&]*)/.exec(x.buildHere);
    var built = target && /:linux\/([a-z0-9]+)/.exec(decodeURIComponent(target[1]));
    return built && built[1] !== a.arch ? null : x.buildHere;
  }
  // The catalog calls a start from a USB stick "try" or "usb".
  function pathOf(g) { return g.path === "usb" ? "try" : g.path; }
  // A newcomer-safe record with everything filled in; any other says nothing.
  function complete(g) {
    var path = pathOf(g);
    return g.newcomerSafe === true && !!PATHS[path] && /^https:\/\//.test((g.evidence || {}).url || "") &&
      g.minRamGiB > 0 && (path === "try" || g.minDiskGiB > 0) && (path !== "keep" || g.minEspMiB > 0);
  }
  function tested(e, os) {
    return (e.gating || []).filter(function (g) { return g.startingOS === os && complete(g); });
  }
  // One record for every computer the answers may describe, or null.
  function covering(e, a, path) {
    var graphics = a.graphics !== "unsure" ? [a.graphics]
      : a.arch !== "arm64" ? ["intel", "amd", "nvidia"]
      : a.os === "macos" ? ["apple"] : ["intel", "amd", "nvidia", "apple"];
    var boots = a.secureBoot === "unsure" ? [true, false] : [a.secureBoot === "on"];
    var records = tested(e, a.os).filter(function (g) {
      // Memory is sold in GiB; disks are sold in GB, which are smaller.
      return pathOf(g) === path && g.architecture === a.arch && Number(a.ram) >= g.minRamGiB &&
        (path === "try" || Number(a.disk) * 1e9 >= g.minDiskGiB * Math.pow(2, 30));
    });
    var found = [];
    graphics.forEach(function (gpu) {
      boots.forEach(function (boot) {
        found.push(records.filter(function (g) { return g.gpu === gpu && g.secureBoot === boot; })[0]);
      });
    });
    return found.every(Boolean) ? found : null;
  }
  function pathsFor(e, a) {
    var paths = {};
    Object.keys(PATHS).forEach(function (p) {
      var records = covering(e, a, p);
      if (records) paths[p] = records;
    });
    return paths;
  }
  // The first safe desktop, the listings marked "recommended" before the rest,
  // with every path it has a button for.
  function recommend(entries, a) {
    var ordered = entries.filter(function (e) { return e.recommended; })
      .concat(entries.filter(function (e) { return !e.recommended; }));
    for (var i = 0; i < ordered.length; i++) {
      var e = ordered[i];
      if (e.hidden || !B.firstPickEligible(e) || (e.architectures || []).indexOf(a.arch) < 0) continue;
      var paths = pathsFor(e, a);
      Object.keys(paths).forEach(function (p) { if (!action(e, a, p)) delete paths[p]; });
      if (Object.keys(paths).length) return { entry: e, paths: paths };
    }
    return null;
  }

  function radios(name, legend, options, checked, change) {
    return el("fieldset", {}, [el("legend", { text: legend }), el("div", { class: name === "path" ? "" : "choices" },
      options.map(function (o) {
        var input = el("input", { type: "radio", name: name, value: o[0], checked: checked === o[0] });
        input.addEventListener("change", function () { change(o[0]); });
        return el("label", {}, [input, el("span", {}, o.slice(1).map(function (t, i) {
          return el(i ? "span" : "strong", { text: i ? " " + t : t });
        }))]);
      }))]);
  }

  function noSafeOption(a, entries) {
    var why;
    if (!entries.some(function (e) { return tested(e, a.os).length; })) {
      why = "No desktop here has yet been tested well enough for someone starting from " + (a.os === "macos" ? "a Mac" : OS[a.os]) + ".";
    } else if (!entries.some(function (e) { return Object.keys(pathsFor(e, a)).length; })) {
      why = "No desktop here has been tested well enough for a computer with your answers about its processor, graphics, memory, free space and Secure Boot." +
        (a.arch === "unsure" || a.graphics === "unsure" || a.secureBoot === "unsure"
          ? " Finding out what you answered \"not sure\" to may change this: your computer's system information lists it." : "");
    } else {
      // recommend() rejected the desktop itself: its listing or its button.
      why = "We tested a desktop for a computer like yours, but we cannot recommend it right now. " +
        "It may not be passing our checks, or Escape Hatch may not be able to set it up from your computer.";
    }
    return [el("h2", { text: "We cannot recommend a desktop for your computer yet" }),
      el("p", { text: why }),
      el("p", {}, ["The safest choice: do not change this computer yet. To look at Linux without risking your files, use a virtual machine (a pretend computer inside your current system) such as ",
        el("a", { href: "https://www.virtualbox.org/", text: "VirtualBox" }), ", or a spare computer with nothing on it you need. Check back here later."]),
      el("p", {}, [el("a", { href: "start.html", text: "What to know before you try Linux" })])];
  }

  // Counts a step once per page load: its name only, never an answer. funnel.js
  // sends nothing unless the visitor turned counting on.
  var counted = {};
  function count(name) {
    if (counted[name] || !window.Funnel) return;
    counted[name] = true;
    window.Funnel.send(name);
  }

  function picker() {
    var root = document.getElementById("picker");
    var a = {}, path = "", ticked = {}, data = null;
    var questions = el("form", {}, QUESTIONS.map(function (q) {
      return radios(q[0], q[1], q[2], "", function (v) {
        count("picker_start");
        a[q[0]] = v; path = ""; ticked = {}; result();
      });
    }));
    var out = el("div", { "aria-live": "polite" });
    var next = el("div", {});
    function install() {
      var e = data.found.entry, x = B.ehInfo(e, a.os);
      next.textContent = "";
      if (!path) return;
      var box = el("div", { "aria-live": "polite" });
      function step() {
        box.textContent = "";
        if (!BACKUP.every(function (t, i) { return ticked[i]; })) return;
        box.appendChild(el("h2", { text: path === "try" ? "Make the USB stick" : "Install" }));
        // The download follows the answers, not the computer this page is open on.
        box.appendChild(el("p", {}, ["Do this on the " + OS[a.os] + " computer you want to use. "].concat(B.downloadStep(x, a.arch))));
        box.appendChild(el("p", { text: "Then press the button and let your browser open Escape Hatch. It asks before it changes anything." }));
        if (path === "try") box.appendChild(el("p", { text: "If you only want to look, do not run an installer from the stick: installing can erase your disk." }));
        var retry = B.retrySlot();
        box.appendChild(B.appLink(retry, x, { class: "btn", href: action(e, a, path),
          text: { try: "Make a USB stick", keep: "Install on this computer", replace: "Write a USB installer" }[path] }, [], a.arch));
        box.appendChild(retry);
      }
      next.appendChild(el("h2", { text: "Back up first" }));
      BACKUP.forEach(function (t, i) {
        var input = el("input", { type: "checkbox", name: "backup" });
        input.addEventListener("change", function () { ticked[i] = input.checked; step(); });
        next.appendChild(el("label", {}, [input, el("span", { text: t })]));
      });
      next.appendChild(box);
      count("backup_checklist_view");
      step();
    }
    function result() {
      out.textContent = "";
      next.textContent = "";
      if (!data || !QUESTIONS.every(function (q) { return a[q[0]]; })) return;
      var found = data.found = recommend(data.entries, a);
      count("picker_complete");
      count(found ? "recommendation_shown" : "recommendation_none");
      if (!found) {
        noSafeOption(a, data.entries).forEach(function (n) { out.appendChild(n); });
        return;
      }
      var e = found.entry, offered = Object.keys(PATHS).filter(function (p) { return found.paths[p]; });
      out.appendChild(el("h2", { text: "We recommend " + B.title(e) }));
      out.appendChild(el("p", { text: e.variantNote || e.summary }));
      offered.forEach(function (p) {
        var records = found.paths[p], gpus = [];
        records.forEach(function (g) { if (gpus.indexOf(GRAPHICS[g.gpu]) < 0) gpus.push(GRAPHICS[g.gpu]); });
        // Only the move keeps the existing startup partition.
        var esp = p === "keep" ? Math.max.apply(null, records.map(function (g) { return g.minEspMiB; })) : 0;
        // bootedDigest: rebuilt since the hardware test.
        var rebuilt = records.some(function (g) { return g.bootedDigest; });
        out.appendChild(el("p", {}, [PATHS[p][0] + (rebuilt ? ": an earlier build was" : ":") + " tested on real hardware, starting from " +
          (a.os === "macos" ? "a Mac" : OS[a.os]) + " with " + gpus.join(", ") + " graphics. " +
          (rebuilt ? "The current build was only booted in a virtual machine. " : "") +
          (esp ? "Your startup disk partition (EFI system partition) must be at least " + esp +
            " MiB. If you cannot check this, do not use this way. " : ""),
          el("a", { href: records[0].evidence.url, text: "How it was tested" })]));
      });
      out.appendChild(el("p", {}, [el("a", { href: B.page(e), text: "See screenshots of " + B.title(e) })]));
      out.appendChild(radios("path", "How do you want to start?", offered.map(function (p) { return [p].concat(PATHS[p]); }),
        path, function (v) { path = v; ticked = {}; install(); }));
    }
    root.appendChild(el("h2", { text: "Find your first desktop" }));
    root.appendChild(el("p", {}, ["Answer six questions. Nothing on your computer is changed, and your answers stay in this browser. " +
      "Only if you turned on counting, the names of the steps you reach are counted, without saying who you are, as described on the ",
      el("a", { href: "privacy.html", text: "privacy page" }), "."]));
    root.appendChild(questions);
    root.appendChild(out);
    root.appendChild(next);
    B.load().then(function (catalog) {
      data = { entries: catalog.entries };
      result();
    }).catch(function () {
      root.appendChild(el("p", { text: "The picker could not load. Reload the page to try again." }));
    });
  }
  B.picker = picker;
})();
