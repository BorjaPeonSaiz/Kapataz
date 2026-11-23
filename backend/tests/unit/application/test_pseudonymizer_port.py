"""SanitizedPrompt, tabla de equivalencias y restitución (RN-11, ADR-030).

La restitución usa solo la tabla del ámbito que seudonimizó: un seudónimo que
no está en ella no se restituye (LLM05, T-37), y un seudónimo partido entre dos
fragmentos del streaming se restituye entero.
"""

import copy
import pickle

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kapataz.application.ports.pseudonymizer import (
    AccountDictionary,
    AliasKind,
    AliasTable,
    KnownParty,
    PartyRole,
    SanitizedPrompt,
    StreamRestorer,
)
from kapataz.application.ports.sanitized_prompt import mint_sanitized_prompt

pytestmark = pytest.mark.req("RN-11")


def _table() -> tuple[AliasTable, str, str]:
    table = AliasTable()
    customer = table.alias_for(AliasKind.CUSTOMER, "Marta López García")
    tax_id = table.alias_for(AliasKind.TAX_ID, "12345678Z")
    return table, customer, tax_id


def test_sanitized_prompt_no_se_construye_fuera_del_seudonimizador():
    with pytest.raises(TypeError, match="seudonimizador"):
        SanitizedPrompt("Marta López García")
    with pytest.raises(TypeError, match="seudonimizador"):
        SanitizedPrompt("texto", _key=object())
    with pytest.raises(TypeError, match="subclases"):
        type("Otra", (SanitizedPrompt,), {})


def test_sanitized_prompt_no_se_copia_ni_se_serializa_ni_muestra_el_texto():
    prompt = mint_sanitized_prompt("Factura de [CLIENTE_1]")
    assert prompt.text == "Factura de [CLIENTE_1]"
    assert "CLIENTE" not in repr(prompt)
    for clone in (copy.copy, copy.deepcopy, pickle.dumps):
        with pytest.raises(TypeError):
            clone(prompt)
    assert prompt == mint_sanitized_prompt("Factura de [CLIENTE_1]")


def test_mismo_dato_mismo_seudonimo_y_distintos_no_se_comparten():
    table, customer, tax_id = _table()
    assert customer == "[CLIENTE_1]"
    assert tax_id == "[NIF_1]"
    assert table.alias_for(AliasKind.CUSTOMER, "marta  lópez garcía") == customer
    assert table.alias_for(AliasKind.CUSTOMER, "Juan Ruiz") == "[CLIENTE_2]"
    assert table.alias_for(AliasKind.TAX_ID, "12.345.678-Z", key="nif:12345678Z") == "[NIF_2]"
    assert table.alias_for(AliasKind.TAX_ID, "otro", key="nif:12345678Z") == "[NIF_2]"
    assert len(table) == 4


def test_restitucion_de_seudonimos_conocidos():
    table, customer, tax_id = _table()
    assert table.restore(f"Cliente {customer}, NIF {tax_id}.") == (
        "Cliente Marta López García, NIF 12345678Z."
    )


@pytest.mark.owasp("LLM05")
def test_llm05_seudonimo_desconocido():
    table, _, _ = _table()
    other_scope = AliasTable()
    other_scope.alias_for(AliasKind.CUSTOMER, "Cliente de otra cuenta")
    text = "Facturado a [CLIENTE_7] y [PERSONA_1]; [cliente_1] no es un seudónimo."
    assert table.restore(text) == text
    # La tabla de otro ámbito no restituye los seudónimos de este.
    assert other_scope.restore("[CLIENTE_1]") == "Cliente de otra cuenta"
    assert AliasTable().restore("[CLIENTE_1]") == "[CLIENTE_1]"


def test_restitucion_con_el_seudonimo_partido_entre_fragmentos():
    table, _, _ = _table()
    restorer = StreamRestorer(table)
    chunks = ["Factura para [CLI", "ENTE_", "1] con NIF [", "NIF_1", "]. Fin [", "sin cerrar"]
    emitted = [restorer.feed(chunk) for chunk in chunks]
    # Nada del seudonimo a medias llega al usuario antes de completarse.
    assert emitted[:2] == ["Factura para ", ""]
    output = "".join(emitted) + restorer.flush()
    assert output == "Factura para Marta López García con NIF 12345678Z. Fin [sin cerrar"


def test_restitucion_en_streaming_no_retiene_corchetes_que_no_son_seudonimos():
    table, _, _ = _table()
    restorer = StreamRestorer(table)
    assert restorer.feed("Medida [en metros] y [") == "Medida [en metros] y "
    assert restorer.feed("x] fin") == "[x] fin"
    assert restorer.flush() == ""


@given(
    text=st.text(alphabet=st.sampled_from(list("ab [_]ACDEILNT1")), max_size=60),
    cuts=st.lists(st.integers(min_value=0, max_value=60), max_size=6),
)
def test_streaming_equivale_a_restituir_el_texto_entero(text, cuts):
    table, _, _ = _table()
    text = f"{text}[CLIENTE_1]{text}[NIF_1]"
    positions = sorted({min(cut, len(text)) for cut in cuts})
    pieces = [text[a:b] for a, b in zip([0, *positions], [*positions, len(text)], strict=True)]
    restorer = StreamRestorer(table)
    streamed = "".join(restorer.feed(piece) for piece in pieces) + restorer.flush()
    assert streamed == table.restore(text)


def test_tabla_y_diccionario_no_muestran_datos_en_su_repr():
    table, _, _ = _table()
    party = KnownParty(role=PartyRole.CUSTOMER, names=("Marta López García",), tax_ids=("X",))
    dictionary = AccountDictionary((party,))
    for value in (table, *table, party, dictionary):
        assert "Marta" not in repr(value)
        assert "12345678Z" not in repr(value)
