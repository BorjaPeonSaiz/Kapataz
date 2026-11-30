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
