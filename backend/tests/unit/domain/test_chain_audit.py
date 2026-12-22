"""Verificador de la cadena de registros de facturación (RN-F-07, ADR-012).

Cada prueba altera lo guardado como lo haría alguien con acceso a la base de
datos y comprueba la clase de anomalía que se detecta, con las de la AEAT.
"""

import dataclasses
import json
from collections.abc import Sequence
from datetime import datetime, timedelta
from uuid import uuid4

import pytest

from kapataz.domain.billing.billing_record import (
    BillingRecord,
    RecordType,
    cancellation_record,
    canonical_json,
    compute_record_hash,
    registration_record,
)
from kapataz.domain.billing.chain_audit import (
    AnomalyKind,
    ChainAnomaly,
    StoredChain,
    StoredRecord,
    audit_chain,
)
from kapataz.domain.billing.ids import BillingRecordId, InvoiceId
from kapataz.domain.billing.invoice import Invoice
from tests.unit.domain.billing_factories import NOW, SYSTEM, draft, issue, line

pytestmark = [pytest.mark.req("RN-F-07"), pytest.mark.owasp("A08")]

A = AnomalyKind


def _alta(
    invoice: Invoice,
    previous: BillingRecord | None,
    minute: int,
    *,
    is_correction: bool = False,
    prior_rejection: bool = False,
) -> BillingRecord:
    return registration_record(
        record_id=BillingRecordId(uuid4()),
        invoice=invoice,
        previous=previous,
        system=SYSTEM,
        generated_at=NOW + timedelta(minutes=minute),
        is_correction=is_correction,
        prior_rejection=prior_rejection,
    )


class Books:
    """Tres facturas emitidas, cada una con su alta, en una sola cadena."""

    def __init__(self) -> None:
        self.invoices = [
            issue(draft(line(price), description="Reforma de baño"), sequence)
            for sequence, price in ((1, "100.00"), (2, "250.00"), (3, "80.00"))
        ]
        self.records: list[BillingRecord] = []
        for minute, invoice in enumerate(self.invoices, start=1):
            previous = self.records[-1] if self.records else None
            self.records.append(_alta(invoice, previous, minute))
        self.head: BillingRecordId | None = self.records[-1].id
        self.issued = {invoice.id for invoice in self.invoices}
        self.readable = {invoice.id: invoice for invoice in self.invoices}

    def stored(self) -> list[StoredRecord]:
        previous_ids = [None, *(record.id for record in self.records[:-1])]
        return [StoredRecord.of(r, p) for r, p in zip(self.records, previous_ids, strict=True)]

    def audit(
        self, records: Sequence[StoredRecord] | None = None, *, now: datetime | None = None
    ) -> list[tuple[AnomalyKind, int | None, int | None]]:
        """Las anomalías, con la posición del registro y de la factura (1, 2 o 3)."""
        found = audit_chain(
            StoredChain(head=self.head, records=tuple(records or self.stored())),
            issued=self.issued,
            invoices=self.readable,
            now=now or NOW + timedelta(hours=1),
        )
        return [self._positions(anomaly) for anomaly in found]

    def _positions(self, anomaly: ChainAnomaly) -> tuple[AnomalyKind, int | None, int | None]:
        return (
            anomaly.kind,
            _position([r.id for r in self.records], anomaly.record_id),
            _position([i.id for i in self.invoices], anomaly.invoice_id),
        )


def _position[T](items: list[T], item: T | None) -> int | None:
    """Del 1 en adelante; None si no es ninguno de la prueba."""
    return items.index(item) + 1 if item in items else None


def _with_content(stored: StoredRecord, **changes: object) -> StoredRecord:
    """El registro con su contenido cambiado por SQL; la huella guardada no cambia."""
    content = json.loads(stored.canonical_json)
    content.update(changes)
    return dataclasses.replace(stored, canonical_json=canonical_json(content))


def _rehashed(stored: StoredRecord) -> StoredRecord:
    """Quien cambia el contenido recalcula también su huella: la huella cuadra."""
    content = json.loads(stored.canonical_json)
    return dataclasses.replace(
        stored, hash=compute_record_hash(RecordType(stored.record_type), content)
    )


def test_una_cadena_integra_no_tiene_anomalias():
    books = Books()
    assert books.audit() == []


def test_subsanacion_y_anulacion_cuadran_con_su_factura():
    books = Books()
    first = books.invoices[0]
    fix = _alta(first, books.records[-1], 4, is_correction=True, prior_rejection=True)
    cancel = cancellation_record(
        record_id=BillingRecordId(uuid4()),
        invoice=first,
        previous=fix,
        system=SYSTEM,
        generated_at=NOW + timedelta(minutes=5),
        external_ref="REF-1",
    )
    books.records += [fix, cancel]
    books.head = cancel.id

    assert books.audit() == []


def test_un_importe_cambiado_en_el_contenido_cambia_la_huella():
    books = Books()
    stored = books.stored()
    stored[1] = _with_content(stored[1], ImporteTotal="1.00")

    assert books.audit(stored) == [(A.HASH_MISMATCH, 2, 2), (A.CONTENT_MISMATCH, 2, 2)]


def test_con_la_huella_recalculada_se_rompe_el_enlace_del_siguiente():
    books = Books()
    stored = books.stored()
    stored[1] = _rehashed(_with_content(stored[1], ImporteTotal="1.00"))

    assert books.audit(stored) == [(A.CONTENT_MISMATCH, 2, 2), (A.PREVIOUS_HASH_MISMATCH, 3, 3)]


def test_un_campo_fuera_de_la_huella_no_cuadra_con_la_factura():
    books = Books()
    stored = books.stored()
    # La AEAT no incluye el nombre del emisor en la huella.
    stored[0] = _with_content(stored[0], NombreRazonEmisor="Otro Nombre")

    assert books.audit(stored) == [(A.CONTENT_MISMATCH, 1, 1)]


def test_una_factura_cambiada_no_cuadra_con_su_registro():
    books = Books()
    second = books.invoices[1]
    changed = issue(dataclasses.replace(draft(line("999.00")), id=second.id), 2)
    books.readable[second.id] = changed

    assert books.audit() == [(A.CONTENT_MISMATCH, 2, 2)]


def test_una_factura_que_no_se_puede_leer_no_se_puede_comparar():
    books = Books()
    del books.readable[books.invoices[2].id]

    assert books.audit() == [(A.CONTENT_MISMATCH, 3, 3)]


def test_una_columna_cambiada_no_cuadra_y_rompe_el_enlace():
    books = Books()
    stored = books.stored()
    stored[1] = dataclasses.replace(stored[1], series_number="F-2026-0099")

    assert books.audit(stored) == [(A.CONTENT_MISMATCH, 2, 2), (A.PREVIOUS_HASH_MISMATCH, 3, 3)]


def test_falta_un_registro_de_en_medio():
    books = Books()
    stored = books.stored()
    del stored[1]

    assert books.audit(stored) == [
        (A.NEXT_MISSING, 1, 1),
        (A.PREVIOUS_MISSING, 3, 3),
        (A.RECORD_MISSING, None, 2),
    ]


def test_falta_el_ultimo_registro():
    books = Books()
    stored = books.stored()[:2]
    assert books.audit(stored) == [(A.NEXT_MISSING, 2, 2), (A.RECORD_MISSING, None, 3)]

    # Aunque se mueva también la cabeza, la factura sigue sin su alta.
    books.head = books.records[1].id
    assert books.audit(stored) == [(A.RECORD_MISSING, None, 3)]


def test_un_registro_que_dice_tener_anterior_pero_no_lo_tiene():
    books = Books()
    stored = books.stored()
    stored[1] = dataclasses.replace(stored[1], previous_id=None, previous=None)

    assert books.audit(stored) == [
        (A.NEXT_MISSING, 1, 1),
        (A.CONTENT_MISMATCH, 2, 2),
        (A.PREVIOUS_MISSING, 2, 2),
    ]


def test_un_registro_generado_antes_que_el_anterior():
    books = Books()
    # La hora guardada aparte no entra en la comprobación del registro: así se
    # construye un alta que enlaza con el primero pero es anterior a él.
    earlier = dataclasses.replace(books.records[0], generated_at=NOW - timedelta(hours=1))
    second = registration_record(
        record_id=BillingRecordId(uuid4()),
        invoice=books.invoices[1],
        previous=earlier,
        system=SYSTEM,
        generated_at=NOW - timedelta(minutes=30),
    )
    books.records = [books.records[0], second]
    books.head = second.id
    books.issued = {books.invoices[0].id, books.invoices[1].id}

    assert books.audit() == [(A.DATE_BEFORE_PREVIOUS, 2, 2)]


def test_un_registro_generado_despues_de_la_hora_actual():
    books = Books()

    assert books.audit(now=NOW + timedelta(minutes=2)) == [(A.DATE_IN_FUTURE, 3, 3)]


@pytest.mark.parametrize("content", ["{no es json", "[]"])
def test_un_contenido_ilegible_es_una_huella_que_no_corresponde(content):
    books = Books()
    stored = books.stored()
    stored[2] = dataclasses.replace(stored[2], canonical_json=content)

    assert books.audit(stored) == [(A.HASH_MISMATCH, 3, 3)]


def test_un_tipo_de_registro_desconocido_deja_la_factura_sin_alta():
    books = Books()
    stored = books.stored()
    stored[2] = dataclasses.replace(stored[2], record_type="otro")

    assert books.audit(stored) == [(A.HASH_MISMATCH, 3, 3), (A.RECORD_MISSING, None, 3)]


def test_un_contenido_sin_los_campos_de_la_huella_es_una_huella_que_no_corresponde():
    books = Books()
    stored = books.stored()
    content = json.loads(stored[2].canonical_json)
    del content["ImporteTotal"]
    stored[2] = dataclasses.replace(stored[2], canonical_json=canonical_json(content))

    assert books.audit(stored) == [(A.HASH_MISMATCH, 3, 3)]


def test_un_enlace_guardado_no_valido_no_coincide():
    books = Books()
    stored = books.stored()
    link = stored[1].previous
    assert link is not None
    stored[1] = dataclasses.replace(stored[1], previous=dataclasses.replace(link, hash="x"))

    assert books.audit(stored) == [(A.CONTENT_MISMATCH, 2, 2), (A.PREVIOUS_HASH_MISMATCH, 2, 2)]


def test_cada_clase_tiene_su_descripcion_sin_datos():
    assert {kind.description for kind in AnomalyKind} == {
        "La huella no corresponde al contenido.",
        "El contenido no cuadra con lo guardado o con su factura.",
        "Falta el registro anterior.",
        "Falta el registro posterior.",
        "El enlace no coincide con el registro anterior.",
        "Generado antes que el registro anterior.",
        "Generado después de la hora actual.",
        "Factura emitida sin registro de alta.",
    }


def test_la_factura_de_otro_registro_no_vale():
    books = Books()
    stored = books.stored()
    stored[0] = dataclasses.replace(stored[0], invoice_id=InvoiceId(uuid4()))

    assert books.audit(stored) == [(A.CONTENT_MISMATCH, 1, None), (A.RECORD_MISSING, None, 1)]


def test_una_hora_de_generacion_ilegible():
    books = Books()
    stored = books.stored()
    stored[2] = _with_content(stored[2], FechaHoraHusoGenRegistro="ayer")

    assert books.audit(stored) == [(A.HASH_MISMATCH, 3, 3), (A.CONTENT_MISMATCH, 3, 3)]


def test_un_bloque_del_sistema_ilegible_no_cuadra_con_la_factura():
    books = Books()
    stored = books.stored()
    # Fuera de la huella y de las columnas: solo lo ve la comparación con la factura.
    stored[2] = _with_content(stored[2], SistemaInformatico="roto")

    assert books.audit(stored) == [(A.CONTENT_MISMATCH, 3, 3)]


def test_un_ciclo_en_los_enlaces_no_cuelga_la_verificacion():
    books = Books()
    stored = books.stored()
    stored[0] = dataclasses.replace(stored[0], previous_id=books.records[2].id)

    assert books.audit(stored) == [
        (A.PREVIOUS_HASH_MISMATCH, 1, 1),
        (A.DATE_BEFORE_PREVIOUS, 1, 1),
    ]
