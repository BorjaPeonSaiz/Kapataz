// El servidor limita las subidas simultáneas (PDF y fotos comparten los huecos): 429 con
// `Retry-After`. Se reintenta unas veces antes de dejarlo.
import { PROBLEM } from "@/api/problem";
import type { ApiResult } from "./api";

const MAX_RETRIES = 3;
const DEFAULT_WAIT_S = 30;
const sleep = (ms: number) => new Promise<void>((r) => setTimeout(r, ms));

export async function sendWhenFree<T>(
  send: () => Promise<ApiResult<T>>,
  onWaiting: (waiting: boolean) => void,
): Promise<ApiResult<T>> {
  let r = await send();
  for (let n = 0; n < MAX_RETRIES && !r.ok && r.type === PROBLEM.tooManyRequests; n++) {
    onWaiting(true);
    await sleep((r.retryAfter ?? DEFAULT_WAIT_S) * 1000);
    onWaiting(false);
    r = await send();
  }
  return r;
}
