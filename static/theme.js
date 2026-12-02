"use strict";

const themeStorageKey = "santa-theme";
const themeRoot = document.documentElement;

try {
  if (localStorage.getItem(themeStorageKey) === "white") {
    themeRoot.dataset.theme = "white";
  }
} catch {
  // The default theme works without browser storage.
}

document.addEventListener("DOMContentLoaded", () => {
  const toggle = document.querySelector("[data-theme-toggle]");
  toggle.setAttribute("aria-pressed", String(themeRoot.dataset.theme === "white"));
  toggle.hidden = false;

  toggle.addEventListener("click", () => {
    const nextTheme = themeRoot.dataset.theme === "white" ? "evergreen" : "white";
    themeRoot.dataset.theme = nextTheme;
    toggle.setAttribute("aria-pressed", String(nextTheme === "white"));
    try {
      localStorage.setItem(themeStorageKey, nextTheme);
    } catch {
      // The selected theme still applies to this page.
    }
  });
});
