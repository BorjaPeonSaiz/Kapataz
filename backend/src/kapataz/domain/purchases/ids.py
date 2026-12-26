"""Identificadores de las compras, con ``NewType`` como los de la ingesta."""

from typing import NewType
from uuid import UUID

SupplierId = NewType("SupplierId", UUID)
PurchaseDocumentId = NewType("PurchaseDocumentId", UUID)
