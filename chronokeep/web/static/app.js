// Chronokeep — tiny progressive-enhancement helpers (no framework).

// Show/hide the secret field based on the chosen auth method.
function syncAuthField() {
  var sel = document.querySelector("[data-auth-select]");
  var box = document.querySelector("[data-secret-field]");
  if (!sel || !box) return;
  var isAgent = sel.value === "agent";
  box.style.display = isAgent ? "none" : "";
  document.querySelectorAll("[data-auth-note]").forEach(function (el) {
    el.hidden = el.getAttribute("data-auth-note") !== sel.value;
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

document.addEventListener("DOMContentLoaded", function () {
  var sel = document.querySelector("[data-auth-select]");
  if (sel) { sel.addEventListener("change", syncAuthField); syncAuthField(); }
  wireCopy();
});
// re-wire copy buttons swapped in by htmx
document.body.addEventListener("htmx:afterSwap", wireCopy);
