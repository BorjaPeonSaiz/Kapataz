"""Contacto y cobro del profesional en PostgreSQL (RF-CF-01, migración 0009).

Ida y vuelta por el repositorio con el rol de la app, columnas a NULL y los
CHECK que repiten la forma normalizada de cada objeto de valor: por SQL
directo, la base de datos rechaza lo que el dominio no habría construido.
"""

import asyncio
from dataclasses import replace

import pytest

from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.settings.iban import Iban
from kapataz.domain.settings.phone_number import PhoneNumber
from kapataz.domain.settings.professional import Professional
from tests.billing_support import ISSUER_ADDRESS, ISSUER_TAX_ID, SEED_AT, create_account
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql
from tests.integration.persistence.sql_support import attempt

IBAN = "ES9121000418450200051332"
_CONTACT = "SELECT trade_name, phone, email, iban FROM professional WHERE tenant_id = :t"


def _professional(tenant_id, **contact) -> Professional:
    return Professional(
        tenant_id=tenant_id,
        name="Reformas Ejemplo",
        tax_id=ISSUER_TAX_ID,
        address=ISSUER_ADDRESS,
        updated_at=SEED_AT,
        **contact,
    )


def _save(factory, professional: Professional) -> Professional:
    async def run() -> Professional:
        async with factory() as uow:
            await uow.set_tenant(professional.tenant_id)
            current = await uow.professional.get()
            version = 0 if current is None else current.lock_version
            saved = await uow.professional.save(replace(professional, lock_version=version))
            await uow.commit()
            return saved

    return asyncio.run(run())


def _get(factory, tenant_id) -> Professional | None:
    async def run():
        async with factory() as uow:
            await uow.set_tenant(tenant_id)
            return await uow.professional.get()

    return asyncio.run(run())


@pytest.mark.req("RF-CF-01")
def test_contacto_ida_y_vuelta_normalizado_y_vuelta_a_nulos(app_factory, database):
    tenant_id = asyncio.run(create_account(app_factory))
    assert run_sql(database, OWNER_ROLE, _CONTACT, {"t": tenant_id}) == [(None,) * 4]

    full = _professional(
        tenant_id,
        trade_name="Electricidad Ejemplo",
        phone=PhoneNumber.parse("612 34 56 78"),
        email=EmailAddress.parse("Taller@Example.com"),
        iban=Iban.parse("ES91 2100 0418 4502 0005 1332"),
    )
    saved = _save(app_factory, full)
    assert saved == replace(full, lock_version=saved.lock_version)
    assert _get(app_factory, tenant_id) == saved
    assert run_sql(database, OWNER_ROLE, _CONTACT, {"t": tenant_id}) == [
        ("Electricidad Ejemplo", "+34612345678", "taller@example.com", IBAN)
    ]

    cleared = _professional(tenant_id)
    saved = _save(app_factory, cleared)
    assert saved == replace(cleared, lock_version=saved.lock_version)
    assert _get(app_factory, tenant_id) == saved
    assert run_sql(database, OWNER_ROLE, _CONTACT, {"t": tenant_id}) == [(None,) * 4]


@pytest.mark.req("RF-CF-01")
@pytest.mark.req("RNF-13")
def test_el_contacto_de_otra_cuenta_ni_se_lee_ni_se_cambia(app_factory, database):
    tenant_id = asyncio.run(create_account(app_factory))
    other = asyncio.run(create_account(app_factory))
    _save(app_factory, _professional(tenant_id, iban=Iban(IBAN)))

    seen = run_sql(database, APP_ROLE, _CONTACT, {"t": tenant_id}, tenant_id=other)
    assert seen == []
    changed = run_sql(
        database,
        APP_ROLE,
        "UPDATE professional SET iban = NULL WHERE tenant_id = :t RETURNING tenant_id",
        {"t": tenant_id},
        tenant_id=other,
    )
    assert changed == []
    assert run_sql(database, OWNER_ROLE, _CONTACT, {"t": tenant_id})[0][3] == IBAN


_REJECTED = {
    "nombre-comercial-vacio": ("trade_name", "", "trade_name_not_blank"),
    "nombre-comercial-con-espacios": ("trade_name", " Taller", "trade_name_not_blank"),
    "telefono-sin-prefijo": ("phone", "612345678", "phone_e164"),
    "telefono-con-espacios": ("phone", "+34 612345678", "phone_e164"),
    "telefono-espanol-corto": ("phone", "+3461234567", "phone_e164"),
    "telefono-espanol-por-3": ("phone", "+34312345678", "phone_e164"),
    "telefono-empieza-por-0": ("phone", "+0123456789", "phone_e164"),
    "telefono-con-letras": ("phone", "+34612345abc", "phone_e164"),
    "email-con-mayusculas": ("email", "Taller@example.com", "email_normalized"),
    "email-con-espacios": ("email", " taller@example.com", "email_normalized"),
    "email-sin-dominio": ("email", "taller@example", "email_normalized"),
    "iban-en-minusculas": ("iban", IBAN.lower(), "iban_normalized"),
    "iban-con-espacios": ("iban", "ES91 2100 0418 4502 0005 1332", "iban_normalized"),
    "iban-corto": ("iban", "ES91210004184", "iban_normalized"),
}


@pytest.mark.req("RF-CF-01")
@pytest.mark.parametrize(("column", "value", "constraint"), _REJECTED.values(), ids=list(_REJECTED))
def test_la_base_de_datos_rechaza_el_contacto_sin_normalizar(
    app_factory, database, column, value, constraint
):
    tenant_id = asyncio.run(create_account(app_factory))
    rejection = attempt(
        database,
        APP_ROLE,
        [
            (
                f"UPDATE professional SET {column} = :v WHERE tenant_id = :t",
                {"v": value, "t": tenant_id},
            )
        ],
        tenant_id=tenant_id,
    )
    assert rejection is not None, "La base de datos lo aceptó."
    assert rejection.sqlstate == "23514", rejection  # check_violation
    assert f"ck_professional_{constraint}" in rejection.message, rejection


@pytest.mark.req("RF-CF-01")
@pytest.mark.parametrize(
    ("column", "value"),
    [
        ("trade_name", "Electricidad Ejemplo"),
        ("phone", "+34461234567"),
        ("phone", "+442079460958"),
        ("email", "taller@correo.example"),
        ("iban", "NO9386011117947"),
        ("iban", "MT84MALT011000012345MTLCAST001S"),
    ],
)
def test_la_base_de_datos_admite_el_contacto_normalizado(app_factory, database, column, value):
    tenant_id = asyncio.run(create_account(app_factory))
    rejection = attempt(
        database,
        APP_ROLE,
        [
            (
                f"UPDATE professional SET {column} = :v WHERE tenant_id = :t",
                {"v": value, "t": tenant_id},
            )
        ],
        tenant_id=tenant_id,
    )
    assert rejection is None
