"""structlog en JSON a la salida estándar, sin datos personales (ADR-015).

Es el único sitio que configura structlog. Los logs de la librería estándar
(uvicorn, SQLAlchemy, Alembic) pasan por los mismos procesadores.
"""

import logging
import re
import sys
from collections.abc import MutableMapping
from typing import Any

import structlog
from structlog.types import EventDict, Processor

from kapataz.domain.customers.tax_id import TAX_ID_SHAPE, printed_tax_id_spans
from kapataz.infrastructure.logging.safe_traceback import format_exception_safely

REDACTED = "[redactado]"

# Claves cuyo valor nunca se registra, aunque alguien las pase por error.
_SENSITIVE_KEYS = frozenset(
    {
        "password",
        "contrasena",
        "token",
        "session",
        "cookie",
        "authorization",
        "secret",
        "secret_key",
        "api_key",
        "email",
        "to",
        "message",
        "body",
    }
)

# Segunda defensa: patrones de datos personales en cualquier texto (ADR-015).
_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"), "[EMAIL]"),
    (re.compile(r"\b[A-Z]{2}\d{2}(?:\s?[A-Z0-9]{4}){4,7}\b"), "[IBAN]"),
    # DNI, NIE (X, Y, Z) y NIF de personas sin DNI ni NIE (K, L, M; S2-09).
    (
        re.compile(r"(?<![\w-])(?:[XYZ]?\d{7,8}|[KLM]\d{7})[A-Z](?![\w-])", re.IGNORECASE),
        "[NIF]",
    ),
    (re.compile(r"(?<![\w-])[ABCDEFGHJNPQRSUVW]\d{7}[0-9A-J](?![\w-])", re.IGNORECASE), "[NIF]"),
    (re.compile(r"(?<![\w-])(?:\+34\s?)?[6789]\d{2}\s?\d{3}\s?\d{3}(?![\w-])"), "[TELEFONO]"),
)

# El evento es el nombre fijo del suceso: no se toca para no romper su búsqueda.
_UNMASKED_KEYS = frozenset({"event", "level", "timestamp", "logger", "request_id"})


def mask_text(value: str) -> str:
    for pattern, replacement in _PATTERNS:
        value = pattern.sub(replacement, value)
    # Después, la detección del NIF del dominio, la misma que la seudonimización
    # y el troceado (hallazgo S5-13): los impresos con separadores que validan
    # («12.345.678-Z») y cualquiera de corrido con forma de NIF, también tras un
    # guion («ref-12345678Z»), que los patrones de arriba no ven. En el log no
    # se filtran fechas ni importes: tapar de más no cuesta nada.
    value = _replaced(value, printed_tax_id_spans(value), "[NIF]")
    return TAX_ID_SHAPE.sub("[NIF]", value)


def _replaced(value: str, spans: list[tuple[int, int]], replacement: str) -> str:
    parts: list[str] = []
    position = 0
    for start, end in spans:
        parts.extend((value[position:start], replacement))
        position = end
    parts.append(value[position:])
    return "".join(parts)


def mask_personal_data(
    _logger: Any,  # noqa: ANN401 - firma de procesador de structlog
    _method_name: str,
    event_dict: EventDict,
) -> EventDict:
    for key, value in list(event_dict.items()):
        if key in _UNMASKED_KEYS:
            continue
        if key.lower() in _SENSITIVE_KEYS:
            event_dict[key] = REDACTED
        elif isinstance(value, str):
            event_dict[key] = mask_text(value)
    return event_dict


def _drop_color_message(
    _logger: Any,  # noqa: ANN401
    _method_name: str,
    event_dict: MutableMapping[str, Any],
) -> MutableMapping[str, Any]:
    # uvicorn duplica cada mensaje con códigos de color.
    event_dict.pop("color_message", None)
    return event_dict


def configure_logging(level: int = logging.INFO) -> None:
    shared: list[Processor] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        _drop_color_message,
        # Como format_exc_info, pero sin el texto de los errores de PostgreSQL (S2-03).
        structlog.processors.ExceptionRenderer(format_exception_safely),
        mask_personal_data,
    ]

    structlog.configure(
        processors=[
            *shared,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.JSONRenderer(ensure_ascii=False),
        ],
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)

    # httpx registra cada URL en INFO; con un cliente de pruebas, esas URL pueden
    # llevar tokens. El SDK de Anthropic usa httpx2 y, en DEBUG, escribe las
    # opciones de cada petición: el prompt entero (RN-11, ADR-015). Ninguno baja
    # de WARNING, aunque la app corra en DEBUG.
    for name in ("httpx", "httpcore", "httpx2", "httpcore2", "anthropic"):
        logging.getLogger(name).setLevel(logging.WARNING)

    for name in ("uvicorn", "uvicorn.error"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers = []
        uvicorn_logger.propagate = True
    # El log de acceso de uvicorn escribe la ruta con la query, que puede llevar
    # un token. Lo sustituye el de RequestContextMiddleware, sin query.
    access = logging.getLogger("uvicorn.access")
    access.handlers = []
    access.propagate = False
    access.disabled = True
