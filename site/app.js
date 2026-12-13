// Bootables site: plain JavaScript, no dependencies. Reads v1/catalog.json.
(function () {
  "use strict";
  var REPO = "https://github.com/tuna-os/bootables";

  function el(tag, attrs, kids) {
    var n = document.createElement(tag);
    Object.keys(attrs || {}).forEach(function (k) {
      if (k === "text") n.textContent = attrs[k];
      else if (k === "class") n.className = attrs[k];
      else n.setAttribute(k, attrs[k]);
    });
    (kids || []).forEach(function (c) { if (c) n.appendChild(typeof c === "string" ? document.createTextNode(c) : c); });
    return n;
  }

  function load() {
    return fetch("v1/catalog.json", { cache: "no-cache" }).then(function (r) {
      if (!r.ok) throw new Error("catalog " + r.status);
      return r.json();
    });
  }

  function title(e) { return e.variant ? e.name + " " + e.variant : e.name; }

  function shot(e, cls) {
    var s = el("div", { class: "shot" + (cls ? " " + cls : "") });
    if (e.screenshots && e.screenshots.length) {
      s.appendChild(el("img", { src: e.screenshots[0].url, alt: e.screenshots[0].caption, loading: "lazy" }));
    } else {
      s.textContent = e.desktop === "none" ? "No desktop" : "No screenshot yet";
    }
    return s;
  }

  function shotNote(e, s) {
    var bits = [];
    if (s.caption) bits.push(s.caption);
    if (s.credit) bits.push(s.credit);
    if (e.screenshotsFrom) bits.push("Taken on " + (e.screenshotsFromName || "a sibling image") + ", which has the same desktop");
    return bits.join(". ");
  }

  function badges(e) {
    var t = [el("span", { class: "tag", text: e.desktopName }), el("span", { class: "tag", text: e.base })];
    if (e.experimental) t.push(el("span", { class: "tag warn", text: "Experimental" }));
    if (e.stale) t.push(el("span", { class: "tag warn", text: "Not updated in 120 days" }));
    if (e.check && !e.check.ok) t.push(el("span", { class: "tag warn", text: "Failing checks" }));
    return el("div", { class: "tags" }, t);
  }

  function card(e) {
    return el("a", { class: "card", href: "image.html?id=" + encodeURIComponent(e.id) }, [
      shot(e),
      el("div", { class: "body" }, [el("h3", { text: title(e) }), el("p", { text: e.summary }), badges(e)])
    ]);
  }

  // Listings that share a family and a name are one product; its other listings are variants.
  function productKey(e) { return e.family.id + "/" + e.name; }

  function lead(list) {
    return list.filter(function (e) { return !e.variant; })[0] || list[0];
  }

  function productCard(list) {
    var main = lead(list);
    var kids = [el("h3", {}, [el("a", { href: "image.html?id=" + encodeURIComponent(main.id), text: main.name })]), el("p", { text: main.summary }), badges(main)];
    if (list.length > 1) {
      kids.push(el("div", { class: "variants" }, list.map(function (e) {
        return el("a", { class: "variant", href: "image.html?id=" + encodeURIComponent(e.id), text: e.variant || "Standard" });
      })));
    }
    return el("div", { class: "card" }, [
      el("a", { class: "cardlink", href: "image.html?id=" + encodeURIComponent(main.id), "aria-label": title(main) }, [shot(main)]),
      el("div", { class: "body" }, kids)
    ]);
  }

  function familyId(f) { return "family-" + f.id; }

  function browse() {
    var grid = document.getElementById("grid"), q = document.getElementById("q"), chips = document.getElementById("chips"),
        jump = document.getElementById("families");
    load().then(function (cat) {
      var entries = cat.entries.filter(function (e) { return !e.hidden; });
      var families = (cat.families || []).filter(function (f) {
        return entries.some(function (e) { return e.family.id === f.id; });
      });
      var filters = [{ label: "All", test: function () { return true; } }];
      var desks = {};
      entries.forEach(function (e) { desks[e.desktop] = e.desktopName; });
      Object.keys(desks).sort().forEach(function (d) {
        filters.push({ label: desks[d], test: function (e) { return e.desktop === d; } });
      });
      filters.push({ label: "arm64", test: function (e) { return e.architectures.indexOf("arm64") >= 0; } });
      var active = 0;
      function render() {
        var term = q.value.trim().toLowerCase();
        var shown = entries.filter(function (e) {
          if (!filters[active].test(e)) return false;
          if (!term) return true;
          return [e.name, e.variant, e.summary, e.desktopName, e.base, e.owner, e.family.name].concat(e.keywords || [])
            .join(" ").toLowerCase().indexOf(term) >= 0;
        });
        grid.textContent = "";
        jump.textContent = "";
        if (!shown.length) grid.appendChild(el("p", { class: "empty", text: "No images match." }));
        families.forEach(function (f) {
          var mine = shown.filter(function (e) { return e.family.id === f.id; });
          if (!mine.length) return;
          var products = {}, order = [];
          mine.forEach(function (e) {
            var k = productKey(e);
            if (!products[k]) { products[k] = []; order.push(k); }
            products[k].push(e);
          });
          // Products with the most variants first, then by name.
          order.sort(function (a, b) { return products[b].length - products[a].length || (a < b ? -1 : 1); });
          jump.appendChild(el("a", { href: "#" + familyId(f), text: f.name }));
          var head = [el("h2", { text: f.name })];
          if (f.summary) head.push(el("p", { text: f.summary }));
          if (f.homepage) head.push(el("a", { href: f.homepage, text: "Project site" }));
          grid.appendChild(el("section", { class: "family", id: familyId(f) }, [
            el("div", { class: "familyhead" }, head),
            el("div", { class: "cards" }, order.map(function (k) { return productCard(products[k]); }))
          ]));
        });
        grid.appendChild(el("section", { class: "family" }, [el("div", { class: "cards" }, [
          el("a", { class: "card", href: REPO + "/blob/main/CONTRIBUTING.md" }, [
            el("div", { class: "shot", text: "+" }),
            el("div", { class: "body" }, [el("h3", { text: "List your image" }), el("p", { text: "Open a pull request with an image.yml and a few screenshots." })])
          ])
        ])]));
      }
      filters.forEach(function (f, i) {
        var b = el("button", { class: "chip", type: "button", "aria-pressed": i === 0 ? "true" : "false", text: f.label });
        b.addEventListener("click", function () {
          active = i;
          Array.prototype.forEach.call(chips.children, function (c, j) { c.setAttribute("aria-pressed", j === i ? "true" : "false"); });
          render();
        });
        chips.appendChild(b);
      });
      q.addEventListener("input", render);
      render();
    }).catch(function () {
      grid.textContent = "";
      grid.appendChild(el("p", { class: "empty", text: "The catalog could not be loaded. Try again in a minute." }));
    });
  }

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

  function verifyCmd(e) {
    var ref = e.check && e.check.digest ? e.image + "@" + e.check.digest : e.ref;
    if (e.signature.key) return "cosign verify --key " + e.signature.key +
      (e.signature.transparencyLog === false ? " --insecure-ignore-tlog=true " : " ") + ref;
    return "cosign verify --certificate-oidc-issuer " + e.signature.keyless.issuer +
      " --certificate-identity-regexp '" + e.signature.keyless.identityRegexp + "' " + ref;
  }

  function detail() {
    var main = document.getElementById("detail");
    var id = new URLSearchParams(location.search).get("id");
    load().then(function (cat) {
      var e = cat.entries.filter(function (x) { return x.id === id; })[0];
      main.textContent = "";
      main.appendChild(el("a", { href: e && e.family ? "./#" + familyId(e.family) : "./",
        text: e && e.family ? "Back to " + e.family.name : "Back to all images" }));
      if (!e) { main.appendChild(el("p", { class: "empty", text: "This image is not in the catalog." })); return; }
      document.title = title(e) + " - Bootables";
      var siblings = cat.entries.filter(function (x) { return !x.hidden && x.family && e.family && productKey(x) === productKey(e); });
      var icon = el("div", { class: "icon" }, [e.icon ? el("img", { src: e.icon, alt: "" }) : null]);
      var actions = el("div", { class: "tags", style: "gap:10px" }, [
        el("a", { class: "btn", href: "#switch", text: "How to install" }),
        e.homepage ? el("a", { class: "btn ghost", href: e.homepage, text: "Homepage" }) : null
      ]);
      main.appendChild(el("div", { class: "head" }, [icon,
        el("div", { style: "flex:1 1 400px;min-width:0" }, [el("h1", { text: title(e) }), el("p", { text: e.summary }), badges(e),
          siblings.length > 1 ? el("div", { class: "variants" }, siblings.map(function (x) {
            return x.id === e.id ? el("span", { class: "variant current", text: x.variant || "Standard" })
              : el("a", { class: "variant", href: "image.html?id=" + encodeURIComponent(x.id), text: x.variant || "Standard" });
          })) : null]),
        actions]));
      var shots = el("div", { class: "shots" });
      var list = e.screenshots && e.screenshots.length ? e.screenshots : [];
      if (!list.length) shots.appendChild(el("div", { class: "shot main", text: e.desktop === "none" ? "No desktop: this image is for servers or building on" : "No screenshots yet" }));
      list.forEach(function (s, i) {
        shots.appendChild(el("figure", { class: "shot" + (i === 0 ? " main" : "") }, [
          el("img", { src: s.url, alt: s.caption, loading: "lazy" }),
          el("figcaption", { text: shotNote(e, s) })
        ]));
      });
      main.appendChild(shots);

      var cmd = "sudo bootc switch " + e.ref;
      var copy = el("button", { type: "button", text: "Copy" });
      copy.addEventListener("click", function () {
        navigator.clipboard.writeText(cmd).then(function () { copy.textContent = "Copied"; });
      });
      var about = el("section", {}, [
        el("h2", { text: "About this image" }),
        el("p", { class: "prose", text: e.description || e.summary }),
        el("h2", { id: "switch", text: "Switch to it" }),
        el("p", { text: "On a computer that already runs a bootc system:" }),
        el("div", { class: "cmd" }, [el("code", { text: cmd }), copy]),
        el("p", { class: "note", text: "Check the signature first with cosign, using the identity or key shown here." }),
        el("div", { class: "cmd" }, [el("code", { text: verifyCmd(e) })]),
        e.escapeHatch && e.escapeHatch.available
          ? el("p", { class: "note" }, ["Not on a bootc system yet? ",
              el("a", { href: "https://github.com/tuna-os/escape-hatch", text: "Escape Hatch" }),
              " can write a USB installer for this image from Windows, macOS or Linux."])
          : null
      ]);
      var ok = e.check && e.check.ok;
      var sig = el("div", { class: "sig" + (ok ? "" : " bad") }, [el("div", {}, [
        el("strong", { text: ok ? signerText(e) : "The latest check did not pass" }), el("br"),
        ok ? "Last checked " + fmtDate(e.check.checkedAt) + "." : ((e.check && e.check.problems.join(" ")) || "Not checked yet.")
      ])]);
      var facts = [["Image", e.image], ["Tag", e.tag]];
      (e.otherTags || []).forEach(function (t) { facts.push([t.label, e.image + ":" + t.tag]); });
      facts.push(["Desktop", e.desktopName], ["Base", e.base], ["Backend", e.backend], ["Arch", e.architectures.join(", ")]);
      if (e.check && e.check.created) facts.push(["Last build", fmtDate(e.check.created)]);
      if (e.license) facts.push(["License", e.license]);
      facts.push(["Maintainers", e.maintainers.length ? e.maintainers.map(function (m) { return "@" + m; }).join(", ") : "Listed by the catalog team"]);
      var dl = el("dl");
      facts.forEach(function (f) { dl.appendChild(el("dt", { text: f[0] })); dl.appendChild(el("dd", { text: f[1] })); });
      var links = el("div", { style: "display:flex;flex-direction:column;gap:6px;font-size:14px;border-top:1px solid var(--line);padding-top:12px" }, [
        el("a", { href: "https://github.com/" + e.source, text: "Source repository" }),
        e.homepage ? el("a", { href: e.homepage, text: "Homepage" }) : null,
        el("a", { href: REPO + "/tree/main/images/" + e.owner + "/" + e.id, text: "Edit this listing" }),
        el("a", { href: REPO + "/issues/new?template=report-image.yml&title=" + encodeURIComponent("Report: " + e.id), text: "Report this image" })
      ]);
      var aside = el("aside", { class: "facts" }, [sig, dl, links,
        el("p", { class: "note", text: "Built and hosted by its maintainers. This catalog checks who signed it, not what is inside." })]);
      main.appendChild(el("div", { class: "cols" }, [about, aside]));
    }).catch(function () {
      main.textContent = "";
      main.appendChild(el("p", { class: "empty", text: "The catalog could not be loaded. Try again in a minute." }));
    });
  }

  window.Bootables = { browse: browse, detail: detail };
})();
