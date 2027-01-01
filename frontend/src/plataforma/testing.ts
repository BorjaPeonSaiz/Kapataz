// Apoyo de las pruebas de la zona: un servidor de mentira por ruta y los datos de partida.
import { vi } from "vitest";
import { config, flushPromises, mount } from "@vue/test-utils";
import type { Component } from "vue";
import { createMemoryHistory } from "vue-router";
import type { Account, Overview, Settings } from "./api";
import { createZoneI18n } from "./i18n";
import { createZoneRouter } from "./router";

export const settings = (over: Partial<Settings> = {}): Settings => ({
  claude_model: "claude-opus-5",
  previous_claude_model: null,
  allowed_models: [
    {
      name: "claude-opus-5",
      prices: { input: "5", output: "25", cache_creation: "6.25", cache_read: "0.5" },
    },
  ],
  opus_to_review: null,
  opus_released_at: null,
  models_checked_at: null,
  effort_chat: "medium",
  effort_classification: "low",
  effort_extraction: "medium",
  ai_account_token_limit: 2_000_000,
  ai_global_token_limit: 50_000_000,
  grace_days: 15,
  read_only_days: 90,
  registration_open: false,
  support_email: "soporte@example.com",
  ...over,
});

const cost = { tokens: 500_000, dollars: "2.50", percent_used: 1, models_without_price: [] };
export const overview = (over: Partial<Overview> = {}): Overview => ({
  month_start: "2027-01-01T00:00:00Z",
  cost,
  standard_accounts: 2,
  courtesy_accounts: 1,
  registration_open: false,
  opus_to_review: null,
  ...over,
});
export const account = (over: Partial<Account> = {}): Account => ({
  id: "11111111-1111-4111-8111-111111111111",
  email: "ana@example.com",
  kind: "standard",
  created_at: "2026-12-01T10:00:00Z",
  limit_tokens: 2_000_000,
  has_own_limit: false,
  cost: { ...cost, percent_used: 25 },
  ...over,
});

export type Call = { method: string; path: string; body: unknown; csrf: string | null };
type Reply = (call: Call, url: URL) => { status?: number; body?: unknown; headers?: HeadersInit };

export const problem =
  (slug: string, status = 422, headers?: HeadersInit) =>
  () => ({
    status,
    body: { type: `/problemas/${slug}`, title: "", status },
    headers,
  });

/** Lo que responde cada «MÉTODO /ruta» (sin /api/platform). Lo demás da el 404 de la zona. */
export const replies: Record<string, Reply> = {};
export const calls: Call[] = [];
export const writes = () => calls.filter((c) => c.method !== "GET");

export function resetServer() {
  calls.length = 0;
  for (const key of Object.keys(replies)) delete replies[key];
  Object.assign(replies, {
    "GET /session": () => ({
      body: {
        email: "admin@example.com",
        expires_at: new Date(Date.now() + 8 * 3_600_000).toISOString(),
      },
    }),
    "GET /settings": () => ({ body: settings() }),
    "GET /overview": () => ({ body: overview() }),
    "GET /accounts": () => ({ body: { items: [account()], next_cursor: null } }),
    "GET /allowed-emails": () => ({ body: { items: [] } }),
    "GET /changes": () => ({ body: { items: [], next_cursor: null } }),
  } satisfies Record<string, Reply>);
}

/** Sustituye a `fetch`; llámalo en `vi.hoisted`, antes de que se cree el cliente. */
export const fetchServer = vi.fn(async (input: Request | string) => {
  const request = typeof input === "string" ? new Request(new URL(input, location.href)) : input;
  const url = new URL(request.url);
  const path = url.pathname.replace("/api/platform", "");
  const text = request.method === "GET" ? "" : await request.clone().text();
  const made = {
    method: request.method,
    path,
    body: text ? JSON.parse(text) : undefined,
    csrf: request.headers.get("X-CSRF-Token"),
  };
  calls.push(made);
  const reply = (replies[`${request.method} ${path}`] ?? problem("no-encontrado", 404))(made, url);
  const status = reply.status ?? 200;
  return new Response(reply.body === undefined ? null : JSON.stringify(reply.body), {
    status,
    headers: { "Content-Type": "application/json", ...reply.headers },
  });
});

export async function openZone(path: string, page: Component) {
  config.global.plugins = [];
  const router = createZoneRouter(createMemoryHistory());
  await router.push(path);
  const w = mount(page, {
    global: { plugins: [router, createZoneI18n()] },
    attachTo: document.body,
  });
  await flushPromises();

  const button = (label: string) => {
    const found = w.findAll("button").filter((b) => b.text() === label);
    if (!found.length) throw new Error(`No hay botón «${label}»`);
    return found.at(-1)!;
  };
  return {
    w,
    router,
    button,
    async click(label: string) {
      const b = button(label);
      // Un clic en un botón de envío manda su formulario, como en el navegador.
      if (b.attributes("type") === "submit") await b.element.closest("form")!.requestSubmit();
      else await b.trigger("click");
      await flushPromises();
    },
    /** El último campo con esa etiqueta: el de la hoja va después que el de la pantalla. */
    async fill(label: string, value: string) {
      const tag = w
        .findAll("label")
        .filter((l) => l.text() === label)
        .at(-1)!;
      await w.get(`#${CSS.escape(tag.attributes("for")!)}`).setValue(value);
    },
    async check(label: string) {
      await w
        .findAll("label")
        .find((l) => l.text() === label)!
        .get("input")
        .setValue(true);
    },
    sheet: () => w.find('[role="dialog"]'),
    confirm: async () => {
      await w.get('[data-testid="sheet-confirm"]').trigger("click");
      await flushPromises();
    },
  };
}
