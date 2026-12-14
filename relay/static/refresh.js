async function refreshListings() {
  try {
    if (document.hidden) return;
    const response = await fetch("/", { cache: "no-store" });
    if (!response.ok || response.redirected) return;
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    if (page.querySelector(".heading h1")?.textContent !== document.querySelector(".heading h1")?.textContent) return;
    const updates = page.querySelectorAll("[data-live]");
    document.querySelectorAll("[data-live]").forEach((panel, index) => {
      if (!updates[index] || panel.matches(":focus-within")) return;
      if ([...panel.querySelectorAll("input")].some(input => input.value !== input.defaultValue)) return;
      if (panel.innerHTML !== updates[index].innerHTML) panel.replaceWith(updates[index]);
    });
  } catch {
    // Retry on the next poll if the local server is restarting.
  } finally {
    setTimeout(refreshListings, 5000);
  }
}
setTimeout(refreshListings, 5000);
