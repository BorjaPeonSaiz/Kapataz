"""``platform_settings`` (migración 0007) y el diccionario de la cuenta, contra PostgreSQL real.

- El modelo y el ``effort`` salen de la tabla y la app no puede cambiarlos
  (RF-SA-02, ADR-005).
- El diccionario de la seudonimización solo lleva datos de la cuenta de la
  tarea (RN-11, ADR-024).
"""

import asyncio
from collections.abc import Iterator

import pytest

from kapataz.application.interpretation.account_dictionary import UnitOfWorkAccountDictionary
from kapataz.application.ports.pseudonymizer import PartyRole
from kapataz.application.ports.structured_llm import AiRouteSettings, Effort, LlmRoute
from kapataz.infrastructure.persistence.platform_settings import SqlAiSettings
from tests.billing_support import add_customer, create_account, synthetic_dni
from tests.integration.conftest import APP_ROLE, OWNER_ROLE
from tests.integration.persistence.conftest import run_sql

MODEL = "modelo-de-prueba-1"


@pytest.fixture
def settings(database) -> Iterator[SqlAiSettings]:
    engine = database.engine(APP_ROLE)
    yield SqlAiSettings(engine)
    asyncio.run(engine.dispose())
    # La base de datos es de toda la sesión: la fila vuelve a nacer vacía.
    run_sql(
        database,
        OWNER_ROLE,
        "UPDATE platform_settings SET claude_model = NULL, effort_chat = NULL, "
        "effort_classification = NULL, effort_extraction = NULL WHERE id = 1",
    )


@pytest.mark.req("RF-SA-02")
def test_sin_ajustes_del_superadministrador_no_hay_modelo(settings):
    for route in LlmRoute:
        assert asyncio.run(settings.for_route(route)) is None


@pytest.mark.req("RF-SA-02")
def test_el_modelo_y_el_effort_de_cada_ruta_salen_de_la_tabla(database, settings):
    run_sql(
        database,
        OWNER_ROLE,
        "UPDATE platform_settings SET claude_model = :model, effort_extraction = 'high' "
        "WHERE id = 1",
        {"model": MODEL},
    )

    assert asyncio.run(settings.for_route(LlmRoute.EXTRACTION)) == AiRouteSettings(
        MODEL, Effort.HIGH
    )
    # Sin effort explícito, la ruta no está configurada: nunca el valor por defecto.
    assert asyncio.run(settings.for_route(LlmRoute.CLASSIFICATION)) is None


@pytest.mark.req("RF-SA-02")
@pytest.mark.owasp("A01")
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE platform_settings SET claude_model = 'otro-modelo'",
        "INSERT INTO platform_settings (id) VALUES (2)",
        "DELETE FROM platform_settings",
    ],
)
def test_la_app_no_puede_cambiar_el_modelo(database, settings, statement):
    del settings
    with pytest.raises(Exception, match="permission denied"):
        run_sql(database, APP_ROLE, statement)


@pytest.mark.req("RF-SA-02")
@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE platform_settings SET effort_chat = 'adaptive'",
        "UPDATE platform_settings SET claude_model = 'Modelo con espacios'",
        "INSERT INTO platform_settings (id) VALUES (2)",
    ],
)
def test_la_tabla_solo_admite_una_fila_y_valores_conocidos(database, settings, statement):
    del settings
    with pytest.raises(Exception, match="check constraint"):
        run_sql(database, OWNER_ROLE, statement)


@pytest.mark.req("RN-11")
@pytest.mark.owasp("A01")
def test_el_diccionario_solo_lleva_datos_de_la_cuenta(app_factory):
    mine = asyncio.run(create_account(app_factory))
    other = asyncio.run(create_account(app_factory))
    asyncio.run(add_customer(app_factory, mine, tax_id=synthetic_dni(71)))
    asyncio.run(add_customer(app_factory, other, tax_id=synthetic_dni(72)))

    dictionary = asyncio.run(UnitOfWorkAccountDictionary(app_factory).for_tenant(mine))

    roles = [party.role for party in dictionary.parties]
    assert roles == [PartyRole.PROFESSIONAL, PartyRole.CUSTOMER]
    tax_ids = {tax_id for party in dictionary.parties for tax_id in party.tax_ids}
    assert str(synthetic_dni(71)) in tax_ids
    assert str(synthetic_dni(72)) not in tax_ids
