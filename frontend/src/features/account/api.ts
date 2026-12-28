// Llamadas del acceso (docs/11 §5). Casi ninguna devuelve datos.
import { api } from "@/api/client";
import { call, empty, type ApiResult } from "@/api/result";

type Empty = Promise<ApiResult<null>>;

export const getRegistration = () => call(() => api.GET("/api/auth/registration"));

/** `code`: la contraseña es buena y falta el código (202). `entered`: ya se está dentro. */
export type LoginStep = "entered" | "code";

export const logIn = (email: string, password: string): Promise<ApiResult<LoginStep>> =>
  call<LoginStep>(async () => {
    const { error, response } = await api.POST("/api/auth/login", { body: { email, password } });
    if (!response.ok) return { response, error };
    return { response, data: response.status === 202 ? "code" : "entered" };
  });

export const logInWithCode = (code: string) =>
  call(() => api.POST("/api/auth/login/second-factor", { body: { code } }));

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
