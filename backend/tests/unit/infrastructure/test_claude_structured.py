"""ClaudeStructuredLlm contra respuestas HTTP sintéticas: sin red y sin la API de pago (ADR-008).

El SDK real de Anthropic habla con un transporte simulado de httpx2. Se
comprueba la petición que saldría (modelo y ``effort`` de la configuración,
salida estructurada, caché del sistema, nada de ``temperature`` ni de
``tool_choice``) y la traducción de cada respuesta y de cada error.
"""

import asyncio
import json
from typing import Any

import anthropic
import httpx2
import pytest
from pydantic import SecretStr

from kapataz.application.interpretation.prompts import extraction_prompt, extraction_task
from kapataz.application.interpretation.schemas import ExtractionOutput, output_json_schema
from kapataz.application.ports.llm import LlmUnavailableError
from kapataz.application.ports.pseudonymizer import AliasTable
from kapataz.application.ports.structured_llm import (
    AiRouteSettings,
    DocumentPagePrompt,
    Effort,
    LlmInvalidOutputError,
    LlmNotConfiguredError,
    LlmRefusalError,
    LlmRequestError,
    LlmRoute,
    LlmUsage,
    StructuredRequest,
    render_document,
)
from kapataz.domain.documents.extraction import DocumentKind
from kapataz.domain.documents.source_document import TextSource
from kapataz.infrastructure.llm.claude_structured import ClaudeStructuredLlm
from kapataz.infrastructure.llm.static_ai_settings import StaticAiSettings
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer
from tests.interpretation_support import (
    CUSTOMER_NAME,
    CUSTOMER_NIF,
    INVOICE_PAGE,
    dictionary,
    extraction_data,
)

# El modelo de las pruebas es un nombre inventado: el de verdad solo sale de
# platform_settings (RF-SA-02).
SETTINGS = AiRouteSettings(model="modelo-de-prueba", effort=Effort.LOW)
API_KEY = "clave-de-prueba-no-real"


def _request() -> StructuredRequest[ExtractionOutput]:
    page = asyncio.run(
        FakePseudonymizer().pseudonymize(
            INVOICE_PAGE, dictionary=dictionary(), aliases=AliasTable()
        )
    )
    return StructuredRequest(
        route=LlmRoute.EXTRACTION,
        system=extraction_prompt().system,
        document=(DocumentPagePrompt(1, TextSource.PDF_TEXT, page),),
        task=extraction_task(DocumentKind.INVOICE),
        output=ExtractionOutput,
        max_output_tokens=16_000,
    )


def _message(text: str, *, stop_reason: str = "end_turn") -> dict[str, object]:
    return {
        "id": "msg_prueba",
        "type": "message",
        "role": "assistant",
        "model": SETTINGS.model,
        # Con pensamiento adaptativo la respuesta puede empezar por un bloque thinking.
        "content": [
            {"type": "thinking", "thinking": "", "signature": "firma"},
            {"type": "text", "text": text},
        ],
        "stop_reason": stop_reason,
        "stop_sequence": None,
        "usage": {
            "input_tokens": 1800,
            "output_tokens": 420,
            "cache_creation_input_tokens": 0,
            "cache_read_input_tokens": 1500,
        },
    }


def _error(status: int, kind: str) -> httpx2.Response:
    return httpx2.Response(
        status,
        json={"type": "error", "error": {"type": kind, "message": "error simulado"}},
        headers={"request-id": "req_prueba"},
    )


class Api:
    """Transporte simulado: guarda cada petición y responde lo preparado."""

    def __init__(self, *responses: httpx2.Response | Exception) -> None:
        self._responses = list(responses)
        self.bodies: list[dict[str, Any]] = []
        self.headers: list[httpx2.Headers] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.bodies.append(json.loads(request.content))
        self.headers.append(request.headers)
        response = self._responses.pop(0)
        if isinstance(response, Exception):
            raise response
        return response

    def llm(self, settings: StaticAiSettings | None = None) -> ClaudeStructuredLlm:
        client = anthropic.AsyncAnthropic(
            api_key=API_KEY,
            max_retries=0,
            http_client=httpx2.AsyncClient(transport=httpx2.MockTransport(self.handler)),
        )
        return ClaudeStructuredLlm(
            SecretStr(API_KEY),
            settings or StaticAiSettings({LlmRoute.EXTRACTION: SETTINGS}),
            client=client,
        )


def _generate(api: Api, settings: StaticAiSettings | None = None):
    return asyncio.run(api.llm(settings).generate(_request()))


def _ok() -> httpx2.Response:
    return httpx2.Response(200, json=_message(json.dumps(extraction_data())))


@pytest.mark.req("RF-SA-02")
@pytest.mark.req("RF-IN-03")
def test_la_peticion_usa_el_modelo_y_el_effort_de_la_configuracion():
    api = Api(_ok())
    settings = StaticAiSettings({LlmRoute.EXTRACTION: SETTINGS})

    reply = _generate(api, settings)

    [body] = api.bodies
    assert settings.reads == [LlmRoute.EXTRACTION]
    assert body["model"] == "modelo-de-prueba"
    assert body["max_tokens"] == 16_000
    assert body["output_config"] == {
        "effort": "low",
        "format": {"type": "json_schema", "schema": output_json_schema(ExtractionOutput)},
    }
    # Parámetros que claude-opus-5-6 no admite o que no queremos (docs del 28/12/2026).
    for absent in ("temperature", "top_p", "top_k", "tool_choice", "tools", "thinking"):
        assert absent not in body
    assert "fallbacks" not in body
    assert reply.model == "modelo-de-prueba"
    assert reply.effort is Effort.LOW
    assert reply.output.number.value == "F-2026-0007"
    assert reply.usage.cache_read_input_tokens == 1500


@pytest.mark.req("RN-05")
@pytest.mark.req("RN-11")
@pytest.mark.owasp("LLM01")
def test_el_sistema_va_cacheado_y_el_documento_delimitado_en_el_mensaje_del_usuario():
    api = Api(_ok())

    _generate(api)

    [body] = api.bodies
    [system] = body["system"]
    assert system == {
        "type": "text",
        "text": extraction_prompt().system.text,
        "cache_control": {"type": "ephemeral"},
    }
    [message] = body["messages"]
    assert message["role"] == "user"
    document, task = message["content"]
    assert document == {"type": "text", "text": render_document(_request().document)}
    assert task["text"].startswith("Extrae los datos")
    sent = json.dumps(body, ensure_ascii=False)
    assert CUSTOMER_NAME not in sent
    assert CUSTOMER_NIF not in sent


@pytest.mark.req("RF-SA-02")
@pytest.mark.req("RNF-08")
def test_sin_modelo_configurado_no_se_envia_nada():
    api = Api()

    with pytest.raises(LlmNotConfiguredError):
        _generate(api, StaticAiSettings())
    assert api.bodies == []


@pytest.mark.req("RF-IN-03")
@pytest.mark.owasp("LLM05")
def test_stop_reason_se_comprueba_antes_de_leer():
    with pytest.raises(LlmRefusalError):
        _generate(Api(httpx2.Response(200, json=_message("", stop_reason="refusal"))))
    with pytest.raises(LlmInvalidOutputError) as cut:
        _generate(Api(httpx2.Response(200, json=_message('{"emisor":', stop_reason="max_tokens"))))
    assert cut.value.truncated
    with pytest.raises(LlmInvalidOutputError) as other:
        _generate(Api(httpx2.Response(200, json=_message("{}", stop_reason="tool_use"))))
    assert not other.value.truncated


@pytest.mark.req("RF-UC-01")
@pytest.mark.owasp("LLM10")
@pytest.mark.parametrize(
    ("text", "stop_reason", "error"),
    [
        ("", "refusal", LlmRefusalError),
        ('{"emisor":', "max_tokens", LlmInvalidOutputError),
        ("{}", "end_turn", LlmInvalidOutputError),
        # claude-opus-5-6: 200 y contenido vacío o a medias, que no se lee.
        ("", "schema_enforcement_failed", LlmInvalidOutputError),
    ],
)
def test_una_respuesta_que_no_sirve_lleva_sus_tokens_para_contabilizarlos(text, stop_reason, error):
    with pytest.raises(error) as caught:
        _generate(Api(httpx2.Response(200, json=_message(text, stop_reason=stop_reason))))

    assert caught.value.model == SETTINGS.model
    assert caught.value.usage == LlmUsage(
        input_tokens=1800, output_tokens=420, cache_read_input_tokens=1500
    )


@pytest.mark.req("RF-IN-03")
@pytest.mark.owasp("LLM05")
def test_una_respuesta_fuera_del_esquema_es_un_error_sin_el_contenido():
    text = json.dumps({**extraction_data(), "total": {"valor": "1.210,00", "confianza": "alta"}})

    with pytest.raises(LlmInvalidOutputError) as caught:
        _generate(Api(httpx2.Response(200, json=_message(text))))

    assert "1.210,00" not in str(caught.value)
    assert caught.value.__cause__ is None


@pytest.mark.req("RNF-08")
@pytest.mark.parametrize(
    ("response", "error"),
    [
        (_error(429, "rate_limit_error"), LlmUnavailableError),
        (_error(529, "overloaded_error"), LlmUnavailableError),
        (_error(500, "api_error"), LlmUnavailableError),
        (_error(401, "authentication_error"), LlmUnavailableError),
        (_error(400, "invalid_request_error"), LlmRequestError),
        (httpx2.ReadTimeout("tiempo agotado"), LlmUnavailableError),
        (httpx2.ConnectError("sin red"), LlmUnavailableError),
    ],
)
def test_los_errores_de_la_api_se_traducen(response, error):
    with pytest.raises(error) as caught:
        _generate(Api(response))

    assert caught.value.__cause__ is None
    assert "error simulado" not in str(caught.value)


@pytest.mark.req("RN-11")
@pytest.mark.owasp("LLM02")
def test_los_logs_solo_llevan_metadatos(captured_logs):
    _generate(Api(_ok()))
    with pytest.raises(LlmUnavailableError):
        _generate(Api(_error(500, "api_error")))

    logs = captured_logs.getvalue()
    events = [json.loads(line) for line in logs.splitlines()]
    assert {event["event"] for event in events} >= {"llm_peticion", "llm_error"}
    request_log = next(event for event in events if event["event"] == "llm_peticion")
    assert request_log["tokens_entrada"] == 1800
    assert request_log["modelo"] == "modelo-de-prueba"
    for forbidden in ("[CLIENTE_1]", "Cuadro eléctrico", "F-2026-0007", API_KEY, "error simulado"):
        assert forbidden not in logs


@pytest.mark.owasp("LLM02")
@pytest.mark.req("RN-11")
def test_la_clave_y_el_documento_no_aparecen_en_las_representaciones():
    assert API_KEY not in repr(Api().llm())
    shown = repr(_request())
    assert "[CLIENTE_1]" not in shown
    assert "Cuadro" not in shown
