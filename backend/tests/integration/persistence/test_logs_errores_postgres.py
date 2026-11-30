"""Un error de PostgreSQL no lleva al log los datos de la fila (S2-03, ADR-015, RNF-01).

PostgreSQL explica en ``DETAIL`` la fila rechazada («Failing row contains
(…)») y la clave repetida («Key (tenant_id, tax_id)=(…)»). ``hide_parameters``
quita los parámetros del texto de SQLAlchemy, pero ese ``DETAIL`` viaja en el
error de asyncpg que SQLAlchemy encadena. Aquí se fuerzan los dos con el rol
de la app y se registran como lo hacen la API (``peticion_fallida``) y la
librería estándar.
"""

import asyncio
import json
import logging
from dataclasses import replace
from uuid import uuid4

import pytest
import structlog
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from kapataz.domain.customers.model import Customer, CustomerId
from kapataz.domain.customers.tax_id import TaxId
from tests.billing_support import SEED_AT, create_account
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql

pytestmark = [pytest.mark.req("RNF-01"), pytest.mark.owasp("A09")]

NAME = "Marta Ejemplo Prueba"
ADDRESS = "Calle Falsa 123, 39001 Santander"
# NIF de una persona sin DNI ni NIE (S2-09), con su letra de control.
TAX_ID = "K1234567L"


def _customer(tenant_id) -> Customer:
    return Customer(
        id=CustomerId(uuid4()),
        tenant_id=tenant_id,
        name=NAME,
        tax_id=TaxId(TAX_ID),
        address=ADDRESS,
        created_at=SEED_AT,
    )


def _log_failure(action) -> None:
    try:
        action()
    except IntegrityError:
        structlog.get_logger("kapataz.http").exception("peticion_fallida")
        logging.getLogger("prueba.stdlib").exception("fallo")
    else:  # pragma: no cover - la prueba exige el error
        pytest.fail("PostgreSQL no ha rechazado la fila.")


def _lines(captured_logs) -> list[dict[str, str]]:
    return [json.loads(line) for line in captured_logs.getvalue().splitlines() if line.strip()]


def _assert_without_row(captured_logs, sqlstate: str, constraint: str) -> None:
    output = captured_logs.getvalue()
    lines = _lines(captured_logs)
    assert len(lines) == 2
    for line in lines:
        assert f"sqlstate={sqlstate}" in line["exception"]
        assert f"restriccion={constraint}" in line["exception"]
    for secret in (NAME, ADDRESS, TAX_ID, "Failing row", "DETAIL", "Key ("):
        assert secret not in output


def test_la_fila_rechazada_por_un_check_no_llega_al_log(app_factory, database, captured_logs):
    tenant_id = asyncio.run(create_account(app_factory))
    run_sql(
        database,
        OWNER_ROLE,
        "ALTER TABLE customers ADD CONSTRAINT ck_prueba_s2_03 CHECK (false) NOT VALID",
    )

    async def add() -> None:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.customers.add(_customer(tenant_id))

    try:
        _log_failure(lambda: asyncio.run(add()))
    finally:
        run_sql(database, OWNER_ROLE, "ALTER TABLE customers DROP CONSTRAINT ck_prueba_s2_03")

    _assert_without_row(captured_logs, "23514", "ck_prueba_s2_03")


def test_la_clave_repetida_no_llega_al_log(app_factory, database, captured_logs):
    # El repositorio traduce el NIF repetido a un error del dominio sin traza;
    # por SQL directo se ve lo que registraría cualquier otro camino.
    tenant_id = asyncio.run(create_account(app_factory))
    customer = _customer(tenant_id)

    async def add_twice() -> None:
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            await uow.customers.add(customer)
            await uow.commit()
        repeated = replace(customer, id=CustomerId(uuid4()))
        async with app_factory() as uow:
            await uow.set_tenant(tenant_id)
            session = uow._session  # el INSERT, sin pasar por el repositorio
            await session.execute(
                text(
                    "INSERT INTO customers (id, tenant_id, name, tax_id, tax_id_type, "
                    "tax_id_country, address, created_at) SELECT :id, tenant_id, name, tax_id, "
                    "tax_id_type, tax_id_country, address, created_at FROM customers "
                    "WHERE id = :original"
                ),
                {"id": repeated.id, "original": customer.id},
            )

    _log_failure(lambda: asyncio.run(add_twice()))

    _assert_without_row(captured_logs, "23505", "uq_customers_tenant_id_tax_id")
    # La fila sigue ahí: el log no la necesita para diagnosticar.
    assert run_sql(database, APP_ROLE, "SELECT count(*) FROM customers", tenant_id=tenant_id) == [
        (1,)
    ]
