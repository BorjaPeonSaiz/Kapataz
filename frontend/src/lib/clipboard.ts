/** Copia un texto. Falso si el navegador no deja: sin HTTPS, por ejemplo, no hay portapapeles. */
export async function copyText(text: string): Promise<boolean> {
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}
