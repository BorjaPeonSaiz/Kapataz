// Las llamadas de la zona. Los tipos salen de docs/api/openapi-plataforma.json (npm run gen:api).
import { call, empty } from "@/api/result";
import { zone } from "./client";
import type { components } from "./schema";

type S = components["schemas"];
export type Overview = S["PlatformOverviewOut"];
export type Settings = S["PlatformSettingsOut"];
export type Setting = S["PlatformSetting"];
export type Account = S["PlatformAccountOut"];
export type AllowedEmail = S["AllowedEmailOut"];
export type Change = S["PlatformChangeOut"];
export type Prices = S["ModelPricesIO"];
export type Cost = S["CostOut"];

export const enter = (email: string, password: string, code: string) =>
  empty(() => zone.POST("/api/platform/session", { body: { email, password, code } }));
export const getSession = () => call(() => zone.GET("/api/platform/session"));
export const leave = () => empty(() => zone.DELETE("/api/platform/session"));

export const getOverview = () => call(() => zone.GET("/api/platform/overview"));
export const getSettings = () => call(() => zone.GET("/api/platform/settings"));

export const changeSetting = (
  setting: Setting,
  value: string | null,
  code?: string,
  legalClosed = false,
) =>
  call(() =>
    zone.PUT("/api/platform/settings/{setting}", {
      params: { path: { setting } },
      body: { value, code: code ?? null, legal_closed: legalClosed },
    }),
  );

export const activateModel = (name: string, prices: Prices, reviewed: boolean, code: string) =>
  call(() =>
    zone.POST("/api/platform/models/activate", { body: { name, prices, reviewed, code } }),
  );
export const revertModel = (code: string) =>
  call(() => zone.POST("/api/platform/models/revert", { body: { code } }));

export const getAccounts = (search: string, cursor?: string) =>
  call(() =>
    zone.GET("/api/platform/accounts", {
      params: { query: { search: search || undefined, cursor } },
    }),
  );
export const createCourtesyAccount = (email: string, password: string, code: string) =>
  call(() => zone.POST("/api/platform/accounts", { body: { email, password, code } }));
export const changeAccountLimit = (id: string, tokens: number | null, code?: string) =>
  empty(() =>
    zone.PUT("/api/platform/accounts/{account_id}/ai-limit", {
      params: { path: { account_id: id } },
      body: { tokens, code: code ?? null },
    }),
  );

export const getAllowedEmails = () => call(() => zone.GET("/api/platform/allowed-emails"));
export const allowEmail = (email: string) =>
  call(() => zone.POST("/api/platform/allowed-emails", { body: { email } }));
export const disallowEmail = (id: string) =>
  empty(() =>
    zone.DELETE("/api/platform/allowed-emails/{email_id}", { params: { path: { email_id: id } } }),
  );

export const getChanges = (cursor?: string) =>
  call(() => zone.GET("/api/platform/changes", { params: { query: { cursor } } }));
