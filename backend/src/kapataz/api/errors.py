"""Errores RFC 9457 (``application/problem+json``) con tipos estables ``/problemas/<slug>``.

El frontend traduce cada ``type`` con i18n: los slugs no cambian sin avisar.
"""

from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any, Literal

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from kapataz.api.platform_problems import PLATFORM_PROBLEMS
from kapataz.api.schemas.documents import ReviewReasonCodeValue, SeverityValue
from kapataz.application.errors import ApplicationError, BillingRuleError
from kapataz.application.ports.security import PasswordHasherBusyError
from kapataz.application.ports.speech import AudioStorageFullError
from kapataz.application.use_cases.speech.start_transcription import AssistantUnavailableError
from kapataz.domain.accounts.errors import TooManyAttemptsError
from kapataz.domain.accounts.password_policy import MIN_PASSWORD_LENGTH
from kapataz.domain.billing.errors import QuoteNotReadyToSendError
from kapataz.domain.documents.errors import ApprovalBlockedError, DuplicateDocumentError
from kapataz.domain.errors import DomainError
from kapataz.domain.platform.errors import (
    PlatformAccessError,
    PlatformCodeRejectedError,
    WrongPlatformCodeError,
)
from kapataz.domain.speech.errors import VoiceDailyLimitReachedError

PROBLEM_MEDIA_TYPE = "application/problem+json"
PROBLEM_TYPE_PREFIX = "/problemas/"
# El comodín final, que sirve la SPA (``spa.py``).
SPA_ROUTE = "/{full_path:path}"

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
    **PLATFORM_PROBLEMS,
    "email-no-valido": (422, "El email no es válido."),
    "contrasena-debil": (
        422,
        f"La contraseña debe tener al menos {MIN_PASSWORD_LENGTH} caracteres.",
    ),
    "credenciales-incorrectas": (401, "Email o contraseña incorrectos."),
    "enlace-no-valido": (400, "El enlace no es válido o ha caducado."),
    "contrasena-del-registro-incorrecta": (422, "No es la contraseña de ese registro."),
    "contrasena-actual-incorrecta": (422, "La contraseña actual no es correcta."),
    "segundo-factor-incorrecto": (422, "El código no vale. Prueba con el siguiente."),
    "segundo-factor-caducado": (401, "Se ha acabado el tiempo o los intentos. Empieza otra vez."),
    "segundo-factor-cambiado": (
        409,
        "La verificación en dos pasos ha cambiado en otro sitio. Recarga la página.",
    ),
    "sesion-no-encontrada": (404, "Esa sesión ya está cerrada."),
    "demasiados-intentos": (429, "Demasiados intentos. Espera un poco y vuelve a probar."),
    "no-autenticado": (401, "Tienes que iniciar sesión."),
    # Espacio de demostración y emisión (Bloque 8, docs/08 §2 y §6).
    "espacio-cambiado": (409, "Has cambiado de espacio en otra pestaña. Recarga la página."),
    "demostracion-no-disponible": (404, "Todavía no hay datos de ejemplo en tu cuenta."),
    "espacio-de-demostracion-ya-existe": (409, "Ya tienes datos de ejemplo en tu cuenta."),
    "demostracion-cargandose": (
        409,
        "Los datos de ejemplo se están cargando. Prueba en un momento.",
    ),
    "demostracion-no-cargada": (
        503,
        "No se han podido cargar los datos de ejemplo. Vuelve a intentarlo.",
    ),
    "demostracion-vaciandose": (
        409,
        "Todavía se están borrando los datos de ejemplo anteriores. Prueba en unos minutos.",
    ),
    "demostracion-en-uso": (
        409,
        "Se está trabajando con los datos de ejemplo. Vuelve a intentarlo en un momento.",
    ),
    "emision-solo-en-demostracion": (
        403,
        "Todavía no se pueden emitir facturas reales. Puedes probarlo en la demostración.",
    ),
    "suscripcion-inactiva": (403, "La suscripción no está activa."),
    # Aviso de IA (Bloque 10, docs/11 §4.1).
    "aviso-de-ia-pendiente": (403, "Antes de usar la IA hay que aceptar cómo se usa."),
    "aviso-de-ia-cambiado": (409, "El aviso de IA ha cambiado. Recarga la página."),
    "mensaje-no-valido": (422, "El mensaje no es válido."),
    "conversacion-no-encontrada": (404, "La conversación no existe."),
    # Propuestas del agente (ADR-018).
    "accion-pendiente-no-encontrada": (404, "La propuesta no existe."),
    "accion-pendiente-caducada": (409, "La propuesta ha caducado."),
    "accion-pendiente-rechazada": (409, "La propuesta no se puede confirmar."),
    "accion-pendiente-sin-ejecutor": (409, "Esta propuesta todavía no se puede ejecutar."),
    "propuesta-desactualizada": (409, "La propuesta ya no está al día."),
    "cambio-de-estado-de-accion-pendiente-no-permitido": (
        409,
        "La propuesta ya no admite ese cambio.",
    ),
    "email-ya-registrado": (409, "Ese email ya tiene cuenta."),
    # Ingesta de documentos (Bloque 4).
    "documento-no-encontrado": (404, "El documento no existe."),
    "documento-sin-pdf": (404, "El documento no tiene PDF."),
    "documento-no-valido": (422, "El documento no es válido."),
    "documento-duplicado": (409, "Este PDF ya está importado."),
    "no-es-un-pdf": (415, "El fichero no es un PDF."),
    "pdf-demasiado-grande": (413, "El PDF pasa de 20 MiB."),
    "demasiados-ficheros": (422, "Se suben de 1 a 2 ficheros cada vez."),
    # Fotos de documentos (Bloque 9b, docs/10 §2).
    "foto-no-admitida": (415, "Solo se admiten fotos en JPEG o PNG."),
    "foto-demasiado-grande": (413, "Una foto pasa de 8 MiB."),
    "demasiadas-fotos": (422, "Un documento lleva de 1 a 5 fotos."),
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
    # Compras (Bloque 9b, ADR-036).
    "compra-no-modificable": (
        409,
        "Una compra no se modifica: se excluye y se vuelve a confirmar.",
    ),
    "compra-no-valida": (422, "Faltan datos para guardar la compra."),
    "proveedor-no-encontrado": (422, "El proveedor no existe."),
    "proveedor-no-coincide": (409, "El documento trae el NIF de otro proveedor."),
    "parte-no-corresponde": (
        422,
        "Una compra se enlaza con un proveedor, y un documento tuyo, con un cliente.",
    ),
    "confirmacion-rapida-no-admitida": (409, "Este documento hay que revisarlo."),
    "proveedor-no-valido": (422, "Los datos del proveedor no son válidos."),
    "proveedor-con-nif-repetido": (409, "Ya hay un proveedor con ese NIF."),
    "proveedor-con-compras": (409, "El proveedor tiene compras: fusiónalo con otro o corrígelo."),
    "fusion-no-valida": (422, "Un proveedor no se puede fusionar consigo mismo."),
    "cliente-no-encontrado": (422, "El cliente no existe."),
    "cliente-no-coincide": (409, "El documento trae el NIF de otro cliente."),
    "cliente-no-valido": (422, "Los datos del cliente no son válidos."),
    "nif-no-valido": (422, "El NIF no es válido."),
    "cliente-con-nif-repetido": (409, "Ya hay un cliente con ese NIF."),
    # «Mis datos» y edición de clientes (docs/08 §4 y §5).
    "datos-modificados": (409, "Estos datos han cambiado desde que los abriste."),
    "datos-del-profesional-no-validos": (422, "Tus datos no son válidos."),
    "telefono-no-valido": (422, "El teléfono no es válido."),
    "iban-no-valido": (422, "El IBAN no es válido."),
    "nif-con-facturas-emitidas": (
        409,
        "El NIF no se puede cambiar: ya hay facturas emitidas con él.",
    ),
    "serie-no-valida": (422, "La serie no es válida."),
    "serie-no-disponible": (409, "Esa serie no se puede usar ahora."),
    "cursor-no-valido": (422, "La posición de la página no es válida."),
    # Facturas (docs/08 §2).
    "factura-no-encontrada": (404, "La factura no existe."),
    "factura-no-valida": (422, "La factura no es válida."),
    "factura-modificada": (409, "La factura ha cambiado desde que la abriste."),
    "factura-emitida-inmutable": (409, "La factura emitida no se puede modificar."),
    "factura-emitida-descuadrada": (500, "Los importes guardados de esta factura no cuadran."),
    "lineas-con-otro-iva": (422, "Lo que no es obra lleva otro IVA y va en su propia factura."),
    "tipo-de-iva-no-valido": (422, "Ese IVA no se puede aplicar a esta factura."),
    "fase-no-disponible": (409, "Eso no se puede facturar ahora."),
    "fase-no-valida": (422, "La factura de esa fase no es válida."),
    "faltan-datos-obligatorios": (422, "Faltan datos para emitir la factura."),
    "resumen-de-emision-desactualizado": (
        409,
        "El número o la fecha han cambiado. Revisa la factura antes de emitirla.",
    ),
    "fecha-anterior-a-la-ultima-emitida": (
        409,
        "Ya hay una factura de esta serie con una fecha posterior.",
    ),
    # Cobros, reclamación y rectificativas (docs/08 §10, ADR-037).
    "factura-sin-emitir": (409, "Esta factura todavía es un borrador."),
    "factura-ya-sustituida": (409, "Esta factura ya se sustituyó por otra."),
    "factura-no-vencida": (409, "Esta factura no tiene nada vencido."),
    "cobro-no-encontrado": (404, "El cobro no existe."),
    "cobro-no-valido": (422, "El importe o la fecha del cobro no son válidos."),
    "cobro-superior-al-pendiente": (409, "El cobro es mayor que lo que queda por cobrar."),
    "devolucion-superior-a-lo-cobrado-de-mas": (
        409,
        "La devolución es mayor que lo que hay que devolver.",
    ),
    "movimiento-ya-anulado": (409, "Ese movimiento ya está anulado."),
    "anulacion-no-permitida": (409, "Antes hay que anular la devolución."),
    "correccion-no-disponible": (409, "Esa corrección no se puede preparar."),
    "base-negativa": (422, "El importe de una factura no puede ser negativo."),
    "numero-no-valido": (422, "El número no es válido."),
    # Una regla de la base de datos (``KZF``): es la última red, un error nuestro.
    "regla-de-facturacion-incumplida": (409, "No se ha guardado nada. Inténtalo de nuevo."),
    # Presupuestos, catálogo y clientes (Bloque 7, ADR-034, ADR-035).
    "presupuesto-no-encontrado": (404, "El presupuesto no existe."),
    "version-no-encontrada": (404, "Esa versión del presupuesto no existe."),
    "presupuesto-no-valido": (422, "El presupuesto no es válido."),
    "linea-no-valida": (422, "Una línea no es válida."),
    "linea-no-encontrada": (422, "Una línea ya no está en el presupuesto."),
    "demasiadas-lineas": (422, "El presupuesto tiene demasiadas líneas."),
    "faltan-datos-para-enviar": (422, "Faltan datos para enviar el presupuesto."),
    "presupuesto-modificado": (409, "El presupuesto ha cambiado desde que lo abriste."),
    "presupuesto-no-editable": (409, "Este presupuesto ya no se edita."),
    "version-nueva-sin-enviar": (409, "Hay una versión nueva sin enviar."),
    "cambio-de-estado-no-permitido": (409, "El presupuesto no admite ese cambio ahora."),
    "numero-o-cliente-de-presupuesto-inmutable": (
        409,
        "El número y el cliente de un presupuesto no cambian.",
    ),
    "version-enviada-inmutable": (409, "Una versión enviada no se modifica."),
    "registro-de-eventos-inmutable": (409, "El registro de eventos no se modifica."),
    "concepto-no-encontrado": (404, "El concepto no existe."),
    "concepto-no-valido": (422, "El concepto no es válido."),
    "concepto-repetido": (409, "Ya tienes un concepto con este nombre."),
    "concepto-de-linea-no-encontrado": (422, "El concepto de una línea no existe."),
    # Precios propuestos y sugerencias del catálogo (ADR-023, D9).
    "unidad-no-valida": (422, "La unidad no es válida."),
    "presupuesto-parecido-no-encontrado": (422, "El presupuesto parecido no existe."),
    "sugerencia-no-disponible": (
        409,
        "Ya no hay muestras suficientes para proponer ese precio.",
    ),
    "evento-de-auditoria-no-valido": (422, "El evento no es válido."),
    # Exportar el libro de facturas (RF-FA-09).
    "periodo-no-valido": (422, "El periodo no es válido."),
    "consulta-demasiado-amplia": (422, "El periodo tiene demasiados documentos. Acórtalo."),
    # Una consulta de precios que pasa de su tiempo máximo (S6-14).
    "consulta-sin-tiempo": (503, "La consulta ha tardado demasiado. Inténtalo de nuevo."),
    # Voz (docs/09-diseno-voz.md §2). La SPA pone el texto por el código.
    "audio-no-admitido": (415, "El audio no es WAV PCM de 16 bits, 16 kHz y un canal."),
    "audio-demasiado-grande": (413, "El audio pasa de 2 MiB."),
    "audio-demasiado-largo": (422, "La grabación dura más de 60 s."),
    "audio-demasiado-corto": (422, "La grabación dura menos de 0,5 s."),
    "transcripcion-en-curso": (409, "Ya hay una transcripción en curso."),
    "limite-de-voz-alcanzado": (429, "Has llegado al límite de dictado de hoy."),
    "asistente-no-disponible": (409, "El asistente no está disponible."),
    "transcripcion-no-encontrada": (404, "La transcripción no existe."),
    "voz-ocupada": (503, "Ahora no se puede dictar. Inténtalo dentro de un momento."),
    "cambio-de-estado-de-transcripcion-no-permitido": (
        409,
        "La transcripción no admite ese cambio.",
    ),
}

# Los 413 con tipo propio: un límite de cuerpo por ruta los lleva en ``detail``
# (``BodySizeLimitMiddleware``) cuando el cuerpo llega sin ``Content-Length``.
BODY_TOO_LARGE_SLUGS = frozenset(
    slug
    for slug, (status, _title) in _DOMAIN_PROBLEMS.items()
    if status == 413  # noqa: PLR2004
)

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


type KnownError = DomainError | ApplicationError


def domain_problem(exc: KnownError) -> tuple[int, str, str]:
    """Estado HTTP, slug y título del problema de un error del dominio o de la aplicación."""
    status, title = _DOMAIN_PROBLEMS.get(exc.slug, (400, "La petición no es válida."))
    return status, exc.slug, title


def domain_title(slug: str) -> str:
    """El título del problema de un slug conocido."""
    return _DOMAIN_PROBLEMS[slug][1]


async def _domain_error(_request: Request, exc: Exception) -> JSONResponse:
    # El registro del manejador garantiza el tipo.
    if not isinstance(exc, DomainError | ApplicationError):
        raise exc
    status, slug, title = domain_problem(exc)
    if status >= 500 or isinstance(exc, BillingRuleError):  # noqa: PLR2004
        _log.error("regla_interna_incumplida", problem=slug)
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


class VoiceDailyLimitProblem(Problem):
    """429 `/problemas/limite-de-voz-alcanzado`: con la hora a la que se renueva el tope (D7)."""

    type: Literal["/problemas/limite-de-voz-alcanzado"]
    status: Literal[429]
    resets_at: datetime = Field(description="Las 00:00 en España del día siguiente.")


class AssistantUnavailableProblem(Problem):
    """409 `/problemas/asistente-no-disponible`: sin chat no se transcribe (D7).

    `reason` dice a qué estado del chat pasa la SPA: `limit_reached` (con
    `period_end`, cuándo se renueva el límite de IA), `unavailable` o
    `subscription_inactive`.
    """

    type: Literal["/problemas/asistente-no-disponible"]
    status: Literal[409]
    reason: Literal["limit_reached", "unavailable", "subscription_inactive"]
    period_end: datetime | None = None


async def _voice_daily_limit(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, VoiceDailyLimitReachedError):
        raise exc
    status, slug, title = domain_problem(exc)
    resets_at = exc.resets_at.astimezone(UTC).isoformat()
    return problem_response(status, slug, title, extra={"resets_at": resets_at})


async def _assistant_unavailable(_request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, AssistantUnavailableError):
        raise exc
    status, slug, title = domain_problem(exc)
    period_end = None if exc.period_end is None else exc.period_end.isoformat()
    return problem_response(
        status, slug, title, extra={"reason": exc.reason, "period_end": period_end}
    )


# Segundos que se piden esperar con el tmpfs de la voz lleno (S9-02): lo que
# tarda kapataz-voz en transcribir unos cuantos audios de la cola.
VOICE_BUSY_RETRY_AFTER_SECONDS = 30


async def _voice_busy(_request: Request, exc: Exception) -> JSONResponse:
    """S9-02: no queda sitio para el audio. No es un fallo nuestro: aviso, no error."""
    if not isinstance(exc, AudioStorageFullError):
        raise exc
    _log.warning("audio_de_voz_sin_sitio")
    status, slug, title = domain_problem(exc)
    return problem_response(
        status, slug, title, headers={"Retry-After": str(VOICE_BUSY_RETRY_AFTER_SECONDS)}
    )


async def _quote_not_ready(_request: Request, exc: Exception) -> JSONResponse:
    """D5 de ``docs/07``: el problema dice qué falta para enviar, con la línea si es de una."""
    if not isinstance(exc, QuoteNotReadyToSendError):
        raise exc
    status, slug, title = domain_problem(exc)
    missing = [
        {"field": item.field, "line_id": None if item.line_id is None else str(item.line_id)}
        for item in exc.missing
    ]
    return problem_response(status, slug, title, extra={"missing": missing})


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


async def _too_many_attempts(_request: Request, exc: Exception) -> JSONResponse:
    """ADR-025: sin decir por qué contador, ni si el email tiene cuenta."""
    if not isinstance(exc, TooManyAttemptsError):
        raise exc
    _log.warning("demasiados_intentos")
    status, slug, title = domain_problem(exc)
    return problem_response(
        status, slug, title, headers={"Retry-After": str(exc.retry_after_seconds)}
    )


def not_found_response() -> JSONResponse:
    """El 404 de una ruta que no existe."""
    return problem_response(404, *_HTTP_PROBLEMS[404])


async def _platform_access(_request: Request, exc: Exception) -> JSONResponse:
    """K8: sin sesión de plataforma, lo mismo que una ruta que no existe."""
    if not isinstance(exc, PlatformAccessError):
        raise exc
    if isinstance(exc, PlatformCodeRejectedError):
        _log.warning("codigo_de_la_plataforma_rechazado", al="entrar")
    return not_found_response()


async def _platform_code(request: Request, exc: Exception) -> JSONResponse:
    _log.warning("codigo_de_la_plataforma_rechazado", al="confirmar")
    return await _domain_error(request, exc)


async def _http_error(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, StarletteHTTPException):
        raise exc
    if exc.status_code == 405 and is_unknown_api_path(request):  # noqa: PLR2004
        return not_found_response()
    slug, title = _HTTP_PROBLEMS.get(exc.status_code, ("error-http", "Error."))
    if exc.status_code == 413 and exc.detail in BODY_TOO_LARGE_SLUGS:  # noqa: PLR2004
        slug, title = exc.detail, _DOMAIN_PROBLEMS[exc.detail][1]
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


def is_unknown_api_path(request: Request) -> bool:
    """Una ruta de ``/api`` que solo casa con el comodín de la SPA, que es de lectura: no
    existe, así que tampoco es un método no permitido."""
    route = request.scope.get("route")
    is_wildcard = getattr(route, "path", None) == SPA_ROUTE
    return is_wildcard and request.url.path.startswith("/api/")


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(PlatformAccessError, _platform_access)
    app.add_exception_handler(WrongPlatformCodeError, _platform_code)
    app.add_exception_handler(DomainError, _domain_error)
    # Incluye las reglas de la base de datos (DatabaseRuleError), que la unidad
    # de trabajo traduce desde su SQLSTATE (R4-08, S4-12). Un SQLSTATE sin
    # traducción sigue como error inesperado: traza segura y 500 (middleware).
    app.add_exception_handler(ApplicationError, _domain_error)
    app.add_exception_handler(ApprovalBlockedError, _approval_blocked)
    app.add_exception_handler(DuplicateDocumentError, _duplicate_document)
    app.add_exception_handler(QuoteNotReadyToSendError, _quote_not_ready)
    app.add_exception_handler(VoiceDailyLimitReachedError, _voice_daily_limit)
    app.add_exception_handler(AssistantUnavailableError, _assistant_unavailable)
    app.add_exception_handler(AudioStorageFullError, _voice_busy)
    app.add_exception_handler(PasswordHasherBusyError, _password_hasher_busy)
    app.add_exception_handler(TooManyAttemptsError, _too_many_attempts)
    app.add_exception_handler(StarletteHTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)


def problem_openapi_responses(
    *statuses: int, extended: Mapping[int, str | tuple[str, ...]] | None = None
) -> dict[int | str, dict[str, Any]]:
    """Respuestas de error para el contrato OpenAPI, con ``application/problem+json``.

    ``extended`` da, por estado, el esquema o los esquemas de los problemas con
    miembros de extensión (``ApprovalBlockedProblem``): ese estado admite uno de
    ellos o el ``Problem`` de siempre, porque otros errores responden con el
    mismo código.
    """
    extended = extended or {}
    descriptions = {
        400: "Petición no válida",
        401: "Sin sesión o credenciales incorrectas",
        403: "Prohibido (csrf-no-valido, suscripcion-inactiva o aviso-de-ia-pendiente)",
        404: "No existe",
        409: "Conflicto con el estado actual",
        413: "Demasiado grande",
        415: "Tipo de fichero o de audio no admitido",
        422: "Datos no válidos",
        429: "Demasiadas peticiones; vuelve a intentarlo tras Retry-After",
        503: "Sin tiempo o sin sitio (consulta-sin-tiempo, voz-ocupada); no se ha guardado nada",
    }
    plain = {"$ref": "#/components/schemas/Problem"}

    def schema(status: int) -> dict[str, Any]:
        names = extended.get(status, ())
        names = (names,) if isinstance(names, str) else names
        if not names:
            return plain
        return {"anyOf": [*({"$ref": f"#/components/schemas/{name}"} for name in names), plain]}

    return {
        status: {
            "description": descriptions.get(status, "Error"),
            "content": {
                PROBLEM_MEDIA_TYPE: {"schema": schema(status)},
            },
        }
        for status in statuses
    }
