const status = document.querySelector("[data-poll]");

if (status) {
  let attempts = 0;
  async function poll() {
    attempts += 1;
    try {
      const response = await fetch(status.dataset.poll, { cache: "no-store" });
      if (response.ok) {
        const result = await response.json();
        if (!["queued", "running"].includes(result.status)) {
          location.reload();
          return;
        }
        status.textContent = "Your brief is " + result.status + ".";
      }
    } catch {
      status.textContent = "Could not refresh the status. Use the refresh link to check.";
    }
    if (attempts < 70) setTimeout(poll, 1500);
  }
  setTimeout(poll, 1500);
}
