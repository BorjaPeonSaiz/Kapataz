// Llamadas del segundo factor y de las sesiones abiertas (docs/11 §5.4 y §5.5).
import { api } from "@/api/client";
import { call, empty, type ApiResult } from "@/api/result";
import type { components } from "@/api/schema";

type S = components["schemas"];
export type SecondFactor = S["SecondFactorOut"];
export type SecondFactorSetup = S["SecondFactorSetupOut"];
export type OpenSession = S["OpenSessionOut"];
type RecoveryCodes = Promise<ApiResult<S["RecoveryCodesOut"]>>;

export const getSecondFactor = () => call(() => api.GET("/api/auth/second-factor"));

export const prepareSecondFactor = () => call(() => api.POST("/api/auth/second-factor/setup"));

export const activateSecondFactor = (password: string, code: string): RecoveryCodes =>
  call(() => api.POST("/api/auth/second-factor/activate", { body: { password, code } }));

export const renewRecoveryCodes = (password: string, code: string): RecoveryCodes =>
  call(() => api.POST("/api/auth/second-factor/recovery-codes", { body: { password, code } }));

export const disableSecondFactor = (password: string, code: string) =>
  empty(() => api.POST("/api/auth/second-factor/disable", { body: { password, code } }));

export const getOpenSessions = () => call(() => api.GET("/api/auth/sessions"));

export const closeSession = (id: string) =>
  empty(() =>
    api.DELETE("/api/auth/sessions/{session_id}", { params: { path: { session_id: id } } }),
  );

export const closeOtherSessions = () => empty(() => api.POST("/api/auth/sessions/close-others"));
