"""Identificadores de la ingesta.

``NewType`` sobre ``UUID``, como en facturación: mypy impide citar una factura
histórica donde se espera una emitida (RN-F-08) sin coste en ejecución.
"""

from typing import NewType
from uuid import UUID

SourceDocumentId = NewType("SourceDocumentId", UUID)
ExtractionId = NewType("ExtractionId", UUID)
HistoricalInvoiceId = NewType("HistoricalInvoiceId", UUID)
HistoricalQuoteId = NewType("HistoricalQuoteId", UUID)
