// Aplica la apariencia elegida en Ajustes antes de pintar, sin destello. Va en un fichero propio y
// no en index.html porque la CSP no admite scripts en línea. La clave es la de src/lib/theme.ts.
(function () {
  try {
    const theme = localStorage.getItem("kapataz.theme");
    if (theme === "light" || theme === "dark") document.documentElement.dataset.theme = theme;
  } catch {
    // Sin almacenamiento manda el sistema.
  }
})();
