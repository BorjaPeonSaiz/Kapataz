"""El servidor con el que se graba el vídeo de la demo (docs/portafolio/guion-demo.md).

    python -m tests.browser.video_server

El de las pruebas de navegador (``server.py``) con tres piezas de verdad que
aquellas no necesitan: la seudonimización (Presidio), la lectura de documentos
(pdfplumber y Tesseract) y la voz (Whisper), en este mismo proceso para que use
el mismo reloj. Por eso corre en la imagen y no en Windows.

La IA es simulada y el vídeo lo dice siempre: aquí se decide qué herramienta
pide el asistente y con qué frase contesta, y lo que «lee» de un documento sale
de su verdad de referencia. Los importes no: van en marcadores, que rellena el
servidor (RN-02). Sin clave de la API, así que nada puede costar dinero.
"""

import asyncio
import json
import os
import re
import tempfile
from collections.abc import AsyncIterator, Callable, Sequence
from pathlib import Path
from typing import Any, Final
from unittest.mock import patch

from pydantic import BaseModel

from kapataz import bootstrap
from kapataz.application.interpretation.account_dictionary import UnitOfWorkAccountDictionary
from kapataz.application.interpretation.interpreter import LlmDocumentInterpreter
from kapataz.application.ports.llm import ChatEvent, ChatRequest
from kapataz.application.ports.purchases import PurchaseUnitOfWorkFactory
from kapataz.application.ports.structured_llm import StructuredRequest, render_document
from kapataz.infrastructure.llm.fake_llm import FakeLlm, FakeReply, FakeToolCall
from kapataz.infrastructure.llm.fake_structured import FakeStructuredLlm
from kapataz.infrastructure.privacy.presidio_pseudonymizer import PresidioPseudonymizer
from kapataz.infrastructure.settings import Settings, VoiceWorkerSettings
from tests.browser import server

# ``server`` ha puesto tools/ en la ruta.
from estimate_eval_cost import truth_responder  # isort: skip

VOICE_URL: Final = server.DATABASE_URL.replace("kapataz_app:app-ci", "kapataz_voice:voice-ci")
EVALS: Final = server.BACKEND.parent / "evals"
# Los documentos que se suben en el vídeo, por un texto que solo lleva cada uno.
UPLOADED: Final = {
    "F-2025-0003": EVALS / "extraction" / "electricista" / "doc-004.json",
    "FV25-7718": EVALS / "purchases" / "electricista" / "doc-002.json",
}

type Result = dict[str, Any]
type Step = Callable[[str, Sequence[Result]], FakeReply]

_LABEL: Final = re.compile(r"\[[A-Z]+_\d+\]")
_BODY: Final = re.compile(r"^\s*<[^>]*>\n(.*)\n</[^>]*>\s*$", re.DOTALL)


def _call(name: str, **arguments: object) -> FakeReply:
    return FakeReply(tool_calls=(FakeToolCall(name, arguments),))


def _mark(path: str) -> str:
    return f"\u27e6{path}\u27e7"


def _debts(_: str, results: Sequence[Result]) -> FakeReply:
    lines = [
        f"{item['nombre_cliente']}, {_mark(f'r1.facturas.{n}.pendiente')}"
        for n, item in enumerate(results[0]["facturas"], 1)
    ]
    return FakeReply(
        text=f"Te deben {_mark('r1.total_pendiente')} en {len(lines)} facturas, y todas han "
        f"vencido: {'; '.join(lines)}."
    )


def _find_customer(message: str, _: Sequence[Result]) -> FakeReply:
    label = _LABEL.search(message)
    # Sin etiqueta, Presidio no ha reconocido el nombre: mejor que falle la toma.
    assert label is not None, "El nombre del cliente ha llegado sin seudonimizar."
    return _call("buscar_clientes", texto=label.group())


def _which_customer(_: str, results: Sequence[Result]) -> FakeReply:
    customers = results[0]["clientes"]
    return FakeReply(
        text=f"Tienes {len(customers)} clientes que se llaman {customers[0]['nombre']}. "
        "¿De cuál me hablas? Dime algo que los distinga, como la obra o la fecha."
    )


def _quote(_: str, results: Sequence[Result]) -> FakeReply:
    return _call(
        "proponer_presupuesto",
        cliente_id=results[0]["clientes"][0]["cliente"],
        asunto="Ampliación de puntos de luz y enchufes, con cuadro nuevo",
        lineas=[
            {"concepto": "Punto de luz sencillo", "cantidad": "6", "unidad": "ud"},
            {"concepto": "Base de enchufe", "cantidad": "4", "unidad": "ud"},
            {
                "concepto": "Cuadro general de mando y protección",
                "cantidad": "1",
                "unidad": "ud",
            },
        ],
    )


def _payment(_: str, results: Sequence[Result]) -> FakeReply:
    invoice = next(i for i in results[0]["facturas"] if i["numero"] == "FK-2026-0004")
    return _call("proponer_cobro", factura_id=invoice["ref"], forma="transferencia")


def _cost(_: str, results: Sequence[Result]) -> FakeReply:
    price = results[0]["precios"][0]
    kind = "Es lo que pagaste" if price["tipo"] == "pagado" else "Es una oferta"
    day = "/".join(reversed(price["fecha"].split("-")))
    return FakeReply(
        text=f"El foco empotrable te sale a {_mark('r1.precios.1.precio_unitario_sin_iva')} "
        f"sin IVA. {kind}: {price['nombre_proveedor']}, {day}."
    )


def _say(text: str) -> Step:
    return lambda _message, _results: FakeReply(text=text)


# Palabras del mensaje, en minúsculas, y los pasos del turno en orden.
SCRIPTS: Final[tuple[tuple[str, tuple[Step, ...]], ...]] = (
    ("me debe", (lambda _m, _r: _call("pendientes_de_cobro"), _debts)),
    ("le he facturado", (_find_customer, _which_customer)),
    (
        "presupuesto para",
        (
            _find_customer,
            _quote,
            _say("Te dejo la propuesta para que la revises. Si está bien, confírmala."),
        ),
    ),
    (
        "me ha pagado",
        (
            lambda _m, _r: _call("pendientes_de_cobro"),
            _payment,
            _say("He preparado el cobro. Revísalo y confírmalo en la tarjeta."),
        ),
    ),
    ("me sale", (lambda _m, _r: _call("precio_de_coste", concepto="foco empotrable"), _cost)),
)


class VideoLlm:
    """El asistente del vídeo: elige el guion por el mensaje y lee los resultados del turno."""

    async def is_available(self) -> bool:
        return True

    async def stream_chat(self, request: ChatRequest) -> AsyncIterator[ChatEvent]:
        message = request.message.text
        steps = next(steps for words, steps in SCRIPTS if words in message.lower())
        results = [_parse(result.content.text) for step in request.steps for result in step.results]
        reply = steps[len(request.steps)](message, results)
        # Para que se lea «Consultando…» y la respuesta llegue a trozos.
        await asyncio.sleep(1.2)
        async for event in FakeLlm(script=[reply], delay_seconds=0.05).stream_chat(request):
            yield event


def _parse(content: str) -> Result:
    body = _BODY.match(content)
    assert body is not None, "El resultado de la herramienta no tiene el formato esperado."
    result: Result = json.loads(body.group(1))
    assert "error" not in result, f"La herramienta ha fallado: {result['error']}"
    return result


def _read_document(request: StructuredRequest[BaseModel]) -> BaseModel:
    text = render_document(request.document)
    truth = next(path for number, path in UPLOADED.items() if number in text)
    return truth_responder(json.loads(truth.read_text(encoding="utf-8")))(request)


async def _serve(settings: Settings, voice: VoiceWorkerSettings, files: Path) -> None:
    mailbox, clock = server.Mailbox(), server.RunningClock()

    def interpreter(
        _settings: Settings, _engine: object, uow_factory: PurchaseUnitOfWorkFactory
    ) -> LlmDocumentInterpreter:
        return LlmDocumentInterpreter(
            PresidioPseudonymizer(),
            FakeStructuredLlm(responder=_read_document),
            UnitOfWorkAccountDictionary(uow_factory),
            clock,
        )

    with patch.multiple(
        bootstrap,
        SystemClock=lambda: clock,
        build_email=lambda _settings: mailbox,
        build_llm=lambda _settings, _ai_settings: VideoLlm(),
        build_interpreter=interpreter,
        build_chat_pseudonymizer=lambda _settings: PresidioPseudonymizer(timeout=30),
    ):
        async with asyncio.TaskGroup() as group:
            group.create_task(server.serve(settings, mailbox, clock, files))
            group.create_task(
                bootstrap.run_voice_worker_process(voice, heartbeat_path=files / "latido-voz")
            )


def main() -> None:
    server._migrate()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        files = Path(directory)
        settings = server._settings(files)
        voice = VoiceWorkerSettings(
            _env_file=None,
            app_env="local",
            database_url=VOICE_URL,
            voice_audio_dir=settings.voice_audio_dir,
            voice_backend="whisper",
            voice_model=os.environ["VOICE_MODEL"],
            voice_cpu_threads=4,
        )
        asyncio.run(_serve(settings, voice, files))


if __name__ == "__main__":
    main()
