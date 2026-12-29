"""Repositorios de la ingesta: documentos importados, extracciones e histórico (ADR-017).

Filtran por la cuenta fijada (``TenantScope``) y RLS lo vuelve a hacer. Las
reglas que no dependen del código (histórico de solo lectura, extracciones
solo de inserción, aprobado si y solo si hay histórico) las aplican los
triggers de la migración 0005, también si un repositorio se equivoca.
"""

from collections.abc import Collection, Iterable
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import and_, delete, exists, or_, select, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.application.ports.documents import (
    DocumentCursor,
    DocumentProgress,
    DocumentSummary,
    Historical,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.documents.content_hash import ContentHash
from kapataz.domain.documents.errors import DuplicateDocumentError
from kapataz.domain.documents.extraction import DocumentKind, Extraction, FieldLocation
from kapataz.domain.documents.historical import (
    HistoricalInvoice,
    HistoricalLine,
    HistoricalParty,
    HistoricalQuote,
    HistoricalShare,
    HistoricalVatRow,
)
from kapataz.domain.documents.ids import (
    ExtractionId,
    HistoricalInvoiceId,
    HistoricalQuoteId,
    SourceDocumentId,
)
from kapataz.domain.documents.issuer import IssuerDoubt
from kapataz.domain.documents.review import SuspiciousContent, SuspiciousContentSource
from kapataz.domain.documents.source_document import (
    DocumentOrigin,
    DocumentStatus,
    FailureReason,
    OtherDocumentKind,
    SourceDocument,
    TextSource,
)
from kapataz.infrastructure.persistence.extraction_codec import (
    FieldRecord,
    from_records,
    to_records,
)
from kapataz.infrastructure.persistence.tables import (
    ExtractionFieldRow,
    ExtractionRow,
    HistoricalInvoiceRow,
    HistoricalLineRow,
    HistoricalQuoteRow,
    HistoricalVatRowRow,
    SourceDocumentRow,
)
from kapataz.infrastructure.persistence.tenant_scope import TenantScope

_HASH_CONSTRAINT = "uq_source_documents_tenant_id_content_hash"


class SqlSourceDocumentRepository:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def add(self, document: SourceDocument) -> None:
        self._scope.check(document.tenant_id)
        if document.status is not DocumentStatus.UPLOADED:
            msg = "Un documento se da de alta recién subido."
            raise ValueError(msg)
        # ON CONFLICT DO NOTHING sobre la restricción única (cuenta, hash): con
        # dos subidas a la vez, la segunda espera a que la primera confirme y
        # no inserta nada (RF-IN-07). Sin error, la transacción sigue viva para
        # leer el documento que ya estaba. Si lo borran entre las dos sentencias
        # (S4-11), ya no hay duplicado y se da de alta a la segunda.
        for _ in range(2):
            inserted = await self._session.scalar(
                pg_insert(SourceDocumentRow)
                .values(**_document_values(document), filename=document.filename)
                .on_conflict_do_nothing(constraint=_HASH_CONSTRAINT)
                .returning(SourceDocumentRow.id)
            )
            if inserted is not None:
                return
            existing = await self.find_by_hash(document.content_hash)
            if existing is not None:
                raise DuplicateDocumentError(existing.id, existing.uploaded_at)
        msg = "El documento duplicado ya no existe."  # pragma: no cover - dos borrados seguidos
        raise RuntimeError(msg)  # pragma: no cover

    async def get(self, document_id: SourceDocumentId) -> SourceDocument | None:
        return await self._load(SourceDocumentRow.id == document_id, for_update=False)

    async def get_for_update(self, document_id: SourceDocumentId) -> SourceDocument | None:
        return await self._load(SourceDocumentRow.id == document_id, for_update=True)

    async def find_by_hash(self, content_hash: ContentHash) -> SourceDocument | None:
        return await self._load(
            SourceDocumentRow.content_hash == content_hash.value, for_update=False
        )

    async def find_duplicate(self, document: SourceDocument) -> SourceDocumentId | None:
        key = document.duplicate_key
        if key is None:
            return None
        row = SourceDocumentRow
        earlier = and_(
            row.status.in_([DocumentStatus.NEEDS_REVIEW.value, DocumentStatus.READY.value]),
            tuple_(row.uploaded_at, row.id) < tuple_(document.uploaded_at, document.id),
        )
        # ix_source_documents_tenant_id_duplicate_key.
        found = await self._session.scalar(
            select(row.id)
            .where(
                row.tenant_id == self._scope.tenant_id,
                row.duplicate_key == key,
                row.id != document.id,
                or_(row.status == DocumentStatus.APPROVED.value, earlier),
            )
            .order_by(row.uploaded_at, row.id)
            .limit(1)
        )
        return _document_id(found)

    async def delete(self, document_id: SourceDocumentId) -> None:
        deleted = await self._session.scalar(
            delete(SourceDocumentRow)
            .where(
                SourceDocumentRow.tenant_id == self._scope.tenant_id,
                SourceDocumentRow.id == document_id,
            )
            .returning(SourceDocumentRow.id)
        )
        if deleted is None:
            # La política only_never_approved (0038) no deja ver al DELETE los demás estados.
            msg = "El documento no existe en la cuenta o no se puede borrar."
            raise LookupError(msg)

    async def save(self, document: SourceDocument) -> None:
        self._scope.check(document.tenant_id)
        extraction = document.extraction
        if extraction is not None and not await self._extraction_exists(extraction.id):
            await self._insert_extraction(document.id, extraction)
        values = _document_values(document)
        for key in ("id", "tenant_id", "content_hash", "uploaded_at"):
            values.pop(key)
        result = await self._session.execute(
            update(SourceDocumentRow)
            .where(
                SourceDocumentRow.tenant_id == self._scope.tenant_id,
                SourceDocumentRow.id == document.id,
            )
            .values(**values)
            .execution_options(synchronize_session=False)
        )
        if getattr(result, "rowcount", None) != 1:
            msg = "El documento no existe en la cuenta."
            raise LookupError(msg)

    async def progress(
        self, document_ids: Collection[SourceDocumentId]
    ) -> tuple[DocumentProgress, ...]:
        if not document_ids:
            return ()
        rows = await self._session.execute(
            select(
                SourceDocumentRow.id,
                SourceDocumentRow.status,
                SourceDocumentRow.kind,
                SourceDocumentRow.discarded_as,
                SourceDocumentRow.failure,
            )
            .where(
                SourceDocumentRow.tenant_id == self._scope.tenant_id,
                SourceDocumentRow.id.in_(list(document_ids)),
            )
            .order_by(SourceDocumentRow.uploaded_at, SourceDocumentRow.id)
        )
        return tuple(
            DocumentProgress(
                id=SourceDocumentId(row_id),
                status=DocumentStatus(status),
                kind=None if kind is None else DocumentKind(kind),
                discarded_as=None if discarded_as is None else OtherDocumentKind(discarded_as),
                failure=None if failure is None else FailureReason(failure),
            )
            for row_id, status, kind, discarded_as, failure in rows
        )

    async def has_photos(self) -> bool:
        # Por los índices de la cuenta; solo se pregunta al abrir la hoja de fotos.
        found = await self._session.scalar(
            select(SourceDocumentRow.id)
            .where(
                SourceDocumentRow.tenant_id == self._scope.tenant_id,
                SourceDocumentRow.origin == DocumentOrigin.PHOTO.value,
            )
            .limit(1)
        )
        return found is not None

    async def list_page(
        self,
        *,
        statuses: frozenset[DocumentStatus] | None,
        kinds: frozenset[DocumentKind] | None = None,
        after: DocumentCursor | None,
        limit: int,
    ) -> tuple[DocumentSummary, ...]:
        if limit < 1:
            msg = "Se pide al menos un documento."
            raise ValueError(msg)
        row = SourceDocumentRow
        # Recorre ix_source_documents_tenant_id_uploaded_at hacia atrás desde el
        # cursor (migración 0010): no ordena la tabla ni cuenta las filas.
        statement = select(
            row.id,
            row.filename,
            row.status,
            row.origin,
            row.kind,
            row.discarded_as,
            row.failure,
            row.uploaded_at,
            row.approved_at,
            row.current_extraction_id,
            row.suspicious_content,
            row.issuer_doubt,
            row.duplicate_of,
        ).where(row.tenant_id == self._scope.tenant_id)
        if statuses:
            statement = statement.where(row.status.in_(sorted(status.value for status in statuses)))
        if kinds:
            statement = statement.where(row.kind.in_(sorted(kind.value for kind in kinds)))
        if after is not None:
            statement = statement.where(
                tuple_(row.uploaded_at, row.id) < tuple_(after.uploaded_at, after.id)
            )
        rows = (
            await self._session.execute(
                statement.order_by(row.uploaded_at.desc(), row.id.desc()).limit(limit)
            )
        ).all()
        # Las extracciones vigentes de toda la página en dos consultas más (sus
        # filas y sus campos), por clave primaria: el número de motivos de
        # revisión de cada documento sale de ellas sin una consulta por fila.
        extractions = await self._extractions(
            [r.current_extraction_id for r in rows if r.current_extraction_id is not None]
        )
        return tuple(
            DocumentSummary(
                id=SourceDocumentId(row_id),
                filename=filename,
                status=DocumentStatus(status),
                kind=None if kind is None else DocumentKind(kind),
                discarded_as=None if discarded_as is None else OtherDocumentKind(discarded_as),
                failure=None if failure is None else FailureReason(failure),
                uploaded_at=uploaded_at,
                approved_at=approved_at,
                extraction=None if extraction_id is None else extractions[extraction_id],
                suspicious_content=_suspicious_content(suspicious_content),
                origin=DocumentOrigin(origin),
                issuer_doubt=None if issuer_doubt is None else IssuerDoubt(issuer_doubt),
                duplicate_of=_document_id(duplicate_of),
            )
            for (
                row_id,
                filename,
                status,
                origin,
                kind,
                discarded_as,
                failure,
                uploaded_at,
                approved_at,
                extraction_id,
                suspicious_content,
                issuer_doubt,
                duplicate_of,
            ) in rows
        )

    # ------------------------------------------------------------ internas

    async def _load(self, condition: Any, *, for_update: bool) -> SourceDocument | None:  # noqa: ANN401 - expresión de SQLAlchemy
        statement = select(SourceDocumentRow).where(
            SourceDocumentRow.tenant_id == self._scope.tenant_id, condition
        )
        if for_update:
            # NO KEY: otro documento que apunta a este (``duplicate_of``) no espera
            # al bloqueo, y dos aprobaciones a la vez no se bloquean entre sí.
            statement = statement.with_for_update(key_share=True)
        row = (
            await self._session.scalars(statement.execution_options(populate_existing=True))
        ).one_or_none()
        if row is None:
            return None
        extraction = None
        if row.current_extraction_id is not None:
            extraction = await self._extraction(row.current_extraction_id)
        return _to_document(row, extraction)

    async def _extraction_exists(self, extraction_id: ExtractionId) -> bool:
        found = await self._session.scalar(
            select(
                exists().where(
                    ExtractionRow.tenant_id == self._scope.tenant_id,
                    ExtractionRow.id == extraction_id,
                )
            )
        )
        return bool(found)

    async def _insert_extraction(
        self, document_id: SourceDocumentId, extraction: Extraction
    ) -> None:
        tenant_id = self._scope.tenant_id
        records = to_records(extraction)
        self._session.add(
            ExtractionRow(
                id=extraction.id,
                tenant_id=tenant_id,
                source_document_id=document_id,
                origin=extraction.origin.value,
                kind=extraction.kind.value,
                field_count=len(records),
                created_at=extraction.created_at,
            )
        )
        await self._session.flush()
        self._session.add_all(
            ExtractionFieldRow(
                tenant_id=tenant_id,
                extraction_id=extraction.id,
                path=record.path,
                value=record.value,
                confidence=record.confidence,
                **_location_values(record.location),
            )
            for record in records
        )
        await self._session.flush()

    async def _extraction(self, extraction_id: UUID) -> Extraction:
        return (await self._extractions([extraction_id]))[extraction_id]

    async def _extractions(self, extraction_ids: list[UUID]) -> dict[UUID, Extraction]:
        """Las extracciones pedidas con sus campos, en dos consultas sea cuantas sean."""
        if not extraction_ids:
            return {}
        rows = list(
            await self._session.scalars(
                select(ExtractionRow)
                .where(
                    ExtractionRow.tenant_id == self._scope.tenant_id,
                    ExtractionRow.id.in_(extraction_ids),
                )
                .execution_options(populate_existing=True)
            )
        )
        if len(rows) != len(set(extraction_ids)):
            msg = "Falta una extracción vigente: la clave foránea lo impide."
            raise LookupError(msg)
        fields = await self._fields([row.id for row in rows])
        return {row.id: _to_extraction(row, fields.get(row.id, [])) for row in rows}

    async def _fields(self, extraction_ids: list[UUID]) -> dict[UUID, list[FieldRecord]]:
        if not extraction_ids:
            return {}
        rows = await self._session.scalars(
            select(ExtractionFieldRow).where(
                ExtractionFieldRow.tenant_id == self._scope.tenant_id,
                ExtractionFieldRow.extraction_id.in_(extraction_ids),
            )
        )
        by_extraction: dict[UUID, list[FieldRecord]] = {}
        for row in rows:
            by_extraction.setdefault(row.extraction_id, []).append(_field_record(row))
        return by_extraction


class SqlHistoricalRepository:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def add(self, historical: Historical) -> None:
        self._scope.check(historical.tenant_id)
        common = _historical_values(historical)
        parent: dict[str, UUID | None]
        if isinstance(historical, HistoricalInvoice):
            self._session.add(HistoricalInvoiceRow(**common, due_date=historical.due_date))
            parent = {"historical_invoice_id": historical.id, "historical_quote_id": None}
        else:
            self._session.add(HistoricalQuoteRow(**common, valid_until=historical.valid_until))
            parent = {"historical_invoice_id": None, "historical_quote_id": historical.id}
        await self._session.flush()
        self._session.add_all(
            HistoricalVatRowRow(
                id=uuid4(),
                tenant_id=historical.tenant_id,
                position=position,
                rate=None if row.rate is None else row.rate.value,
                base=row.base,
                tax=row.tax,
                **parent,
            )
            for position, row in enumerate(historical.vat_breakdown)
        )
        self._session.add_all(
            HistoricalLineRow(
                id=uuid4(),
                tenant_id=historical.tenant_id,
                position=position,
                description=line.description,
                quantity=None if line.quantity is None else line.quantity.value,
                unit=line.unit,
                unit_price=line.unit_price,
                discount=None if line.discount is None else line.discount.value,
                amount=line.amount,
                vat_rate=None if line.vat_rate is None else line.vat_rate.value,
                **parent,
            )
            for position, line in enumerate(historical.lines)
        )
        await self._session.flush()

    async def get_for_document(self, document_id: SourceDocumentId) -> Historical | None:
        tenant_id = self._scope.tenant_id
        invoice = (
            await self._session.scalars(
                select(HistoricalInvoiceRow)
                .where(
                    HistoricalInvoiceRow.tenant_id == tenant_id,
                    HistoricalInvoiceRow.source_document_id == document_id,
                )
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if invoice is not None:
            vat_rows, lines = await self._children(
                HistoricalVatRowRow.historical_invoice_id, invoice.id
            )
            return HistoricalInvoice(
                id=HistoricalInvoiceId(invoice.id),
                due_date=invoice.due_date,
                **_historical_fields(invoice, vat_rows, lines),
            )
        quote = (
            await self._session.scalars(
                select(HistoricalQuoteRow)
                .where(
                    HistoricalQuoteRow.tenant_id == tenant_id,
                    HistoricalQuoteRow.source_document_id == document_id,
                )
                .execution_options(populate_existing=True)
            )
        ).one_or_none()
        if quote is None:
            return None
        vat_rows, lines = await self._children(HistoricalVatRowRow.historical_quote_id, quote.id)
        return HistoricalQuote(
            id=HistoricalQuoteId(quote.id),
            valid_until=quote.valid_until,
            **_historical_fields(quote, vat_rows, lines),
        )

    async def delete_for_document(self, document_id: SourceDocumentId) -> None:
        # Las líneas y las filas de IVA se van en cascada: solo así se borran.
        for table in (HistoricalInvoiceRow, HistoricalQuoteRow):
            await self._session.execute(
                delete(table).where(
                    table.tenant_id == self._scope.tenant_id,
                    table.source_document_id == document_id,
                )
            )

    async def reassign_customer(self, from_customer: CustomerId, to_customer: CustomerId) -> int:
        changed = 0
        for table in (HistoricalInvoiceRow, HistoricalQuoteRow):
            result = await self._session.execute(
                update(table)
                .where(table.tenant_id == self._scope.tenant_id, table.customer_id == from_customer)
                .values(customer_id=to_customer)
                .execution_options(synchronize_session=False)
            )
            changed += int(getattr(result, "rowcount", 0))
        return changed

    async def _children(
        self,
        parent_column: Any,  # noqa: ANN401 - columna de SQLAlchemy
        parent_id: UUID,
    ) -> tuple[list[HistoricalVatRowRow], list[HistoricalLineRow]]:
        tenant_id = self._scope.tenant_id
        line_parent = getattr(HistoricalLineRow, parent_column.key)
        vat_rows = await self._session.scalars(
            select(HistoricalVatRowRow)
            .where(HistoricalVatRowRow.tenant_id == tenant_id, parent_column == parent_id)
            .order_by(HistoricalVatRowRow.position)
        )
        lines = await self._session.scalars(
            select(HistoricalLineRow)
            .where(HistoricalLineRow.tenant_id == tenant_id, line_parent == parent_id)
            .order_by(HistoricalLineRow.position)
        )
        return list(vat_rows), list(lines)


# ---------------------------------------------------------------- conversiones


def _document_values(document: SourceDocument) -> dict[str, Any]:
    return {
        "id": document.id,
        "tenant_id": document.tenant_id,
        "content_hash": document.content_hash.value,
        "status": document.status.value,
        "origin": document.origin.value,
        "kind": None if document.kind is None else document.kind.value,
        "kind_chosen": document.kind_chosen,
        "issuer_doubt": None if document.issuer_doubt is None else document.issuer_doubt.value,
        "duplicate_key": document.duplicate_key,
        "duplicate_of": document.duplicate_of,
        "text_source": None if document.text_source is None else document.text_source.value,
        "discarded_as": None if document.discarded_as is None else document.discarded_as.value,
        "failure": None if document.failure is None else document.failure.value,
        "suspicious_content": [
            {"source": finding.source.value, "page": finding.page}
            for finding in document.suspicious_content
        ],
        "uploaded_at": document.uploaded_at,
        "approved_at": document.approved_at,
        "current_extraction_id": None if document.extraction is None else document.extraction.id,
    }


def _to_document(row: SourceDocumentRow, extraction: Extraction | None) -> SourceDocument:
    return SourceDocument(
        id=SourceDocumentId(row.id),
        tenant_id=TenantId(row.tenant_id),
        filename=row.filename,
        content_hash=ContentHash(row.content_hash),
        uploaded_at=row.uploaded_at,
        status=DocumentStatus(row.status),
        origin=DocumentOrigin(row.origin),
        kind=None if row.kind is None else DocumentKind(row.kind),
        text_source=None if row.text_source is None else TextSource(row.text_source),
        discarded_as=None if row.discarded_as is None else OtherDocumentKind(row.discarded_as),
        failure=None if row.failure is None else FailureReason(row.failure),
        extraction=extraction,
        suspicious_content=_suspicious_content(row.suspicious_content),
        approved_at=row.approved_at,
        kind_chosen=row.kind_chosen,
        issuer_doubt=None if row.issuer_doubt is None else IssuerDoubt(row.issuer_doubt),
        duplicate_of=_document_id(row.duplicate_of),
    )


def _document_id(value: UUID | None) -> SourceDocumentId | None:
    return None if value is None else SourceDocumentId(value)


def _suspicious_content(items: list[dict[str, object]]) -> tuple[SuspiciousContent, ...]:
    return tuple(
        SuspiciousContent(SuspiciousContentSource(str(item["source"])), _page(item.get("page")))
        for item in items
    )


def _page(value: object) -> int | None:
    if value is None or (isinstance(value, int) and not isinstance(value, bool)):
        return value
    msg = "La página de un hallazgo es un entero."
    raise ValueError(msg)


def _location_values(location: FieldLocation | None) -> dict[str, int | None]:
    if location is None:
        return {"page": None, "x0": None, "top": None, "x1": None, "bottom": None}
    return {
        "page": location.page,
        "x0": location.x0,
        "top": location.top,
        "x1": location.x1,
        "bottom": location.bottom,
    }


def _field_record(row: ExtractionFieldRow) -> FieldRecord:
    location = None
    if row.page is not None:
        if row.x0 is None or row.top is None or row.x1 is None or row.bottom is None:
            msg = "Posición incompleta: el CHECK de extraction_fields lo impide."
            raise ValueError(msg)
        location = FieldLocation(row.page, row.x0, row.top, row.x1, row.bottom)
    return FieldRecord(row.path, row.value, row.confidence, location)


def _to_extraction(row: ExtractionRow, records: Iterable[FieldRecord]) -> Extraction:
    return from_records(
        extraction_id=ExtractionId(row.id),
        origin=row.origin,
        kind=row.kind,
        created_at=row.created_at,
        records=records,
    )


def _party_values(prefix: str, party: HistoricalParty | None) -> dict[str, str | None]:
    return {
        f"{prefix}_name": None if party is None else party.name,
        f"{prefix}_tax_id": None if party is None else party.tax_id,
        f"{prefix}_address": None if party is None else party.address,
    }


def _historical_values(historical: Historical) -> dict[str, Any]:
    withholding, guarantee = historical.withholding, historical.guarantee
    return {
        "id": historical.id,
        "tenant_id": historical.tenant_id,
        "source_document_id": historical.source_document_id,
        "customer_id": historical.customer_id,
        "number": historical.number,
        "issue_date": historical.issue_date,
        **_party_values("issuer", historical.issuer),
        **_party_values("customer", historical.customer),
        "reverse_charge": historical.reverse_charge,
        "withholding_rate": _share_rate(withholding),
        "withholding_amount": None if withholding is None else withholding.amount,
        "guarantee_rate": _share_rate(guarantee),
        "guarantee_amount": None if guarantee is None else guarantee.amount,
        "printed_total": historical.printed_total,
        "printed_amount_due": historical.printed_amount_due,
        "subject": historical.subject,
        "line_count": len(historical.lines),
        "vat_row_count": len(historical.vat_breakdown),
        "approved_at": historical.approved_at,
    }


def _share_rate(share: HistoricalShare | None) -> Any:  # noqa: ANN401 - Decimal o None
    return None if share is None or share.rate is None else share.rate.value


def _share(rate: Any, amount: Any) -> HistoricalShare | None:  # noqa: ANN401
    if amount is None:
        return None
    return HistoricalShare(rate=None if rate is None else Percentage(rate), amount=amount)


def _historical_fields(
    row: HistoricalInvoiceRow | HistoricalQuoteRow,
    vat_rows: list[HistoricalVatRowRow],
    lines: list[HistoricalLineRow],
) -> dict[str, Any]:
    issuer = (
        None
        if row.issuer_name is None
        else HistoricalParty(row.issuer_name, row.issuer_tax_id, row.issuer_address)
    )
    return {
        "tenant_id": TenantId(row.tenant_id),
        "source_document_id": SourceDocumentId(row.source_document_id),
        "customer_id": CustomerId(row.customer_id),
        "number": row.number,
        "issue_date": row.issue_date,
        "issuer": issuer,
        "customer": HistoricalParty(row.customer_name, row.customer_tax_id, row.customer_address),
        "lines": tuple(
            HistoricalLine(
                description=line.description,
                quantity=None if line.quantity is None else Quantity(line.quantity),
                unit=line.unit,
                unit_price=line.unit_price,
                discount=None if line.discount is None else Percentage(line.discount),
                amount=line.amount,
                vat_rate=None if line.vat_rate is None else Percentage(line.vat_rate),
            )
            for line in lines
        ),
        "vat_breakdown": tuple(
            HistoricalVatRow(
                rate=None if vat.rate is None else Percentage(vat.rate), base=vat.base, tax=vat.tax
            )
            for vat in vat_rows
        ),
        "reverse_charge": row.reverse_charge,
        "withholding": _share(row.withholding_rate, row.withholding_amount),
        "guarantee": _share(row.guarantee_rate, row.guarantee_amount),
        "printed_total": row.printed_total,
        "printed_amount_due": row.printed_amount_due,
        "approved_at": row.approved_at,
        "subject": row.subject,
    }
