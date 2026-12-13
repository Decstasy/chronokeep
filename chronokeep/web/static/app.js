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
