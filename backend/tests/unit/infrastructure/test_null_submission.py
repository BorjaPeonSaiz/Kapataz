"""Adaptador nulo de envío de registros a la AEAT (ADR-012).

Hasta que haya proveedor de envío (Bloque 12), la emisión entrega cada registro
a este adaptador, que no hace nada. Que la emisión lo llama, y que con él emite
igual, lo comprueba ``tests/unit/application/test_issue_invoice.py`` (RF-VF-01).
"""

import asyncio
from typing import Any

import pytest

from kapataz.infrastructure.fiscal.null_submission import NullBillingRecordSubmission


@pytest.mark.infra("adaptador nulo sin comportamiento; su uso desde la emisión es RF-VF-01")
def test_el_adaptador_nulo_no_hace_nada():
    record: Any = object()
    assert asyncio.run(NullBillingRecordSubmission().submit(record)) is None
