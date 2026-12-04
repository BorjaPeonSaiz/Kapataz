"""Los logs no llevan emails, contraseñas ni tokens (ADR-015, RNF-01)."""

import json
import logging

import pytest
import structlog
from sqlalchemy.exc import IntegrityError

from kapataz.api.cookies import SESSION_COOKIE
from kapataz.infrastructure.logging.setup import (
    REDACTED,
    mask_personal_data,
    mask_text,
)
from tests.support import STRONG_PASSWORD, harness

# A09 en todo el módulo (plan de verificación, Fase 7). RNF-01 en las que comprueban que no
# quedan datos personales (ADR-015); las otras dos comprueban qué sí debe quedar en el log.
pytestmark = pytest.mark.owasp("A09")


@pytest.mark.req("RNF-01")
def test_flujo_de_cuenta_no_deja_datos_personales_en_logs(captured_logs):
    email = "maria.garcia@example.com"
    with harness() as h:
        h.register_and_verify(email)
        verification_token = h.last_verification_token()
        h.log_in(email)
        session_token = h.client.cookies.get(SESSION_COOKIE)
        h.client.get(f"/verificar-email?token={verification_token}")
        h.post("/api/chat", {"message": "Mi DNI es 12345678Z"})

    output = captured_logs.getvalue()
    lines = [json.loads(line) for line in output.splitlines() if line.strip()]
    assert any(line["event"] == "peticion" for line in lines)
    assert all("request_id" in line for line in lines if line["event"] == "peticion")
    for secret in (email, STRONG_PASSWORD, verification_token, session_token, "12345678Z"):
        assert secret not in output


@pytest.mark.infra("la traza de cada petición lleva la cuenta (observabilidad)")
def test_log_de_peticion_lleva_la_cuenta_tras_autenticar(captured_logs):
    with harness() as h:
        h.register_and_verify("ana@example.com")
        h.log_in("ana@example.com")
        tenant_id = h.client.get("/api/auth/me").json()["tenant_id"]

    lines = [json.loads(line) for line in captured_logs.getvalue().splitlines() if line.strip()]
    me_lines = [line for line in lines if line.get("path") == "/api/auth/me"]
    assert me_lines[-1]["tenant_id"] == tenant_id


@pytest.mark.req("RNF-01")
@pytest.mark.parametrize(
    ("text", "replacement"),
    [
        ("escribe a ana.lopez+obra@example.com mañana", "[EMAIL]"),
        ("NIF 12345678Z del cliente", "[NIF]"),
        ("NIE X1234567L", "[NIF]"),
        # S2-09: NIF de personas sin DNI ni NIE (menores, extranjeros sin NIE).
        ("NIF K1234567L del menor", "[NIF]"),
        ("NIF L7654321B", "[NIF]"),
        ("nif m1234567z", "[NIF]"),
        ("CIF B12345678", "[NIF]"),
        # S5-13: el CIF en minúsculas, los NIF impresos con separadores y uno
        # detrás de un guion.
        ("cif b12345674", "[NIF]"),
        ("NIF 12.345.678-Z del cliente", "[NIF]"),
        ("CIF B-39.145.198", "[NIF]"),
        ("NIE x 1234567 l", "[NIF]"),
        ("ref-12345678Z", "[NIF]"),
        ("IBAN ES9121000418450200051332", "[IBAN]"),
        ("llama al 612 345 678", "[TELEFONO]"),
        ("llama al +34 912345678", "[TELEFONO]"),
    ],
)
def test_enmascarado_de_patrones(text, replacement):
    masked = mask_text(text)
    assert replacement in masked


@pytest.mark.req("RNF-01")
@pytest.mark.parametrize("tax_id", ["K1234567L", "L7654321B", "M1234567Z"])
def test_los_nif_k_l_m_no_quedan_en_ningun_campo_del_log(captured_logs, tax_id):
    structlog.get_logger("prueba").warning("dato", detalle=f"cliente con NIF {tax_id}")

    assert tax_id not in captured_logs.getvalue()
    assert "[NIF]" in captured_logs.getvalue()


class _PostgresError(Exception):
    """Como un error de asyncpg: mensaje con DETAIL y atributos de diagnóstico."""

    sqlstate = "23514"
    constraint_name = "ck_customers_prueba"
    table_name = "customers"
    column_name = None
    schema_name = "public"


@pytest.mark.req("RNF-01")
def test_la_traza_de_un_error_de_base_de_datos_no_lleva_su_texto(captured_logs):
    # S2-03: hide_parameters quita los parámetros, pero el DETAIL de PostgreSQL
    # viaja en el mensaje del error encadenado.
    name, address = "Marta Ejemplo Prueba", "Calle Falsa 123, Santander"
    detail = (
        'new row for relation "customers" violates check constraint "ck_customers_prueba"\n'
        f"DETAIL:  Failing row contains ({name}, 12345678Z, {address})."
    )

    def postgres() -> None:
        raise _PostgresError(detail)

    def insert() -> None:
        try:
            postgres()
        except _PostgresError as error:
            raise IntegrityError("INSERT INTO customers ...", None, error) from error

    try:
        insert()
    except IntegrityError:
        structlog.get_logger("prueba").exception("fallo")
        logging.getLogger("prueba.stdlib").exception("fallo")

    output = captured_logs.getvalue()
    lines = [json.loads(line) for line in output.splitlines() if line.strip()]
    assert len(lines) == 2
    for line in lines:
        assert "sqlstate=23514" in line["exception"]
        assert "restriccion=ck_customers_prueba" in line["exception"]
        assert "Traceback (most recent call last)" in line["exception"]
    for secret in (name, address, "12345678Z", "Failing row", "DETAIL"):
        assert secret not in output


@pytest.mark.infra("fuera de la base de datos, la traza de un error es la de siempre")
def test_la_traza_de_otros_errores_no_cambia(captured_logs):
    # Fuera de la base de datos, la traza es la de siempre (después se enmascara).
    def fails() -> None:
        raise ValueError("importe no válido")

    try:
        fails()
    except ValueError:
        structlog.get_logger("prueba").exception("fallo")

    [line] = [json.loads(line) for line in captured_logs.getvalue().splitlines() if line]
    assert line["exception"].endswith("ValueError: importe no válido")


@pytest.mark.infra("el enmascarado de los logs respeta los identificadores técnicos")
def test_enmascarado_no_toca_identificadores():
    request_id = "3f9a1c2b4d5e6f708192a3b4c5d6e7f8"
    uuid = "0b6f1d2e-3c4a-4b5c-8d9e-0f1a2b3c4d5e"
    assert mask_text(f"{request_id} {uuid}") == f"{request_id} {uuid}"


@pytest.mark.req("RNF-01")
def test_claves_sensibles_se_redactan():
    event = mask_personal_data(
        None, "info", {"event": "x", "password": "p", "email": "e", "token": "t", "status": 200}
    )
    assert event == {
        "event": "x",
        "password": REDACTED,
        "email": REDACTED,
        "token": REDACTED,
        "status": 200,
    }


@pytest.mark.req("RNF-01")
@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("cif b12345674 y otros", "b12345674"),
        ("NIF 12.345.678-Z del cliente", "345"),
        ("CIF B-39.145.198.", "145"),
        ("NIE x 1234567 l", "1234567"),
        ("ref-12345678Z", "12345678"),
        ("cliente 12 345 678 z", "345"),
    ],
)
def test_s5_13_ningun_nif_impreso_queda_en_el_log(text: str, secret: str):
    # Hallazgo S5-13 de la revisión de seguridad: el log no tapaba el CIF en
    # minúsculas ni los NIF con separadores; ahora usa también la detección
    # del dominio (``TAX_ID_SHAPE`` y ``printed_tax_id_spans``).
    masked = mask_text(text)

    assert secret not in masked
    assert "[NIF]" in masked


@pytest.mark.req("RNF-01")
def test_s5_13_el_log_no_tapa_importes_fechas_ni_numeros_de_documento():
    text = "Factura F-2025-0002 del 01/10/2025, total 12.345.678,90 y pedido 12.345.678-A"

    assert mask_text(text) == text
