"""Mensajes de error que comparten varias herramientas: nuestros, sin datos de la cuenta."""

from typing import Final

from kapataz.domain.catalog.usual_price import MIN_SAMPLES

CUSTOMER_NOT_FOUND: Final = "Ese cliente ya no existe en la cuenta."
SUPPLIER_NOT_FOUND: Final = "Ese proveedor ya no existe en la cuenta."
FEW_SAMPLES: Final = f"Menos de {MIN_SAMPLES} muestras: el precio es orientativo (RN-07)."
