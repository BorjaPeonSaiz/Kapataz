"""Los problemas propios de la zona de superadministración (ADR-031).

Aparte de ``errors.py``: la app de los clientes traduce todos los de allí, y su
JavaScript no puede nombrar la zona (D7). Estos los traduce la página de la zona.
"""

from typing import Final

PLATFORM_PROBLEMS: Final[dict[str, tuple[int, str]]] = {
    # Nunca sale con su nombre (``errors._platform_access``): decirlo sería decir
    # que la zona existe.
    "sin-acceso-a-la-plataforma": (404, "No existe."),
    "codigo-de-confirmacion-incorrecto": (422, "El código no vale. Prueba con el siguiente."),
    "ajuste-de-plataforma-no-valido": (422, "Ese valor no es válido."),
    "modelo-no-permitido": (422, "Ese modelo no está permitido. Actívalo con sus precios."),
    "modelo-sin-revisar": (422, "Falta marcar que has mirado su retención y sus cambios."),
    "sin-modelo-anterior": (409, "No hay un modelo anterior al que volver."),
    "pendientes-legales-sin-confirmar": (
        422,
        "Falta marcar que los pendientes legales están cerrados.",
    ),
    "no-existe-en-la-plataforma": (404, "Ya no existe."),
    "superadministrador-ya-existe": (409, "Ya hay un superadministrador con ese email."),
    "uso-de-ia-no-valido": (422, "El límite o el precio no es válido."),
}
