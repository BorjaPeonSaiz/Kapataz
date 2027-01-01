import { mkdir, open, writeFile } from "node:fs/promises";
import type { Locator, Page } from "@playwright/test";

/** El volumen que comparten la grabación y el montaje (record.sh). */
const WORK = "/video";
/**
 * El capítulo que se graba; los anteriores se recorren deprisa, para llegar a él. Vacío, todos; con
 * `ensayo`, ninguno: se recorre todo deprisa para comprobar que funciona.
 */
export const ONLY = process.env.CHAPTER ?? "";

type Speech = { id: string; start: number };

/** Lo que dura un WAV PCM, en milisegundos. */
async function duration(id: string): Promise<number> {
  const file = await open(`${WORK}/voice/${id}.wav`);
  try {
    const header = Buffer.alloc(44);
    await file.read(header, 0, 44, 0);
    const { size } = await file.stat();
    return ((size - 44) / header.readUInt32LE(28)) * 1000;
  } finally {
    await file.close();
  }
}

/**
 * Un capítulo: guarda los fotogramas de la página con su hora y cuándo empieza cada frase. La voz y
 * los subtítulos los pone después `assemble.py`.
 */
export class Studio {
  private frames: number[] = [];
  private speech: Speech[] = [];
  private writes: Promise<void>[] = [];
  readonly recording: boolean;

  private constructor(
    readonly page: Page,
    private readonly chapter: string,
  ) {
    this.recording = ONLY === "" || ONLY === chapter;
  }

  static async start(page: Page, chapter: string): Promise<Studio> {
    const studio = new Studio(page, chapter);
    if (!studio.recording) return studio;
    const folder = `${WORK}/frames/${chapter}`;
    const phone = page.viewportSize()!.width < 500;
    await mkdir(folder, { recursive: true });
    await page.screencast.start({
      quality: 92,
      size: size(page),
      onFrame: ({ data, timestamp }) => {
        const index = studio.frames.push(timestamp) - 1;
        studio.writes.push(writeFile(`${folder}/${index}.jpg`, data));
      },
    });
    await page.screencast.showActions({
      // En el móvil no hay flecha: se marca dónde se toca.
      cursor: phone ? "none" : "pointer",
      duration: 700,
      style: {
        title: "display: none",
        highlight: "outline: 3px solid rgb(217 119 6 / 0.8); border-radius: 6px",
        ...(phone && {
          point:
            "width: 44px; height: 44px; border-radius: 50%; background: rgb(58 46 40 / 0.35); " +
            "border: 2px solid rgb(255 255 255 / 0.9); box-sizing: border-box",
        }),
      },
    });
    return studio;
  }

  async stop(tail = 900): Promise<void> {
    if (!this.recording) return;
    await this.pause(tail);
    const end = Date.now();
    await this.page.screencast.stop();
    await Promise.all(this.writes);
    await writeFile(
      `${WORK}/frames/${this.chapter}/take.json`,
      JSON.stringify({ frames: this.frames, speech: this.speech, end }),
    );
  }

  /** Dice la frase mientras pasa algo en pantalla, y no sigue hasta que acaban las dos cosas. */
  async say(id: string, action?: () => Promise<void>): Promise<void> {
    if (!this.recording) return action?.();
    const spoken = duration(id).then((ms) => this.pause(ms + 350));
    this.speech.push({ id, start: Date.now() });
    // La voz va un poco por delante de lo que se ve.
    if (action) await this.pause(500).then(action);
    await spoken;
  }

  /** Lo que se oye pero no lo dice la narradora: el dictado. */
  async sound(id: string): Promise<void> {
    this.speech.push({ id, start: Date.now() });
    // También sin grabar: es lo que está oyendo el micrófono.
    await this.page.waitForTimeout((await duration(id)) + 400);
  }

  async pause(ms: number): Promise<void> {
    if (this.recording) await this.page.waitForTimeout(ms);
  }

  /** Escribe a la velocidad de una persona. */
  async type(field: Locator, text: string): Promise<void> {
    if (!this.recording) return field.fill(text);
    await field.click();
    await field.fill("");
    await field.pressSequentially(text, { delay: 45 });
    await this.pause(400);
  }

  /** Baja o sube hasta que se vea, despacio. */
  async show(target: Locator, block: "center" | "start" | "end" = "center"): Promise<void> {
    await target.first().waitFor();
    await target.first().evaluate((element, options) => element.scrollIntoView(options), {
      behavior: this.recording ? "smooth" : "instant",
      block,
    } as ScrollIntoViewOptions);
    await this.pause(900);
  }
}

/** Los píxeles reales de la página: el doble que los del CSS, para que la letra salga nítida. */
function size(page: Page): { width: number; height: number } {
  const { width, height } = page.viewportSize()!;
  return { width: width * SCALE, height: height * SCALE };
}

// Chromium graba a la densidad de `--force-device-scale-factor`, no a la del contexto. Con
// decimales (1.3333) no entrega ningún fotograma.
export const SCALE = 2;
