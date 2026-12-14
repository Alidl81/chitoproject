(() => {
  const root = document.documentElement;
  const scheme = matchMedia("(prefers-color-scheme: light)");
  const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
  const storageKey = "chitoproject-site-theme";
  let preference;
  try { preference = localStorage.getItem(storageKey); } catch {}
  let explicit = preference === "light" || preference === "dark";
  root.dataset.theme = explicit ? preference : (scheme.matches ? "light" : "dark");

  document.addEventListener("DOMContentLoaded", () => {
    const button = document.querySelector("[data-theme-switch]");
    const meta = document.querySelector('meta[name="theme-color"]');
    let switching = false;

    function apply(theme) {
      root.dataset.theme = theme;
      button?.setAttribute("aria-label", theme === "dark" ? "فعال‌کردن تم روشن" : "فعال‌کردن تم تیره");
      if (meta) meta.content = theme === "dark" ? "#100e18" : "#fbf9ff";
    }

    function remember(theme) {
      explicit = true;
      try { localStorage.setItem(storageKey, theme); } catch {}
      apply(theme);
    }

    apply(root.dataset.theme);
    if (button) button.hidden = false;
    scheme.addEventListener("change", (event) => {
      if (!explicit) apply(event.matches ? "light" : "dark");
    });

    button?.addEventListener("click", async () => {
      if (switching) return;
      const theme = root.dataset.theme === "dark" ? "light" : "dark";
      if (!document.startViewTransition || reducedMotion.matches) {
        remember(theme);
        return;
      }
      switching = true;
      const rect = button.getBoundingClientRect();
      const x = rect.left + rect.width / 2;
      const y = rect.top + rect.height / 2;
      const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y)) + 1;
      root.classList.add("theme-reveal");
      const transition = document.startViewTransition(() => remember(theme));
      try {
        await transition.ready;
        root.animate(
          { clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${radius}px at ${x}px ${y}px)`] },
          { duration: 620, easing: "cubic-bezier(.24,.66,.26,1)", pseudoElement: "::view-transition-new(root)" },
        );
        await transition.finished;
      } catch {
        remember(theme);
        transition.skipTransition();
      } finally {
        root.classList.remove("theme-reveal");
        switching = false;
      }
    });

    const editableCopy = document.querySelectorAll("[data-content]");
    if (!editableCopy.length) return;
    fetch("/site-content.json", { credentials: "omit" })
      .then((response) => response.ok ? response.json() : null)
      .then((content) => {
        if (!content) return;
        editableCopy.forEach((element) => {
          const value = content[element.dataset.content];
          if (typeof value === "string" && value && value !== element.textContent) {
            element.textContent = value;
          }
        });
      })
      .catch(() => {}); // The initial page already contains the default public copy.
  });
})();
