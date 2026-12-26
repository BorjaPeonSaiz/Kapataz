"""Prompts de la ingesta, leídos de sus ficheros versionados (ADR-019, docs/04 §3.6).

Cada fichero de ``prompts/`` empieza con ``<!-- kapataz:prompt <nombre> <versión> -->``
y tiene dos partes separadas por ``<!-- kapataz:tarea -->``: el prompt de
sistema y la petición que va después del documento. Cambiar el texto exige
subir la versión, y la huella cambia sola: la evaluación la compara con la del
último informe (docs/04 §2, principio 8).

Los prompts no llevan datos del usuario ni secretos (LLM07): son el prefijo
estable que se guarda en caché (ADR-028).
"""

import hashlib
import json
import re
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from typing import Final

from pydantic import BaseModel

from kapataz.application.interpretation.schemas import (
    ClassificationOutput,
    ExtractionOutput,
    output_json_schema,
)
from kapataz.application.ports.structured_llm import SystemPrompt, TaskInstruction
from kapataz.domain.documents.extraction import DocumentKind

_HEADER = re.compile(r"\A<!-- kapataz:prompt (?P<name>[a-z_]+) (?P<version>[0-9]+) -->\n")
_TASK_MARKER: Final = "<!-- kapataz:tarea -->\n"
_KIND_PLACEHOLDER: Final = "{clase}"
_KIND_TEXT: Final = {
    DocumentKind.INVOICE: "una factura emitida por el autónomo",
    DocumentKind.QUOTE: "un presupuesto del autónomo",
    DocumentKind.SUPPLIER_INVOICE: "una factura de un proveedor, que el autónomo recibe",
    DocumentKind.SUPPLIER_DELIVERY_NOTE: "un albarán de un proveedor, que el autónomo recibe",
    DocumentKind.SUPPLIER_OFFER: (
        "un presupuesto o una tarifa de un proveedor, que el autónomo recibe"
    ),
}


class PromptFileError(Exception):
    """Un fichero de prompt no tiene el formato esperado: es un fallo de despliegue."""


@dataclass(frozen=True, slots=True)
class RoutePrompt:
    system: SystemPrompt
    task: str


def _load(name: str, output: type[BaseModel]) -> RoutePrompt:
    raw = files("kapataz.application.interpretation").joinpath("prompts", f"{name}.md")
    content = raw.read_text(encoding="utf-8").replace("\r\n", "\n")
    header = _HEADER.match(content)
    if header is None or header["name"] != name:
        msg = f"El prompt {name} no empieza con su cabecera de versión."
        raise PromptFileError(msg)
    body = content[header.end() :]
    if body.count(_TASK_MARKER) != 1:
        msg = f"El prompt {name} no separa una sola vez el sistema de la tarea."
        raise PromptFileError(msg)
    system_text, task_text = (part.strip() for part in body.split(_TASK_MARKER))
    schema = json.dumps(output_json_schema(output), sort_keys=True, ensure_ascii=False)
    fingerprint = hashlib.sha256(f"{content}\n{schema}".encode()).hexdigest()
    return RoutePrompt(
        system=SystemPrompt(
            name=name, version=header["version"], text=system_text, fingerprint=fingerprint
        ),
        task=task_text,
    )


@cache
def classification_prompt() -> RoutePrompt:
    return _load("clasificacion", ClassificationOutput)


@cache
def extraction_prompt() -> RoutePrompt:
    prompt = _load("extraccion", ExtractionOutput)
    if _KIND_PLACEHOLDER not in prompt.task:
        msg = "La tarea de extracción no dice dónde va la clase del documento."
        raise PromptFileError(msg)
    return prompt


def classification_task() -> TaskInstruction:
    return TaskInstruction(classification_prompt().task)


def extraction_task(kind: DocumentKind) -> TaskInstruction:
    """La tarea con la clase del documento: un valor de una lista cerrada, nunca del documento."""
    return TaskInstruction(extraction_prompt().task.replace(_KIND_PLACEHOLDER, _KIND_TEXT[kind]))
