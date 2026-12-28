// Llamadas del acceso (docs/11 §5). Ninguna devuelve datos salvo `getRegistration`.
import { api } from "@/api/client";
import { call, type ApiResult } from "@/api/result";

/** Respuestas sin cuerpo: `call` espera datos, así que se da un `null` explícito. */
function empty(run: () => Promise<{ error?: unknown; response: Response }>) {
  return call<null>(async () => {
    const { error, response } = await run();
    return response.ok ? { response, data: null } : { response, error };
  });
}

type Empty = Promise<ApiResult<null>>;

export const getRegistration = () => call(() => api.GET("/api/auth/registration"));

export const logIn = (email: string, password: string): Empty =>
  empty(() => api.POST("/api/auth/login", { body: { email, password } }));

export const register = (email: string, password: string): Empty =>
  empty(() => api.POST("/api/auth/register", { body: { email, password } }));

export const verifyEmail = (token: string, password: string): Empty =>
  empty(() => api.POST("/api/auth/verify-email", { body: { token, password } }));

export const requestPasswordReset = (email: string): Empty =>
  empty(() => api.POST("/api/auth/request-password-reset", { body: { email } }));

export const resetPassword = (token: string, newPassword: string): Empty =>
  empty(() => api.POST("/api/auth/reset-password", { body: { token, new_password: newPassword } }));

export const changePassword = (currentPassword: string, newPassword: string): Empty =>
  empty(() =>
    api.PUT("/api/auth/password", {
      body: { current_password: currentPassword, new_password: newPassword },
    }),
  );
