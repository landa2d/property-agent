// "Add tenant" (D37): send the PDF as the raw request body, then let HTMX poll the status card.
document.addEventListener("submit", async (event) => {
  const form = event.target.closest("#upload-form");
  if (!form) return;
  event.preventDefault();
  const file = form.elements.pdf.files[0];
  const status = document.getElementById("upload-status");
  const button = form.querySelector("button");
  if (!file) return;
  const query = new URLSearchParams({
    threshold: form.elements.threshold.value,
    zone: form.elements.zone.value,
    live: form.dataset.live ? "true" : "false",
  });
  button.disabled = true;
  status.innerHTML = '<div class="upload-card"><span class="spinner"></span> Uploading…</div>';
  try {
    const response = await fetch("/tenants/upload?" + query, {
      method: "POST",
      headers: { "HX-Request": "true", "Content-Type": "application/pdf" },
      body: file,
    });
    if (!response.ok) {
      const reasons = { 403: "the page was not loaded from this app", 413: "the file is too large" };
      throw new Error(`HTTP ${response.status}${reasons[response.status] ? ": " + reasons[response.status] : ""}`);
    }
    status.innerHTML = await response.text(); // this app's own fragment, escaped by Jinja
    htmx.process(status);
  } catch (error) {
    const card = document.createElement("div");
    card.className = "upload-card bad";
    card.innerHTML = "<strong>Not added.</strong> ";
    card.append(`The upload did not reach the server (${error.message || "network error"}). Is the app running?`);
    status.replaceChildren(card);
  } finally {
    button.disabled = false;
  }
});
