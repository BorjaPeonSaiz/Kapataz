"""Repositorio de presupuestos con sus versiones y líneas (RF-PR-01 a RF-PR-07, ADR-034).

- **Número** (``next_number``): ``MAX(number) + 1`` de la cuenta, la serie y el
  año, con ``pg_advisory_xact_lock`` sobre los tres; ``uq_quotes_number`` es
  su índice y la última barrera.
- **Bloqueo optimista** (``save``): ``UPDATE … WHERE lock_version = :leído``,
  que lo incrementa. Sin fila actualizada, ``QuoteModifiedError`` (409).
- **Versión enviada** (``KZQ02``): ni ella ni sus líneas cambian. Una versión
  se inserta sin ``sent_at``, después sus líneas y, si está enviada, se marca
  al final: es el único cambio que el trigger admite en una versión.
- **Escrituras con SQL de Core**, sin el mapa de identidades de la sesión:
  el caso de uso lee el presupuesto y lo guarda en la misma unidad de trabajo,
  y una línea que se borra y se vuelve a insertar con su id chocaría con la
  que se leyó. Las lecturas piden ``populate_existing`` por lo mismo.

Filtra por la cuenta fijada (``TenantScope``) y RLS vuelve a hacerlo.
"""

from collections import defaultdict
from collections.abc import Collection, Mapping
from dataclasses import replace
from datetime import date
from typing import Any, Final
from uuid import UUID

from sqlalchemy import Select, String, cast, delete, func, insert, or_, select, text, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from kapataz.application.ports.repositories import QuoteCursor, QuoteListItem
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.billing.codes import RecipientType
from kapataz.domain.billing.errors import QuoteModifiedError
from kapataz.domain.billing.ids import QuoteId, QuoteLineId, QuoteVersionId
from kapataz.domain.billing.money import Money
from kapataz.domain.billing.numbering import DocumentNumber, Series
from kapataz.domain.billing.party import PartyCopy, SentParties
from kapataz.domain.billing.quantity import Percentage, Quantity
from kapataz.domain.billing.quote import (
    PriceReferenceKind,
    PriceSource,
    PriceSourceKind,
    Quote,
    QuoteLine,
    QuoteStatus,
    QuoteVersion,
    ReplacedProposal,
)
from kapataz.domain.customers.model import CustomerId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.infrastructure.persistence.issuer_contact import contact_values, to_contact
from kapataz.infrastructure.persistence.like import LIKE_ESCAPE, escape_like
from kapataz.infrastructure.persistence.tables import (
    CustomerRow,
    QuoteLineRow,
    QuoteRow,
    QuoteVersionRow,
)
from kapataz.infrastructure.persistence.tenant_scope import TenantScope

# Mismo texto que ``Quote.ensure_lock_version``: la pantalla decide por el slug.
_MODIFIED = "El presupuesto ha cambiado desde que lo abriste."
# Clave del bloqueo consultivo de la numeración: cuenta, serie y año.
_NUMBER_LOCK = text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))")
# Ancho de la secuencia en el número impreso (``DocumentNumber.__str__``).
_SEQUENCE_WIDTH: Final = 4
_LINES_OF_VERSION = (QuoteLineRow.tenant_id == QuoteVersionRow.tenant_id) & (
    QuoteLineRow.quote_version_id == QuoteVersionRow.id
)


class SqlQuoteRepository:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    # ------------------------------------------------------------ lectura

    async def get(self, quote_id: QuoteId) -> Quote | None:
        return (await self._aggregates([quote_id])).get(quote_id)

    async def get_for_update(self, quote_id: QuoteId) -> Quote | None:
        # Primero el bloqueo y después la lectura: si hubo que esperar, la
        # sentencia que bloquea devolvería las versiones de antes.
        await self._session.execute(
            select(QuoteRow.id)
            .where(QuoteRow.tenant_id == self._scope.tenant_id, QuoteRow.id == quote_id)
            .with_for_update()
        )
        return await self.get(quote_id)

    async def quote_id_of(self, version_id: QuoteVersionId) -> QuoteId | None:
        found = await self._session.scalar(
            select(QuoteVersionRow.quote_id).where(
                QuoteVersionRow.tenant_id == self._scope.tenant_id,
                QuoteVersionRow.id == version_id,
            )
        )
        return None if found is None else QuoteId(found)

    async def get_version(self, version_id: QuoteVersionId) -> QuoteVersion | None:
        tenant_id = self._scope.tenant_id
        rows = (
            await self._session.execute(
                select(QuoteVersionRow, QuoteLineRow)
                .outerjoin(QuoteLineRow, _LINES_OF_VERSION)
                .where(QuoteVersionRow.tenant_id == tenant_id, QuoteVersionRow.id == version_id)
                .order_by(QuoteLineRow.position)
                .execution_options(populate_existing=True)
            )
        ).all()
        if not rows:
            return None
        return _to_version(
            rows[0][0], [_to_line(line_row) for _, line_row in rows if line_row is not None]
        )

    async def list_page(
        self,
        *,
        statuses: Collection[QuoteStatus] | None,
        search: str | None,
        after: QuoteCursor | None,
        limit: int,
    ) -> tuple[QuoteListItem, ...]:
        # ix_quotes_tenant_id_created_at: la cuenta y el orden por fecha.
        query = self._listed(select(QuoteRow.id, CustomerRow.name), search)
        if statuses:
            query = query.where(QuoteRow.status.in_(sorted(status.value for status in statuses)))
        if after is not None:
            query = query.where(
                tuple_(QuoteRow.created_at, QuoteRow.id) < tuple_(after.created_at, after.id)
            )
        rows = (
            await self._session.execute(
                query.order_by(QuoteRow.created_at.desc(), QuoteRow.id.desc()).limit(limit)
            )
        ).all()
        quotes = await self._aggregates([QuoteId(row[0]) for row in rows])
        # Un presupuesto no se borra, así que están todos.
        return tuple(
            QuoteListItem(quote=quotes[QuoteId(quote_id)], customer_name=name)
            for quote_id, name in rows
        )

    async def count_by_status(self, *, search: str | None) -> Mapping[QuoteStatus, int]:
        query = self._listed(select(QuoteRow.status, func.count()), search).group_by(
            QuoteRow.status
        )
        rows = (await self._session.execute(query)).all()
        return {QuoteStatus(status): count for status, count in rows}

    async def numbers_of(self, quote_ids: Collection[QuoteId]) -> Mapping[QuoteId, DocumentNumber]:
        if not quote_ids:
            return {}
        rows = await self._session.execute(
            select(QuoteRow.id, QuoteRow.series, QuoteRow.year, QuoteRow.number).where(
                QuoteRow.tenant_id == self._scope.tenant_id, QuoteRow.id.in_(list(quote_ids))
            )
        )
        return {
            QuoteId(row.id): DocumentNumber(Series(row.series), row.year, row.number)
            for row in rows
        }

    async def expirable(self, today: date) -> tuple[QuoteId, ...]:
        # ix_quotes_tenant_id_sent: solo los enviados de la cuenta. Un enviado
        # tiene enviada su versión actual, que es la última.
        tenant_id = self._scope.tenant_id
        later = aliased(QuoteVersionRow)
        newer_exists = (
            select(later.id)
            .where(
                later.tenant_id == QuoteVersionRow.tenant_id,
                later.quote_id == QuoteVersionRow.quote_id,
                later.version > QuoteVersionRow.version,
            )
            .exists()
        )
        rows = await self._session.scalars(
            select(QuoteRow.id)
            .join(
                QuoteVersionRow,
                (QuoteVersionRow.tenant_id == QuoteRow.tenant_id)
                & (QuoteVersionRow.quote_id == QuoteRow.id),
            )
            .where(
                QuoteRow.tenant_id == tenant_id,
                QuoteRow.status == QuoteStatus.SENT.value,
                ~newer_exists,
                QuoteVersionRow.valid_until < today,
            )
            .order_by(QuoteRow.created_at, QuoteRow.id)
        )
        return tuple(QuoteId(quote_id) for quote_id in rows)

    def _listed[*Ts](self, query: Select[*Ts], search: str | None) -> Select[*Ts]:
        """La consulta del listado en la cuenta fijada, con la búsqueda si la hay."""
        tenant_id = self._scope.tenant_id
        query = query.join(
            CustomerRow,
            (CustomerRow.tenant_id == QuoteRow.tenant_id)
            & (CustomerRow.id == QuoteRow.customer_id),
        ).where(QuoteRow.tenant_id == tenant_id)
        if not search:
            return query
        # Sin acentos ni mayúsculas, como el buscador de clientes (customer_name_key).
        pattern = func.concat("%", func.customer_name_key(cast(escape_like(search), String)), "%")
        subject = (
            select(QuoteVersionRow.subject)
            .where(
                QuoteVersionRow.tenant_id == QuoteRow.tenant_id,
                QuoteVersionRow.quote_id == QuoteRow.id,
            )
            .order_by(QuoteVersionRow.version.desc())
            .limit(1)
            .scalar_subquery()
        )
        # Como ``DocumentNumber.__str__``: al menos cuatro cifras, sin recortar
        # las que pasen (lpad recorta si la longitud es menor que el texto).
        sequence = cast(QuoteRow.number, String)
        number = func.concat(
            QuoteRow.series,
            "-",
            cast(QuoteRow.year, String),
            "-",
            func.lpad(sequence, func.greatest(_SEQUENCE_WIDTH, func.length(sequence)), "0"),
        )
        return query.where(
            or_(
                func.customer_name_key(cast(number, String)).like(pattern, escape=LIKE_ESCAPE),
                func.customer_name_key(CustomerRow.name).like(pattern, escape=LIKE_ESCAPE),
                func.customer_name_key(subject).like(pattern, escape=LIKE_ESCAPE),
            )
        )

    async def _aggregates(self, quote_ids: Collection[QuoteId]) -> dict[QuoteId, Quote]:
        """Los presupuestos con sus versiones y líneas, en una sola sentencia.

        Con una por tabla, un guardado entre medias mezclaría dos estados: el de
        la cabecera de antes con las líneas de después (R7-B-03).
        """
        if not quote_ids:
            return {}
        rows = await self._session.execute(
            select(QuoteRow, QuoteVersionRow, QuoteLineRow)
            .join(
                QuoteVersionRow,
                (QuoteVersionRow.tenant_id == QuoteRow.tenant_id)
                & (QuoteVersionRow.quote_id == QuoteRow.id),
            )
            .outerjoin(QuoteLineRow, _LINES_OF_VERSION)
            .where(QuoteRow.tenant_id == self._scope.tenant_id, QuoteRow.id.in_(list(quote_ids)))
            .order_by(QuoteRow.id, QuoteVersionRow.version, QuoteLineRow.position)
            .execution_options(populate_existing=True)
        )
        quotes: dict[UUID, QuoteRow] = {}
        versions: dict[UUID, dict[UUID, QuoteVersionRow]] = defaultdict(dict)
        lines: dict[UUID, list[QuoteLine]] = defaultdict(list)
        for quote_row, version_row, line_row in rows:
            quotes[quote_row.id] = quote_row
            versions[quote_row.id][version_row.id] = version_row
            if line_row is not None:
                lines[version_row.id].append(_to_line(line_row))
        return {
            QuoteId(row.id): Quote(
                id=QuoteId(row.id),
                tenant_id=TenantId(row.tenant_id),
                customer_id=CustomerId(row.customer_id),
                number=DocumentNumber(Series(row.series), row.year, row.number),
                status=QuoteStatus(row.status),
                versions=tuple(
                    _to_version(version_row, lines[version_row.id])
                    for version_row in versions[row.id].values()
                ),
                created_at=row.created_at,
                lock_version=row.lock_version,
            )
            for row in quotes.values()
        }

    # ------------------------------------------------------------ escritura

    async def next_number(self, series: Series, year: int) -> DocumentNumber:
        tenant_id = self._scope.tenant_id
        # Se suelta al acabar la transacción: la siguiente alta ya ve este número.
        key = f"kapataz.quote_number:{tenant_id}:{series.code}:{year}"
        await self._session.execute(_NUMBER_LOCK, {"key": key})
        # uq_quotes_number (tenant_id, series, year, number): el máximo es una lectura del índice.
        last = await self._session.scalar(
            select(func.max(QuoteRow.number)).where(
                QuoteRow.tenant_id == tenant_id,
                QuoteRow.series == series.code,
                QuoteRow.year == year,
            )
        )
        return DocumentNumber(series, year, (last or 0) + 1)

    async def add(self, quote: Quote) -> None:
        self._scope.check(quote.tenant_id)
        await self._session.execute(
            insert(QuoteRow).values(
                id=quote.id,
                tenant_id=quote.tenant_id,
                customer_id=quote.customer_id,
                series=quote.number.series.code,
                year=quote.number.year,
                number=quote.number.sequence,
                status=quote.status.value,
                created_at=quote.created_at,
                lock_version=quote.lock_version,
            )
        )
        for version in quote.versions:
            await self._insert_version(quote, version)

    async def save(self, quote: Quote) -> Quote:
        """Estado, versiones nuevas, la de un borrador reescrita, enviada o descartada.

        Una versión ya enviada no se vuelve a escribir (no puede cambiar) y
        quitarla del presupuesto la borraría, que ``KZQ02`` rechaza.
        """
        self._scope.check(quote.tenant_id)
        tenant_id = self._scope.tenant_id
        # La fila queda bloqueada hasta el final: otro save espera y, al seguir,
        # ya no encuentra el lock_version que leyó.
        lock_version = await self._session.scalar(
            update(QuoteRow)
            .where(
                QuoteRow.tenant_id == tenant_id,
                QuoteRow.id == quote.id,
                QuoteRow.lock_version == quote.lock_version,
            )
            .values(
                status=quote.status.value,
                lock_version=QuoteRow.lock_version + 1,
                # Se escriben aunque no cambien: si cambian, KZQ01 lo rechaza.
                customer_id=quote.customer_id,
                series=quote.number.series.code,
                year=quote.number.year,
                number=quote.number.sequence,
            )
            .returning(QuoteRow.lock_version)
            .execution_options(synchronize_session=False)
        )
        if lock_version is None:
            raise QuoteModifiedError(_MODIFIED)
        stored = {
            row.id: row.sent_at
            for row in (
                await self._session.execute(
                    select(QuoteVersionRow.id, QuoteVersionRow.sent_at).where(
                        QuoteVersionRow.tenant_id == tenant_id,
                        QuoteVersionRow.quote_id == quote.id,
                    )
                )
            ).all()
        }
        current_ids = {version.id for version in quote.versions}
        dropped = [version_id for version_id in stored if version_id not in current_ids]
        if dropped:
            # La versión de un borrador sustituida por otra con id nuevo, o la
            # versión nueva descartada (sus líneas se van en cascada). Una
            # enviada no se borra: KZQ02.
            await self._session.execute(
                delete(QuoteVersionRow)
                .where(QuoteVersionRow.tenant_id == tenant_id, QuoteVersionRow.id.in_(dropped))
                .execution_options(synchronize_session=False)
            )
        for version in quote.versions:
            if version.id not in stored:
                await self._insert_version(quote, version)
            elif stored[version.id] is None:
                await self._rewrite_version(version)
        return replace(quote, lock_version=lock_version)

    async def _insert_version(self, quote: Quote, version: QuoteVersion) -> None:
        await self._session.execute(
            insert(QuoteVersionRow).values(
                id=version.id,
                tenant_id=quote.tenant_id,
                quote_id=quote.id,
                version=version.version,
                created_at=version.created_at,
                **_version_values(version, sent=False),
            )
        )
        await self._insert_lines(quote.tenant_id, version)
        if version.is_sent:
            await self._mark_sent(version)

    async def _rewrite_version(self, version: QuoteVersion) -> None:
        """Una versión sin enviar: sus líneas de nuevo y, si se acaba de enviar, la marca."""
        tenant_id = self._scope.tenant_id
        await self._session.execute(
            delete(QuoteLineRow)
            .where(QuoteLineRow.tenant_id == tenant_id, QuoteLineRow.quote_version_id == version.id)
            .execution_options(synchronize_session=False)
        )
        await self._insert_lines(tenant_id, version)
        await self._session.execute(
            update(QuoteVersionRow)
            .where(QuoteVersionRow.tenant_id == tenant_id, QuoteVersionRow.id == version.id)
            .values(**_version_values(version, sent=version.is_sent))
            .execution_options(synchronize_session=False)
        )

    async def _mark_sent(self, version: QuoteVersion) -> None:
        await self._session.execute(
            update(QuoteVersionRow)
            .where(
                QuoteVersionRow.tenant_id == self._scope.tenant_id,
                QuoteVersionRow.id == version.id,
            )
            .values(**_sent_values(version))
            .execution_options(synchronize_session=False)
        )

    async def _insert_lines(self, tenant_id: TenantId, version: QuoteVersion) -> None:
        if not version.lines:
            return
        await self._session.execute(
            insert(QuoteLineRow),
            [
                {
                    "id": line.id,
                    "tenant_id": tenant_id,
                    "quote_version_id": version.id,
                    "position": position,
                    "description": line.description,
                    "quantity": line.quantity.value,
                    "unit": line.unit,
                    "unit_price": line.unit_price,
                    "discount_pct": None if line.discount is None else line.discount.value,
                    "is_material": line.is_material,
                    "outside_works": line.outside_works,
                    **_source_values("", line.price_source),
                    **_proposal_values(line.replaced_proposal),
                }
                for position, line in enumerate(version.lines, start=1)
            ],
        )


def _version_values(version: QuoteVersion, *, sent: bool) -> dict[str, Any]:
    """Columnas de la versión; sin el envío hasta que sus líneas están guardadas."""
    values: dict[str, Any] = {
        "recipient_type": None if version.recipient_type is None else version.recipient_type.value,
        "dwelling_over_two_years": version.dwelling_over_two_years,
        "subject": version.subject,
        "conditions": version.conditions,
        "validity_days": version.validity_days,
    }
    return values | _sent_values(version) if sent else values


def _sent_values(version: QuoteVersion) -> dict[str, Any]:
    """Lo que fija el envío: la hora, la validez y la copia de las partes."""
    values: dict[str, Any] = {"sent_at": version.sent_at, "valid_until": version.valid_until}
    parties = version.parties
    if parties is None:
        return values
    recipient, issuer = parties.recipient, parties.issuer
    return {
        **values,
        "recipient_name": recipient.name,
        "recipient_tax_id": None if recipient.tax_id is None else recipient.tax_id.value,
        "recipient_address": recipient.address,
        "issuer_name": None if issuer is None else issuer.name,
        "issuer_tax_id": (None if issuer is None or issuer.tax_id is None else issuer.tax_id.value),
        "issuer_address": None if issuer is None else issuer.address,
        **contact_values(parties.issuer_contact),
    }


def _to_parties(row: QuoteVersionRow) -> SentParties | None:
    """None en un borrador y en las enviadas antes de que se copiaran (migración 0021)."""
    if row.recipient_name is None:
        return None
    return SentParties(
        recipient=_party_copy(row.recipient_name, row.recipient_tax_id, row.recipient_address),
        issuer=(
            None
            if row.issuer_name is None
            else _party_copy(row.issuer_name, row.issuer_tax_id, row.issuer_address)
        ),
        issuer_contact=to_contact(row),
    )


def _party_copy(name: str, tax_id: str | None, address: str | None) -> PartyCopy:
    return PartyCopy(name, None if tax_id is None else TaxId(tax_id), address)


def _source_values(prefix: str, source: PriceSource) -> dict[str, Any]:
    return {
        f"{prefix}price_source": source.kind.value,
        f"{prefix}price_source_samples": source.sample_count,
        f"{prefix}price_source_min": source.minimum,
        f"{prefix}price_source_max": source.maximum,
        f"{prefix}price_source_excluded": source.excluded_count,
        f"{prefix}price_source_reference_id": source.reference_id,
        f"{prefix}price_source_reference_kind": (
            None if source.reference_kind is None else source.reference_kind.value
        ),
    }


_NO_PROPOSAL: Final = {
    "proposed_unit_price": None,
    "proposed_price_source": None,
    "proposed_price_source_samples": None,
    "proposed_price_source_min": None,
    "proposed_price_source_max": None,
    "proposed_price_source_excluded": None,
    "proposed_price_source_reference_id": None,
    "proposed_price_source_reference_kind": None,
}


def _proposal_values(proposal: ReplacedProposal | None) -> dict[str, Any]:
    if proposal is None:
        return dict(_NO_PROPOSAL)
    return {
        "proposed_unit_price": proposal.unit_price,
        **_source_values("proposed_", proposal.source),
    }


def _to_version(row: QuoteVersionRow, lines: list[QuoteLine]) -> QuoteVersion:
    return QuoteVersion(
        id=QuoteVersionId(row.id),
        version=row.version,
        lines=tuple(lines),
        recipient_type=None if row.recipient_type is None else RecipientType(row.recipient_type),
        dwelling_over_two_years=row.dwelling_over_two_years,
        valid_until=row.valid_until,
        created_at=row.created_at,
        subject=row.subject,
        conditions=row.conditions,
        validity_days=row.validity_days,
        sent_at=row.sent_at,
        parties=_to_parties(row),
    )


def _to_source(
    kind: str,
    samples: int | None,
    minimum: Money | None,
    maximum: Money | None,
    excluded: int | None,
    reference_id: UUID | None,
    reference_kind: str | None,
) -> PriceSource:
    return PriceSource(
        kind=PriceSourceKind(kind),
        sample_count=samples,
        minimum=minimum,
        maximum=maximum,
        excluded_count=excluded,
        reference_id=reference_id,
        reference_kind=None if reference_kind is None else PriceReferenceKind(reference_kind),
    )


def _to_line(row: QuoteLineRow) -> QuoteLine:
    proposal = None
    if row.proposed_unit_price is not None and row.proposed_price_source is not None:
        proposal = ReplacedProposal(
            unit_price=row.proposed_unit_price,
            source=_to_source(
                row.proposed_price_source,
                row.proposed_price_source_samples,
                row.proposed_price_source_min,
                row.proposed_price_source_max,
                row.proposed_price_source_excluded,
                row.proposed_price_source_reference_id,
                row.proposed_price_source_reference_kind,
            ),
        )
    return QuoteLine(
        id=QuoteLineId(row.id),
        description=row.description,
        quantity=Quantity(row.quantity),
        unit_price=row.unit_price,
        price_source=_to_source(
            row.price_source,
            row.price_source_samples,
            row.price_source_min,
            row.price_source_max,
            row.price_source_excluded,
            row.price_source_reference_id,
            row.price_source_reference_kind,
        ),
        unit=row.unit,
        discount=None if row.discount_pct is None else Percentage(row.discount_pct),
        is_material=row.is_material,
        outside_works=row.outside_works,
        replaced_proposal=proposal,
    )
