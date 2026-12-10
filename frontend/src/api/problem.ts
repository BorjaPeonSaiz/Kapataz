// Errores RFC 9457 (application/problem+json). El `type` fija el mensaje para la persona;
// lo desconocido cae en un mensaje genérico.
const BASE = "/problemas/";

export const PROBLEM = {
  badCredentials: `${BASE}credenciales-incorrectas`,
  registrationClosed: `${BASE}registro-cerrado`,
  subscriptionInactive: `${BASE}suscripcion-inactiva`,
  csrfInvalid: `${BASE}csrf-no-valido`,
  invalidData: `${BASE}datos-no-validos`,
  weakPassword: `${BASE}contrasena-debil`,
  invalidEmail: `${BASE}email-no-valido`,
  invalidLink: `${BASE}enlace-no-valido`,
  notAuthenticated: `${BASE}no-autenticado`,
  notFound: `${BASE}no-encontrado`,
  approvalBlocked: `${BASE}aprobacion-bloqueada`,
  notAPdf: `${BASE}no-es-un-pdf`,
  pdfTooLarge: `${BASE}pdf-demasiado-grande`,
  tooManyRequests: `${BASE}demasiadas-peticiones`,
  internal: `${BASE}error-interno`,
  messageInvalid: `${BASE}mensaje-no-valido`,
  conversationNotFound: `${BASE}conversacion-no-encontrada`,
  emailTaken: `${BASE}email-ya-registrado`,
  documentNotFound: `${BASE}documento-no-encontrado`,
  documentInvalid: `${BASE}documento-no-valido`,
  documentDuplicate: `${BASE}documento-duplicado`,
  tooManyFiles: `${BASE}demasiados-ficheros`,
  documentStateChange: `${BASE}cambio-de-estado-de-documento-no-permitido`,
  extractionInvalid: `${BASE}extraccion-no-valida`,
  amountInvalid: `${BASE}importe-no-valido`,
  historyInvalid: `${BASE}historico-no-valido`,
  historyReadOnly: `${BASE}historico-no-modificable`,
  customerNotFound: `${BASE}cliente-no-encontrado`,
  customerMismatch: `${BASE}cliente-no-coincide`,
  customerInvalid: `${BASE}cliente-no-valido`,
  taxIdInvalid: `${BASE}nif-no-valido`,
  customerTaxIdTaken: `${BASE}cliente-con-nif-repetido`,
  cursorInvalid: `${BASE}cursor-no-valido`,
  invoiceIssuedImmutable: `${BASE}factura-emitida-inmutable`,
  badRequest: `${BASE}peticion-no-valida`,
  forbidden: `${BASE}prohibido`,
  methodNotAllowed: `${BASE}metodo-no-permitido`,
  tooLarge: `${BASE}demasiado-grande`,
  pendingActionNotFound: `${BASE}accion-pendiente-no-encontrada`,
  pendingActionExpired: `${BASE}accion-pendiente-caducada`,
  pendingActionRejected: `${BASE}accion-pendiente-rechazada`,
  pendingActionNoExecutor: `${BASE}accion-pendiente-sin-ejecutor`,
  pendingActionStateChange: `${BASE}cambio-de-estado-de-accion-pendiente-no-permitido`,
} as const;

// type → clave de i18n (errors.problem.*).
const MESSAGE_KEYS: Record<string, string> = {
  [PROBLEM.badCredentials]: "errors.problem.badCredentials",
  [PROBLEM.registrationClosed]: "errors.problem.registrationClosed",
  [PROBLEM.subscriptionInactive]: "errors.problem.subscriptionInactive",
  [PROBLEM.csrfInvalid]: "errors.problem.csrfInvalid",
  [PROBLEM.invalidData]: "errors.problem.invalidData",
  [PROBLEM.weakPassword]: "errors.problem.weakPassword",
  [PROBLEM.invalidEmail]: "errors.problem.invalidEmail",
  [PROBLEM.invalidLink]: "errors.problem.invalidLink",
  [PROBLEM.notAuthenticated]: "errors.problem.notAuthenticated",
  [PROBLEM.notFound]: "errors.problem.notFound",
  [PROBLEM.approvalBlocked]: "errors.problem.approvalBlocked",
  [PROBLEM.notAPdf]: "errors.problem.notAPdf",
  [PROBLEM.pdfTooLarge]: "errors.problem.pdfTooLarge",
  [PROBLEM.tooManyRequests]: "errors.problem.tooManyRequests",
  [PROBLEM.internal]: "errors.problem.internal",
  [PROBLEM.messageInvalid]: "errors.problem.messageInvalid",
  [PROBLEM.conversationNotFound]: "errors.problem.conversationNotFound",
  [PROBLEM.emailTaken]: "errors.problem.emailTaken",
  [PROBLEM.documentNotFound]: "errors.problem.documentNotFound",
  [PROBLEM.documentInvalid]: "errors.problem.documentInvalid",
  [PROBLEM.documentDuplicate]: "errors.problem.documentDuplicate",
  [PROBLEM.tooManyFiles]: "errors.problem.tooManyFiles",
  [PROBLEM.documentStateChange]: "errors.problem.documentStateChange",
  [PROBLEM.extractionInvalid]: "errors.problem.extractionInvalid",
  [PROBLEM.amountInvalid]: "errors.problem.amountInvalid",
  [PROBLEM.historyInvalid]: "errors.problem.historyInvalid",
  [PROBLEM.historyReadOnly]: "errors.problem.historyReadOnly",
  [PROBLEM.customerNotFound]: "errors.problem.customerNotFound",
  [PROBLEM.customerMismatch]: "errors.problem.customerMismatch",
  [PROBLEM.customerInvalid]: "errors.problem.customerInvalid",
  [PROBLEM.taxIdInvalid]: "errors.problem.taxIdInvalid",
  [PROBLEM.customerTaxIdTaken]: "errors.problem.customerTaxIdTaken",
  [PROBLEM.cursorInvalid]: "errors.problem.cursorInvalid",
  [PROBLEM.invoiceIssuedImmutable]: "errors.problem.invoiceIssuedImmutable",
  [PROBLEM.badRequest]: "errors.problem.badRequest",
  [PROBLEM.forbidden]: "errors.problem.forbidden",
  [PROBLEM.methodNotAllowed]: "errors.problem.methodNotAllowed",
  [PROBLEM.tooLarge]: "errors.problem.tooLarge",
  [PROBLEM.pendingActionNotFound]: "errors.problem.pendingActionNotFound",
  [PROBLEM.pendingActionExpired]: "errors.problem.pendingActionExpired",
  [PROBLEM.pendingActionRejected]: "errors.problem.pendingActionRejected",
  [PROBLEM.pendingActionNoExecutor]: "errors.problem.pendingActionNoExecutor",
  [PROBLEM.pendingActionStateChange]: "errors.problem.pendingActionStateChange",
};

export function problemType(error: unknown): string | undefined {
  if (typeof error === "object" && error !== null && "type" in error) {
    const type = (error as { type?: unknown }).type;
    return typeof type === "string" ? type : undefined;
  }
  return undefined;
}

/** Clave de i18n del mensaje para un error de la API; genérica si el type no se conoce. */
export function problemMessageKey(error: unknown): string {
  const type = problemType(error);
  return (type && MESSAGE_KEYS[type]) || "errors.problem.unknown";
}
