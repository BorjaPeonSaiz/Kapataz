// Fotos de un documento antes de subirlas (docs/10 §3.2, ADR-010): se reducen a 3.000 px de lado
// mayor y se pasan a JPEG en el navegador. Solo viven en la memoria de la pestaña (C3).

/** Hojas por documento, como en el servidor (`demasiadas-fotos`). */
export const MAX_PHOTOS = 5;
export const PHOTO_ACCEPT = "image/jpeg,image/png";
const MAX_SIDE = 3000;
const JPEG_QUALITY = 0.9;

export const isPhoto = (f: File) => PHOTO_ACCEPT.split(",").includes(f.type);

/** Medidas con el lado mayor en 3.000 px como mucho; una foto pequeña no se agranda. */
export function fitSize(width: number, height: number): { width: number; height: number } {
  const scale = Math.min(1, MAX_SIDE / Math.max(width, height));
  return { width: Math.round(width * scale), height: Math.round(height * scale) };
}

/**
 * La foto reducida, en JPEG y sin metadatos (tampoco el GPS), o `null` si no se puede abrir. El
 * navegador aplica el giro del EXIF al dibujarla.
 */
export async function shrinkPhoto(file: File): Promise<File | null> {
  const url = URL.createObjectURL(file);
  const canvas = document.createElement("canvas");
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    const { width, height } = fitSize(image.naturalWidth, image.naturalHeight);
    canvas.width = width;
    canvas.height = height;
    const context = canvas.getContext("2d");
    if (!context || !width || !height) return null;
    // Un PNG con transparencia quedaría en negro al pasarlo a JPEG.
    context.fillStyle = "#fff";
    context.fillRect(0, 0, width, height);
    context.drawImage(image, 0, 0, width, height);
    const blob = await new Promise<Blob | null>((resolve) =>
      canvas.toBlob(resolve, "image/jpeg", JPEG_QUALITY),
    );
    return blob && new File([blob], "foto.jpg", { type: "image/jpeg" });
  } catch {
    return null;
  } finally {
    URL.revokeObjectURL(url);
    // Safari no suelta la memoria de un lienzo grande hasta que se vacía.
    canvas.width = canvas.height = 0;
  }
}
