"""Trazas de error sin el mensaje de ninguna excepción (S2-03, S6-R-04, ADR-015).

Es el renderizador de excepciones de todos los logs (``setup.py``) y la traza
de los errores inesperados de ``kapataz-admin``. Pasa por aquí cualquier
``exc_info``: el ``.exception()`` de un logger de la app o de la librería
estándar, y el «Exception in ASGI application» de uvicorn.

El mensaje de una excepción puede llevar datos de la cuenta, y no solo en
los errores de la base de datos («Failing row contains (…)» o «Key (tenant_id,
tax_id)=(…)» en ``DETAIL``): un ``ValidationError`` de Pydantic cita
``input_value``, y un nombre o una dirección no tienen patrón que
``mask_personal_data`` reconozca. Por eso la traza se forma como la de Python
(marcos, encadenamiento y grupos), pero de cada excepción solo con su tipo,
sin mensaje ni notas; de un error de la base de datos, además, el SQLSTATE y
los nombres de la restricción, la tabla, la columna y el esquema
(``traceback_without_messages``, la misma que usan los fallos del chat, del
progreso y de la API desde S6-05).
"""

from types import TracebackType

from kapataz.infrastructure.logging.exception_summary import traceback_without_messages

type ExcInfo = tuple[type[BaseException], BaseException, TracebackType | None]


def format_exception_safely(exc_info: ExcInfo) -> str:
    """La traza de ``exc_info`` sin mensajes, con solo el tipo de cada excepción.

    Sin el salto de línea final, como ``structlog.processors.format_exc_info``.
    """
    return traceback_without_messages(exc_info[1])
