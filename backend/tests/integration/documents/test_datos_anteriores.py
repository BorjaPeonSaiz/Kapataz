"""Los datos anteriores de la cuenta se siguen ocultando a Claude (S10-54, RN-11).

Cada caso corre con el doble en memoria y con PostgreSQL y el rol de la app (M-08).
"""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from uuid import uuid4

import pytest

from kapataz.application.interpretation.account_dictionary import UnitOfWorkAccountDictionary
from kapataz.application.ports.pseudonymizer import AliasTable
from kapataz.application.use_cases.admin.forget_former_data import ForgetFormerData, ForgottenData
from kapataz.application.use_cases.customers.update_customer import UpdateCustomer
from kapataz.application.use_cases.professional.save_professional import (
    ProfessionalData,
    SaveProfessional,
)
from kapataz.application.use_cases.purchases.manage_suppliers import (
    DeleteSupplier,
    MergeSuppliers,
    UpdateSupplier,
)
from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.billing.numbering import Series
from kapataz.domain.errors import DataModifiedError
from kapataz.domain.former_data import FormerDataKind, FormerDatum
from kapataz.domain.purchases.supplier import SupplierTaxId
from kapataz.domain.settings.iban import Iban
from kapataz.domain.settings.phone_number import PhoneNumber
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.payments.fake_subscriptions import FakeSubscriptions
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from tests.billing_support import (
    ISSUER_ADDRESS,
    ISSUER_TAX_ID,
    SEED_AT,
    add_customer,
    create_account,
)
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.persistence.sql_support import run_transaction
from tests.integration.plans import query_plan
from tests.purchases_support import add_supplier, in_tenant

pytestmark = [pytest.mark.req("RN-11"), pytest.mark.req("RNF-17")]

# De fuera de la UE: ningún patrón lo reconoce, solo el diccionario (R-17).
BRITISH = "GB123456789"
MAX_WAIT_S = 20
MY_DATA = ProfessionalData(
    name="Marta Ejemplo Prueba",
    trade_name="Electricidad Ejemplo",
    tax_id=ISSUER_TAX_ID,
    address="Calle Falsa 123, 39001 Santander",
    phone=PhoneNumber.parse("612 34 56 78"),
    email=EmailAddress.parse("taller@correo.example"),
    iban=Iban.parse("ES9121000418450200051332"),
    payment_days=30,
    invoice_series=Series.invoices(),
)


@pytest.fixture(params=["memoria", "postgresql"])
def factory(request):
    if request.param == "memoria":
        return MemoryUnitOfWorkFactory()
    return request.getfixturevalue("app_factory")


@pytest.fixture
def tenant_id(factory):
    return asyncio.run(create_account(factory))


def _update_supplier(factory, supplier, **changes):
    edited = replace(supplier, **changes)
    use_case = UpdateSupplier(factory, FakeSubscriptions())
    return asyncio.run(
        use_case.execute(
            supplier.tenant_id,
            supplier.id,
            name=edited.name,
            tax_id=edited.tax_id,
            address=edited.address,
            lock_version=edited.lock_version,
        )
    ).supplier


def _merge(factory, kept, absorbed):
    return asyncio.run(
        MergeSuppliers(factory, FakeSubscriptions()).execute(
            kept.tenant_id,
            kept.id,
            absorbed.id,
            lock_version=kept.lock_version,
            absorbed_lock_version=absorbed.lock_version,
        )
    ).supplier


def _save_mine(factory, tenant_id, lock_version, **changes):
    """Guarda «Mis datos» y devuelve el ``lock_version`` nuevo. La cuenta nace con el 1."""
    save = SaveProfessional(factory, FrozenClock(SEED_AT), FakeSubscriptions())
    data = replace(MY_DATA, **changes)
    view = asyncio.run(save.execute(tenant_id, data, lock_version=lock_version))
    assert view.professional is not None
    return view.professional.lock_version


def _forget(factory, tenant_id, written):
    return asyncio.run(ForgetFormerData(factory).execute(tenant_id, written))


def _sent(factory, tenant_id, text, **limits):
    """Lo que llegaría a Claude, sin reconocimiento de nombres: solo diccionario y patrones."""
    dictionary = asyncio.run(UnitOfWorkAccountDictionary(factory, **limits).for_tenant(tenant_id))
    aliases = AliasTable()
    sent = asyncio.run(
        FakePseudonymizer().pseudonymize(text, dictionary=dictionary, aliases=aliases)
    ).text
    assert aliases.restore(sent) == text
    return sent


def _former(factory, tenant_id, side, limit=None):
    return in_tenant(factory, tenant_id, lambda uow: getattr(uow, side).former.recent(limit=limit))


def test_lo_que_tenia_un_cliente_sigue_tapado_al_corregirlo(factory, tenant_id):
    customer_id = asyncio.run(add_customer(factory, tenant_id))
    before = in_tenant(factory, tenant_id, lambda uow: uow.customers.get(customer_id))
    text = f"Obra de {before.name}, NIF {before.tax_id}, en {before.address}."
    use_case = UpdateCustomer(factory, FakeSubscriptions())
    asyncio.run(
        use_case.execute(
            tenant_id,
            customer_id,
            name="Renombrado Del Todo",
            tax_id=None,
            address=None,
            lock_version=before.lock_version,
        )
    )

    sent = _sent(factory, tenant_id, text)

    for value in (before.name, str(before.tax_id), before.address):
        assert value not in sent


def test_lo_que_tenia_un_proveedor_sigue_tapado_tras_varias_correcciones(factory, tenant_id):
    supplier = add_supplier(factory, tenant_id, "Ferralla Trasmiera", BRITISH)
    second = _update_supplier(factory, supplier, name="Ferrallas Trasmera", tax_id=None)
    _update_supplier(factory, second, name="Hierros Cantabria")

    sent = _sent(
        factory, tenant_id, f"Ferralla Trasmiera ({BRITISH}), Ferrallas Trasmera, Hierros Cantabria"
    )

    assert sent.count("[PROVEEDOR_") == 3
    assert BRITISH not in sent
    assert "Ferralla" not in sent


@pytest.mark.req("RF-CF-01")
def test_lo_que_tenia_el_profesional_sigue_tapado_al_cambiarlo(factory, tenant_id):
    version = _save_mine(factory, tenant_id, 1)
    _save_mine(
        factory,
        tenant_id,
        version,
        name="Renombrada Del Todo",
        trade_name=None,
        tax_id=None,
        address=None,
        phone=None,
        email=None,
        iban=None,
    )
    printed = {
        "PROFESIONAL": ("Marta Ejemplo Prueba", "Electricidad Ejemplo", "Renombrada Del Todo"),
        "NIF": (str(ISSUER_TAX_ID),),
        "DIRECCION": ("Calle Falsa 123, 39001 Santander",),
        "TELEFONO": ("612 34 56 78",),
        "EMAIL": ("taller@correo.example",),
        "IBAN": ("ES91 2100 0418 4502 0005 1332",),
    }

    dictionary = asyncio.run(UnitOfWorkAccountDictionary(factory).for_tenant(tenant_id))

    for kind, values in printed.items():
        for value in values:
            text = f"Datos: {value}."
            sent = asyncio.run(
                FakePseudonymizer().pseudonymize(text, dictionary=dictionary, aliases=AliasTable())
            ).text
            assert sent == f"Datos: [{kind}_1]."
    # Salvo los nombres, los patrones también los verían: que los lleve el diccionario.
    mine = [party for party in dictionary.parties if party.former]
    assert {
        value
        for party in mine
        for values in (party.tax_ids, party.addresses, party.phones, party.emails, party.ibans)
        for value in values
    } == {
        str(ISSUER_TAX_ID),
        ISSUER_ADDRESS,
        "Calle Falsa 123, 39001 Santander",
        "+34612345678",
        "taller@correo.example",
        "ES9121000418450200051332",
    }


@pytest.mark.req("RF-CF-01")
def test_guardar_mis_datos_sin_cambiarlos_no_guarda_nada_anterior(factory, tenant_id):
    version = _save_mine(factory, tenant_id, 1)
    before = _former(factory, tenant_id, "professional")

    _save_mine(factory, tenant_id, version, payment_days=15)

    assert _former(factory, tenant_id, "professional") == before


@pytest.mark.req("RF-CF-01")
def test_un_conflicto_en_mis_datos_no_guarda_nada_anterior(factory, tenant_id):
    with pytest.raises(DataModifiedError):
        _save_mine(factory, tenant_id, 7)

    assert _former(factory, tenant_id, "professional") == ()


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_los_del_profesional_de_otra_cuenta_ni_se_leen_ni_se_quitan(factory, tenant_id):
    other = asyncio.run(create_account(factory))
    version = _save_mine(factory, other, 1)
    _save_mine(factory, other, version, trade_name=None)

    assert _former(factory, tenant_id, "professional") == ()
    assert "Electricidad" in _sent(factory, tenant_id, "Electricidad Ejemplo")
    assert _forget(factory, tenant_id, "Electricidad Ejemplo") == ForgottenData()
    assert FormerDatum(FormerDataKind.NAME, "Electricidad Ejemplo") in _former(
        factory, other, "professional"
    )


@pytest.mark.req("RNF-01")
def test_se_quita_uno_del_profesional_cuando_ya_no_esta_en_mis_datos(factory, tenant_id):
    version = _save_mine(factory, tenant_id, 1)
    before = len(_former(factory, tenant_id, "professional"))
    for written in ("electricidad ejemplo", "612-345-678", "es91 2100 0418 4502 0005 1332"):
        assert _forget(factory, tenant_id, written) == ForgottenData(still_registered=True)

    _save_mine(factory, tenant_id, version, phone=None, email=None)

    assert _forget(factory, tenant_id, "612-345-678") == ForgottenData(rows=1, left=before + 1)
    assert FormerDatum(FormerDataKind.EMAIL, "taller@correo.example") in _former(
        factory, tenant_id, "professional"
    )


def test_cabe_el_email_mas_largo(factory, tenant_id):
    longest = EmailAddress.parse("a" * (254 - len("@correo.example")) + "@correo.example")
    version = _save_mine(factory, tenant_id, 1, email=longest)
    _save_mine(factory, tenant_id, version)

    assert FormerDatum(FormerDataKind.EMAIL, str(longest)) in _former(
        factory, tenant_id, "professional"
    )


def test_volver_a_un_dato_de_antes_no_lo_repite(factory, tenant_id):
    supplier = add_supplier(factory, tenant_id, "Uno Dos")
    for name in ("Tres Cuatro", "Uno Dos", "Tres Cuatro"):
        supplier = _update_supplier(factory, supplier, name=name)

    names = [datum.value for datum in _former(factory, tenant_id, "suppliers")]
    assert sorted(names) == ["Tres Cuatro", "Uno Dos"]


def test_al_fusionar_los_del_absorbido_pasan_al_que_se_queda(factory, tenant_id):
    kept = add_supplier(factory, tenant_id, "Hierros Cantabria")
    first = add_supplier(factory, tenant_id, "Ferralla Trasmiera", BRITISH)
    absorbed = _update_supplier(factory, first, name="Ferrallas Trasmera")

    merged = _merge(factory, kept, absorbed)

    assert merged.tax_id == SupplierTaxId(BRITISH)
    former = in_tenant(factory, tenant_id, lambda uow: uow.suppliers.former.of(kept.id))
    # El NIF no: es el que tiene ahora el que se queda.
    assert set(former) == {
        FormerDatum(FormerDataKind.NAME, "Ferralla Trasmiera"),
        FormerDatum(FormerDataKind.NAME, "Ferrallas Trasmera"),
    }
    assert in_tenant(factory, tenant_id, lambda uow: uow.suppliers.former.of(first.id)) == ()
    assert "Ferralla" not in _sent(factory, tenant_id, "Ferralla Trasmiera y Ferrallas Trasmera")


def test_al_borrar_el_proveedor_se_van_con_el(factory, tenant_id):
    supplier = add_supplier(factory, tenant_id, "Ferralla Trasmiera")
    renamed = _update_supplier(factory, supplier, name="Hierros Cantabria")
    assert len(_former(factory, tenant_id, "suppliers")) == 1

    asyncio.run(
        DeleteSupplier(factory, FakeSubscriptions()).execute(
            tenant_id, renamed.id, lock_version=renamed.lock_version
        )
    )

    assert _former(factory, tenant_id, "suppliers") == ()


def test_un_conflicto_no_guarda_nada(factory, tenant_id):
    supplier = add_supplier(factory, tenant_id, "Ferralla Trasmiera")
    with pytest.raises(DataModifiedError):
        _update_supplier(factory, replace(supplier, lock_version=5), name="Otro Nombre")

    assert _former(factory, tenant_id, "suppliers") == ()


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_los_de_otra_cuenta_ni_se_leen_ni_se_quitan(factory, tenant_id):
    other = asyncio.run(create_account(factory))
    _update_supplier(
        factory, add_supplier(factory, other, "Ferralla Trasmiera"), name="Hierros Cantabria"
    )

    assert _former(factory, tenant_id, "suppliers") == ()
    assert "Ferralla" in _sent(factory, tenant_id, "Ferralla Trasmiera")
    assert _forget(factory, tenant_id, "Ferralla Trasmiera") == ForgottenData()
    assert len(_former(factory, other, "suppliers")) == 1


@pytest.mark.req("RNF-01")
def test_se_quita_uno_suelto_y_los_demas_siguen(factory, tenant_id):
    supplier = add_supplier(factory, tenant_id, "Ferralla Trasmiera", BRITISH)
    _update_supplier(factory, supplier, name="Hierros Cantabria", tax_id=None)

    assert _forget(factory, tenant_id, "gb 123 456 789") == ForgottenData(rows=1, left=1)

    assert _former(factory, tenant_id, "suppliers") == (
        FormerDatum(FormerDataKind.NAME, "Ferralla Trasmiera"),
    )


def test_si_se_pasan_del_tope_quedan_los_mas_recientes(factory, tenant_id):
    supplier = add_supplier(factory, tenant_id, "Ferralla Trasmiera")
    second = _update_supplier(factory, supplier, name="Aceros Besaya")
    _update_supplier(factory, second, name="Hierros Cantabria")

    sent = _sent(factory, tenant_id, "Ferralla Trasmiera y Aceros Besaya", max_former=1)

    assert "Ferralla Trasmiera" in sent
    assert "Aceros Besaya" not in sent


@pytest.mark.req("RNF-01")
def test_quien_fue_cliente_y_proveedor_se_quita_de_los_dos_lados(factory, tenant_id):
    former = (FormerDatum(FormerDataKind.NAME, "Ana Ruiz Gil"),)
    other = (FormerDatum(FormerDataKind.NAME, "Otro Nombre"),)
    customer_id = asyncio.run(add_customer(factory, tenant_id))
    supplier = add_supplier(factory, tenant_id, "Hierros Cantabria")

    async def remember(uow):
        await uow.customers.former.remember(customer_id, former + other)
        await uow.suppliers.former.remember(supplier.id, former)

    in_tenant(factory, tenant_id, remember)

    assert _forget(factory, tenant_id, "ana ruiz gil") == ForgottenData(rows=2, left=1)
    assert _former(factory, tenant_id, "customers") == other
    assert _former(factory, tenant_id, "suppliers") == ()


@pytest.mark.req("RNF-01")
def test_lo_que_sigue_en_una_ficha_no_se_da_por_quitado(factory, tenant_id):
    """Al corregir esa ficha se volvería a guardar."""
    supplier = add_supplier(factory, tenant_id, "Ferralla Trasmiera")
    renamed = _update_supplier(factory, supplier, name="Hierros Cantabria")
    back = _update_supplier(factory, renamed, name="Ferralla Trasmiera")

    assert _forget(factory, tenant_id, "ferralla trasmiera") == ForgottenData(still_registered=True)
    assert len(_former(factory, tenant_id, "suppliers")) == 2

    _update_supplier(factory, back, name="Hierros Cantabria")
    assert _forget(factory, tenant_id, "ferralla trasmiera") == ForgottenData(rows=1, left=1)


@pytest.mark.parametrize("filler", ["-", "s/n", "x"])
def test_un_relleno_en_la_direccion_ni_bloquea_la_ia_ni_se_guarda(factory, tenant_id, filler):
    supplier = replace(add_supplier(factory, tenant_id, "Hierros Cantabria"), address=filler)
    saved = _update_supplier(factory, supplier)
    text = "Pintar salón - dos manos"

    assert _sent(factory, tenant_id, text) == text
    _update_supplier(factory, saved, address="Calle Mayor 1")
    assert _former(factory, tenant_id, "suppliers") == ()
    assert _sent(factory, tenant_id, text) == text


def test_un_rotulo_leido_como_nif_ni_bloquea_la_ia_ni_se_guarda(factory, tenant_id):
    """«NIF» casaría dentro de «[NIF_1]» y no saldría ningún texto con un NIF."""
    supplier = add_supplier(factory, tenant_id, "Hierros Cantabria", "NIF")

    assert _sent(factory, tenant_id, "NIF B12345674") == "NIF [NIF_1]"
    _update_supplier(factory, supplier, tax_id=None)
    assert _former(factory, tenant_id, "suppliers") == ()


@pytest.mark.req("RNF-01")
def test_quitar_un_dato_espera_a_la_fusion_que_lo_esta_copiando(app_factory, database):
    tenant_id = asyncio.run(create_account(app_factory))
    kept = add_supplier(app_factory, tenant_id, "Hierros Cantabria")
    first = add_supplier(app_factory, tenant_id, "Ferralla Trasmiera")
    absorbed = _update_supplier(app_factory, first, name="Ferrallas Trasmera")
    waiting = (
        "SELECT count(*) FROM pg_locks JOIN pg_stat_activity USING (pid)"
        " WHERE NOT granted AND datname = current_database()"
    )
    forgetting = []

    @asynccontextmanager
    async def pausing_before_commit():
        async with app_factory() as uow:
            commit = uow.commit

            async def commit_when_the_other_waits():
                forget = ForgetFormerData(app_factory).execute(tenant_id, "Ferralla Trasmiera")
                forgetting.append(asyncio.create_task(forget))
                while await asyncio.to_thread(run_sql, database, OWNER_ROLE, waiting) == [(0,)]:
                    assert not forgetting[0].done(), "No ha esperado a la fusión."
                await commit()

            uow.commit = commit_when_the_other_waits
            yield uow

    async def race():
        async with asyncio.timeout(MAX_WAIT_S):
            await MergeSuppliers(pausing_before_commit, FakeSubscriptions()).execute(
                tenant_id,
                kept.id,
                absorbed.id,
                lock_version=kept.lock_version,
                absorbed_lock_version=absorbed.lock_version,
            )
            return await forgetting[0]

    assert asyncio.run(race()) == ForgottenData(rows=1, left=1)
    assert _former(app_factory, tenant_id, "suppliers") == (
        FormerDatum(FormerDataKind.NAME, "Ferrallas Trasmera"),
    )


@pytest.mark.parametrize("side", ["customers", "suppliers", "professional"])
def test_las_lecturas_usan_el_indice_de_su_lado(app_factory, database, side):
    """En cada turno del chat y en cada documento se leen los de la cuenta, no la tabla entera."""
    accounts = [uuid4() for _ in range(20)]
    owner = side.removesuffix("s")
    # El profesional es uno por cuenta: los mismos 500 datos anteriores, todos suyos.
    mine = side == "professional"
    owner_id_column, each = ("tenant_id", 500) if mine else ("id", 10)
    statements = (
        (
            "INSERT INTO tenants (id, name, kind, parent_tenant_id, created_at) "
            "SELECT id, NULL, 'standard', NULL, now() FROM unnest(CAST(:ids AS uuid[])) AS id"
        ),
        "INSERT INTO professional (tenant_id, name, updated_at) "
        "SELECT id, 'Nombre', now() FROM unnest(CAST(:ids AS uuid[])) AS id"
        if mine
        else (
            f"INSERT INTO {side} (id, tenant_id, name, created_at) "
            "SELECT gen_random_uuid(), t.id, 'Nombre ' || g, now() "
            "FROM unnest(CAST(:ids AS uuid[])) AS t(id) CROSS JOIN generate_series(1, 50) g"
        ),
        (
            f"INSERT INTO former_party_data (id, tenant_id, {owner}_id, kind, value) "
            f"SELECT gen_random_uuid(), o.tenant_id, o.{owner_id_column}, 'name', 'Anterior ' || g "
            f"FROM {side} o CROSS JOIN generate_series(1, {each}) g "
            "WHERE o.tenant_id = ANY (CAST(:ids AS uuid[]))"
        ),
    )
    run_transaction(database, OWNER_ROLE, [(sql, {"ids": accounts}) for sql in statements])
    for statement in ("ANALYZE former_party_data", f"ANALYZE {side}"):
        run_sql(database, OWNER_ROLE, statement)
    [(owner_id,)] = run_sql(
        database,
        OWNER_ROLE,
        f"SELECT {owner_id_column} FROM {side} WHERE tenant_id = :tenant LIMIT 1",
        {"tenant": accounts[0]},
    )

    async def plans():
        engine = database.engine(APP_ROLE)
        try:
            return [
                await query_plan(engine, accounts[0], "FROM former_party_data", read)
                for read in (
                    lambda uow: getattr(uow, side).former.recent(limit=10_000),
                    lambda uow: getattr(uow, side).former.of(owner_id),
                )
            ]
        finally:
            await engine.dispose()

    for nodes in asyncio.run(plans()):
        assert f"uq_former_party_data_{owner}" in {node.get("Index Name") for node in nodes}, nodes
