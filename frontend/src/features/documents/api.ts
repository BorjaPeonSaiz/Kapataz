// Cliente tipado de /api/documents (RF-IN-01 a RF-IN-09). Los tipos salen de schema.d.ts,
// generado desde docs/api/openapi.json; aquí no se redeclara nada del contrato.
import { api } from "@/api/client";
import { PROBLEM, problemType } from "@/api/problem";
import { empty } from "@/api/result";
import type { components } from "@/api/schema";

type S = components["schemas"];

export type DocumentStatus = S["DocumentSummaryOut"]["status"];
export type DocumentSummary = S["DocumentSummaryOut"];
export type DocumentDetail = S["DocumentDetailOut"];
export type DocumentPage = S["DocumentPageOut"];
export type DocumentProgress = S["DocumentProgressOut"];
export type ExtractionValues = S["ExtractionValues"];
export type ReviewReason = S["ReviewReasonOut"];
export type ReviewReasonCode = ReviewReason["code"];
/** Motivo que bloquea la aprobación (409): solo código, gravedad y campo. */
export type PendingReason = S["PendingReasonOut"];
export type FieldLocation = S["FieldLocationOut"];
export type CustomerCandidates = S["CustomerCandidatesOut"];
export type SupplierCandidates = S["SupplierCandidatesOut"];
export type UploadResult = S["UploadOut"];
export type ApproveBody = Partial<S["ApproveRequest"]>;
export type DocumentKind = S["ReclassifyRequest"]["kind"];
type SummaryKind = NonNullable<DocumentSummary["kind"]>;

// Ficheros por petición: 2 x 20 MB caben en el cuerpo máximo del servidor (S4-01). Más ficheros
// se suben en tandas seguidas.
export const MAX_UPLOAD_FILES = 2;

export type ApiFailure = {
  ok: false;
  status: number;
  /** `type` del problema (RFC 9457), si lo hay. */
  type?: string;
  /** Errores por campo del 422 (`loc` apunta al campo del cuerpo). */
  errors?: S["FieldError"][];
  /** Solo en el 409 `aprobacion-bloqueada`: motivos que impiden aprobar. */
  pendingReasons?: PendingReason[];
  /** Segundos de la cabecera `Retry-After` (429), si venía. */
  retryAfter?: number;
};
export type ApiResult<T> = { ok: true; data: T } | ApiFailure;

const SEVERITIES = new Set(["blocking", "needs_acknowledgment", "informative"]);

/**
 * Extrae `pending_reasons` del 409 (ApprovalBlockedProblem). Se valida lo mínimo y se descarta
 * lo que no encaje; el texto con importes sale de `review_reasons` del detalle.
 */
export function parsePendingReasons(problem: unknown): PendingReason[] {
  if (typeof problem !== "object" || problem === null) return [];
  const raw = (problem as { pending_reasons?: unknown }).pending_reasons;
  if (!Array.isArray(raw)) return [];
  const out: PendingReason[] = [];
  for (const item of raw) {
    if (typeof item !== "object" || item === null) continue;
    const r = item as Record<string, unknown>;
    if (typeof r.code !== "string" || typeof r.severity !== "string") continue;
    if (!SEVERITIES.has(r.severity)) continue;
    out.push({
      code: r.code as ReviewReasonCode,
      severity: r.severity as PendingReason["severity"],
      field: typeof r.field === "string" ? r.field : null,
    });
  }
  return out;
}

function failure(status: number, problem: unknown): ApiFailure {
  const type = problemType(problem);
  const f: ApiFailure = { ok: false, status, type };
  if (typeof problem === "object" && problem !== null) {
    const errors = (problem as { errors?: unknown }).errors;
    if (Array.isArray(errors)) f.errors = errors as S["FieldError"][];
  }
  if (status === 409 && type === PROBLEM.approvalBlocked) {
    f.pendingReasons = parsePendingReasons(problem);
  }
  return f;
}

function settle<T>(r: { data?: T; error?: unknown; response: Response }): ApiResult<T> {
  if (r.response.ok && r.data !== undefined) return { ok: true, data: r.data };
  const f = failure(r.response.status, r.error);
  const wait = Number(r.response.headers.get("Retry-After"));
  if (Number.isFinite(wait) && wait > 0) f.retryAfter = wait;
  return f;
}

/** Qué documentos pide el listado; sin nada, todos. */
export type DocumentFilter = { status?: DocumentStatus[]; kind?: SummaryKind[] };

export async function listDocuments(
  opts: DocumentFilter & { cursor?: string | null; limit?: number } = {},
): Promise<ApiResult<DocumentPage>> {
  const query: DocumentFilter & { cursor?: string; limit?: number } = {};
  if (opts.status?.length) query.status = opts.status;
  if (opts.kind?.length) query.kind = opts.kind;
  if (opts.cursor) query.cursor = opts.cursor;
  if (opts.limit) query.limit = opts.limit;
  return settle(
    await api.GET("/api/documents", {
      params: { query },
      // Una repetición por estado (?status=a&status=b), como espera FastAPI.
      querySerializer: { array: { style: "form", explode: true } },
    }),
  );
}

// Páginas que se recorren como máximo al juntar todos los documentos de un estado: 10 x 100.
const MAX_LIST_PAGES = 10;

/**
 * Todos los documentos de unos estados, recorriendo el cursor de página en página (100 por
 * página, el máximo del contrato). Se corta en `MAX_LIST_PAGES` páginas: `truncated` avisa de
 * que había más.
 */
export async function listAllDocuments(
  status: DocumentStatus[],
): Promise<ApiResult<{ items: DocumentSummary[]; truncated: boolean }>> {
  const items: DocumentSummary[] = [];
  let cursor: string | null = null;
  for (let n = 0; n < MAX_LIST_PAGES; n++) {
    const r: ApiResult<DocumentPage> = await listDocuments({ status, cursor, limit: 100 });
    if (!r.ok) return r;
    items.push(...r.data.items);
    cursor = r.data.next_cursor;
    if (!cursor) return { ok: true, data: { items, truncated: false } };
  }
  return { ok: true, data: { items, truncated: true } };
}

/** Sube de 1 a 10 PDF (multipart, campo `files`). Cada fichero trae su resultado. */
export async function uploadDocuments(files: File[]): Promise<ApiResult<UploadResult>> {
  if (files.length < 1 || files.length > MAX_UPLOAD_FILES) {
    return { ok: false, status: 422, type: PROBLEM.invalidData };
  }
  return settle(
    await api.POST("/api/documents", {
      // El contrato tipa `files` como string[] (falta `format: binary`); el cuerpo real es
      // FormData, que se arma aquí y no pasa por el serializador JSON.
      body: { files: [] },
      bodySerializer: () => {
        const form = new FormData();
        for (const file of files) form.append("files", file, file.name);
        return form;
      },
    }),
  );
}

/** Sube las fotos de un documento, una por hoja y en orden: forman un solo documento. */
export async function uploadPhotos(photos: File[]): Promise<ApiResult<UploadResult>> {
  return settle(
    await api.POST("/api/documents/photos", {
      body: { photos: [] },
      bodySerializer: () => {
        const form = new FormData();
        for (const photo of photos) form.append("photos", photo, photo.name);
        return form;
      },
    }),
  );
}

/** Si toca avisar de que la foto no sustituye al papel: una vez por cuenta (docs/10, C2). */
export async function getPhotoNotice(): Promise<ApiResult<S["PhotoNoticeOut"]>> {
  return settle(await api.GET("/api/documents/photos/notice"));
}

export async function getDocument(id: string): Promise<ApiResult<DocumentDetail>> {
  return settle(
    await api.GET("/api/documents/{document_id}", { params: { path: { document_id: id } } }),
  );
}

/** El PDF original como Blob (el servidor lo sirve siempre como `attachment`). */
export async function getDocumentFile(id: string): Promise<ApiResult<Blob>> {
  const r = await api.GET("/api/documents/{document_id}/file", {
    params: { path: { document_id: id } },
    parseAs: "blob",
  });
  if (r.response.ok && r.data) return { ok: true, data: r.data as unknown as Blob };
  return failure(r.response.status, r.error);
}

export async function getCustomerCandidates(id: string): Promise<ApiResult<CustomerCandidates>> {
  return settle(
    await api.GET("/api/documents/{document_id}/customer-candidates", {
      params: { path: { document_id: id } },
    }),
  );
}

export async function getSupplierCandidates(id: string): Promise<ApiResult<SupplierCandidates>> {
  return settle(
    await api.GET("/api/documents/{document_id}/supplier-candidates", {
      params: { path: { document_id: id } },
    }),
  );
}

/** Con `kind`, el usuario elige además la clase, aunque sea la que tenía (RN-14). */
export async function correctExtraction(
  id: string,
  values: ExtractionValues & { kind?: DocumentKind },
): Promise<ApiResult<DocumentDetail>> {
  return settle(
    await api.PUT("/api/documents/{document_id}/extraction", {
      params: { path: { document_id: id } },
      body: values,
    }),
  );
}

/**
 * Aprueba el documento. Si hay motivos pendientes responde 409 `aprobacion-bloqueada` con
 * `pendingReasons`; se reintenta con `acknowledged` (motivos aceptados) y, si procede,
 * `customer_id` (fusión con un cliente existente).
 */
export async function approveDocument(
  id: string,
  body: ApproveBody = {},
): Promise<ApiResult<DocumentDetail>> {
  return settle(
    await api.POST("/api/documents/{document_id}/approve", {
      params: { path: { document_id: id } },
      body,
    }),
  );
}

export async function excludeDocument(id: string): Promise<ApiResult<DocumentDetail>> {
  return settle(
    await api.POST("/api/documents/{document_id}/exclude", {
      params: { path: { document_id: id } },
    }),
  );
}

/** Solo un descartado o un fallido, y con él su PDF: no se puede deshacer (S4-11). */
export async function deleteDocument(id: string): Promise<ApiResult<null>> {
  return empty(() =>
    api.DELETE("/api/documents/{document_id}", { params: { path: { document_id: id } } }),
  );
}

export async function reopenDocument(id: string): Promise<ApiResult<DocumentDetail>> {
  return settle(
    await api.POST("/api/documents/{document_id}/reopen", {
      params: { path: { document_id: id } },
    }),
  );
}

export async function retryDocument(id: string): Promise<ApiResult<DocumentDetail>> {
  return settle(
    await api.POST("/api/documents/{document_id}/retry", { params: { path: { document_id: id } } }),
  );
}

export async function reclassifyDocument(
  id: string,
  kind: DocumentKind,
): Promise<ApiResult<DocumentDetail>> {
  return settle(
    await api.POST("/api/documents/{document_id}/reclassify", {
      params: { path: { document_id: id } },
      body: { kind },
    }),
  );
}

/** Abre el flujo SSE de progreso (la operación 12). El llamador lee el cuerpo con readSse. */
export async function openDocumentEvents(
  signal?: AbortSignal,
): Promise<ApiResult<ReadableStream<Uint8Array>>> {
  const r = await api.GET("/api/documents/events", { parseAs: "stream", signal });
  if (r.response.ok && r.data) return { ok: true, data: r.data };
  return failure(r.response.status, r.error);
}
