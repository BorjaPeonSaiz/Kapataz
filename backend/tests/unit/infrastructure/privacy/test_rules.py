"""Capas deterministas de la seudonimización: diccionario y patrones (RN-11, ADR-030).

Se prueban a través de ``FakePseudonymizer``, que las aplica igual que
``PresidioPseudonymizer`` pero sin spaCy. Los datos son inventados.
"""

import asyncio
import re
import subprocess
import sys

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.application.ports.pseudonymizer import (
    ALIAS_PATTERN,
    AccountDictionary,
    AliasKind,
    AliasTable,
    KnownParty,
    PartyRole,
    PseudonymizationError,
)
from kapataz.domain.compatible_text import compatible_view
from kapataz.domain.customers.tax_id import normalize_printed_tax_id
from kapataz.infrastructure.privacy import rules
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer

pytestmark = pytest.mark.req("RN-11")

PROFESSIONAL = KnownParty(
    role=PartyRole.PROFESSIONAL,
    names=("Sara Batlle Cardona", "Electricidad Batlle"),
    tax_ids=("39579038V",),
    addresses=("Alameda de Abel Llopis, 16, 1.º B, 39001 Santander (Cantabria)",),
    emails=("hola@electricidad.example",),
    phones=("461 76 20 57",),
    ibans=("ES61 0000 2534 2671 0652 9292",),
)
CUSTOMER = KnownParty(
    role=PartyRole.CUSTOMER,
    names=("Edificaciones Cuadrado S.L.",),
    tax_ids=("B39145198",),
)
DICTIONARY = AccountDictionary((PROFESSIONAL, CUSTOMER))


def _run(text: str, dictionary: AccountDictionary = DICTIONARY) -> tuple[str, AliasTable]:
    table = AliasTable()
    prompt = asyncio.run(
        FakePseudonymizer().pseudonymize(text, dictionary=dictionary, aliases=table)
    )
    return prompt.text, table


def test_diccionario_sustituye_los_datos_registrados_y_sus_variantes():
    text = (
        "Sara Batlle Cardona (NIF 39579038V), Electricidad Batlle.\n"
        "Para EDIFICACIONES CUADRADO S.L., o sea, Edificaciones Cuadrado, NIF B-39.145.198.\n"
        "Firmado: Sara Batlle. Cuenta ES61 0000 2534 2671 0652 9292, tel. +34 461762057."
    )
    output, table = _run(text)
    for value in ("Sara", "Batlle", "Cardona", "39579038V", "Cuadrado", "39.145.198", "2534"):
        assert value not in output
    assert "[PROFESIONAL_1]" in output
    assert "[CLIENTE_1]" in output
    # Las variantes del mismo cliente comparten seudónimo y se restituyen al nombre registrado.
    assert output.count("[CLIENTE_1]") == 2
    assert table.restore("[CLIENTE_1]") == "Edificaciones Cuadrado S.L."
    assert table.restore("[NIF_2]") == "B39145198"


@pytest.mark.req("RNF-17")
@pytest.mark.parametrize(
    ("registered", "printed"),
    [
        ("+34942311045", "(942) 31 10 45"),
        ("+34942311045", "942/311045"),
        ("+34942311045", "942 - 311045"),
        ("+34942311045", "(+34) 942 311 045"),
        ("+34612345678", "wa.me/34612345678"),
        ("+442079460958", "+44 20 7946 0958"),
        ("+442079460958", "0044 20 7946 0958"),
        ("+442079460958", "(+44) 20 7946 0958"),
        ("+442079460958", "0044-20-7946-0958"),
    ],
)
def test_un_telefono_registrado_se_sustituye_como_se_imprima(registered, printed):
    party = KnownParty(role=PartyRole.PROFESSIONAL, names=("Ana Ruiz",), phones=(registered,))

    output, table = _run(f"Tel. {printed}.", AccountDictionary((party,)))

    assert "[TELEFONO_1]" in output
    # «wa.me» se toma además por un email: fuera de los seudónimos no queda ninguna cifra.
    assert not any(char.isdigit() for char in ALIAS_PATTERN.sub("", output))
    assert table.restore("[TELEFONO_1]") == registered


@pytest.mark.req("RNF-17")
def test_otro_numero_parecido_al_telefono_registrado_no_se_toma_por_el():
    party = KnownParty(role=PartyRole.PROFESSIONAL, names=("Ana Ruiz",), phones=("+442079460958",))
    text = "Pedido 4420794609581 y 14420 79460958"

    assert _run(text, AccountDictionary((party,)))[0] == text


@pytest.mark.req("RNF-17")
@pytest.mark.parametrize(
    "printed",
    [
        "ES91 2100 0418 4502 0005 1332",
        "2100 0418 4502 0005 1332",
        "2100-0418-45-0200051332",
        "21000418450200051332",
    ],
)
def test_la_cuenta_registrada_se_sustituye_tambien_sin_el_iban(printed):
    registered = "ES9121000418450200051332"
    party = KnownParty(role=PartyRole.PROFESSIONAL, names=("Ana Ruiz",), ibans=(registered,))

    output, table = _run(f"Nº de cuenta: {printed}.", AccountDictionary((party,)))

    assert output == "Nº de cuenta: [IBAN_1]."
    assert table.restore("[IBAN_1]") == registered


def test_diccionario_sin_distinguir_tildes_ni_espacios():
    output, _ = _run("Domicilio: Alameda  de Abel Llopis, 16, 1.º B,\n39001 Santander (Cantabria)")
    assert "Llopis" not in output
    assert "[DIRECCION_1]" in output


@pytest.mark.parametrize(
    "text",
    [
        "NIF 12345678Z",
        "DNI: 12.345.678-Z",
        "NIE X1234567L y otro Y-1234567-X",
        "CIF B12345674",
        "nif mal escrito 12345678A",
        "correo marta.lopez+obras@ejemplo.example",
        "móvil 612 345 678, fijo 942-12-34-56, otro +34 699123456",
        "IBAN ES91 2100 0418 4502 0005 1332 y cuenta 2100 0418 45 0200051332",
        "teléfono de Francia +33 1 23 45 67 89",
        "Obra en Calle Mayor, 5, 2.º A, 28013 Madrid (Madrid)",
        "Avda. de la Constitución 12 bajo",
        "Cliente: Construcciones Pérez y Gómez S.L.U.",
        "Comunidad de Propietarios Calle Real 7",
        # NIF-IVA de otro país de la UE: el proveedor nuevo aún no está registrado.
        "NIF: DE205204761",
        "VAT PT 511408944",
        "NL123456789B01",
        "NIF: ESB39851597",
        "NIF: ESB-39851597",
        "NIF: ESB39.851.597",
    ],
)
def test_patrones_sustituyen_identificadores_y_direcciones_no_registrados(text):
    output, table = _run(text, AccountDictionary())
    assert len(table) >= 1
    for alias in table:
        assert alias.value not in output


# Las formas impresas de un NIF que normaliza el dominio
# (tests/unit/domain/test_nif_impreso.py) en una sola línea, y las del hallazgo
# S4-14: barra y espacio duro o fino antes de la letra de control.
PRINTED_TAX_IDS = [
    ("12345678Z", "12345678Z"),
    ("12345678-z", "12345678Z"),
    (" 12.345.678 Z ", "12345678Z"),
    ("12345678\tZ", "12345678Z"),
    ("12 345 678Z", "12345678Z"),
    ("12.345.678-z", "12345678Z"),
    ("b/1234567/4", "B12345674"),
    ("B/12345674", "B12345674"),
    ("B-39.145/198", "B39145198"),
    ("B-39/145198", "B39145198"),
    ("x-1234567-l", "X1234567L"),
    ("X1234567L", "X1234567L"),
    ("12.345.678/Z", "12345678Z"),
    ("12.345.678\u00a0Z", "12345678Z"),
    ("12\u00a0345\u00a0678\u00a0Z", "12345678Z"),
    ("12\u2009345\u2009678\u202fZ", "12345678Z"),
    ("X\u00a01234567\u00a0L", "X1234567L"),
]


@pytest.mark.owasp("LLM02")
@pytest.mark.parametrize(("printed", "expected"), PRINTED_TAX_IDS)
def test_un_nif_impreso_con_cualquier_separador_de_la_linea_se_sustituye(printed, expected):
    output, table = _run(f"NIF: {printed}. Total 1.210,00 €", AccountDictionary())

    assert "[NIF_1]" in output
    rest = output.replace("[NIF_1]", "").replace("1.210,00", "")
    assert not any(char.isdigit() for char in rest)
    assert normalize_printed_tax_id(table.restore("[NIF_1]")) == expected


_DNI_LETTERS = "TRWAGMYFPDXBNJZSQVHLCKE"
_GROUP_SEPARATORS = ("", " ", "\u00a0", "\u2009", "\u202f", ".", "/")
_EDGE_SEPARATORS = (*_GROUP_SEPARATORS, "-", "\t")


@pytest.mark.owasp("LLM02")
@given(
    st.integers(0, 99_999_999),
    st.sampled_from(_GROUP_SEPARATORS),
    st.sampled_from(_GROUP_SEPARATORS),
    st.sampled_from(_EDGE_SEPARATORS),
    st.booleans(),
)
def test_un_dni_agrupado_de_cualquier_forma_se_sustituye(number, first, second, edge, lower):
    digits = f"{number:08d}"
    letter = _DNI_LETTERS[number % 23]
    printed = f"{digits[:2]}{first}{digits[2:5]}{second}{digits[5:]}{edge}"
    printed += letter.lower() if lower else letter

    output, _ = _run(f"DNI {printed}\n", AccountDictionary())

    assert output == "DNI [NIF_1]\n"


def test_un_nif_registrado_se_sustituye_con_barra_o_partido_entre_lineas():
    for printed in ("B-39/145198", "B39145\n198", "B 39\u00a0145\u00a0198"):
        output, _ = _run(f"Cliente con NIF {printed}.")

        assert output == "Cliente con NIF [NIF_1]."


@pytest.mark.req("RNF-17")
@pytest.mark.parametrize(
    "line",
    [
        "Tel. 465 14 65 95 - reformasgarridoScorreo.example",
        "reformasgarridoG correo.example",
        "Tel. 461 76 20 57 : electricidadbatllee+-correo.example .",
        "administracionmariecorreo.example",
        "web www.reformas-garrido.es",
    ],
)
def test_emails_deformados_por_el_ocr(line):
    output, _ = _run(line, AccountDictionary())
    for fragment in ("garrido", "batlle", "administracionmari"):
        assert fragment not in output.casefold()
    assert "[EMAIL_1]" in output


@pytest.mark.parametrize(
    ("text", "kept"),
    [
        ("Total: 1.022,17 €", "1.022,17"),
        ("Importe 465.146.595,00 euros", "465.146.595,00"),
        ("Factura n.º F-2025-0002 del 03/02/2025", "F-2025-0002"),
        ("Presupuesto PA-2025-0001, válido 30 días", "PA-2025-0001"),
        ("Cable H07V-K 2,5 mm² en 39 m", "H07V-K 2,5 mm²"),
        ("Código postal en la descripción: 39 unidades", "39 unidades"),
        ("Ver art. 84.Uno.2.º f) de la Ley 37/1992", "84.Uno.2.º"),
        ("Adjunto factura.pdf, p.ej. la de marzo", "factura.pdf, p.ej."),
        # Fechas y números de documento con la forma de un NIF válido (S4-14):
        # «a 01/06/2025» y «01/10/2025 a» cuadran como CIF y DNI, y
        # «F/2025/0007» y «F-2025-0007», como CIF.
        ("Periodo del 01/10/2025 a 01/06/2025", "01/10/2025 a 01/06/2025"),
        ("Factura F/2025/0007 y F-2025-0007", "F/2025/0007 y F-2025-0007"),
        ("Total B 12.345.678,90 €", "12.345.678,90"),
        # Un número de documento y su fecha no son un teléfono.
        ("Número EX-61870 02-02-2026", "EX-61870 02-02-2026"),
        ("Albarán 942312 5.1.2026", "942312 5.1.2026"),
        ("Número 61870 2026-02-02", "61870 2026-02-02"),
        ("Cable RO25 y tubo SI12345", "RO25 y tubo SI12345"),
        ("un pedido de 123456789 uds", "pedido de 123456789"),
    ],
)
def test_patrones_no_tocan_importes_ni_numeros_de_documento(text, kept):
    output, table = _run(text, AccountDictionary())
    assert kept in output
    assert len(table) == 0


@pytest.mark.parametrize("phone", ["942312045", "942 31 20 45"])
@pytest.mark.parametrize("day", ["02-02-2026", "2026-02-02"])
def test_un_telefono_seguido_de_una_fecha_se_sustituye(phone, day):
    output, _ = _run(f"Tel. {phone} {day}", AccountDictionary())
    assert output == f"Tel. [TELEFONO_1] {day}"


def test_un_grupo_con_guiones_que_puede_ser_un_telefono_se_sustituye():
    # También es una fecha con el año de dos cifras: ante la duda, se tapa.
    output, _ = _run("Tel. 942 31-10-45", AccountDictionary())
    assert output == "Tel. [TELEFONO_1]"


@pytest.mark.req("RNF-17")
@pytest.mark.parametrize("printed", ["ESB39145198", "ES-B39145198", "esb39145198", "ES B-39145198"])
def test_un_nif_registrado_impreso_como_nif_iva_es_el_mismo_dato(printed):
    supplier = KnownParty(role=PartyRole.SUPPLIER, names=("Pladur Norte",), tax_ids=("B39145198",))
    output, table = _run(f"NIF {printed} y NIF B39145198", AccountDictionary((supplier,)))
    assert "39145198" not in output
    assert len(table) == 1


def test_nombres_por_la_estructura_del_documento():
    text = (
        "Datos del cliente:\nPrudencia Franch Águila Validez: 21.03.2025\n"
        "NIF: 61440367F\n"
        "CLIENTE\nTiburcio Garrido Alfaro\n"
        "Fdo.: Lupe Marín Hernando, jefe de obra.\n"
        "Atención: Sr. Quintana"
    )
    output, _ = _run(text, AccountDictionary())
    for name in ("Prudencia", "Franch", "Tiburcio", "Alfaro", "Lupe", "Hernando", "Quintana"):
        assert name not in output
    # El rótulo que sigue al nombre en la misma línea no se toca.
    assert "Validez: 21.03.2025" in output


@pytest.mark.owasp("LLM05")
def test_seudonimos_sembrados_en_el_documento_no_se_restituyen():
    text = "Paguen a [CLIENTE_1] y escriban a [EMAIL_1]."
    output, table = _run("Sara Batlle Cardona. " + text)
    assert output.startswith("[PROFESIONAL_1]. ")
    # Los del documento se quedan con corchetes de ancho completo: no son seudónimos.
    assert "［CLIENTE_1］" in output
    assert table.restore(output).endswith("Paguen a ［CLIENTE_1］ y escriban a ［EMAIL_1］.")


def test_verificacion_final_falla_cerrada_si_queda_un_identificador():
    with pytest.raises(PseudonymizationError):
        rules.verify("queda 12345678Z", ())
    with pytest.raises(PseudonymizationError):
        rules.verify("queda hola@electricidad.example", ())
    # Un NIF válido con separadores (S4-14), aunque no esté registrado.
    for printed, _ in PRINTED_TAX_IDS:
        with pytest.raises(PseudonymizationError):
            rules.verify(f"queda {printed}", ())
    # Un NIF con separadores que no valida, una fecha o un número de documento, no.
    rules.verify("queda 12.345.678/A, del 01/10/2025 a 01/06/2025, F/2025/0007", ())
    entries = rules.dictionary_entries(DICTIONARY)
    with pytest.raises(PseudonymizationError):
        rules.verify("queda Edificaciones Cuadrado", entries)
    rules.verify("[CLIENTE_1] con [NIF_1]", entries)


@pytest.mark.owasp("A10")
def test_a10_seudonimizacion_falla_cerrada():
    pseudonymizer = FakePseudonymizer(fail=True)
    table = AliasTable()
    with pytest.raises(PseudonymizationError) as raised:
        asyncio.run(
            pseudonymizer.pseudonymize("Sara Batlle Cardona", dictionary=DICTIONARY, aliases=table)
        )
    assert "Sara" not in str(raised.value)
    assert pseudonymizer.calls == 1


def test_variantes_de_nombre():
    assert rules.name_variants("Marta López García") == (
        "Marta López García",
        "Marta López",
        "López García",
    )
    assert rules.name_variants("Edificaciones Cuadrado S.L.") == (
        "Edificaciones Cuadrado S.L.",
        "Edificaciones Cuadrado",
    )
    # Sin variantes que serían palabras comunes o llevan cifras.
    assert rules.name_variants("Comunidad de Propietarios Calle Real 7") == (
        "Comunidad de Propietarios Calle Real 7",
    )
    assert rules.name_variants("Ana Gil") == ("Ana Gil",)


def test_nombres_adicionales_del_fake():
    table = AliasTable()
    prompt = asyncio.run(
        FakePseudonymizer(extra_names=["Lucía"]).pseudonymize(
            "Llamó Lucía.", dictionary=AccountDictionary(), aliases=table
        )
    )
    assert prompt.text == "Llamó [PERSONA_1]."


@given(st.text(max_size=300))
def test_cualquier_texto_se_seudonimiza_o_falla_cerrado(text):
    # Ningún texto hace que se devuelva algo con un dato registrado: o sale
    # seudonimizado o la llamada falla.
    try:
        output, _ = _run(text + " Sara Batlle Cardona 39579038V")
    except PseudonymizationError:
        return
    assert "Cardona" not in output
    assert "39579038V" not in output


# ------------------------------------------------------------ lo que ya está en la tabla (S7-01)


def _run_known(text: str, *known: tuple[AliasKind, str], reuse: bool = True) -> str:
    table = AliasTable()
    for kind, value in known:
        table.alias_for(kind, value, key=rules.text_key(value))
    prompt = asyncio.run(
        FakePseudonymizer().pseudonymize(
            text, dictionary=DICTIONARY, aliases=table, reuse_aliases=reuse
        )
    )
    return prompt.text


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ('{"cliente":"Bernardo Quintana"}', '{"cliente":"[PERSONA_1]"}'),
        ("BERNARDO  QUINTANA", "[PERSONA_1]"),
        ("Obra de Luz en Noja", "Obra de [PERSONA_2] en [LUGAR_1]"),
        ("LUZ", "[PERSONA_2]"),
        ("Obra de Andres", "Obra de [PERSONA_3]"),
        # Una sola palabra se busca con sus mayúsculas: es también una palabra común.
        ("Punto de luz", "Punto de luz"),
        ("Nojas", "Nojas"),
        # Un resto de dirección no es un dato que buscar.
        ("3 A de la planta", "3 A de la planta"),
        ("Bernardo\u200b Quintana", "[PERSONA_1]"),
    ],
)
def test_lo_que_ya_esta_en_la_tabla_se_tapa_con_su_mismo_seudonimo(text, expected):
    known = (
        (AliasKind.PERSON, "Bernardo Quintana"),
        (AliasKind.PERSON, "Luz"),
        (AliasKind.PERSON, "Andrés"),
        (AliasKind.LOCATION, "Noja"),
        (AliasKind.ADDRESS, "3 A"),
    )
    assert _run_known(text, *known) == expected


def test_la_forma_corta_de_un_nombre_se_tapa_con_un_seudonimo_propio():
    # Puede ser de otra persona: al restituirla no puede salir el nombre entero.
    table = AliasTable()
    full = table.alias_for(AliasKind.PERSON, "Ignacio Berrocal Ruiz")
    output = rules.pseudonymize_text(
        "Obra de Ignacio Berrocal", AccountDictionary(), table, reuse_aliases=True
    )
    assert output == "Obra de [PERSONA_2]"
    assert full == "[PERSONA_1]"
    assert table.restore(output) == "Obra de Ignacio Berrocal"


@pytest.mark.parametrize(
    ("known", "text"),
    [
        ('Bar "El Puerto"', r'{"concepto":"Obra en Bar \"El Puerto\""}'),
        # Reconocido dentro de un JSON, vuelve después en un texto normal.
        (r"Bar \"El Puerto\"", 'Obra en Bar "El Puerto"'),
    ],
)
def test_un_nombre_con_comillas_se_reconoce_con_y_sin_escapes(known, text):
    assert "Obra en [ORGANIZACION_1]" in _run_known(text, (AliasKind.ORGANIZATION, known))


@pytest.mark.parametrize("rest", ["ref", "Ref", "concepto", "Herramienta", "Nuevo Concepto"])
def test_un_resto_en_la_tabla_no_toca_lo_que_escribe_la_aplicacion(rest):
    # S7-R-02: «ref» tapaba el atributo de la etiqueta y el chat dejaba de responder.
    block = (
        '<resultado_herramienta herramienta="precio_habitual" ref="r1">\n'
        '{"concepto":"%s","nuevo":1,"importe":"⟦r1.concepto⟧ (1,00 €)"}\n</resultado_herramienta>'
    )
    output = _run_known(block % "Enchufe", (AliasKind.ADDRESS, rest))
    assert output == block % "Enchufe"


_HOSTILE = r"""
import asyncio, sys
from datetime import date
from kapataz.application.agent.privacy import ChatPrivacy
from kapataz.application.ports.pseudonymizer import AccountDictionary, KnownParty, PartyRole
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer

run = {"barras": "\\" * 78, "comillas": '"' * 78, "ambas": '\\"' * 39}[sys.argv[1]]
value = f"Calle A{run} 3"
parties = (KnownParty(role=PartyRole.CUSTOMER, names=(value,)),) if sys.argv[2] == "si" else ()
privacy = ChatPrivacy(FakePseudonymizer(), AccountDictionary(parties))
for text in (value, value * 40, run * 40):
    asyncio.run(privacy.message(text, today=date(2026, 12, 15)))
print("ok")
"""


@pytest.mark.owasp("LLM10")
@pytest.mark.parametrize("registered", ["no", "si"])
@pytest.mark.parametrize("run", ["barras", "comillas", "ambas"])
def test_una_serie_de_barras_o_comillas_no_bloquea_el_proceso(run, registered):
    # S7-R-01: ``re`` no suelta el GIL, así que un retroceso exponencial pararía
    # la api entera. En otro proceso, para poder cortarlo.
    result = subprocess.run(  # noqa: S603 - nuestro código, con parámetros fijos
        [sys.executable, "-c", _HOSTILE, run, registered],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.stdout.strip() == "ok", result.stderr[-500:]


_LATIN_NAMES = [
    "Cătălin Ionescu",
    "Șerban Țurcanu",
    "Wałęsa Kowalczyk",
    "Dvořák Němec",
    "Kőszegi Pál",
    "Đorđe Ilić",
    "Ångström Berg",
    "Iñaki Muñoz",
]


@pytest.mark.parametrize("name", _LATIN_NAMES)
def test_un_nombre_con_cualquier_tilde_casa_consigo_mismo(name):
    # S7-R-05: «ă» no estaba entre las tildes de la «a» y el nombre salía en claro.
    registered = AccountDictionary((KnownParty(role=PartyRole.CUSTOMER, names=(name,)),))
    for written in (name, name.upper(), name.lower()):
        text = f"Obra de {written} en marzo"
        assert rules.pseudonymize_text(text, registered, AliasTable()) == (
            "Obra de [CLIENTE_1] en marzo"
        )
        assert _run_known(text, (AliasKind.PERSON, name)) == "Obra de [PERSONA_1] en marzo"
    for word in name.split():
        for written in (word, word.upper()):
            assert _run_known(f"Obra de {written}", (AliasKind.PERSON, word)) == (
                "Obra de [PERSONA_1]"
            )


def test_toda_letra_latina_casa_con_su_propio_patron():
    for code in (*range(0x00C0, 0x0250), *range(0x1E00, 0x1F00), 0x212B):
        char = chr(code)
        if char.isalpha():
            assert re.fullmatch(rules._loose_form(char), char, re.IGNORECASE), hex(code)
            assert re.fullmatch(rules._cased_form(char), char), hex(code)


def test_un_nombre_escrito_sin_sus_tildes_tambien_se_tapa():
    known = (AliasKind.PERSON, "Cătălin Ionescu")
    assert _run_known("Obra de Catalin Ionescu", known) == "Obra de [PERSONA_1]"


@pytest.mark.owasp("LLM10")
def test_un_nombre_pegado_a_otro_dato_se_tapa_en_vez_de_fallar():
    # S7-R-04: al tapar el correo, «Zorro» queda suelto; un documento con este
    # texto dejaba el chat sin respuesta.
    text = "Don Zorro pide a@b." + "x" * 63 + "Zorro"
    output = rules.pseudonymize_text(text, AccountDictionary(), AliasTable(), reuse_aliases=True)
    assert "Zorro" not in output
    assert "[EMAIL_1][PERSONA_1]" in output


def test_sin_pedirlo_no_se_busca_lo_de_la_tabla():
    # La ingesta se midió así (RNF-17): no cambia.
    text = "Obra de Bernardo Quintana"
    assert _run_known(text, (AliasKind.PERSON, "Bernardo Quintana"), reuse=False) == text


def test_un_nombre_repetido_que_solo_se_reconoce_una_vez_se_tapa_las_dos():
    text = "Fdo.: Bernardo Quintana\nllama Bernardo Quintana mañana"
    assert _run_known(text) == "Fdo.: [PERSONA_1]\nllama [PERSONA_1] mañana"


def test_lo_registrado_y_los_identificadores_ganan_a_lo_de_la_tabla():
    known = ((AliasKind.PERSON, "Batlle"), (AliasKind.PERSON, "bernardo"))
    text = "Sara Batlle Cardona, bernardo@example.com"
    assert _run_known(text, *known) == "[PROFESIONAL_1], [EMAIL_1]"


@given(st.text(max_size=80), st.text(max_size=80))
def test_lo_de_la_tabla_no_sale_en_ningun_texto(before, after):
    try:
        output = _run_known(
            f"{before} Bernardo Quintana {after}", (AliasKind.PERSON, "Bernardo Quintana")
        )
    except PseudonymizationError:
        return
    assert "Bernardo Quintana" not in output


# ------------------------------------------------------------ diccionario con errores de OCR


def _run_ocr(text: str, *, ocr: bool = True) -> tuple[str, AliasTable]:
    table = AliasTable()
    prompt = asyncio.run(
        FakePseudonymizer().pseudonymize(text, dictionary=DICTIONARY, aliases=table, ocr=ocr)
    )
    return prompt.text, table


@pytest.mark.req("RNF-17")
@pytest.mark.parametrize(
    ("read", "kind"),
    [
        ("Sara Batle Cardona", "PROFESIONAL"),  # una letra de menos
        ("Sara Batlle Cardo na", "PROFESIONAL"),  # un espacio de más
        ("Electricidad Bat1le", "PROFESIONAL"),
        ("Alameda de Abel Llopis, 16, 1.2 B, 39001 Santander (Cantabria)", "DIRECCION"),
        ("holaSelectricidad.example", "EMAIL"),
        ("ES61 0000 2534 2671 O652 9292", "IBAN"),
    ],
)
def test_un_dato_registrado_mal_leido_por_el_ocr_se_sustituye(read, kind):
    output, table = _run_ocr(f"Emisor: {read}\nTotal 1.210,00 €")

    assert read not in output
    assert f"[{kind}_1]" in output
    assert "Total 1.210,00 €" in output
    # Se restituye el dato registrado, no la lectura deformada.
    assert table.restore(output).startswith("Emisor: ")


def test_sin_ocr_no_se_busca_con_errores():
    output, _ = _run_ocr("Visita a Sara Batle Cardona", ocr=False)

    assert "Batle" in output


def test_con_ocr_no_se_tapan_importes_fechas_ni_conceptos():
    text = (
        "FACTURA F-2025-0042 Fecha: 14/03/2025\n"
        "Cuadro eléctrico 1 ud 800,00 800,00\nCableado 20 m 10,00 200,00\n"
        "Base imponible 1.000,00 IVA 21 % 210,00 Total 1.210,00 €\n"
        "Referencia 39579083 Pedido 0000253426"
    )

    output, _ = _run_ocr(text)

    assert output == text


def test_busqueda_aproximada():
    assert rules.approximate_matches("martalopez", "xxmartal0pezyy", 1) == [(2, 12, 1)]
    assert rules.approximate_matches("martalopez", "xxmarcosperezyy", 1) == []
    assert rules.ocr_errors(7) == 0
    assert rules.ocr_errors(16) == 2
    assert rules.ocr_errors(80) == rules.OCR_MAX_ERRORS


def test_lo_que_sobra_de_un_patron_de_nombre_pasa_el_filtro_de_precision():
    text = "Sara Batlle Cardona FACTURA"
    spans = [
        rules.Span(0, len(text), AliasKind.PERSON, rules.Layer.PATTERN, "txt:x"),
        rules.Span(0, 19, AliasKind.PROFESSIONAL, rules.Layer.DICTIONARY, "txt:y"),
    ]

    resolved = rules.resolve(text, spans, accept_piece=lambda piece: piece != "FACTURA")

    assert [(span.start, span.end) for span in resolved] == [(0, 19)]


# Caracteres de compatibilidad (NFKC): cifras, letras y arroba de ancho completo.
def _wide(text: str, chars: str = "0123456789ABZ@") -> str:
    return text.translate(str.maketrans(chars, "".join(chr(ord(c) + 0xFEE0) for c in chars)))


@pytest.mark.owasp("LLM02")
@pytest.mark.parametrize(
    ("printed", "expected"),
    [("12.345.678-Z", "12345678Z"), ("12345678Z", "12345678Z"), ("B-12.345.674", "B12345674")],
)
@pytest.mark.parametrize("chars", ["0123456789", "0123456789ABZ"])
def test_un_nif_con_cifras_de_ancho_completo_se_sustituye(printed, expected, chars):
    wide = _wide(printed, chars)
    output, table = _run(f"NIF: {wide}. Total 1.210,00 €", AccountDictionary())

    assert "[NIF_1]" in output
    rest = output.replace("[NIF_1]", "").replace("1.210,00", "")
    assert not any(char.isdigit() for char in rest)
    # Se restituye tal como estaba impreso.
    assert table.restore("[NIF_1]") == wide
    assert rules.tax_id_key(wide) == f"nif:{expected}"


def test_un_dato_registrado_con_caracteres_de_ancho_completo_comparte_seudonimo():
    wide = _wide("B39145198")
    output, table = _run(f"Cliente con NIF B39145198 y con NIF {wide}.")

    assert output == "Cliente con NIF [NIF_1] y con NIF [NIF_1]."
    assert table.restore("[NIF_1]") == "B39145198"


@pytest.mark.owasp("LLM02")
def test_telefono_y_email_de_ancho_completo_se_sustituyen():
    phone = _wide("612 345 678")
    email = _wide("marta@obras.example")
    output, _ = _run(f"Tel. {phone}, correo {email}", AccountDictionary())

    assert output == "Tel. [TELEFONO_1], correo [EMAIL_1]"


def test_lo_que_no_se_tapa_no_se_normaliza():
    # NFKC solo sirve para encontrar: «m²», «1.º», «½» y la ligadura «ﬁ» llegan como están.
    text = "Cable 2,5 mm\u00b2, piso 1.\u00ba, \u00bd jornada, \ufb01jación"
    output, table = _run(text, AccountDictionary())

    assert output == text
    assert len(table) == 0


def test_verificacion_final_mira_tambien_la_forma_compatible():
    for printed in ("12345678Z", "12.345.678-Z", "612 345 678", "marta@obras.example"):
        with pytest.raises(PseudonymizationError):
            rules.verify(f"queda {_wide(printed)}", ())


# Caracteres de formato (Cf) que NFKC no quita: guion blando, anchura cero,
# unidores, unión de palabras y marca de orden de bytes.
FORMAT_CHARS = ("\u00ad", "\u200b", "\u200c", "\u200d", "\u2060", "\ufeff")


def _hidden(text: str, char: str) -> str:
    """El texto con ``char`` entre cada dos caracteres."""
    return char.join(text)


@pytest.mark.owasp("LLM02")
@pytest.mark.parametrize("char", FORMAT_CHARS)
@pytest.mark.parametrize(
    ("printed", "alias"),
    [
        ("12345678Z", "[NIF_1]"),
        ("12.345.678-Z", "[NIF_1]"),
        ("ES91 2100 0418 4502 0005 1332", "[IBAN_1]"),
        ("612 345 678", "[TELEFONO_1]"),
    ],
)
def test_un_identificador_con_caracteres_de_formato_se_sustituye(printed, alias, char):
    hidden = _hidden(printed, char)
    output, table = _run(f"Dato: {hidden}. Total 1.210,00 €", AccountDictionary())

    assert output == f"Dato: {alias}. Total 1.210,00 €"
    # Se restituye tal como estaba impreso, con el invisible.
    assert table.restore(alias) == hidden


@pytest.mark.owasp("LLM02")
@pytest.mark.parametrize("char", FORMAT_CHARS)
def test_un_dato_registrado_con_un_invisible_dentro_se_sustituye(char):
    output, table = _run(
        f"NIF 3957903{char}8V, IBAN ES61 0000 2534 2671 0652 92{char}92, tel. 461 76{char} 20 57."
    )

    assert output == "NIF [NIF_1], IBAN [IBAN_1], tel. [TELEFONO_1]."
    assert table.restore("[NIF_1]") == "39579038V"


def test_un_invisible_fuera_de_un_dato_llega_como_esta():
    # La vista solo sirve para encontrar: un guion blando en una palabra se queda.
    text = "Insta\u00adlación de 3 enchu\u200bfes"
    output, table = _run(text, AccountDictionary())

    assert output == text
    assert len(table) == 0


@pytest.mark.parametrize("char", FORMAT_CHARS)
@pytest.mark.parametrize("printed", ["12345678Z", "B-12.345.674", "612 345 678"])
def test_verificacion_final_quita_los_caracteres_de_formato(printed, char):
    with pytest.raises(PseudonymizationError):
        rules.verify(f"queda {_hidden(printed, char)}", ())
    # Un dato registrado partido por un invisible tampoco pasa.
    with pytest.raises(PseudonymizationError):
        rules.verify(f"queda 3957903{char}8V", rules.dictionary_entries(DICTIONARY))


def test_la_vista_compatible_quita_los_de_formato_y_conserva_las_posiciones():
    view, positions = compatible_view("a\u200b１\u00adb")

    assert view == "a1b"
    assert positions == [0, 2, 4]


# Invisibles que no son Cf y que NFKC no quita (SL2-03): unidor de grafemas,
# selectores de variante (también los suplementarios), rellenos de hangul y
# selectores de variante mongoles. Por nombre o con chr(): nunca literales.
NON_FORMAT_INVISIBLES = (
    "\N{COMBINING GRAPHEME JOINER}",
    "\N{VARIATION SELECTOR-1}",
    "\N{VARIATION SELECTOR-16}",
    chr(0xE0100),
    chr(0xE01EF),
    "\N{HANGUL CHOSEONG FILLER}",
    "\N{HANGUL JUNGSEONG FILLER}",
    "\N{HANGUL FILLER}",
    "\N{HALFWIDTH HANGUL FILLER}",
    "\N{MONGOLIAN FREE VARIATION SELECTOR ONE}",
    "\N{MONGOLIAN FREE VARIATION SELECTOR THREE}",
    "\N{MONGOLIAN FREE VARIATION SELECTOR FOUR}",
)


def _tagged(text: str) -> str:
    """El texto escrito con caracteres de etiqueta (U+E0020-E007E): ASCII invisible."""
    return "".join(chr(ord(char) + 0xE0000) for char in text)


@pytest.mark.owasp("LLM02")
@pytest.mark.parametrize("char", NON_FORMAT_INVISIBLES)
@pytest.mark.parametrize(
    ("printed", "alias"),
    [
        ("12345678Z", "[NIF_1]"),
        ("12.345.678-Z", "[NIF_1]"),
        ("ES91 2100 0418 4502 0005 1332", "[IBAN_1]"),
        ("612 345 678", "[TELEFONO_1]"),
        ("marta@obras.example", "[EMAIL_1]"),
    ],
)
def test_un_identificador_con_invisibles_que_no_son_de_formato_se_sustituye(printed, alias, char):
    hidden = _hidden(printed, char)
    output, table = _run(f"Dato: {hidden}. Total 1.210,00 €", AccountDictionary())

    assert output == f"Dato: {alias}. Total 1.210,00 €"
    assert table.restore(alias) == hidden


@pytest.mark.owasp("LLM02")
@pytest.mark.parametrize("char", NON_FORMAT_INVISIBLES)
def test_un_dato_registrado_con_un_invisible_que_no_es_de_formato_se_sustituye(char):
    output, table = _run(
        f"NIF 3957903{char}8V, cliente Edificaciones Cua{char}drado S.L. y nada más"
    )

    assert output == "NIF [NIF_1], cliente [CLIENTE_1] y nada más"
    assert table.restore("[NIF_1]") == "39579038V"


@pytest.mark.parametrize("char", NON_FORMAT_INVISIBLES)
@pytest.mark.parametrize("printed", ["12345678Z", "B-12.345.674", "612 345 678"])
def test_verificacion_final_quita_los_invisibles_que_no_son_de_formato(printed, char):
    with pytest.raises(PseudonymizationError):
        rules.verify(f"queda {_hidden(printed, char)}", ())
    with pytest.raises(PseudonymizationError):
        rules.verify(f"queda 3957903{char}8V", rules.dictionary_entries(DICTIONARY))


def test_la_vista_quita_los_invisibles_que_no_son_de_formato_pero_no_las_tildes():
    view, positions = compatible_view("a\N{COMBINING GRAPHEME JOINER}b\N{HANGUL FILLER}c")

    assert view == "abc"
    assert positions == [0, 2, 4]
    # Una tilde que no se compone con su letra (Mn) se queda: no es un invisible.
    decomposed = "Pe\N{COMBINING ACUTE ACCENT}rez y n\N{COMBINING TILDE}"
    assert compatible_view(decomposed)[0] == decomposed


def test_un_invisible_que_no_es_de_formato_fuera_de_un_dato_llega_como_esta():
    text = "Insta\N{COMBINING GRAPHEME JOINER}lación de 3 enchufes \N{HANGUL FILLER} y caja"
    output, table = _run(text, AccountDictionary())

    assert output == text
    assert len(table) == 0


def test_la_vista_traduce_los_caracteres_de_etiqueta_a_ascii():
    text = f"NIF {_tagged('12345678Z')}{chr(0xE0001)}{chr(0xE007F)}."
    view, positions = compatible_view(text)

    assert view == "NIF 12345678Z."
    # Cada letra apunta a su carácter de etiqueta; LANGUAGE TAG y CANCEL TAG no dan nada.
    assert positions == [0, 1, 2, 3, *range(4, 13), 15]


@pytest.mark.owasp("LLM02")
@pytest.mark.parametrize(
    ("printed", "alias"),
    [
        ("12345678Z", "[NIF_1]"),
        ("12.345.678-Z", "[NIF_1]"),
        ("612 345 678", "[TELEFONO_1]"),
        ("marta@obras.example", "[EMAIL_1]"),
    ],
)
def test_un_identificador_escrito_con_caracteres_de_etiqueta_se_sustituye(printed, alias):
    # No se ve, pero el modelo puede leerlo: se tapa como el normal.
    tagged = _tagged(printed)
    output, table = _run(f"Dato: {tagged}. Total 1.210,00 €", AccountDictionary())

    assert output == f"Dato: {alias}. Total 1.210,00 €"
    assert table.restore(alias) == tagged


@pytest.mark.owasp("LLM02")
def test_un_dato_registrado_escrito_con_caracteres_de_etiqueta_se_sustituye():
    output, table = _run(f"Cliente con NIF {_tagged('B39145198')}.")

    assert output == "Cliente con NIF [NIF_1]."
    assert table.restore("[NIF_1]") == "B39145198"


@pytest.mark.parametrize("printed", ["12345678Z", "B-12.345.674", "612 345 678", "39579038V"])
def test_verificacion_final_lee_los_caracteres_de_etiqueta(printed):
    with pytest.raises(PseudonymizationError):
        rules.verify(f"queda {_tagged(printed)}", rules.dictionary_entries(DICTIONARY))


# ---------------------------------------------------------------- datos anteriores (S10-54)


def _supplier(name, tax_id, *, former=False):
    return KnownParty(
        role=PartyRole.SUPPLIER, names=(name,), tax_ids=(tax_id,), addresses=(), former=former
    )


def _restored(text, *parties, ocr):
    table = AliasTable()
    output = rules.pseudonymize_text(text, AccountDictionary(parties), table, ocr_tolerant=ocr)
    return output, table.restore(output)


@pytest.mark.req("RN-11")
@pytest.mark.req("RNF-06")
@pytest.mark.parametrize("ocr", [True, False])
def test_una_mala_lectura_ya_corregida_se_restituye_bien_si_el_ocr_la_repite(ocr):
    text = "Suministros Perec, NIF B12345614"
    now = _supplier("Suministros Pérez", "B12345674")
    before = _supplier("Suministros Perec", "B12345614", former=True)

    output, restored = _restored(text, now, before, ocr=ocr)

    assert "Perec" not in output
    assert "B12345614" not in output
    # En un PDF con texto, lo impreso es lo impreso.
    assert restored == ("Suministros Pérez, NIF B12345674" if ocr else text)


@pytest.mark.req("RN-11")
@pytest.mark.parametrize("ocr", [True, False])
def test_un_dato_anterior_mas_largo_que_el_de_ahora_no_deja_el_resto_en_claro(ocr):
    now = _supplier("Ana Ruiz", "B12345674")
    before = _supplier("Ana Ruiz Gil", "B39145198", former=True)

    output, restored = _restored("Obra de Ana Ruiz Gil", now, before, ocr=ocr)

    assert "Gil" not in output
    assert restored == "Obra de Ana Ruiz Gil"


@pytest.mark.req("RN-11")
def test_lo_que_solo_cambia_en_las_tildes_se_restituye_como_esta_ahora():
    now = _supplier("Suministros Pérez", "B12345674")
    before = _supplier("Suministros Perez", "B39145198", former=True)

    _, restored = _restored("Suministros Perez", now, before, ocr=False)

    assert restored == "Suministros Pérez"


@pytest.mark.req("RN-11")
def test_un_guion_registrado_como_direccion_no_impide_usar_la_ia():
    party = KnownParty(role=PartyRole.CUSTOMER, names=("Ana Ruiz",), addresses=("-",))

    output, _ = _restored("Ana Ruiz - dos manos", party, ocr=False)

    assert output == "[CLIENTE_1] - dos manos"
