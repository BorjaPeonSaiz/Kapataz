"""Cómo se muestran en ``repr`` los objetos con datos personales.

Una sola política para el NIF, el email, el teléfono, el IBAN, los nombres o
razones sociales y los domicilios: el ``repr`` acaba en trazas, en errores de
pruebas y en volcados de depuración, donde el dato no puede aparecer entero
(nada de datos personales en logs). Se deja ver lo justo para reconocer el
valor al depurar, y nunca más de la mitad. El valor completo sigue en el
atributo, que es lo que usan la persistencia, la API y la seudonimización.

Los secretos (el hash de la contraseña) no se muestran ni en parte: van con
``field(repr=False)``, que no toca la igualdad ni el hash de la dataclass.
"""

from collections.abc import Callable
from dataclasses import fields
from typing import TYPE_CHECKING, Any, Final

if TYPE_CHECKING:
    from _typeshed import DataclassInstance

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


def redacted_tax_id(value: str) -> str:
    """La primera letra o cifra (dice el tipo en un CIF o un NIE) y las dos últimas.

    Sirve también para el NIF impreso de un documento importado, que puede no
    ser válido: se oculta igual que uno válido.
    """
    return redacted(value, head=1, tail=2)


def redacted_email(value: str) -> str:
    """La inicial del usuario y la última parte del dominio.

    El dominio puede ser el apellido o la empresa de alguien, así que solo
    queda su última parte (``es``, ``com``).
    """
    local, _, domain = value.rpartition("@")
    top_level = domain.rpartition(".")[2]
    return f"{redacted(local, head=1, tail=0)}@{ELLIPSIS}{top_level}"


def redacted_name(value: str) -> str:
    """Nombre, razón social o domicilio: solo la inicial.

    El final de un nombre es el apellido y el de un domicilio, el municipio:
    lo que identifica. La inicial basta para distinguir dos valores al depurar.
    """
    return redacted(value, head=1, tail=0)


def tax_id_repr(value: str) -> str:
    return repr(redacted_tax_id(value))


def email_repr(value: str) -> str:
    return repr(redacted_email(value))


def name_repr(value: str) -> str:
    return repr(redacted_name(value))


def masked_repr(obj: "DataclassInstance", /, **masks: Callable[[Any], str]) -> str:
    """El ``repr`` que generaría la dataclass, con algunos campos ocultos.

    Cada máscara recibe el valor del campo y devuelve el texto que se muestra
    en su lugar; un campo None se muestra como None, porque no dice nada. Se
    usa desde un ``__repr__`` propio, que la dataclass respeta, para no tocar
    la igualdad ni el hash. Respeta ``field(repr=False)``.
    """
    names = {f.name for f in fields(obj)}
    # Una máscara con el nombre mal escrito dejaría el campo en claro sin que
    # nadie lo notara; mejor que falle la primera prueba que pida el repr.
    if unknown := masks.keys() - names:
        msg = f"Máscaras de campos que no existen: {sorted(unknown)}."
        raise ValueError(msg)
    shown: list[str] = []
    for f in fields(obj):
        if not f.repr:
            continue
        value = getattr(obj, f.name)
        mask = masks.get(f.name)
        text = repr(value) if mask is None or value is None else mask(value)
        shown.append(f"{f.name}={text}")
    return f"{type(obj).__qualname__}({', '.join(shown)})"
