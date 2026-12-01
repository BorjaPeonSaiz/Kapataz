"""Texto libre que la app guarda tal cual: nombres, domicilios, descripciones.

Se exige no vacío y sin espacios en los bordes, en vez de recortarlo en
silencio: dos textos que se ven iguales tienen que ser iguales, porque el
nombre y el domicilio se copian en la factura emitida (RN-F-02) y en la
huella del registro (RN-F-07), y los conceptos se comparan con el histórico.
Una sola definición para clientes, partes, profesional, líneas, presupuestos
y catálogo; cada entidad pone su límite y su mensaje.
"""


def is_trimmed(value: str) -> bool:
    """No vacío y sin espacios al principio ni al final."""
    return bool(value) and value == value.strip()


def is_trimmed_text(value: str, max_length: int) -> bool:
    """``is_trimmed`` y de ``max_length`` caracteres como mucho."""
    return is_trimmed(value) and len(value) <= max_length
