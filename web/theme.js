// Before anything is drawn, so the page never flashes in the other theme.
(() => {
  const d = document.documentElement, dark = matchMedia("(prefers-color-scheme: dark)");
  let own = null;
  try { own = localStorage.getItem("syncpad-theme"); } catch {}
  const set = () => { d.dataset.theme = own === "light" || own === "dark" ? own : dark.matches ? "dark" : "light"; };
  set();
  dark.addEventListener("change", () => { if (!d.dataset.own) set(); });
  if (own) d.dataset.own = "1";
})();
