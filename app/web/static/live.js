// Live view (D40): the "under the hood" panel shows one tab at a time; the choice is kept.
(() => {
  const panel = document.querySelector(".live-tabs");
  if (!panel) return;
  const show = (tab) => {
    panel.dataset.tab = tab;
    panel.querySelectorAll("[role=tab]").forEach((b) => b.setAttribute("aria-selected", b.dataset.tab === tab));
    try { localStorage.setItem("live-tab", tab); } catch (_) {}
  };
  panel.querySelectorAll("[role=tab]").forEach((b) => b.addEventListener("click", () => show(b.dataset.tab)));
  let saved = null;
  try { saved = localStorage.getItem("live-tab"); } catch (_) {}
  show(["flow", "records", "log"].includes(saved) ? saved : "flow");
})();
