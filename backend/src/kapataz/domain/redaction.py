"""Cómo se muestran en ``repr`` los objetos de valor con datos personales.

Una sola política para el NIF, el email, el teléfono y el IBAN: el ``repr``
acaba en trazas, en errores de pruebas y en volcados de depuración, donde el
dato no puede aparecer entero (nada de datos personales en logs). Se deja ver
lo justo para reconocer el valor al depurar. El valor completo sigue en el
atributo ``value`` y en ``str``, que es lo que usan la persistencia, la API y
la seudonimización.
"""

from typing import Final

ELLIPSIS: Final = "..."


def redacted(value: str, *, head: int, tail: int) -> str:
    """``value`` con solo ``head`` caracteres al principio y ``tail`` al final.

    Si lo visible taparía menos de la mitad, no se muestra nada: un valor
    corto quedaría casi entero.
    """
    if head < 0 or tail < 0:
        raise ValueError("head y tail no pueden ser negativos.")
    if 2 * (head + tail) > len(value):
        return ELLIPSIS
    # ``value[-0:]`` devolvería el valor entero; por eso se corta desde la longitud.
    return f"{value[:head]}{ELLIPSIS}{value[len(value) - tail :]}"
