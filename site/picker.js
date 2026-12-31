// The front door: starting system -> one desktop -> try, keep or replace ->
// backup -> install. A desktop is recommended only when newcomer-safe.json has
// a tested "gate" for this starting system, path and hardware. Its fields:
//   id          catalog entry        os        windows, macos or linux
//   path        try, keep, replace   arch      ["amd64", "arm64"]
//   graphics    ["nvidia", "other"]  minFreeGB free space (keep and replace)
//   why         one plain sentence   evidence  https link to the test report
// Anything missing means no recommendation.
(function () {
  "use strict";
  var B = window.Bootables, el = B.el;
  var OS = { windows: "Windows", macos: "Mac", linux: "Linux" };
  var QUESTIONS = [
    ["os", "What is on your computer now?", [["windows", "I have Windows"], ["macos", "I have a Mac"], ["linux", "I have Linux"]]],
    ["arch", "What kind of processor does it have?", [["amd64", "Intel or AMD (most PCs, older Macs)"],
      ["arm64", "ARM or Apple silicon (M1 and newer)"], ["unsure", "I am not sure"]]],
    ["graphics", "Does it have an NVIDIA graphics card?", [["nvidia", "Yes"], ["other", "No"], ["unsure", "I am not sure"]]],
    ["disk", "How much free disk space does it have?", [["0", "Under 50 GB, or not sure"], ["50", "50 to 100 GB"], ["100", "Over 100 GB"]]]
  ];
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
    // A build?target= link names the one processor its stick is for.
    var target = /[?&]target=([^&]*)/.exec(x.buildHere);
    var built = target && /:linux\/([a-z0-9]+)/.exec(decodeURIComponent(target[1]));
    return built && built[1] !== a.arch ? null : x.buildHere;
  }
  // A gate with everything filled in; any other says nothing was tested.
  function complete(g) {
    return !!(PATHS[g.path] && g.why && /^https:\/\//.test(g.evidence || "") && (g.arch || []).length &&
      (g.graphics || []).length && (g.path === "try" || g.minFreeGB > 0));
  }
  function fits(g, a) {
    var graphics = a.graphics === "unsure" ? ["nvidia", "other"] : [a.graphics];
    return g.arch.indexOf(a.arch) >= 0 &&
      graphics.every(function (v) { return g.graphics.indexOf(v) >= 0; }) &&
      (g.path === "try" || Number(a.disk) >= g.minFreeGB);
  }
  // The first desktop in the data's order with a usable gate, with every path it has.
  function recommend(entries, gates, a) {
    var found = null;
    gates.forEach(function (g) {
      if (g.os !== a.os || !complete(g) || !fits(g, a)) return;
      var e = entries.filter(function (x) { return x.id === g.id; })[0];
      if (!e || e.hidden || !B.newcomerSafe(e) || (e.architectures || []).indexOf(a.arch) < 0 || !action(e, a, g.path)) return;
      if (!found) found = { entry: e, paths: {} };
      if (found.entry === e) found.paths[g.path] = g;
    });
    return found;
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

  function noSafeOption(a, gates) {
    var tested = gates.filter(function (g) { return g.os === a.os && complete(g); });
    var why;
    if (!tested.length) {
      why = "No desktop here has yet been tested well enough for someone starting from " + (a.os === "macos" ? "a Mac" : OS[a.os]) + ".";
    } else if (!tested.some(function (g) { return fits(g, a); })) {
      why = "No desktop here has been tested well enough for a computer with your answers about its processor, graphics card and free space." +
        (a.arch === "unsure" || a.graphics === "unsure" ? " Finding out what you answered \"not sure\" to may change this: your computer's system information lists both." : "");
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

  function picker() {
    var root = document.getElementById("picker");
    var a = {}, path = "", ticked = {}, data = null;
    var questions = el("form", {}, QUESTIONS.map(function (q) {
      return radios(q[0], q[1], q[2], "", function (v) { a[q[0]] = v; path = ""; ticked = {}; result(); });
    }));
    var out = el("div", { "aria-live": "polite" });
    var next = el("div", {});
    function install() {
      var e = data.found.entry, x = B.ehInfo(e, a.os);
      next.textContent = "";
      if (!path) return;
      var box = el("div", {});
      function step() {
        box.textContent = "";
        if (!BACKUP.every(function (t, i) { return ticked[i]; })) return;
        box.appendChild(el("h2", { text: path === "try" ? "Make the USB stick" : "Install" }));
        // The download follows the answers, not the computer this page is open on.
        box.appendChild(el("p", {}, ["Do this on the " + OS[a.os] + " computer you want to use. "].concat(B.downloadStep(x, a.arch))));
        box.appendChild(el("p", { text: "Then press the button and let your browser open Escape Hatch. It asks before it changes anything." }));
        if (path === "try") box.appendChild(el("p", { text: "If you only want to look, do not run an installer from the stick: installing can erase your disk." }));
        box.appendChild(el("a", { class: "btn", href: action(e, a, path),
          text: { try: "Make a USB stick", keep: "Install on this computer", replace: "Write a USB installer" }[path] }));
      }
      next.appendChild(el("h2", { text: "Back up first" }));
      BACKUP.forEach(function (t, i) {
        var input = el("input", { type: "checkbox", name: "backup" });
        input.addEventListener("change", function () { ticked[i] = input.checked; step(); });
        next.appendChild(el("label", {}, [input, el("span", { text: t })]));
      });
      next.appendChild(box);
      step();
    }
    function result() {
      out.textContent = "";
      next.textContent = "";
      if (!data || !QUESTIONS.every(function (q) { return a[q[0]]; })) return;
      var found = data.found = recommend(data.entries, data.gates, a);
      if (!found) {
        noSafeOption(a, data.gates).forEach(function (n) { out.appendChild(n); });
        return;
      }
      var e = found.entry, offered = Object.keys(PATHS).filter(function (p) { return found.paths[p]; });
      out.appendChild(el("h2", { text: "We recommend " + B.title(e) }));
      offered.forEach(function (p) {
        var g = found.paths[p];
        out.appendChild(el("p", {}, [PATHS[p][0] + ": " + g.why + " ", el("a", { href: g.evidence, text: "How it was tested" })]));
      });
      out.appendChild(el("p", {}, [el("a", { href: B.page(e), text: "See screenshots of " + B.title(e) })]));
      out.appendChild(radios("path", "How do you want to start?", offered.map(function (p) { return [p].concat(PATHS[p]); }),
        path, function (v) { path = v; ticked = {}; install(); }));
    }
    root.appendChild(el("h2", { text: "Find your first desktop" }));
    root.appendChild(el("p", { text: "Answer four questions. Nothing is changed or sent anywhere." }));
    root.appendChild(questions);
    root.appendChild(out);
    root.appendChild(next);
    function json(r) { if (!r.ok) throw new Error(r.status); return r.json(); }
    Promise.all([B.load(), fetch("newcomer-safe.json", { cache: "no-cache" }).then(json)]).then(function (got) {
      data = { entries: got[0].entries, gates: got[1].gates || [] };
      result();
    }).catch(function () {
      root.appendChild(el("p", { text: "The picker could not load. Reload the page to try again." }));
    });
  }
  B.picker = picker;
})();
