// The side panel behind the missing-data icons (D37): opens when HTMX fills it, closes on ×,
// Escape or a click outside it.
(() => {
  const panel = () => document.getElementById("side-panel");
  const close = () => { const p = panel(); if (p) p.hidden = true; };
  document.addEventListener("htmx:afterSwap", (e) => {
    const target = (e.detail && e.detail.target) || e.target;
    if (!target || target.id !== "side-panel-body") return;
    const p = panel();
    p.hidden = false;
    p.querySelector(".side-close").focus();
  });
  document.addEventListener("click", (e) => {
    // An icon inside a <summary> must not also open or close the contract.
    if (e.target.closest("summary .alert-icon")) e.preventDefault();
    const p = panel();
    if (!p || p.hidden) return;
    if (e.target.closest("[data-close-panel]")) return close();
    if (!p.contains(e.target) && !e.target.closest(".alert-icon")) close();
  });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") close(); });
})();
