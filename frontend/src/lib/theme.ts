// Apariencia (docs/11 §4, K18): se guarda en este dispositivo, no en la cuenta. Al cargar la
// aplica `public/theme.js` antes de pintar; aquí, al cambiarla en Ajustes.
export type Theme = "system" | "light" | "dark";

/** La misma clave que lee `public/theme.js`. */
export const THEME_KEY = "kapataz.theme";

/** La que se está aplicando en esta pestaña. */
export function currentTheme(): Theme {
  const applied = document.documentElement.dataset.theme;
  return applied === "light" || applied === "dark" ? applied : "system";
}

export function setTheme(theme: Theme) {
  if (theme === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = theme;
  try {
    if (theme === "system") localStorage.removeItem(THEME_KEY);
    else localStorage.setItem(THEME_KEY, theme);
  } catch {
    // Sin almacenamiento (modo privado estricto), dura lo que la pestaña.
  }
}
