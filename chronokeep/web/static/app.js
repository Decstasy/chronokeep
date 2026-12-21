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
    return {
      q: (p.get("q") || "").toLowerCase(), state: p.get("state") || "",
      org: p.get("org") || "", group: p.get("group") || "",
      sort: sort, dir: dir,
    };
  }
  // A row matches a group filter when the selected group id is anywhere in its
  // group chain (self + ancestors), so a parent group also matches nested hosts.
  function matchGroup(r, g) {
    if (!g) return true;
    var gs = r.getAttribute("data-groups") || "";
    if (g === "none") return gs === "";
    return (" " + gs + " ").indexOf(" " + g + " ") !== -1;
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
      var ok = (!st.q || hay.indexOf(st.q) !== -1)
        && (!st.state || r.getAttribute("data-state") === st.state)
        && (!st.org || r.getAttribute("data-org") === st.org)
        && matchGroup(r, st.group);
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

  // Org / group dropdowns. Picking an org narrows the group list to that org's
  // groups (and clears a now-hidden group), mirroring the source form.
  var orgSel = document.querySelector("[data-fleet-org]");
  var groupSel = document.querySelector("[data-fleet-group]");
  function scopeGroups() {
    if (!groupSel) return;
    var oid = orgSel ? orgSel.value : "";
    Array.prototype.forEach.call(groupSel.options, function (opt) {
      if (!opt.value || opt.value === "none") return;  // keep "All" / "Ungrouped"
      var hide = oid && opt.getAttribute("data-org") !== oid;
      opt.hidden = hide;
      if (hide && opt.value === groupSel.value) { groupSel.value = ""; setParam("group", ""); }
    });
  }
  if (orgSel) {
    orgSel.value = current().org;
    orgSel.addEventListener("change", function () { setParam("org", orgSel.value); scopeGroups(); apply(); });
  }
  if (groupSel) {
    groupSel.value = current().group;
    groupSel.addEventListener("change", function () { setParam("group", groupSel.value); apply(); });
  }
  scopeGroups();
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

// Schedule builder: a friendly "Simple" mode (frequency + day/hour pickers) over
// a raw "Cron" field (the real schedule_cron input). The Simple controls COMPOSE a
// cron string into that field; a debounced server call renders the next run times so
// the preview can't drift from the scheduler. Like the rest of the UI, this needs JS.
function wireSchedule() {
  document.querySelectorAll("[data-schedule]").forEach(wireScheduleOne);
}
function wireScheduleOne(root) {
  var $ = function (s) { return root.querySelector(s); };
  var cronInput = $("[data-sched-cron]");
  var freq = $("[data-sched-freq]");
  var inherit = $("[data-sched-inherit]");
  var body = $("[data-sched-body]");
  var summary = $("[data-sched-summary]");
  var preview = $("[data-sched-preview]");
  var dayNames = { 0: "Sun", 1: "Mon", 2: "Tue", 3: "Wed", 4: "Thu", 5: "Fri", 6: "Sat" };

  function val(sel) { var el = $(sel); return el ? el.value : ""; }
  function pad2(n) { return ("0" + n).slice(-2); }
  // The time picker is two 24h selects (hour 0-23, minute 0-59) rather than an
  // <input type="time">, whose AM/PM display follows the browser locale.
  function readTime() { return pad2(val("[data-sched-th]") || "2") + ":" + pad2(val("[data-sched-tm]") || "0"); }
  function writeTime(h, m) { setVal("[data-sched-th]", String(+h)); setVal("[data-sched-tm]", String(+m)); }
  function selectedDays() {
    return Array.prototype.slice.call(root.querySelectorAll(".dchip.on")).map(function (b) { return +b.getAttribute("data-d"); });
  }
  function selectedHours() {
    return Array.prototype.slice.call(root.querySelectorAll(".hchip.on")).map(function (b) { return +b.getAttribute("data-h"); }).sort(function (a, b) { return a - b; });
  }
  function dowField(days) {               // [] or all 7 -> "*", else sorted CSV
    if (days.length === 0 || days.length === 7) return "*";
    return days.slice().sort(function (a, b) { return a - b; }).join(",");
  }
  function daysPhrase(days) {
    if (days.length === 0 || days.length === 7) return "every day";
    var s = days.slice().sort(function (a, b) { return a - b; }).join(",");
    if (s === "1,2,3,4,5") return "Mon–Fri";
    if (s === "0,6") return "weekends";
    return days.slice().sort(function (a, b) { return a - b; }).map(function (d) { return dayNames[d]; }).join(", ");
  }

  // Build a cron string + a short human summary from the Simple controls.
  function compose() {
    var f = freq.value, cron = "", text = "";
    if (f === "minutes") {
      var n = val("[data-sched-nmin]"); cron = "*/" + n + " * * * *"; text = "Every " + n + " minutes";
    } else if (f === "hourly") {
      var nh = +val("[data-sched-nhour]"), m = +val("[data-sched-hmin]") || 0;
      cron = m + " " + (nh === 1 ? "*" : "*/" + nh) + " * * *";
      text = (nh === 1 ? "Every hour" : "Every " + nh + " hours") + " at :" + ("0" + m).slice(-2);
    } else if (f === "daily") {
      var t = readTime().split(":"), days = selectedDays();
      cron = (+t[1]) + " " + (+t[0]) + " * * " + dowField(days);
      text = "At " + t[0] + ":" + t[1] + ", " + daysPhrase(days);
    } else if (f === "hours") {
      var hm = +val("[data-sched-hrmin]") || 0, hrs = selectedHours(), d2 = selectedDays();
      if (!hrs.length) {           // nothing to compose — nudge instead of inventing 00:00
        if (summary) summary.textContent = "Pick at least one hour.";
        return "";
      }
      cron = hm + " " + hrs.join(",") + " * * " + dowField(d2);
      text = "At :" + ("0" + hm).slice(-2) + " past " + hrs.map(function (h) { return ("0" + h).slice(-2); }).join(", ") + ", " + daysPhrase(d2);
    } else if (f === "monthly") {
      var tm = readTime().split(":"), dom = +val("[data-sched-dom]") || 1;
      cron = (+tm[1]) + " " + (+tm[0]) + " " + dom + " * *";
      text = "At " + tm[0] + ":" + tm[1] + ", on day " + dom + " of the month";
    }
    if (summary) summary.textContent = text;
    return cron;
  }

  function showRows() {
    var f = freq.value;
    root.querySelectorAll("[data-sched-for]").forEach(function (row) {
      row.hidden = row.getAttribute("data-sched-for").split(" ").indexOf(f) === -1;
    });
  }

  var timer = null;
  function refreshPreview() {
    var cron = cronInput.value.trim();
    if (!cron) { preview.textContent = "Choose a schedule to see when it runs."; return; }
    clearTimeout(timer);
    timer = setTimeout(function () {
      fetch("/schedule/preview?cron=" + encodeURIComponent(cron), { credentials: "same-origin" })
        .then(function (r) { return r.ok ? r.text() : null; })
        .then(function (t) { if (t !== null) preview.innerHTML = t; })
        .catch(function () {});
    }, 300);
  }

  // Simple controls changed -> recompose into the cron field, then preview.
  function onSimpleChange() { showRows(); cronInput.value = compose(); refreshPreview(); }

  // Switching into "Specific hours" with nothing lit: seed a sensible default so the
  // user starts from a valid schedule rather than an empty one.
  function onFreqChange() {
    if (freq.value === "hours" && !selectedHours().length) setHours([2]);
    onSimpleChange();
  }

  function setMode(mode) {
    root.querySelectorAll("[data-sched-mode]").forEach(function (b) { b.classList.toggle("on", b.getAttribute("data-sched-mode") === mode); });
    $('[data-sched-panel="simple"]').hidden = mode !== "simple";
    $('[data-sched-panel="cron"]').hidden = mode !== "cron";
    if (mode === "simple") onSimpleChange();  // adopt the simple value
  }

  // Parse a cron back into the Simple controls. Returns true if it fit a pattern.
  function parseDow(f) {
    if (f === "*" || f === "?") return [];
    var out = [];
    var ok = f.split(",").every(function (tok) {
      var mr = tok.match(/^(\d+)-(\d+)$/);
      if (mr) { for (var i = +mr[1]; i <= +mr[2]; i++) out.push(i % 7); return true; }
      if (/^\d+$/.test(tok)) { out.push((+tok) % 7); return true; }
      return false;
    });
    return ok ? out : null;
  }
  function setDays(days) {
    root.querySelectorAll(".dchip").forEach(function (b) { b.classList.toggle("on", days.indexOf(+b.getAttribute("data-d")) !== -1); });
  }
  function setHours(hrs) {
    root.querySelectorAll(".hchip").forEach(function (b) { b.classList.toggle("on", hrs.indexOf(+b.getAttribute("data-h")) !== -1); });
  }
  function setVal(sel, v) { var el = $(sel); if (el) el.value = v; }
  function inOpts(sel, v) { var el = $(sel); return el && Array.prototype.some.call(el.options, function (o) { return +o.value === +v; }); }
  function parse(cron) {
    var p = cron.trim().split(/\s+/);
    if (p.length !== 5) return false;
    var mi = p[0], h = p[1], dom = p[2], mon = p[3], dow = p[4];
    var sm = mi.match(/^\*\/(\d+)$/);
    if (sm && h === "*" && dom === "*" && mon === "*" && dow === "*" && inOpts("[data-sched-nmin]", sm[1])) {
      freq.value = "minutes"; setVal("[data-sched-nmin]", sm[1]); return true;
    }
    var sh = h.match(/^\*\/(\d+)$/);
    if (/^\d+$/.test(mi) && (sh || h === "*") && dom === "*" && mon === "*" && dow === "*") {
      var n = sh ? sh[1] : "1";
      if (inOpts("[data-sched-nhour]", n)) { freq.value = "hourly"; setVal("[data-sched-nhour]", n); setVal("[data-sched-hmin]", mi); return true; }
    }
    if (mon === "*" && dom === "*" && /^\d+$/.test(mi)) {
      var days = parseDow(dow);
      if (days !== null) {
        if (/^\d+$/.test(h)) {  // single hour -> Daily
          freq.value = "daily"; writeTime(h, mi); setDays(days); return true;
        }
        if (/^\d+(,\d+)+$/.test(h)) {  // hour list -> Specific hours
          freq.value = "hours"; setVal("[data-sched-hrmin]", mi);
          setHours(h.split(",").map(Number)); setDays(days); return true;
        }
      }
    }
    if (/^\d+$/.test(mi) && /^\d+$/.test(h) && /^\d+$/.test(dom) && mon === "*" && dow === "*") {
      freq.value = "monthly"; writeTime(h, mi); setVal("[data-sched-dom]", dom); return true;
    }
    return false;
  }

  function applyInherit() {
    var on = inherit.checked;
    body.classList.toggle("sched-off", on);
    body.setAttribute("aria-disabled", on ? "true" : "false");
    // A disabled field isn't submitted, so inherit = clear the host override.
    cronInput.disabled = on;
    if (!on && !cronInput.value.trim()) cronInput.value = compose();
    preview.hidden = on;
  }

  // --- wiring ---
  root.querySelectorAll("[data-sched-mode]").forEach(function (b) {
    b.addEventListener("click", function () { setMode(b.getAttribute("data-sched-mode")); });
  });
  freq.addEventListener("change", onFreqChange);
  $('[data-sched-panel="simple"]').addEventListener("change", function (e) { if (e.target !== freq) onSimpleChange(); });
  $('[data-sched-panel="simple"]').addEventListener("input", function (e) { if (e.target.matches("input")) onSimpleChange(); });
  root.querySelectorAll(".dchip, .hchip").forEach(function (b) {
    b.addEventListener("click", function () { b.classList.toggle("on"); onSimpleChange(); });
  });
  root.querySelectorAll("[data-sched-quick]").forEach(function (a) {
    a.addEventListener("click", function (e) {
      e.preventDefault();
      var q = a.getAttribute("data-sched-quick");
      setDays(q === "weekdays" ? [1, 2, 3, 4, 5] : q === "weekend" ? [0, 6] : [0, 1, 2, 3, 4, 5, 6]);
      onSimpleChange();
    });
  });
  cronInput.addEventListener("input", refreshPreview);
  if (inherit) inherit.addEventListener("change", function () { applyInherit(); refreshPreview(); });

  // --- init ---
  var seeded = cronInput.value.trim();
  if (seeded && parse(seeded)) { setMode("simple"); }       // round-trips to Simple
  else if (seeded) { showRows(); setMode("cron"); }          // custom -> Cron tab
  else { showRows(); }                                       // inherit / new -> defaults
  if (inherit) applyInherit();
  showRows();
  refreshPreview();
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
  wireSchedule();
});
// re-wire copy buttons swapped in by htmx
document.body.addEventListener("htmx:afterSwap", wireCopy);
