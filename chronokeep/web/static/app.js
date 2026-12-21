// Chronokeep — tiny progressive-enhancement helpers (no framework).

// Show only the blocks relevant to the chosen auth method.
// Each block declares which methods it belongs to: data-auth-show="key,agent".
function syncAuthField() {
  var sel = document.querySelector("[data-auth-select]");
  if (!sel) return;
  var current = sel.value;
  document.querySelectorAll("[data-auth-show]").forEach(function (el) {
    var allowed = el.getAttribute("data-auth-show").split(",");
    el.hidden = allowed.indexOf(current) === -1;
  });
}

// While adding a host, mirror the Name into SSH host until the operator edits
// SSH host themselves. Programmatic .value changes don't fire "input", so the
// mirror only stops on a genuine user edit of the host field.
function wireFqdnMirror() {
  var name = document.querySelector("[data-mirror-src]");
  var host = document.querySelector("[data-mirror-dst]");
  if (!name || !host) return;
  // On an edit form the host already has a value — never overwrite it.
  var locked = host.value.trim() !== "";
  host.addEventListener("input", function () { locked = true; });
  name.addEventListener("input", function () {
    if (!locked) host.value = name.value.trim();
  });
}

// Copy-to-clipboard for key/command blocks.
function wireCopy() {
  document.querySelectorAll("[data-copy]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      var target = document.querySelector(btn.getAttribute("data-copy"));
      if (!target) return;
      navigator.clipboard.writeText(target.value || target.textContent || "").then(function () {
        var old = btn.textContent;
        btn.textContent = "copied";
        setTimeout(function () { btn.textContent = old; }, 1400);
      });
    });
  });
}

// Restore browser: clicking "select" fills both the source subpath and a
// sensible destination (the file's original absolute location, since backups
// preserve absolute paths via rsync -R). data-path avoids inlining a filename
// into a JS string (which would be an injection vector).
function wireRestorePicker() {
  var list = document.querySelector("[data-pick-root]") || document;
  list.addEventListener("click", function (ev) {
    var btn = ev.target.closest(".picksel");
    if (!btn) return;
    ev.preventDefault();
    ev.stopPropagation();
    var path = btn.getAttribute("data-path") || "";
    var sub = document.getElementById("subpath");
    var dest = document.getElementById("dest_path");
    if (sub) sub.value = path;
    if (dest) dest.value = "/" + path;
  });
}

// Fleet list: live search + status filter + sort over server-rendered rows,
// with the state persisted in the URL (?q&state&sort) so Back restores it.
function wireFleet() {
  var fleet = document.querySelector("[data-fleet]");
  if (!fleet) return;
  var rows = Array.prototype.slice.call(fleet.querySelectorAll("[data-name]"));
  var search = document.querySelector("[data-fleet-search]");
  var countEl = document.querySelector("[data-fleet-count]");
  var sevRank = { failed: 0, overdue: 1, aborted: 2, running: 3, pending: 4, healthy: 5, disabled: 6 };

  // Each sort key has a sensible first-click direction; clicking the active
  // key again flips it. (name A→Z, most-severe first, stalest first, largest first.)
  var defaultDir = { name: "asc", status: "asc", stale: "asc", size: "desc" };

  function params() { return new URLSearchParams(location.search); }
  function current() {
    var p = params();
    var sort = p.get("sort") || "name";
    var dir = p.get("dir") || defaultDir[sort] || "asc";
    return { q: (p.get("q") || "").toLowerCase(), state: p.get("state") || "", sort: sort, dir: dir };
  }
  function setParam(k, v) {
    var p = params();
    if (v) p.set(k, v); else p.delete(k);
    history.replaceState(null, "", location.pathname + (p.toString() ? "?" + p.toString() : ""));
  }

  // Ascending comparator for a given key; direction is applied by the caller.
  function cmpAsc(a, b, sort) {
    if (sort === "size") return (+a.getAttribute("data-size") || -1) - (+b.getAttribute("data-size") || -1);
    if (sort === "stale") return (+a.getAttribute("data-ok") || 0) - (+b.getAttribute("data-ok") || 0);
    if (sort === "status") {
      var d = sevRank[a.getAttribute("data-state")] - sevRank[b.getAttribute("data-state")];
      if (d) return d;
    }
    return a.getAttribute("data-name").localeCompare(b.getAttribute("data-name"));
  }

  function apply() {
    var st = current();
    var shown = 0;
    rows.forEach(function (r) {
      var hay = (r.getAttribute("data-name") + " " + r.getAttribute("data-host")).toLowerCase();
      var ok = (!st.q || hay.indexOf(st.q) !== -1) && (!st.state || r.getAttribute("data-state") === st.state);
      r.hidden = !ok;
      if (ok) shown++;
    });
    if (countEl) countEl.textContent = shown + " of " + rows.length;
    var empty = fleet.querySelector("[data-fleet-empty]");
    if (empty) empty.hidden = shown !== 0;

    var sorted = rows.slice().sort(function (a, b) { return cmpAsc(a, b, st.sort); });
    if (st.dir === "desc") sorted.reverse();
    sorted.forEach(function (r) { fleet.appendChild(r); });

    document.querySelectorAll("[data-sort]").forEach(function (b) {
      var active = b.getAttribute("data-sort") === st.sort;
      b.classList.toggle("on", active);
      if (active) b.setAttribute("data-dir", st.dir); else b.removeAttribute("data-dir");
    });
    document.querySelectorAll("[data-chip]").forEach(function (c) {
      c.classList.toggle("on", c.getAttribute("data-chip") === st.state);
    });
  }

  if (search) {
    search.value = current().q;
    search.addEventListener("input", function () { setParam("q", search.value.trim()); apply(); });
  }
  document.querySelectorAll("[data-sort]").forEach(function (b) {
    b.addEventListener("click", function (e) {
      e.preventDefault();
      var st = current();
      var key = b.getAttribute("data-sort");
      if (st.sort === key) {
        setParam("dir", st.dir === "asc" ? "desc" : "asc");  // re-click flips direction
      } else {
        setParam("sort", key);
        setParam("dir", defaultDir[key] || "asc");           // new key → its default
      }
      apply();
    });
  });
  document.querySelectorAll("[data-chip]").forEach(function (c) {
    c.addEventListener("click", function (e) {
      e.preventDefault();
      var cur = current().state;
      setParam("state", cur === c.getAttribute("data-chip") ? "" : c.getAttribute("data-chip"));
      apply();
    });
  });
  apply();
}

// Dark / light toggle. The no-flash <head> script has already applied the
// saved choice to <html>; here we just flip it and remember the new one.
function wireTheme() {
  var btn = document.getElementById("theme-toggle");
  if (!btn) return;
  function sync() {
    var light = document.documentElement.getAttribute("data-theme") === "light";
    btn.setAttribute("aria-pressed", light ? "true" : "false");
    btn.setAttribute("aria-label", light ? "Switch to dark theme" : "Switch to light theme");
  }
  btn.addEventListener("click", function () {
    var light = document.documentElement.getAttribute("data-theme") === "light";
    if (light) document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", "light");
    try { localStorage.setItem("ck-theme", light ? "dark" : "light"); } catch (e) {}
    sync();
  });
  sync();
}

// Fleet auto-refresh: poll a tiny state fingerprint and reload the page only
// when a run starts, finishes, or is queued. A full reload (not a DOM swap)
// keeps wireFleet's search/sort/filter intact because that state lives in the
// URL. Paused while the tab is hidden.
function wireFleetPulse() {
  var el = document.querySelector("[data-pulse]");
  if (!el) return;
  var sig = el.getAttribute("data-pulse");
  var url = el.getAttribute("data-pulse-url");
  setInterval(function () {
    if (document.visibilityState !== "visible") return;
    fetch(url, { credentials: "same-origin" })
      .then(function (r) { return r.ok ? r.text() : null; })
      .then(function (t) { if (t !== null && t !== sig) location.reload(); })
      .catch(function () {});
  }, 5000);
}

// On the source form, show only the groups that belong to the chosen org.
function wireOrgGroup() {
  var os = document.querySelector("[data-org-select]");
  var gs = document.querySelector("[data-group-select]");
  if (!os || !gs) return;
  function sync() {
    var oid = os.value;
    for (var i = 0; i < gs.options.length; i++) {
      var opt = gs.options[i];
      if (!opt.value) continue; // keep the "— none —" option
      var match = opt.getAttribute("data-org") === oid;
      opt.hidden = !match;
      if (!match && opt.selected) { gs.value = ""; }
    }
  }
  os.addEventListener("change", sync);
  sync();
}

document.addEventListener("DOMContentLoaded", function () {
  var sel = document.querySelector("[data-auth-select]");
  if (sel) { sel.addEventListener("change", syncAuthField); syncAuthField(); }
  wireFqdnMirror();
  wireCopy();
  wireRestorePicker();
  wireFleet();
  wireTheme();
  wireFleetPulse();
  wireOrgGroup();
});
// re-wire copy buttons swapped in by htmx
document.body.addEventListener("htmx:afterSwap", wireCopy);
