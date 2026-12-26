import { afterEach, describe, expect, it, vi } from "vitest";
import { fitSize, isPhoto, shrinkPhoto } from "./photos";

const photo = (type = "image/jpeg") => new File(["x"], "IMG_1.jpg", { type });

/** Un navegador que abre la imagen con esas medidas y apunta lo que se dibuja. */
function stubBrowser(width: number, height: number, decodes = true) {
  const drawn: { width: number; height: number }[] = [];
  const context = {
    fillStyle: "",
    fillRect: vi.fn(),
    drawImage: (_: unknown, _x: number, _y: number, w: number, h: number) =>
      drawn.push({ width: w, height: h }),
  };
  vi.stubGlobal(
    "Image",
    class {
      src = "";
      naturalWidth = width;
      naturalHeight = height;
      decode = () => (decodes ? Promise.resolve() : Promise.reject(new Error("dañada")));
    },
  );
  vi.stubGlobal("URL", { createObjectURL: vi.fn(() => "blob:foto"), revokeObjectURL: vi.fn() });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue(context as never);
  vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation((done, type) =>
    done(new Blob(["pequeña"], { type })),
  );
  return drawn;
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe("fotos antes de subirlas", () => {
  it("bajan a 3.000 px de lado mayor sin deformarse ni agrandarse req('RF-IN-01')", () => {
    expect(fitSize(4032, 3024)).toEqual({ width: 3000, height: 2250 });
    expect(fitSize(3024, 4032)).toEqual({ width: 2250, height: 3000 });
    expect(fitSize(1200, 900)).toEqual({ width: 1200, height: 900 });
  });

  it("solo valen JPEG y PNG req('RF-IN-01')", () => {
    expect(isPhoto(photo())).toBe(true);
    expect(isPhoto(photo("image/png"))).toBe(true);
    expect(isPhoto(photo("image/heic"))).toBe(false);
    expect(isPhoto(photo("application/pdf"))).toBe(false);
  });

  it("se dibujan de nuevo en un JPEG, sin el nombre ni los metadatos de la cámara req('RF-IN-10')", async () => {
    const drawn = stubBrowser(4032, 3024);
    const small = await shrinkPhoto(photo("image/png"));

    expect(drawn).toEqual([{ width: 3000, height: 2250 }]);
    expect(small?.type).toBe("image/jpeg");
    expect(small?.name).toBe("foto.jpg");
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:foto");
  });

  it("una foto que no se puede abrir da null y no deja su URL viva req('RF-IN-01')", async () => {
    stubBrowser(10, 10, false);
    expect(await shrinkPhoto(photo())).toBeNull();
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:foto");
  });
});
