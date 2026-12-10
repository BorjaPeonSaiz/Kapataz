"""Criterio común de LLM07: lo que va a Claude como prefijo fijo no lleva secretos ni datos.

El prompt de sistema y las definiciones de las herramientas son iguales para
todas las cuentas y forman el prefijo del prompt caching (ADR-028): ni
secretos, ni rutas o direcciones del servidor, ni datos de una cuenta, ni
plantillas sin rellenar. Lo usan las pruebas de los prompts de la ingesta y
las del chat, para que el criterio sea el mismo.
"""

import re
from typing import Final

from kapataz.infrastructure.privacy import rules

# Se buscan sin distinguir mayúsculas.
PROMPT_SECRETS: Final = (
    "sk-ant",
    "api_key",
    "apikey",
    "anthropic",
    "kapataz_",
    "/opt/",
    "c:\\",
    "postgres",
    "password",
    "localhost",
    "://",
)
_ISO_DATE: Final = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")


def assert_no_secrets(text: str) -> None:
    """Ni un secreto, ni una ruta o dirección del servidor, ni un identificador."""
    folded = text.casefold()
    for secret in PROMPT_SECRETS:
        assert secret not in folded, secret
    # Ni un NIF, un email o un teléfono, tampoco disfrazados (la misma comprobación
    # final de la seudonimización).
    rules.verify(text, ())


def assert_no_date(text: str) -> None:
    """Ni una fecha: la de hoy va en el mensaje del usuario, nunca en el prefijo fijo (chat).

    Los prompts de la ingesta sí llevan una de ejemplo para el formato.
    """
    assert _ISO_DATE.search(text) is None


def assert_no_template(text: str) -> None:
    """Ni plantillas sin rellenar."""
    assert "{" not in text
    assert "}" not in text
