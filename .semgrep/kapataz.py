# Pruebas de las reglas de kapataz.yml (semgrep --test; job «seguridad» del CI):
#   semgrep scan --test --metrics=off --config .semgrep/kapataz.yml .semgrep/kapataz.py
# «ruleid» marca la línea siguiente como hallazgo esperado y «ok», como
# código correcto que la regla no debe marcar. No es código de la app.
from decimal import Decimal
from fractions import Fraction


def float_explicito(a: Decimal) -> object:
    # ruleid: kapataz-billing-sin-float
    x = float(a)
    # ruleid: kapataz-billing-sin-float
    y = 0.21
    # ok: kapataz-billing-sin-float
    z = Decimal("0.21")
    return (x, y, z)


def division_entre_enteros(a: int, b: int, n: str, items: list[int], q: Fraction) -> object:
    # ruleid: kapataz-billing-division-entre-enteros
    r1 = 1 / 3
    # ruleid: kapataz-billing-division-entre-enteros
    r2 = a / b
    # ruleid: kapataz-billing-division-entre-enteros
    r3 = len(items) / 2
    # ruleid: kapataz-billing-division-entre-enteros
    r4 = int(n) / 100
    # ruleid: kapataz-billing-division-entre-enteros
    r5 = q.numerator / q.denominator
    # ruleid: kapataz-billing-division-entre-enteros
    r6 = round(q) / len(items)
    c: int = 7
    # ruleid: kapataz-billing-division-entre-enteros
    r7 = c / 2
    acumulado = 5
    # ruleid: kapataz-billing-division-entre-enteros
    acumulado /= 2
    return (r1, r2, r3, r4, r5, r6, r7, acumulado)


def division_exacta(a: int, n: str, items: list[int], q: Fraction, f: Fraction) -> object:
    # ok: kapataz-billing-division-entre-enteros
    k1 = Fraction(a) / 100
    # ok: kapataz-billing-division-entre-enteros
    k2 = q / 2
    # ok: kapataz-billing-division-entre-enteros
    k3 = Decimal(n) / 3
    # ok: kapataz-billing-division-entre-enteros
    k4 = a // 2
    # ok: kapataz-billing-division-entre-enteros
    k5 = q / len(items)
    # ok: kapataz-billing-division-entre-enteros
    k6 = Fraction(len(items)) / 2
    # ok: kapataz-billing-division-entre-enteros
    k7 = round(q, 2) / 2
    # ok: kapataz-billing-division-entre-enteros
    k8 = int(n) * f / 2
    # ok: kapataz-billing-division-entre-enteros
    k9 = q.numerator / q
    # ok: kapataz-billing-division-entre-enteros
    k10 = "%d/%m/%Y"
    return (k1, k2, k3, k4, k5, k6, k7, k8, k9, k10)


def firma_con_igualdad(signer: object, message: bytes, action: object, key: bytes) -> object:
    import hmac  # noqa: PLC0415

    # ruleid: kapataz-firma-sin-comparacion-en-tiempo-constante
    f1 = signer.sign(message) == action.signature
    # ruleid: kapataz-firma-sin-comparacion-en-tiempo-constante
    f2 = action.signature != signer.sign(message)
    expected = hmac.new(key, message, "sha256").hexdigest()
    signature = "00"
    # ruleid: kapataz-firma-sin-comparacion-en-tiempo-constante
    f3 = hmac.new(key, message, "sha256").hexdigest() == signature
    # ruleid: kapataz-firma-sin-comparacion-en-tiempo-constante
    f4 = signature == expected
    # ruleid: kapataz-firma-sin-comparacion-en-tiempo-constante
    f5 = signer.sign(message).value == action.signature.value
    # ruleid: kapataz-firma-sin-comparacion-en-tiempo-constante
    f6 = hmac.digest(key, message, "sha256") != b""
    received_firma = "00"
    # ruleid: kapataz-firma-sin-comparacion-en-tiempo-constante
    f7 = expected == received_firma
    return (f1, f2, f3, f4, f5, f6, f7)


def firma_en_tiempo_constante(signer: object, message: bytes, action: object, key: bytes) -> object:
    import hmac  # noqa: PLC0415

    expected = hmac.new(key, message, "sha256").hexdigest()
    # ok: kapataz-firma-sin-comparacion-en-tiempo-constante
    g1 = hmac.compare_digest(expected, action.signature.value)
    # ok: kapataz-firma-sin-comparacion-en-tiempo-constante
    g2 = signer.verify(message, action.signature)
    # La huella del contenido no es secreta.
    # ok: kapataz-firma-sin-comparacion-en-tiempo-constante
    g3 = action.fingerprint != action.fingerprint
    # ok: kapataz-firma-sin-comparacion-en-tiempo-constante
    g4 = action.signature is None
    # ok: kapataz-firma-sin-comparacion-en-tiempo-constante
    g5 = action.status == "pending"
    machine = "x"
    # ok: kapataz-firma-sin-comparacion-en-tiempo-constante
    g6 = machine == "y"
    return (g1, g2, g3, g4, g5, g6)
