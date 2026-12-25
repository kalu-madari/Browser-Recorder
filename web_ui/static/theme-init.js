(function initTheme() {
  var theme = "light";
  try {
    var saved = window.localStorage.getItem("br_theme");
    if (saved === "dark" || saved === "light") {
      theme = saved;
    }
  } catch (_err) {
    theme = "light";
  }
  document.documentElement.setAttribute("data-theme", theme);
})();
