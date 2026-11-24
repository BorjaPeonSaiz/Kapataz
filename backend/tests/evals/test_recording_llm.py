"""RecordingLlm y ReplayingLlm: la captura de docs/04 §3.3, sin la API de pago (ADR-008).

Graban lo que sale hacia el adaptador (solo ``SanitizedPrompt``), la respuesta
o el error, y lo reproducen sin llamar a nadie. Corren en CI: no son ``llm``.
"""

import asyncio
import json
from dataclasses import replace
from uuid import UUID

import pytest

from kapataz.application.interpretation.interpreter import LlmDocumentInterpreter
from kapataz.application.interpretation.prompts import extraction_prompt, extraction_task
from kapataz.application.interpretation.schemas import ExtractionOutput
from kapataz.application.ports.ingestion import ExtractedDocument, InterpretationFailedError
from kapataz.application.ports.llm import LlmUnavailableError
from kapataz.application.ports.pseudonymizer import AliasTable
from kapataz.application.ports.structured_llm import (
    DocumentPagePrompt,
    LlmInvalidOutputError,
    LlmRefusalError,
    LlmRoute,
    LlmUsage,
    StructuredRequest,
)
from kapataz.application.use_cases.read_document_text import (
    DocumentPage,
    DocumentText,
    TextSource,
)
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.source_document import FailureReason
from kapataz.domain.documents.source_document import TextSource as DocumentTextSource
from kapataz.infrastructure.clock import FrozenClock
from kapataz.infrastructure.llm.fake_structured import FakeStructuredLlm
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from tests.billing_support import SEED_AT
from tests.documents_support import new_document
from tests.evals.recording_llm import (
    NotSanitizedError,
    RecordingLlm,
    ReplayingLlm,
    ReplayMissError,
    read_recording,
)
from tests.interpretation_support import (
    CUSTOMER_NAME,
    CUSTOMER_NIF,
    INVOICE_PAGE,
    StaticDictionary,
    classification_output,
    dictionary,
    extraction_output,
)

pytestmark = [pytest.mark.req("RNF-17"), pytest.mark.req("RNF-06"), pytest.mark.owasp("LLM02")]

FIXED_ID = UUID("00000000-0000-4000-8000-000000000001")


def _request(page_text: str = INVOICE_PAGE) -> StructuredRequest[ExtractionOutput]:
    sanitized = asyncio.run(
        FakePseudonymizer().pseudonymize(page_text, dictionary=dictionary(), aliases=AliasTable())
    )
    return StructuredRequest(
        route=LlmRoute.EXTRACTION,
        system=extraction_prompt().system,
        document=(DocumentPagePrompt(1, TextSource.TEXT_LAYER, sanitized),),
        task=extraction_task(DocumentKind.INVOICE),
        output=ExtractionOutput,
        max_output_tokens=16_000,
    )


def test_graba_lo_que_sale_y_la_respuesta(tmp_path):
    path = tmp_path / "llamadas.jsonl"
    recorder = RecordingLlm(
        FakeStructuredLlm({LlmRoute.EXTRACTION: [extraction_output()]}), path=path
    )

    reply = asyncio.run(recorder.generate(_request()))

    [call] = recorder.calls
    assert call.outcome == "ok"
    assert call.stop_reason == "end_turn"
    assert call.route == "extraccion"
    assert call.system_fingerprint == extraction_prompt().system.fingerprint
    assert call.output == reply.output.model_dump(mode="json", by_alias=True)
    assert call.model == "fake-llm"
    assert call.usage is not None
    assert call.usage["input_tokens"] > 0
    # El documento va delimitado y seudonimizado: ni el nombre ni el NIF del cliente.
    assert call.document.startswith("<documento_importado")
    assert CUSTOMER_NAME not in call.payload
    assert CUSTOMER_NIF not in call.payload
    assert read_recording(path) == recorder.calls
    assert json.loads(path.read_text("utf-8"))["request_key"] == call.request_key


@pytest.mark.parametrize(
    ("error", "outcome", "stop_reason"),
    [
        (LlmRefusalError("x", model="m", stop_reason="refusal"), "refusal", "refusal"),
        (
            LlmInvalidOutputError("x", truncated=True, model="m", stop_reason="max_tokens"),
            "invalid_output",
            "max_tokens",
        ),
        (LlmUnavailableError("x"), "unavailable", None),
    ],
)
def test_graba_el_error_y_lo_relanza(error, outcome, stop_reason):
    recorder = RecordingLlm(FakeStructuredLlm({LlmRoute.EXTRACTION: [error]}))

    with pytest.raises(type(error)):
        asyncio.run(recorder.generate(_request()))

    [call] = recorder.calls
    assert (call.outcome, call.stop_reason, call.output) == (outcome, stop_reason, None)


def test_una_pagina_sin_seudonimizar_no_se_graba_ni_se_envia():
    inner = FakeStructuredLlm({LlmRoute.EXTRACTION: [extraction_output()]})
    recorder = RecordingLlm(inner)
    request = _request()
    # Un str en lugar de un SanitizedPrompt: el tipo no lo impide en tiempo de ejecución.
    raw = replace(request.document[0], text=INVOICE_PAGE)
    tampered = replace(request, document=(raw,))

    with pytest.raises(NotSanitizedError):
        asyncio.run(recorder.generate(tampered))

    assert recorder.calls == []
    assert inner.requests == []


def test_reproduce_respuestas_y_errores_en_orden():
    truncated = LlmInvalidOutputError(
        "x", truncated=True, usage=LlmUsage(10, 20), stop_reason="max_tokens"
    )
    recorder = RecordingLlm(
        FakeStructuredLlm({LlmRoute.EXTRACTION: [truncated, extraction_output()]})
    )
    with pytest.raises(LlmInvalidOutputError):
        asyncio.run(recorder.generate(_request()))
    expected = asyncio.run(recorder.generate(_request()))
    replaying = ReplayingLlm(recorder.calls)

    with pytest.raises(LlmInvalidOutputError) as raised:
        asyncio.run(replaying.generate(_request()))
    reply = asyncio.run(replaying.generate(_request()))

    assert raised.value.truncated
    assert raised.value.usage == LlmUsage(10, 20)
    assert reply.output == expected.output
    assert replaying.replayed == 2
    assert list(replaying.pending()) == []


def test_una_peticion_no_grabada_falla_sin_inventar():
    recorder = RecordingLlm(FakeStructuredLlm({LlmRoute.EXTRACTION: [extraction_output()]}))
    asyncio.run(recorder.generate(_request()))
    replaying = ReplayingLlm(recorder.calls)

    with pytest.raises(ReplayMissError):
        asyncio.run(replaying.generate(_request(INVOICE_PAGE + "\nOtra línea")))


def _interpreter(llm):
    return LlmDocumentInterpreter(
        FakePseudonymizer(),
        llm,
        StaticDictionary(),
        FrozenClock(SEED_AT),
        new_id=lambda: FIXED_ID,
    )


def _run(interpreter):
    document = new_document(FIXED_ID).mark_read(DocumentTextSource.PDF_TEXT)
    text = DocumentText((DocumentPage(1, INVOICE_PAGE, TextSource.TEXT_LAYER),))
    return asyncio.run(interpreter.interpret(document, text))


def test_la_ingesta_reproducida_da_la_misma_extraccion(tmp_path):
    path = tmp_path / "ingesta.jsonl"
    fake = FakeStructuredLlm(
        {
            LlmRoute.CLASSIFICATION: [classification_output()],
            LlmRoute.EXTRACTION: [extraction_output()],
        }
    )
    recorded = _run(_interpreter(RecordingLlm(fake, path=path)))

    replayed = _run(_interpreter(ReplayingLlm.from_file(path)))

    assert isinstance(recorded, ExtractedDocument)
    assert replayed == recorded
    assert [call.route for call in read_recording(path)] == ["clasificacion", "extraccion"]


def test_un_error_grabado_se_reproduce_como_el_mismo_fallo():
    recorder = RecordingLlm(
        FakeStructuredLlm({LlmRoute.CLASSIFICATION: [LlmRefusalError("x", stop_reason="refusal")]})
    )
    with pytest.raises(InterpretationFailedError):
        _run(_interpreter(recorder))

    with pytest.raises(InterpretationFailedError) as raised:
        _run(_interpreter(ReplayingLlm(recorder.calls)))

    assert raised.value.reason is FailureReason.INVALID_EXTRACTION
