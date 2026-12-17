"""Nombre comercial, teléfono, email e IBAN del profesional (RF-CF-01)."""

from datetime import UTC, datetime
from typing import Any
from uuid import uuid4

import pytest

from kapataz.domain.accounts.email_address import EmailAddress
from kapataz.domain.accounts.errors import InvalidEmailError
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.customers.tax_id import TaxId
from kapataz.domain.settings.iban import Iban, InvalidIbanError, ccc_check_digits, is_valid_iban
from kapataz.domain.settings.phone_number import InvalidPhoneNumberError, PhoneNumber
from kapataz.domain.settings.professional import InvalidProfessionalError, Professional

NOW = datetime(2026, 11, 24, 9, 0, tzinfo=UTC)
TENANT = TenantId(uuid4())
# IBAN de ejemplo publicados (ISO 13616 y bancos), no cuentas de nadie.
SPANISH_IBAN = "ES9121000418450200051332"


def professional(**overrides) -> Professional:
    values: dict[str, Any] = {
        "tenant_id": TENANT,
        "name": "Reformas Ejemplo",
        "tax_id": TaxId("12345678Z"),
        "address": "Calle Mayor 1, 28001 Madrid",
        "updated_at": NOW,
    }
    values.update(overrides)
    return Professional(**values)


def _numeric(text: str) -> int:
    return int("".join(str(int(char, 36)) for char in text))


def _iban_with_check(check: str) -> str:
    """IBAN español con el CCC bien y cuyo resto mod 97 es 1 con esos dígitos de control."""
    for number in range(100_000):
        account = f"{number:010d}"
        bban = f"21000418{ccc_check_digits('2100', '0418', account)}{account}"
        if _numeric(f"{bban}ES{check}") % 97 == 1:
            return f"ES{check}{bban}"
    raise AssertionError(check)


def _iban_from_bban(bban: str) -> str:
    """IBAN español con los dígitos de control del mod 97 bien calculados para ese BBAN."""
    return f"ES{98 - _numeric(f'{bban}ES00') % 97:02d}{bban}"


@pytest.mark.req("RF-CF-01")
def test_sin_contacto_los_cuatro_campos_quedan_vacios():
    pro = professional()
    assert (pro.trade_name, pro.phone, pro.email, pro.iban) == (None, None, None, None)


@pytest.mark.req("RF-CF-01")
def test_el_profesional_guarda_su_contacto_y_su_cuenta():
    pro = professional(
        trade_name="Electricidad Ejemplo",
        phone=PhoneNumber.parse("612 34 56 78"),
        email=EmailAddress.parse(" Taller@Example.COM "),
        iban=Iban.parse("es91 2100 0418 4502 0005 1332"),
    )
    assert pro.trade_name == "Electricidad Ejemplo"
    assert str(pro.phone) == "+34612345678"
    assert str(pro.email) == "taller@example.com"
    assert str(pro.iban) == SPANISH_IBAN


@pytest.mark.req("RF-CF-01")
@pytest.mark.parametrize("trade_name", ["", "   ", " Electricidad", "Electricidad ", "x" * 121])
def test_nombre_comercial_no_valido(trade_name):
    with pytest.raises(InvalidProfessionalError, match="nombre comercial"):
        professional(trade_name=trade_name)


@pytest.mark.req("RF-CF-01")
def test_nombre_comercial_de_120_caracteres():
    assert professional(trade_name="x" * 120).trade_name == "x" * 120


# --------------------------------------------------------------------- IBAN


@pytest.mark.req("RF-CF-01")
@pytest.mark.parametrize(
    "value",
    [
        SPANISH_IBAN,
        "GB82WEST12345698765432",
        "DE89370400440532013000",
        "FR1420041010050500013M02606",
        "NO9386011117947",  # el más corto (15)
        "MT84MALT011000012345MTLCAST001S",  # 31, con letras en la cuenta
        "BR1800360305000010009795493C1",  # fuera de SEPA: solo formato y control
    ],
)
def test_iban_valido(value):
    assert is_valid_iban(value)
    assert Iban(value).value == value


@pytest.mark.req("RF-CF-01")
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("ES91 2100 0418 4502 0005 1332", SPANISH_IBAN),
        ("es91-2100-0418-4502-0005-1332", SPANISH_IBAN),
        ("  ES9121000418\t450200051332 ", SPANISH_IBAN),
    ],
)
def test_el_iban_se_normaliza(raw, expected):
    assert Iban.parse(raw) == Iban(expected)
    assert str(Iban.parse(raw)) == expected


@pytest.mark.req("RF-CF-01")
@pytest.mark.parametrize(
    "value",
    [
        "ES9121000418450200051333",  # última cifra cambiada: falla el mod 97
        "ES9221000418450200051332",  # dígitos de control cambiados
        "ES1221000418450200051332",
        "GB82WEST12345698765433",
        "ES912100041845020005133",  # ES tiene 24 caracteres
        "ES91210004184502000513321",
        "DE8937040044053201300",  # DE tiene 22
        "ES91",
        "XX00",
        "1291210004184502",  # sin país
        "E59121000418450200051332",
        "ESAB21000418450200051332",  # control con letras
        "ES91 2100 0418 4502 0005 1332",  # sin normalizar
        "es9121000418450200051332",
        "ES9121000418450200O51332",  # letra O en una cuenta española de cifras: falla el control
        "ES912100041845020005133２",  # cifra no ASCII
        "BR18" + "0" * 31,  # más de 34
        "",
    ],
)
def test_iban_no_valido(value):
    assert not is_valid_iban(value)
    with pytest.raises(InvalidIbanError):
        Iban(value)


@pytest.mark.req("RF-CF-01")
@pytest.mark.parametrize("check", ["00", "01", "99"])
def test_control_fuera_de_02_a_98_aunque_cuadre_el_mod_97(check):
    value = _iban_with_check(check)
    assert _numeric(value[4:] + value[:4]) % 97 == 1
    with pytest.raises(InvalidIbanError):
        Iban(value)


@pytest.mark.req("RF-CF-01")
def test_el_ccc_del_ejemplo_publicado_es_45():
    # ES91 2100 0418 45 0200051332: entidad 2100, oficina 0418, control 45.
    assert ccc_check_digits("2100", "0418", "0200051332") == "45"


@pytest.mark.req("RF-CF-01")
@pytest.mark.parametrize("wrong", ["00", "44", "54", "99"])
def test_iban_espanol_con_el_mod_97_bien_pero_el_ccc_mal(wrong):
    # El mod 97 cuadra (dígitos del IBAN recalculados), pero el control nacional no.
    value = _iban_from_bban(f"21000418{wrong}0200051332")
    assert _numeric(value[4:] + value[:4]) % 97 == 1
    assert not is_valid_iban(value)
    with pytest.raises(InvalidIbanError):
        Iban(value)


@pytest.mark.req("RF-CF-01")
def test_iban_espanol_con_el_ccc_recalculado_es_valido():
    account = "1234567890"
    value = _iban_from_bban(f"00491500{ccc_check_digits('0049', '1500', account)}{account}")
    assert Iban(value).value == value


@pytest.mark.req("RF-CF-01")
def test_el_mod_97_se_calcula_con_las_letras_como_numeros():
    # ES = 14 28: el número reordenado de ES91 2100 0418 4502 0005 1332.
    assert _numeric("21000418450200051332ES91") == 21000418450200051332142891
    assert 21000418450200051332142891 % 97 == 1


@pytest.mark.req("RF-CF-01")
def test_el_repr_no_muestra_el_iban_entero():
    iban = Iban(SPANISH_IBAN)
    assert repr(iban) == "Iban('ES...1332')"
    assert SPANISH_IBAN not in repr(professional(iban=iban))
    assert iban.country == "ES"


# ----------------------------------------------------------------- teléfono


@pytest.mark.req("RF-CF-01")
@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("612345678", "+34612345678"),
        ("612 34 56 78", "+34612345678"),
        ("+34 612-34-56-78", "+34612345678"),
        ("0034 612 345 678", "+34612345678"),
        ("(+34) 912.345.678", "+34912345678"),
        ("461 23 45 67", "+34461234567"),  # segmento 4 de los datos sintéticos (ADR-020)
        ("+44 20 7946 0958", "+442079460958"),
        ("+351 912 345 678", "+351912345678"),
    ],
)
def test_el_telefono_se_normaliza_en_e164(raw, expected):
    assert str(PhoneNumber.parse(raw)) == expected
    assert PhoneNumber(expected) == PhoneNumber.parse(raw)


@pytest.mark.req("RF-CF-01")
@pytest.mark.parametrize(
    "raw",
    [
        "",
        "12345",
        "312 34 56 78",  # no empieza por 4 a 9
        "612 34 56 7",  # ocho cifras
        "6123456789",  # diez cifras
        "+34 312 34 56 78",
        "+34 61234567",
        "+0 123 456 789",
        "+1234567",  # menos de 8 cifras
        "+1234567890123456",  # más de 15
        "612 34 56 7８",  # cifra no ASCII
        "612-34-56-78 ext 2",
        "teléfono",
    ],
)
def test_telefono_no_valido(raw):
    with pytest.raises(InvalidPhoneNumberError):
        PhoneNumber.parse(raw)


@pytest.mark.req("RF-CF-01")
@pytest.mark.parametrize("value", ["612345678", "+34 612345678", "0034612345678", "+34612345678\n"])
def test_el_telefono_sin_normalizar_no_se_construye(value):
    with pytest.raises(InvalidPhoneNumberError):
        PhoneNumber(value)


# -------------------------------------------------------------------- email


@pytest.mark.req("RF-CF-01")
@pytest.mark.parametrize("raw", ["", "taller", "taller@example", "taller @example.com"])
def test_el_email_del_profesional_usa_el_objeto_de_valor_de_cuentas(raw):
    with pytest.raises(InvalidEmailError):
        professional(email=EmailAddress.parse(raw))


@pytest.mark.req("RF-CF-01")
def test_el_iban_se_imprime_en_grupos_de_cuatro():
    assert Iban("ES9121000418450200051332").printed == "ES91 2100 0418 4502 0005 1332"
