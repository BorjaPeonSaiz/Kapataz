"""Hora y fecha de España: la única definición de ``Europe/Madrid`` del backend (R6-06).

El ``Clock`` da instantes en UTC. Las fechas que ve el usuario o que tienen
efecto (la expedición de una factura, el envío y la validez de un
presupuesto, el mes del límite de IA, «hoy» en las consultas) son las de
España peninsular, así que todas salen de aquí. Si un día hay cuentas en
Canarias, se cambia en un solo sitio (ver ADR-012 y el pendiente de la
asesoría sobre la fecha de expedición).

``zoneinfo`` es de la biblioteca estándar: lee la base de datos de zonas
horarias del sistema, sin red ni estado propio, igual que ``Decimal`` lee su
contexto. Por eso cabe en el dominio.
"""

from datetime import date, datetime
from typing import Final
from zoneinfo import ZoneInfo

SPAIN_TIMEZONE: Final = ZoneInfo("Europe/Madrid")


def spain_date(moment: datetime) -> date:
    """La fecha en España de un instante con zona horaria."""
    if moment.tzinfo is None:
        # Sin zona, la fecha dependería de la del servidor: un error de quien llama.
        msg = "La hora necesita zona horaria para saber su fecha en España."
        raise ValueError(msg)
    return moment.astimezone(SPAIN_TIMEZONE).date()
