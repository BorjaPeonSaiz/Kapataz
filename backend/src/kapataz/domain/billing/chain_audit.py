"""Verificador de la cadena de registros de facturación (RN-F-07, ADR-012).

Lo usa ``kapataz-admin verify-billing-chain``. ``verify_chain`` comprueba una
cadena de ``BillingRecord`` ya construidos y para en el primer fallo; pero un
``BillingRecord`` con la huella alterada ni siquiera se deja construir. Aquí
se parte de lo guardado tal cual (``StoredRecord``) y se devuelven todas las
anomalías, con las clases que define la AEAT en su esquema de eventos del
sistema informático de facturación (plan maestro, Bloque 8):

- la huella no corresponde al contenido;
- el contenido no cuadra con lo guardado aparte o con su factura (la huella
  solo cubre unos pocos campos: un cambio por SQL en un importe o en un nombre
  no la toca, pero sí deja de coincidir con la factura);
- falta el registro anterior o el posterior;
- el enlace con el anterior (su huella) no coincide;
- la hora de generación es anterior a la del registro anterior, o posterior a
  la hora actual.

Además, una factura emitida sin su registro de alta también es un registro que
falta. Ninguna anomalía lleva datos personales: solo ids y su clase.
"""

import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from enum import StrEnum
from typing import Self

from kapataz.domain.billing.billing_record import (
    BillingRecord,
    CanonicalContent,
    ChainLink,
    RecordType,
    canonical_json,
    compute_record_hash,
    content_from_invoice,
)
from kapataz.domain.billing.ids import BillingRecordId, InvoiceId
from kapataz.domain.billing.invoice import Invoice
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.errors import DomainError


class AnomalyKind(StrEnum):
    HASH_MISMATCH = "hash_mismatch"
    CONTENT_MISMATCH = "content_mismatch"
    PREVIOUS_MISSING = "previous_missing"
    NEXT_MISSING = "next_missing"
    PREVIOUS_HASH_MISMATCH = "previous_hash_mismatch"
    DATE_BEFORE_PREVIOUS = "date_before_previous"
    DATE_IN_FUTURE = "date_in_future"
    RECORD_MISSING = "record_missing"

    @property
    def description(self) -> str:
        return _DESCRIPTIONS[self]


_DESCRIPTIONS = {
    AnomalyKind.HASH_MISMATCH: "La huella no corresponde al contenido.",
    AnomalyKind.CONTENT_MISMATCH: "El contenido no cuadra con lo guardado o con su factura.",
    AnomalyKind.PREVIOUS_MISSING: "Falta el registro anterior.",
    AnomalyKind.NEXT_MISSING: "Falta el registro posterior.",
    AnomalyKind.PREVIOUS_HASH_MISMATCH: "El enlace no coincide con el registro anterior.",
    AnomalyKind.DATE_BEFORE_PREVIOUS: "Generado antes que el registro anterior.",
    AnomalyKind.DATE_IN_FUTURE: "Generado después de la hora actual.",
    AnomalyKind.RECORD_MISSING: "Factura emitida sin registro de alta.",
}


@dataclass(frozen=True, slots=True, kw_only=True)
class StoredLink:
    """Datos del registro anterior tal como están guardados, sin validar."""

    issuer_tax_id: str
    series_number: str
    issue_date: date
    hash: str


@dataclass(frozen=True, slots=True, kw_only=True)
class StoredRecord:
    """Un registro tal como está guardado. Al construirlo no se comprueba nada."""

    id: BillingRecordId
    invoice_id: InvoiceId
    previous_id: BillingRecordId | None
    record_type: str
    is_correction: bool
    prior_rejection: bool
    issuer_tax_id: str
    series_number: str
    issue_date: date
    previous: StoredLink | None
    generated_at: datetime
    external_ref: str | None
    # Lleva nombres y NIF en claro, como ``BillingRecord.canonical_json``.
    canonical_json: str = field(repr=False)
    hash: str

    @classmethod
    def of(cls, record: BillingRecord, previous_id: BillingRecordId | None) -> Self:
        """Lo que se guarda de un registro válido: así lo guarda la persistencia."""
        link = record.previous
        return cls(
            id=record.id,
            invoice_id=record.invoice_id,
            previous_id=previous_id,
            record_type=record.record_type.value,
            is_correction=record.is_correction,
            prior_rejection=record.prior_rejection,
            issuer_tax_id=str(record.issuer_tax_id),
            series_number=record.series_number,
            issue_date=record.issue_date,
            previous=None
            if link is None
            else StoredLink(
                issuer_tax_id=str(link.issuer_tax_id),
                series_number=link.series_number,
                issue_date=link.issue_date,
                hash=link.hash,
            ),
            generated_at=record.generated_at,
            external_ref=record.external_ref,
            canonical_json=record.canonical_json,
            hash=record.hash,
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class StoredChain:
    """La cadena de una cuenta tal como está guardada: su cabeza y todos sus registros."""

    head: BillingRecordId | None
    records: tuple[StoredRecord, ...]


@dataclass(frozen=True, slots=True)
class ChainAnomaly:
    kind: AnomalyKind
    record_id: BillingRecordId | None
    invoice_id: InvoiceId | None


def audit_chain(
    chain: StoredChain,
    *,
    issued: Collection[InvoiceId],
    invoices: Mapping[InvoiceId, Invoice],
    now: datetime,
) -> tuple[ChainAnomaly, ...]:
    """Todas las anomalías de la cadena de una cuenta, en el orden de la cadena.

    El orden es el del enlace desde la cabeza; los registros que no se
    alcanzan desde ella van antes, por hora de generación.

    ``issued`` son las facturas que la base de datos tiene por emitidas;
    ``invoices``, las que se han podido leer, emitidas o citadas por un
    registro. Una que no está ahí no se puede comparar con su registro.
    """
    by_id = {record.id: record for record in chain.records}
    followed = {r.previous_id for r in chain.records if r.previous_id is not None}
    found: list[ChainAnomaly] = []
    for record in _in_order(chain, by_id):
        previous = None if record.previous_id is None else by_id.get(record.previous_id)
        content = _content(record)
        kinds = _record_anomalies(record, content, invoices.get(record.invoice_id))
        claims_previous = record.previous is not None or (
            content is not None and "RegistroAnterior" in _chain_block(content)
        )
        if previous is None and (record.previous_id is not None or claims_previous):
            kinds.append(AnomalyKind.PREVIOUS_MISSING)
        if previous is not None:
            if not _links_to(record, content, previous):
                kinds.append(AnomalyKind.PREVIOUS_HASH_MISMATCH)
            if record.generated_at < previous.generated_at:
                kinds.append(AnomalyKind.DATE_BEFORE_PREVIOUS)
        if record.id not in followed and record.id != chain.head:
            kinds.append(AnomalyKind.NEXT_MISSING)
        if record.generated_at > now:
            kinds.append(AnomalyKind.DATE_IN_FUTURE)
        found += [ChainAnomaly(kind, record.id, record.invoice_id) for kind in kinds]
    registered = {
        r.invoice_id
        for r in chain.records
        if r.record_type == RecordType.REGISTRATION.value and not r.is_correction
    }
    found += [
        ChainAnomaly(AnomalyKind.RECORD_MISSING, None, invoice_id)
        for invoice_id in sorted(set(issued) - registered, key=str)
    ]
    return tuple(found)


def _in_order(
    chain: StoredChain, by_id: Mapping[BillingRecordId, StoredRecord]
) -> list[StoredRecord]:
    walked: list[StoredRecord] = []
    seen: set[BillingRecordId] = set()
    current = chain.head
    # ``seen`` corta un ciclo, que solo puede haber en una cadena alterada.
    while current is not None and current in by_id and current not in seen:
        seen.add(current)
        walked.append(by_id[current])
        current = by_id[current].previous_id
    loose = sorted(
        (r for r in chain.records if r.id not in seen), key=lambda r: (r.generated_at, str(r.id))
    )
    return loose + walked[::-1]


def _record_anomalies(
    record: StoredRecord, content: CanonicalContent | None, invoice: Invoice | None
) -> list[AnomalyKind]:
    """Lo que se comprueba con el registro solo: su huella, sus columnas y su factura."""
    record_type = _record_type(record)
    if content is None or record_type is None:
        return [AnomalyKind.HASH_MISMATCH]
    try:
        hash_ok = compute_record_hash(record_type, content) == record.hash
    except DomainError:
        return [AnomalyKind.HASH_MISMATCH]
    kinds = [] if hash_ok else [AnomalyKind.HASH_MISMATCH]
    if not _columns_match(record, record_type, content) or not _invoice_matches(
        record, record_type, content, invoice
    ):
        kinds.append(AnomalyKind.CONTENT_MISMATCH)
    return kinds


def _content(record: StoredRecord) -> CanonicalContent | None:
    try:
        loaded = json.loads(record.canonical_json)
    except ValueError:
        return None
    return loaded if isinstance(loaded, dict) else None


def _record_type(record: StoredRecord) -> RecordType | None:
    try:
        return RecordType(record.record_type)
    except ValueError:
        return None


def _chain_block(content: CanonicalContent) -> CanonicalContent:
    block = content.get("Encadenamiento")
    return block if isinstance(block, dict) else {}


def _columns_match(
    record: StoredRecord, record_type: RecordType, content: CanonicalContent
) -> bool:
    """Lo guardado en columnas aparte (para buscar y enlazar) es lo del contenido."""
    suffix = "Anulada" if record_type is RecordType.CANCELLATION else ""
    expected_id = {
        f"IDEmisorFactura{suffix}": record.issuer_tax_id,
        f"NumSerieFactura{suffix}": record.series_number,
        f"FechaExpedicionFactura{suffix}": record.issue_date.strftime("%d-%m-%Y"),
    }
    expected_chain = (
        {"PrimerRegistro": "S"}
        if record.previous is None
        else {"RegistroAnterior": _link_block(record.previous)}
    )
    try:
        generated_ok = (
            datetime.fromisoformat(str(content.get("FechaHoraHusoGenRegistro")))
            == record.generated_at
        )
    except ValueError:
        return False
    flags_ok = content.get("RechazoPrevio") == _yes_no(record.prior_rejection) and (
        record_type is RecordType.CANCELLATION
        or content.get("Subsanacion") == _yes_no(record.is_correction)
    )
    return (
        content.get("IDFactura") == expected_id
        and content.get("Encadenamiento") == expected_chain
        and content.get("RefExterna") == record.external_ref
        and generated_ok
        and flags_ok
    )


def _invoice_matches(
    record: StoredRecord,
    record_type: RecordType,
    content: CanonicalContent,
    invoice: Invoice | None,
) -> bool:
    if invoice is None or not invoice.is_issued or invoice.id != record.invoice_id:
        return False
    try:
        expected = content_from_invoice(record_type, content, invoice)
    except (DomainError, ValueError):
        return False
    return canonical_json(expected) == record.canonical_json


def _links_to(
    record: StoredRecord, content: CanonicalContent | None, previous: StoredRecord
) -> bool:
    """El enlace del registro, en sus columnas y en su contenido, es el del anterior."""
    expected = StoredLink(
        issuer_tax_id=previous.issuer_tax_id,
        series_number=previous.series_number,
        issue_date=previous.issue_date,
        hash=previous.hash,
    )
    if record.previous != expected:
        return False
    if content is None:
        return True
    return _chain_block(content).get("RegistroAnterior") == _link_block(expected)


def _link_block(link: StoredLink) -> CanonicalContent | str:
    try:
        return ChainLink(
            issuer_tax_id=TaxId(link.issuer_tax_id),
            series_number=link.series_number,
            issue_date=link.issue_date,
            hash=link.hash,
        ).canonical()
    except (DomainError, ValueError):
        # Un enlace guardado que ni siquiera es válido no coincide con nada.
        return "enlace no válido"


def _yes_no(value: bool) -> str:  # noqa: FBT001
    return "S" if value else "N"
