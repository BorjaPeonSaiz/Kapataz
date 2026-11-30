"""Errores RFC 9457 (``application/problem+json``) con tipos estables ``/problemas/<slug>``.

El frontend traduce cada ``type`` con i18n: los slugs no cambian sin avisar.
"""

from typing import Any, Literal

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException

from kapataz.api.schemas.documents import ReviewReasonCodeValue, SeverityValue
from kapataz.application.ports.security import PasswordHasherBusyError
from kapataz.domain.documents.errors import ApprovalBlockedError, DuplicateDocumentError
from kapataz.domain.errors import DomainError
from kapataz.infrastructure.persistence.sql_errors import sqlstate_of

PROBLEM_MEDIA_TYPE = "application/problem+json"
PROBLEM_TYPE_PREFIX = "/problemas/"

_log = structlog.get_logger(__name__)


class FieldError(BaseModel):
    loc: list[str | int]
    msg: str
    type: str


class Problem(BaseModel):
    """Detalle de un problema según RFC 9457."""

    model_config = ConfigDict(extra="allow")

    type: str
    title: str
    status: int
    detail: str | None = None
    errors: list[FieldError] | None = None


class PendingReasonOut(BaseModel):
    """Un motivo que impide aprobar: el campo que hay que corregir o aceptar (RF-IN-06)."""

    code: ReviewReasonCodeValue
    severity: SeverityValue
    field: str | None = Field(description="Ruta del campo: `total`, `lines[2].amount`…")


class ApprovalBlockedProblem(Problem):
    """409 `/problemas/aprobacion-bloqueada`: un `Problem` con los motivos pendientes.

    `pending_reasons` es un miembro de extensión de RFC 9457 (§3.2).
    """

    type: Literal["/problemas/aprobacion-bloqueada"]
    status: Literal[409]
    pending_reasons: list[PendingReasonOut] = Field(
        description="Motivos sin corregir o sin aceptar, en el orden del detalle."
    )


# slug -> (estado HTTP, título para personas)
_DOMAIN_PROBLEMS: dict[str, tuple[int, str]] = {
    "email-no-valido": (422, "El email no es válido."),
    "contrasena-debil": (422, "La contraseña debe tener al menos 12 caracteres."),
    "registro-cerrado": (403, "El registro está cerrado."),
    "credenciales-incorrectas": (401, "Email o contraseña incorrectos."),
    "enlace-no-valido": (400, "El enlace no es válido o ha caducado."),
    "no-autenticado": (401, "Tienes que iniciar sesión."),
    "suscripcion-inactiva": (403, "La suscripción no está activa."),
    "mensaje-no-valido": (422, "El mensaje no es válido."),
    "email-ya-registrado": (409, "Ese email ya tiene cuenta."),
    # Ingesta de documentos (Bloque 4).
    "documento-no-encontrado": (404, "El documento no existe."),
    "documento-no-valido": (422, "El documento no es válido."),
    "documento-duplicado": (409, "Este PDF ya está importado."),
    "no-es-un-pdf": (415, "El fichero no es un PDF."),
    "pdf-demasiado-grande": (413, "El PDF pasa de 20 MiB."),
    "demasiados-ficheros": (422, "Se suben de 1 a 2 ficheros cada vez."),
    "cambio-de-estado-de-documento-no-permitido": (
        409,
        "El documento no admite ese cambio en su estado actual.",
    ),
    "extraccion-no-valida": (422, "La extracción no es válida."),
    "importe-no-valido": (422, "Un importe, una cantidad o un porcentaje no es válido."),
    "historico-no-valido": (422, "Faltan datos para guardar el documento en el histórico."),
    "aprobacion-bloqueada": (409, "Quedan motivos de revisión sin corregir o sin aceptar."),
    "historico-no-modificable": (
        409,
        "El histórico importado no se modifica: se excluye y se vuelve a aprobar.",
    ),
    "cliente-no-encontrado": (422, "El cliente no existe."),
    "cliente-no-coincide": (409, "El documento trae el NIF de otro cliente."),
    "cliente-no-valido": (422, "Los datos del cliente no son válidos."),
    "nif-no-valido": (422, "El NIF no es válido."),
    "cliente-con-nif-repetido": (409, "Ya hay un cliente con ese NIF."),
    "cursor-no-valido": (422, "La posición de la página no es válida."),
    "factura-emitida-inmutable": (409, "La factura emitida no se puede modificar."),
}

# SQLSTATE propios de los triggers (arquitectura §5.4) que la API traduce. Los
# demás llegan como error interno: son fallos del programa, no del usuario.
_SQLSTATE_PROBLEMS: dict[str, str] = {
    # Migración 0005: histórico de solo lectura, alta atada a un documento
    # aprobado y aprobado si y solo si tiene histórico (RN-F-08, RN-08).
    "KZF08": "historico-no-modificable",
    # Migración 0003: factura emitida inmutable (RN-F-02).
    "KZF02": "factura-emitida-inmutable",
}

_HTTP_PROBLEMS: dict[int, tuple[str, str]] = {
    400: ("peticion-no-valida", "La petición no es válida."),
    401: ("no-autenticado", "Tienes que iniciar sesión."),
    403: ("prohibido", "No tienes permiso."),
    404: ("no-encontrado", "No existe."),
    405: ("metodo-no-permitido", "Método no permitido."),
    413: ("demasiado-grande", "La petición es demasiado grande."),
    429: ("demasiadas-peticiones", "Demasiadas peticiones. Espera un poco."),
}

INTERNAL_ERROR = ("error-interno", "Algo ha fallado. Inténtalo de nuevo.")
BODY_TOO_LARGE = ("demasiado-grande", "La petición es demasiado grande.")
TOO_MANY_REQUESTS = _HTTP_PROBLEMS[429]
CSRF_INVALID = ("csrf-no-valido", "La sesión del formulario ha caducado. Recarga la página.")
VALIDATION_ERROR = ("datos-no-validos", "Hay datos que no son válidos.")


def problem_body(status: int, slug: str, title: str, detail: str | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "type": f"{PROBLEM_TYPE_PREFIX}{slug}",
        "title": title,
        "status": status,
    }
    if detail is not None:
        body["detail"] = detail
    return body


def problem_response(
    status: int,
    slug: str,
    title: str,
    *,
    detail: str | None = None,
    headers: dict[str, str] | None = None,
    extra: dict[str, Any] | None = None,
) -> JSONResponse:
    body = problem_body(status, slug, title, detail)
    if extra:
        body.update(extra)
    return JSONResponse(body, status_code=status, media_type=PROBLEM_MEDIA_TYPE, headers=headers)


def domain_problem(exc: DomainError) -> tuple[int, str, str]:
    """Estado HTTP, slug y título del problema de un error de negocio."""
    status, title = _DOMAIN_PROBLEMS.get(exc.slug, (400, "La petición no es válida."))
    return status, exc.slug, title


async def _domain_error(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, DomainError):  # lo garantiza el registro del manejador
        raise exc
    status, slug, title = domain_problem(exc)
    return problem_response(status, slug, title)


async def _approval_blocked(_request: Request, exc: Exception) -> JSONResponse:
    """RF-IN-06: el problema lleva los motivos pendientes para señalarlos en la pantalla."""
    if not isinstance(exc, ApprovalBlockedError):
        raise exc
    status, slug, title = domain_problem(exc)
    pending = [
        PendingReasonOut(
            code=reason.code.value, severity=reason.severity.value, field=reason.field
        ).model_dump()
        for reason in exc.reasons
    ]
    return problem_response(status, slug, title, extra={"pending_reasons": pending})


async def _duplicate_document(_request: Request, exc: Exception) -> JSONResponse:
    """RF-IN-07: el problema dice qué documento ya estaba y desde cuándo."""
    if not isinstance(exc, DuplicateDocumentError):
        raise exc
    status, slug, title = domain_problem(exc)
    return problem_response(status, slug, title, extra=duplicate_extra(exc))


def duplicate_extra(exc: DuplicateDocumentError) -> dict[str, str]:
    return {
        "existing_document_id": str(exc.existing_id),
        "existing_uploaded_at": exc.uploaded_at.isoformat(),
    }


async def _database_rule(_request: Request, exc: Exception) -> JSONResponse:
    """Una regla de la base de datos (trigger con SQLSTATE propio) que la app no vio antes.

    Pasa si dos peticiones se cruzan o si un caso de uso se equivoca: la base
    de datos es la última barrera. Se registra el SQLSTATE, nunca el texto de
    PostgreSQL, que puede citar la fila (S2-03).
    """
    if not isinstance(exc, DBAPIError):
        raise exc
    sqlstate = sqlstate_of(exc)
    slug = _SQLSTATE_PROBLEMS.get(sqlstate or "")
    if slug is None:
        # Sigue como cualquier error inesperado: traza segura y 500 (middleware).
        raise exc
    _log.warning("regla_de_base_de_datos", sqlstate=sqlstate)
    status, title = _DOMAIN_PROBLEMS[slug]
    return problem_response(status, slug, title)


# Segundos que se piden esperar cuando no hay sitio para calcular otra contraseña:
# lo que tardan los cálculos que van delante (F-04).
PASSWORD_HASHER_RETRY_AFTER_SECONDS = 2


async def _password_hasher_busy(_request: Request, exc: Exception) -> JSONResponse:
    """F-04: demasiados cálculos de Argon2 a la vez. Igual para cualquier email."""
    if not isinstance(exc, PasswordHasherBusyError):
        raise exc
    _log.warning("calculo_de_contrasena_sin_sitio")
    slug, title = TOO_MANY_REQUESTS
    return problem_response(
        429, slug, title, headers={"Retry-After": str(PASSWORD_HASHER_RETRY_AFTER_SECONDS)}
    )


async def _http_error(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):
        raise exc
    slug, title = _HTTP_PROBLEMS.get(exc.status_code, ("error-http", "Error."))
    headers = dict(exc.headers) if exc.headers else None
    return problem_response(exc.status_code, slug, title, headers=headers)


async def _validation_error(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, RequestValidationError):
        raise exc
    # Nunca se devuelve el valor recibido: podría ser una contraseña.
    errors = [
        {
            "loc": list(error.get("loc", ())),
            "msg": error.get("msg", ""),
            "type": error.get("type", ""),
        }
        for error in exc.errors()
    ]
    slug, title = VALIDATION_ERROR
    return problem_response(422, slug, title, extra={"errors": errors})


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(DomainError, _domain_error)
    app.add_exception_handler(ApprovalBlockedError, _approval_blocked)
    app.add_exception_handler(DuplicateDocumentError, _duplicate_document)
    app.add_exception_handler(DBAPIError, _database_rule)
    app.add_exception_handler(PasswordHasherBusyError, _password_hasher_busy)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)


def problem_openapi_responses(
    *statuses: int, extended: dict[int, str] | None = None
) -> dict[int | str, dict[str, Any]]:
    """Respuestas de error para el contrato OpenAPI, con ``application/problem+json``.

    ``extended`` da, por estado, el esquema de un problema con miembros de
    extensión (``ApprovalBlockedProblem``): ese estado admite el problema
    extendido o el ``Problem`` de siempre, porque otros errores responden con
    el mismo código.
    """
    extended = extended or {}
    descriptions = {
        400: "Petición no válida",
        401: "Sin sesión o credenciales incorrectas",
        403: "Prohibido (csrf-no-valido, registro-cerrado o suscripcion-inactiva)",
        404: "No existe",
        409: "Conflicto con el estado actual",
        413: "Demasiado grande",
        415: "Tipo de fichero no admitido",
        422: "Datos no válidos",
        429: "Demasiadas peticiones; vuelve a intentarlo tras Retry-After",
    }
    plain = {"$ref": "#/components/schemas/Problem"}
    return {
        status: {
            "description": descriptions.get(status, "Error"),
            "content": {
                PROBLEM_MEDIA_TYPE: {
                    "schema": (
                        {"anyOf": [{"$ref": f"#/components/schemas/{extended[status]}"}, plain]}
                        if status in extended
                        else plain
                    )
                }
            },
        }
        for status in statuses
    }
