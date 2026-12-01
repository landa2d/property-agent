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
    if (!response.ok) throw new Error(String(response.status));
    status.innerHTML = await response.text(); // this app's own fragment, escaped by Jinja
    htmx.process(status);
  } catch (error) {
    status.innerHTML = '<div class="upload-card bad"><strong>Not added.</strong> The upload failed.</div>';
  } finally {
    button.disabled = false;
  }
});
