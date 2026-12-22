"""Normalización, WER y vocabulario de oficio de la evaluación de la voz (docs/04 §4.6, V10).

Frases escritas para la prueba, no sacadas de ``evals/speech/``.
"""

import pytest

from speech_metrics import (
    TermHits,
    WordErrors,
    count_phrase,
    number_words,
    spell_out,
    term_hits,
    word_errors,
    words,
)

pytestmark = pytest.mark.req("RF-VO-02")


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, "cero"),
        (1, "uno"),
        (16, "dieciséis"),
        (21, "veintiuno"),
        (22, "veintidós"),
        (31, "treinta y uno"),
        (60, "sesenta"),
        (100, "cien"),
        (101, "ciento uno"),
        (200, "doscientos"),
        (515, "quinientos quince"),
        (1000, "mil"),
        (1200, "mil doscientos"),
        (21_000, "veintiún mil"),
        (31_000, "treinta y un mil"),
        (100_000, "cien mil"),
        (1_000_000, "un millón"),
        (2_500_000, "dos millones quinientos mil"),
    ],
)
def test_los_numeros_pasan_a_letra(value, expected):
    assert number_words(value) == expected


def test_fuera_de_la_tabla_no_hay_letra():
    with pytest.raises(ValueError, match="fuera de la tabla"):
        number_words(1_000_000_000)


@pytest.mark.parametrize(
    ("whisper", "spoken"),
    [
        ("3 puntos de luz", "tres puntos de luz"),
        ("cable de 2,5", "cable de dos coma cinco"),
        ("cable de 2.5", "cable de dos coma cinco"),
        ("1.200 ladrillos", "mil doscientos ladrillos"),
        ("1.200,50 €", "mil doscientos coma cincuenta euros"),
        ("0,05", "cero coma cero cinco"),
        ("paneles de 60x60", "paneles de sesenta por sesenta"),
        ("paneles de 60 × 60", "paneles de sesenta por sesenta"),
        ("bases de 16 A", "bases de dieciséis amperios"),
        ("de 30 mA", "de treinta miliamperios"),
        ("de 6 mm2", "de seis milímetros cuadrados"),
        ("18 m² de alicatado", "dieciocho metros cuadrados de alicatado"),
        ("1 m³ de arena", "uno metro cúbico de arena"),
        ("25 ml de bordillo", "veinticinco metros lineales de bordillo"),
        ("un piso de 70 m.", "un piso de setenta metros"),
        ("el 21%", "el veintiuno por ciento"),
        ("oficial de 1ª", "oficial de primera"),
        ("el 2.º piso", "el segundo piso"),
        ("de 2 a 3", "de dos a tres"),
    ],
)
def test_las_cifras_y_los_simbolos_de_whisper_pasan_a_letra(whisper, spoken):
    assert words(whisper) == words(spoken)


def test_la_a_minuscula_es_la_preposicion_y_no_amperios():
    assert "amperios" not in spell_out("de 2 a 3")


def test_un_numero_fuera_de_la_tabla_se_queda_en_cifras_y_cuenta_como_error():
    assert words("1000000000 euros") == ("1000000000", "euros")


def test_el_genero_de_los_numerales_no_es_un_error():
    assert words("1 hora y doscientas tejas") == words("una hora y doscientos tejas")
    assert words("21 baldosas") == words("veintiuna baldosas")


def test_minusculas_sin_signos_y_con_tildes():
    assert words("¿Cuánto cobré, el año pasado?") == ("cuánto", "cobré", "el", "año", "pasado")
    assert words("dieciseis") != words("dieciséis")


def test_sin_pasar_las_cifras_a_letra_quedan_como_palabras_distintas():
    assert words("3 puntos", spell_numbers=False) == ("3", "puntos")


def test_wer_con_sustitucion_borrado_e_insercion():
    reference = words("tres puntos de luz sencillos")

    errors = word_errors(reference, words("3 puntos luz sencillo y"))

    assert errors == WordErrors(substitutions=1, deletions=1, insertions=1, reference_words=5)
    assert errors.wer == pytest.approx(3 / 5)


def test_wer_identico_y_vacio():
    reference = words("solera de hormigón")

    assert word_errors(reference, reference).wer == 0
    assert word_errors(reference, ()) == WordErrors(0, 3, 0, 3)


def test_el_wer_del_corpus_suma_los_errores_de_todas_las_grabaciones():
    total = WordErrors(1, 0, 0, 10) + WordErrors(0, 2, 1, 5)

    assert total == WordErrors(1, 2, 1, 15)
    assert total.wer == pytest.approx(4 / 15)


def test_una_referencia_sin_palabras_no_tiene_wer():
    with pytest.raises(ValueError, match="sin palabras"):
        _ = WordErrors(0, 0, 1, 0).wer


def test_las_apariciones_se_cuentan_por_palabras_y_sin_solaparse():
    haystack = words("rozas y más rozas, miliamperios")

    assert count_phrase(haystack, ("rozas",)) == 2
    assert count_phrase(haystack, ("amperios",)) == 0
    assert count_phrase(("a", "a", "a"), ("a", "a")) == 1


@pytest.mark.req("RF-VO-04")
def test_acierto_en_terminos_de_oficio():
    reference = words("Cambiar el diferencial por uno de cuarenta amperios y treinta miliamperios.")
    hypothesis = words("Cambiar el diferencia por uno de 40 A y 30 mA.")

    hits = term_hits(reference, hypothesis, ("diferencial", "amperios", "miliamperios"))

    assert hits == TermHits(hits=2, total=3)


@pytest.mark.req("RF-VO-04")
def test_un_termino_repetido_cuenta_cada_aparicion():
    reference = words("rozas en el salón y rozas en la cocina")

    assert term_hits(reference, words("rozas en el salón y rosas en la cocina"), ("rozas",)) == (
        TermHits(hits=1, total=2)
    )
