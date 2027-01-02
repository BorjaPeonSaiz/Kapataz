"""Repositorios de datos maestros: profesional, clientes, catálogo y cobros.

Todos filtran por la cuenta fijada (``TenantScope``); RLS vuelve a hacerlo en
la base de datos (ADR-024).
"""

from collections.abc import Collection
from dataclasses import replace
from datetime import datetime

from sqlalchemy import String, cast, func, select, text, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.model import TenantId, UserId
from kapataz.domain.billing.ids import InvoiceId, PaymentId
from kapataz.domain.billing.numbering import Series
from kapataz.domain.billing.payment import Payment, PaymentKind, PaymentMethod
from kapataz.domain.catalog.concepts import DismissedSuggestion
from kapataz.domain.catalog.model import CatalogItem, CatalogItemId, CatalogItemOrigin
from kapataz.domain.customers.errors import DuplicateCustomerTaxIdError
from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.errors import DataModifiedError
from kapataz.domain.settings.iban import Iban
from kapataz.domain.settings.phone_number import PhoneNumber
from kapataz.domain.settings.professional import Professional
from kapataz.infrastructure.persistence.former_data_repository import SqlFormerDataRepository
from kapataz.infrastructure.persistence.like import LIKE_ESCAPE, escape_like
from kapataz.infrastructure.persistence.tables import (
    CatalogItemRow,
    CatalogSuggestionDismissalRow,
    CustomerRow,
    FormerPartyDataRow,
    PaymentRow,
    PaymentVoidRow,
    ProfessionalRow,
)
from kapataz.infrastructure.persistence.tenant_scope import TenantScope

_CUSTOMER_TAX_ID_CONSTRAINT = "uq_customers_tenant_id_tax_id"
# La v1 solo admite NIF español (§1.4).
_SPANISH_NIF_TYPE = "nif"
_SPAIN = "ES"


class SqlProfessionalRepository:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope
        self.former = SqlFormerDataRepository[TenantId](
            session, scope, FormerPartyDataRow.professional_id
        )

    async def get(self) -> Professional | None:
        row = await self._session.scalar(
            select(ProfessionalRow).where(ProfessionalRow.tenant_id == self._scope.tenant_id)
        )
        if row is None:
            return None
        return Professional(
            tenant_id=TenantId(row.tenant_id),
            name=row.name,
            tax_id=None if row.tax_id is None else TaxId(row.tax_id),
            address=row.address,
            updated_at=row.updated_at,
            trade_name=row.trade_name,
            phone=None if row.phone is None else PhoneNumber(row.phone),
            email=None if row.email is None else EmailAddress(row.email),
            iban=None if row.iban is None else Iban(row.iban),
            payment_days=row.payment_days,
            invoice_series=Series(row.invoice_series),
            lock_version=row.lock_version,
        )

    async def save(self, professional: Professional) -> Professional:
        self._scope.check(professional.tenant_id)
        values = {
            "name": professional.name,
            "tax_id": _stored(professional.tax_id),
            "address": professional.address,
            "updated_at": professional.updated_at,
            "trade_name": professional.trade_name,
            "phone": _stored(professional.phone),
            "email": _stored(professional.email),
            "iban": _stored(professional.iban),
            "payment_days": professional.payment_days,
            "invoice_series": professional.invoice_series.code,
            "lock_version": professional.lock_version + 1,
        }
        statement = pg_insert(ProfessionalRow).values(tenant_id=professional.tenant_id, **values)
        # El WHERE es el bloqueo optimista: con otro lock_version no escribe ni devuelve nada.
        lock_version = await self._session.scalar(
            statement.on_conflict_do_update(
                index_elements=["tenant_id"],
                set_=values,
                where=ProfessionalRow.lock_version == professional.lock_version,
            ).returning(ProfessionalRow.lock_version)
        )
        if lock_version is None:
            raise DataModifiedError("Los datos del profesional han cambiado desde que se leyeron.")
        return replace(professional, lock_version=lock_version)


def _stored(value: TaxId | PhoneNumber | EmailAddress | Iban | None) -> str | None:
    """Columna de un objeto de valor opcional: su ``str`` es la forma normalizada."""
    return None if value is None else str(value)


class SqlCustomerRepository:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope
        self.former = SqlFormerDataRepository[CustomerId](
            session, scope, FormerPartyDataRow.customer_id
        )

    async def add(self, customer: Customer) -> None:
        self._scope.check(customer.tenant_id)
        self._session.add(
            CustomerRow(
                id=customer.id,
                tenant_id=customer.tenant_id,
                created_at=customer.created_at,
                lock_version=customer.lock_version,
                **_editable_customer_values(customer),
            )
        )
        try:
            await self._session.flush()
        except IntegrityError as error:
            _raise_duplicate_tax_id(error)
            raise

    async def save(self, customer: Customer) -> Customer:
        self._scope.check(customer.tenant_id)
        try:
            lock_version = await self._session.scalar(
                update(CustomerRow)
                .where(
                    CustomerRow.tenant_id == self._scope.tenant_id,
                    CustomerRow.id == customer.id,
                    CustomerRow.lock_version == customer.lock_version,
                )
                .values(
                    lock_version=CustomerRow.lock_version + 1, **_editable_customer_values(customer)
                )
                .returning(CustomerRow.lock_version)
                .execution_options(synchronize_session=False)
            )
        except IntegrityError as error:
            _raise_duplicate_tax_id(error)
            raise
        if lock_version is None:
            raise DataModifiedError("El cliente ha cambiado desde que se leyó.")
        return replace(customer, lock_version=lock_version)

    async def get(self, customer_id: CustomerId) -> Customer | None:
        row = await self._session.scalar(
            select(CustomerRow).where(
                CustomerRow.tenant_id == self._scope.tenant_id, CustomerRow.id == customer_id
            )
        )
        return None if row is None else _to_customer(row)

    async def get_by_tax_id(self, tax_id: TaxId) -> Customer | None:
        # uq_customers_tenant_id_tax_id hace de índice (RF-IN-08).
        row = await self._session.scalar(
            select(CustomerRow).where(
                CustomerRow.tenant_id == self._scope.tenant_id, CustomerRow.tax_id == str(tax_id)
            )
        )
        return None if row is None else _to_customer(row)

    async def find_similar_by_name(
        self, name: str, *, min_similarity: float, limit: int
    ) -> tuple[Customer, ...]:
        if not 0 < min_similarity <= 1 or limit < 1:
            msg = "La similitud mínima va de 0 a 1 y se pide al menos un candidato."
            raise ValueError(msg)
        # El operador % de pg_trgm usa el índice GIN ix_customers_name_trgm con
        # el umbral de la transacción (SET LOCAL): la búsqueda no recorre la
        # tabla entera. El orden, del más parecido al menos.
        await self._session.execute(
            text("SELECT set_config('pg_trgm.similarity_threshold', :threshold, true)"),
            {"threshold": str(min_similarity)},
        )
        key = func.customer_name_key(CustomerRow.name)
        wanted = func.customer_name_key(cast(name, String))
        rows = await self._session.scalars(
            select(CustomerRow)
            .where(CustomerRow.tenant_id == self._scope.tenant_id, key.op("%")(wanted))
            .order_by(func.similarity(key, wanted).desc(), CustomerRow.created_at, CustomerRow.id)
            .limit(limit)
        )
        return tuple(_to_customer(row) for row in rows)

    async def list_all(self, *, limit: int) -> tuple[Customer, ...]:
        if limit < 1:
            msg = "Se pide al menos un cliente."
            raise ValueError(msg)
        rows = await self._session.scalars(
            select(CustomerRow)
            .where(CustomerRow.tenant_id == self._scope.tenant_id)
            .order_by(CustomerRow.created_at, CustomerRow.id)
            .limit(limit)
        )
        return tuple(_to_customer(row) for row in rows)

    async def search(self, text: str | None, *, limit: int) -> tuple[Customer, ...]:
        if limit < 1:
            msg = "Se pide al menos un cliente."
            raise ValueError(msg)
        query = select(CustomerRow).where(CustomerRow.tenant_id == self._scope.tenant_id)
        if text:
            # LIKE con comodines a los dos lados usa el índice GIN de trigramas
            # ix_customers_name_trgm sobre customer_name_key(name).
            pattern = func.concat("%", func.customer_name_key(cast(escape_like(text), String)), "%")
            query = query.where(
                func.customer_name_key(CustomerRow.name).like(pattern, escape=LIKE_ESCAPE)
            )
        rows = await self._session.scalars(
            query.order_by(func.customer_name_key(CustomerRow.name), CustomerRow.id).limit(limit)
        )
        return tuple(_to_customer(row) for row in rows)


def _editable_customer_values(customer: Customer) -> dict[str, str | None]:
    has_tax_id = customer.tax_id is not None
    return {
        "name": customer.name,
        "tax_id": _stored(customer.tax_id),
        "tax_id_type": _SPANISH_NIF_TYPE if has_tax_id else None,
        "tax_id_country": _SPAIN if has_tax_id else None,
        "address": customer.address,
    }


def _raise_duplicate_tax_id(error: IntegrityError) -> None:
    if _CUSTOMER_TAX_ID_CONSTRAINT in str(error.orig):
        raise DuplicateCustomerTaxIdError("Ya hay un cliente con ese NIF.") from None


def _to_customer(row: CustomerRow) -> Customer:
    return Customer(
        id=CustomerId(row.id),
        tenant_id=TenantId(row.tenant_id),
        name=row.name,
        tax_id=None if row.tax_id is None else TaxId(row.tax_id),
        address=row.address,
        created_at=row.created_at,
        lock_version=row.lock_version,
    )


class SqlCatalogRepository:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def add(self, item: CatalogItem) -> None:
        self._scope.check(item.tenant_id)
        self._session.add(
            CatalogItemRow(
                id=item.id,
                tenant_id=item.tenant_id,
                concept=item.concept,
                unit=item.unit,
                reference_price=item.reference_price,
                origin=item.origin.value,
                is_material=item.is_material,
                created_at=item.created_at,
                archived_at=item.archived_at,
            )
        )
        await self._session.flush()

    async def get(self, item_id: CatalogItemId) -> CatalogItem | None:
        row = await self._session.scalar(
            select(CatalogItemRow)
            .where(CatalogItemRow.tenant_id == self._scope.tenant_id, CatalogItemRow.id == item_id)
            .execution_options(populate_existing=True)
        )
        return None if row is None else _to_catalog_item(row)

    async def save(self, item: CatalogItem) -> None:
        self._scope.check(item.tenant_id)
        await self._session.execute(
            update(CatalogItemRow)
            .where(CatalogItemRow.tenant_id == item.tenant_id, CatalogItemRow.id == item.id)
            .values(
                concept=item.concept,
                unit=item.unit,
                reference_price=item.reference_price,
                is_material=item.is_material,
                archived_at=item.archived_at,
            )
            .execution_options(synchronize_session=False)
        )

    async def list_items(
        self, *, archived: bool, search: str | None, limit: int
    ) -> tuple[CatalogItem, ...]:
        if limit < 1:
            msg = "Se pide al menos un concepto."
            raise ValueError(msg)
        # ix_catalog_items_tenant_id: el catálogo de una cuenta son decenas o
        # cientos de conceptos; el filtro y el orden van sobre esas filas.
        query = select(CatalogItemRow).where(
            CatalogItemRow.tenant_id == self._scope.tenant_id,
            CatalogItemRow.archived_at.is_not(None)
            if archived
            else CatalogItemRow.archived_at.is_(None),
        )
        if search:
            pattern = func.concat(
                "%", func.customer_name_key(cast(escape_like(search), String)), "%"
            )
            query = query.where(
                func.customer_name_key(CatalogItemRow.concept).like(pattern, escape=LIKE_ESCAPE)
            )
        rows = await self._session.scalars(
            query.order_by(func.lower(CatalogItemRow.concept), CatalogItemRow.id)
            .limit(limit)
            .execution_options(populate_existing=True)
        )
        return tuple(_to_catalog_item(row) for row in rows)

    async def active_with_concept(self, concept: str) -> tuple[CatalogItem, ...]:
        rows = await self._session.scalars(
            select(CatalogItemRow)
            .where(
                CatalogItemRow.tenant_id == self._scope.tenant_id,
                CatalogItemRow.archived_at.is_(None),
                func.lower(CatalogItemRow.concept) == func.lower(cast(concept, String)),
            )
            .order_by(CatalogItemRow.created_at, CatalogItemRow.id)
        )
        return tuple(_to_catalog_item(row) for row in rows)

    async def dismiss_suggestion(
        self, tenant_id: TenantId, suggestion: DismissedSuggestion, *, at: datetime
    ) -> None:
        self._scope.check(tenant_id)
        await self._session.execute(
            pg_insert(CatalogSuggestionDismissalRow)
            .values(
                tenant_id=tenant_id,
                concept_key=suggestion.concept_key,
                unit_key=suggestion.unit or "",
                dismissed_at=at,
            )
            .on_conflict_do_nothing()
        )

    async def dismissed_suggestions(self, *, limit: int) -> tuple[DismissedSuggestion, ...]:
        if limit < 1:
            msg = "Se pide al menos una sugerencia."
            raise ValueError(msg)
        # La clave primaria empieza por la cuenta: hace de índice.
        row = CatalogSuggestionDismissalRow
        rows = await self._session.scalars(
            select(row)
            .where(row.tenant_id == self._scope.tenant_id)
            .order_by(row.dismissed_at.desc(), row.concept_key, row.unit_key)
            .limit(limit)
        )
        return tuple(
            DismissedSuggestion(concept_key=found.concept_key, unit=found.unit_key or None)
            for found in rows
        )


def _to_catalog_item(row: CatalogItemRow) -> CatalogItem:
    return CatalogItem(
        id=CatalogItemId(row.id),
        tenant_id=TenantId(row.tenant_id),
        concept=row.concept,
        unit=row.unit,
        reference_price=row.reference_price,
        origin=CatalogItemOrigin(row.origin),
        is_material=row.is_material,
        created_at=row.created_at,
        archived_at=row.archived_at,
    )


class SqlPaymentRepository:
    def __init__(self, session: AsyncSession, scope: TenantScope) -> None:
        self._session = session
        self._scope = scope

    async def add(self, payment: Payment) -> None:
        self._scope.check(payment.tenant_id)
        self._session.add(
            PaymentRow(
                id=payment.id,
                tenant_id=payment.tenant_id,
                invoice_id=payment.invoice_id,
                amount=payment.amount,
                paid_at=payment.paid_at,
                method=payment.method.value,
                created_at=payment.created_at,
                kind=payment.kind.value,
            )
        )
        await self._session.flush()

    async def void(self, payment_id: PaymentId, user_id: UserId, at: datetime) -> None:
        self._session.add(
            PaymentVoidRow(
                payment_id=payment_id,
                tenant_id=self._scope.tenant_id,
                user_id=user_id,
                voided_at=at,
            )
        )
        await self._session.flush()

    async def list_for(self, invoice_ids: Collection[InvoiceId]) -> tuple[Payment, ...]:
        rows = await self._session.execute(
            select(PaymentRow, PaymentVoidRow.voided_at)
            .outerjoin(
                PaymentVoidRow,
                (PaymentVoidRow.tenant_id == PaymentRow.tenant_id)
                & (PaymentVoidRow.payment_id == PaymentRow.id),
            )
            .where(
                PaymentRow.tenant_id == self._scope.tenant_id,
                PaymentRow.invoice_id.in_(list(invoice_ids)),
            )
            .order_by(PaymentRow.paid_at, PaymentRow.created_at, PaymentRow.id)
        )
        return tuple(
            Payment(
                id=PaymentId(row.id),
                tenant_id=TenantId(row.tenant_id),
                invoice_id=InvoiceId(row.invoice_id),
                amount=row.amount,
                paid_at=row.paid_at,
                method=PaymentMethod(row.method),
                created_at=row.created_at,
                kind=PaymentKind(row.kind),
                voided_at=voided_at,
            )
            for row, voided_at in rows
        )
