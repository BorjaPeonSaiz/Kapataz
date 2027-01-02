"""Corregir, fusionar y borrar proveedores (RF-CM-02, S9b-21, ``docs/11`` §6.3).

Cada caso corre con el doble en memoria y con PostgreSQL y el rol de la app, que
tienen que hacer lo mismo (M-08). Las carreras con una aprobación, solo con
PostgreSQL: las corta el bloqueo de la fila del proveedor.
"""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy.exc import IntegrityError

from kapataz.application.use_cases.documents.approve_document import ApproveDocument
from kapataz.application.use_cases.documents.common import SupplierNotFoundError
from kapataz.application.use_cases.purchases.manage_suppliers import (
    AbsorbedSupplierNotFoundError,
    DeleteSupplier,
    GetSupplier,
    MergeSuppliers,
    UpdateSupplier,
)
from kapataz.domain.accounts.errors import SubscriptionInactiveError
from kapataz.domain.errors import DataModifiedError
from kapataz.domain.purchases.errors import (
    DuplicateSupplierTaxIdError,
    InvalidSupplierMergeError,
    SupplierWithPurchasesError,
)
from kapataz.domain.purchases.supplier import SupplierTaxId
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from tests.billing_support import SEED_AT, create_account
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.integration.conftest import OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.purchases_support import add_supplier, buy, in_tenant, reviewed
from tests.unit.domain.document_factories import SUPPLIER_NIF

pytestmark = pytest.mark.req("RF-CM-02")

FRENCH = "FR12345678901"
DAY = date(2026, 11, 3)
MAX_WAIT_S = 20


@pytest.fixture(params=["memoria", "postgresql"])
def factory(request):
    if request.param == "memoria":
        return MemoryUnitOfWorkFactory()
    return request.getfixturevalue("app_factory")


@pytest.fixture
def tenant_id(factory):
    return asyncio.run(create_account(factory))


def _get(factory, tenant_id, supplier_id):
    return asyncio.run(GetSupplier(factory).execute(tenant_id, supplier_id))


def _update(factory, supplier, subscriptions=None, **changes):
    values = {
        "name": supplier.name,
        "tax_id": supplier.tax_id,
        "address": supplier.address,
        "lock_version": supplier.lock_version,
        **changes,
    }
    use_case = UpdateSupplier(factory, subscriptions or FakeSubscriptions())
    return asyncio.run(use_case.execute(supplier.tenant_id, supplier.id, **values))


def _merge(factory, kept, absorbed, *, tenant_id=None, subscriptions=None):
    use_case = MergeSuppliers(factory, subscriptions or FakeSubscriptions())
    return asyncio.run(
        use_case.execute(
            tenant_id or kept.tenant_id,
            kept.id,
            absorbed.id,
            lock_version=kept.lock_version,
            absorbed_lock_version=absorbed.lock_version,
        )
    )


def _delete(factory, supplier, *, tenant_id=None, subscriptions=None):
    use_case = DeleteSupplier(factory, subscriptions or FakeSubscriptions())
    return asyncio.run(
        use_case.execute(
            tenant_id or supplier.tenant_id, supplier.id, lock_version=supplier.lock_version
        )
    )


def _everyone(factory, tenant_id):
    return in_tenant(factory, tenant_id, lambda uow: uow.suppliers.list_all(limit=10))


# ---------------------------------------------------------------- corregir


def test_corregir_la_ficha_guarda_los_tres_datos_y_sube_la_version(factory, tenant_id):
    supplier = add_supplier(factory, tenant_id, "Suministros Perez", SUPPLIER_NIF)
    buy(factory, supplier, "F-1", DAY)

    saved = _update(
        factory,
        supplier,
        name="Suministros Pérez",
        tax_id=SupplierTaxId(FRENCH),
        address="Calle Mayor 1",
    )

    assert saved == _get(factory, tenant_id, supplier.id)
    assert (saved.supplier, saved.purchase_count) == (
        replace(
            supplier,
            name="Suministros Pérez",
            tax_id=SupplierTaxId(FRENCH),
            address="Calle Mayor 1",
            lock_version=1,
        ),
        1,
    )
    # Y se pueden quitar los dos opcionales.
    emptied = _update(factory, saved.supplier, tax_id=None, address=None).supplier
    assert (emptied.tax_id, emptied.address) == (None, None)


def test_una_copia_antigua_o_un_nif_repetido_no_se_guardan(factory, tenant_id):
    supplier = add_supplier(factory, tenant_id, tax_id=SUPPLIER_NIF)
    other = add_supplier(factory, tenant_id, "Otro", FRENCH)
    saved = _update(factory, supplier, address="Calle Mayor 1").supplier

    with pytest.raises(DataModifiedError):
        _update(factory, supplier, name="Tarde")
    with pytest.raises(DuplicateSupplierTaxIdError):
        _update(factory, other, tax_id=supplier.tax_id)

    assert _get(factory, tenant_id, supplier.id).supplier == saved
    assert _get(factory, tenant_id, other.id).supplier == other


def test_el_repositorio_tambien_rechaza_una_copia_antigua(factory, tenant_id):
    """Lo que corta a dos peticiones que leyeron la misma versión antes de guardar."""
    supplier = add_supplier(factory, tenant_id)
    in_tenant(factory, tenant_id, lambda uow: uow.suppliers.save(supplier))
    with pytest.raises(DataModifiedError):
        in_tenant(factory, tenant_id, lambda uow: uow.suppliers.save(supplier))


# ---------------------------------------------------------------- fusionar


@pytest.mark.req("RN-16")
def test_fusionar_mueve_las_compras_y_borra_el_otro(factory, tenant_id):
    kept = add_supplier(factory, tenant_id, "Suministros Pérez", SUPPLIER_NIF)
    absorbed = add_supplier(factory, tenant_id, "Sum. Pérez", FRENCH)
    buy(factory, kept, "F-1", DAY)
    moved = [buy(factory, absorbed, number, DAY) for number in ("F-2", "F-3")]

    async def totals(uow):
        return (
            await uow.purchases.totals(supplier_id=None, period=None),
            await uow.purchases.totals(supplier_id=kept.id, period=None),
        )

    everything, _ = in_tenant(factory, tenant_id, totals)
    merged = _merge(factory, kept, absorbed)

    # Con los dos datos puestos, el que se queda no cambia los suyos.
    assert merged.supplier == replace(kept, lock_version=1)
    assert merged.purchase_count == 3
    assert _everyone(factory, tenant_id) == (merged.supplier,)
    # La compra es la misma, con otro proveedor, y el total comprado no cambia.
    for purchase in moved:
        found = in_tenant(
            factory,
            tenant_id,
            lambda uow, p=purchase: uow.purchases.get_for_document(p.source_document_id),
        )
        assert found == replace(purchase, supplier_id=kept.id)
    assert in_tenant(factory, tenant_id, totals) == (everything, everything)


def test_el_que_se_queda_toma_el_nif_y_el_domicilio_que_le_faltan(factory, tenant_id):
    kept = add_supplier(factory, tenant_id, "Suministros Pérez")
    absorbed = add_supplier(factory, tenant_id, "Sum. Pérez", SUPPLIER_NIF)
    absorbed = _update(factory, absorbed, address="Calle Mayor 1").supplier

    merged = _merge(factory, kept, absorbed).supplier

    assert merged == replace(kept, tax_id=absorbed.tax_id, address=absorbed.address, lock_version=1)


def test_una_fusion_que_no_vale_no_cambia_nada(factory, tenant_id):
    kept = add_supplier(factory, tenant_id, "Uno")
    absorbed = add_supplier(factory, tenant_id, "Dos")
    purchase = buy(factory, absorbed, "F-1", DAY)
    missing = replace(absorbed, id=uuid4())
    before = set(_everyone(factory, tenant_id))

    for target, other, error in (
        (kept, kept, InvalidSupplierMergeError),
        (missing, absorbed, SupplierNotFoundError),
        (kept, missing, AbsorbedSupplierNotFoundError),
        (replace(kept, lock_version=1), absorbed, DataModifiedError),
        (kept, replace(absorbed, lock_version=1), DataModifiedError),
    ):
        with pytest.raises(error):
            _merge(factory, target, other)

    assert set(_everyone(factory, tenant_id)) == before
    assert _get(factory, tenant_id, purchase.supplier_id).purchase_count == 1


# ---------------------------------------------------------------- borrar


def test_solo_se_borra_un_proveedor_sin_compras(factory, tenant_id):
    bought = add_supplier(factory, tenant_id, "Con compras")
    unused = add_supplier(factory, tenant_id, "Sin compras")
    buy(factory, bought, "F-1", DAY)

    with pytest.raises(SupplierWithPurchasesError):
        _delete(factory, bought)
    with pytest.raises(DataModifiedError):
        _delete(factory, replace(unused, lock_version=1))
    _delete(factory, unused)

    assert _everyone(factory, tenant_id) == (bought,)
    with pytest.raises(SupplierNotFoundError):
        _delete(factory, unused)


# ---------------------------------------------------------------- cuenta y suscripción


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_desde_otra_cuenta_el_proveedor_no_existe(factory, tenant_id):
    theirs = add_supplier(factory, tenant_id, tax_id=SUPPLIER_NIF)
    other = asyncio.run(create_account(factory))
    mine = add_supplier(factory, other, "Mío")
    intruder = replace(theirs, tenant_id=other)

    for action in (
        lambda: _get(factory, other, theirs.id),
        lambda: _update(factory, intruder, name="Robado"),
        lambda: _delete(factory, theirs, tenant_id=other),
        lambda: _merge(factory, theirs, mine, tenant_id=other),
        lambda: _merge(factory, mine, theirs, tenant_id=other),
    ):
        with pytest.raises(SupplierNotFoundError):
            action()

    assert _everyone(factory, tenant_id) == (theirs,)
    assert _everyone(factory, other) == (mine,)


@pytest.mark.req("RN-12")
def test_sin_suscripcion_se_ve_la_ficha_pero_no_se_cambia(factory, tenant_id):
    supplier = add_supplier(factory, tenant_id, "Uno")
    other = add_supplier(factory, tenant_id, "Dos")
    subscriptions = FakeSubscriptions()
    subscriptions.deactivate(tenant_id)

    for action in (
        lambda: _update(factory, supplier, subscriptions, name="Otro"),
        lambda: _merge(factory, supplier, other, subscriptions=subscriptions),
        lambda: _delete(factory, supplier, subscriptions=subscriptions),
    ):
        with pytest.raises(SubscriptionInactiveError):
            action()

    assert _get(factory, tenant_id, supplier.id).supplier == supplier


# ---------------------------------------------------------------- PostgreSQL


def test_la_base_de_datos_impide_borrar_con_compras(app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    supplier = add_supplier(app_factory, tenant_id)
    buy(app_factory, supplier, "F-1", DAY)

    with pytest.raises(IntegrityError, match="fk_purchase_documents_supplier"):
        in_tenant(app_factory, tenant_id, lambda uow: uow.suppliers.delete(supplier.id))


def _approval(factory, tenant_id, document_id):
    use_case = ApproveDocument(factory, FrozenClock(SEED_AT), FakeSubscriptions())
    return use_case.execute(tenant_id, document_id)


@pytest.mark.parametrize("action", ["fusionar", "borrar"])
def test_aprobar_con_un_proveedor_que_desaparece_a_la_vez_pide_repetir(
    app_factory, database, action
):
    """La aprobación ya ha elegido el proveedor cuando otra petición lo quita."""
    tenant_id = asyncio.run(create_account(app_factory))
    kept = add_supplier(app_factory, tenant_id, "Uno", FRENCH)
    chosen = add_supplier(app_factory, tenant_id, "Dos", SUPPLIER_NIF)
    document = reviewed(app_factory, tenant_id)

    async def vanish():
        if action == "borrar":
            use_case = DeleteSupplier(app_factory, FakeSubscriptions())
            await use_case.execute(tenant_id, chosen.id, lock_version=0)
        else:
            merge = MergeSuppliers(app_factory, FakeSubscriptions())
            await merge.execute(
                tenant_id, kept.id, chosen.id, lock_version=0, absorbed_lock_version=0
            )

    @asynccontextmanager
    async def vanishing_after_reading():
        async with app_factory() as uow:
            read = uow.suppliers.get_by_tax_id

            async def read_and_vanish(tax_id):
                found = await read(tax_id)
                await vanish()
                return found

            uow.suppliers.get_by_tax_id = read_and_vanish
            yield uow

    async def race():
        async with asyncio.timeout(MAX_WAIT_S):
            await _approval(vanishing_after_reading, tenant_id, document.id)

    with pytest.raises(DataModifiedError):
        asyncio.run(race())
    status = "SELECT status FROM source_documents WHERE id = :id"
    assert run_sql(database, OWNER_ROLE, status, {"id": document.id}) != [("approved",)]

    # Al repetir se crea el proveedor: nadie tiene ya el NIF que trae el documento.
    asyncio.run(_approval(app_factory, tenant_id, document.id))
    assert len(_everyone(app_factory, tenant_id)) == 2


def test_fusionar_los_dos_a_la_vez_en_sentidos_contrarios_no_se_bloquea(app_factory):
    """Gana una; la otra espera y encuentra que ya no están los dos."""
    tenant_id = asyncio.run(create_account(app_factory))
    one = add_supplier(app_factory, tenant_id, "Uno")
    two = add_supplier(app_factory, tenant_id, "Dos")
    both_locking = asyncio.Barrier(2)

    @asynccontextmanager
    async def locking_together():
        async with app_factory() as uow:
            lock = uow.suppliers.get_for_update
            first = True

            async def lock_when_both_are_ready(supplier_id):
                nonlocal first
                if first:
                    first = False
                    await both_locking.wait()
                return await lock(supplier_id)

            uow.suppliers.get_for_update = lock_when_both_are_ready
            yield uow

    async def race():
        merge = MergeSuppliers(locking_together, FakeSubscriptions())
        versions = {"lock_version": 0, "absorbed_lock_version": 0}
        async with asyncio.timeout(MAX_WAIT_S):
            return await asyncio.gather(
                merge.execute(tenant_id, one.id, two.id, **versions),
                merge.execute(tenant_id, two.id, one.id, **versions),
                return_exceptions=True,
            )

    outcomes = asyncio.run(race())

    assert sum(isinstance(outcome, SupplierNotFoundError) for outcome in outcomes) == 1, outcomes
    assert len(_everyone(app_factory, tenant_id)) == 1


@pytest.mark.parametrize("action", ["fusionar", "borrar"])
def test_fusionar_y_borrar_esperan_a_la_compra_que_se_esta_aprobando(app_factory, database, action):
    """La compra ya está escrita, sin confirmar: no se queda sin proveedor ni se pierde."""
    tenant_id = asyncio.run(create_account(app_factory))
    kept = add_supplier(app_factory, tenant_id, "Uno", FRENCH)
    chosen = add_supplier(app_factory, tenant_id, "Dos", SUPPLIER_NIF)
    document = reviewed(app_factory, tenant_id)
    waiting = (
        "SELECT count(*) FROM pg_locks JOIN pg_stat_activity USING (pid)"
        " WHERE NOT granted AND datname = current_database()"
    )
    others = []

    def change():
        if action == "borrar":
            use_case = DeleteSupplier(app_factory, FakeSubscriptions())
            return use_case.execute(tenant_id, chosen.id, lock_version=0)
        merge = MergeSuppliers(app_factory, FakeSubscriptions())
        return merge.execute(tenant_id, kept.id, chosen.id, lock_version=0, absorbed_lock_version=0)

    @asynccontextmanager
    async def pausing_before_commit():
        async with app_factory() as uow:
            commit = uow.commit

            async def commit_when_the_other_waits():
                others.append(asyncio.create_task(change()))
                while await asyncio.to_thread(run_sql, database, OWNER_ROLE, waiting) == [(0,)]:
                    assert not others[0].done(), "No ha esperado a la aprobación."
                await commit()

            uow.commit = commit_when_the_other_waits
            yield uow

    async def race():
        async with asyncio.timeout(MAX_WAIT_S):
            await _approval(pausing_before_commit, tenant_id, document.id)
            return (await asyncio.gather(*others, return_exceptions=True))[0]

    outcome = asyncio.run(race())

    if action == "borrar":
        assert isinstance(outcome, SupplierWithPurchasesError)
        assert _get(app_factory, tenant_id, chosen.id).purchase_count == 1
    else:
        assert outcome.purchase_count == 1
        assert _get(app_factory, tenant_id, kept.id).purchase_count == 1
