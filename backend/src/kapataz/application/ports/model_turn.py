"""ModelTurn: los bloques que produjo el propio modelo dentro del turno (ADR-030, ADR-006).

Es la excepción explícita a «solo ``SanitizedPrompt``» que aprobó Borja en la
fase 1 del Bloque 6: en el bucle del agente, la API exige que la respuesta con
las llamadas a herramientas (el pensamiento firmado, el texto y los
``tool_use``) se le devuelva **tal cual** en la iteración siguiente. No es
texto nuestro: salió de Claude, que solo ve seudónimos.

Este módulo está protegido por import-linter: solo lo importan
``application.ports.llm`` (que reexporta ``ModelTurn``) y los adaptadores de
``infrastructure.llm``, que son los únicos que crean uno (``mint_model_turn``)
a partir de la respuesta que recibieron y los únicos que leen su contenido
(``model_turn_payload``). El resto del código lo pasa de una iteración a la
siguiente sin poder crearlo ni meterle texto.
"""

import json
from typing import Final, final

# Solo los adaptadores del modelo tienen esta llave (contrato de import-linter).
_MINT_KEY: Final = object()


@final
class ModelTurn:
    """Respuesta del modelo que se le devuelve en la iteración siguiente del mismo turno.

    ``producer`` dice qué adaptador la creó y ``model``, qué modelo: un
    adaptador rechaza la de otro. ``tool_call_ids`` son los identificadores de
    las llamadas a herramientas que contiene, para casar cada resultado con su
    llamada. El contenido no se muestra en el ``repr`` ni se puede leer fuera de
    ``infrastructure.llm``.
    """

    __slots__ = ("_model", "_payload", "_producer", "_tool_call_ids")

    def __init__(
        self,
        payload: str,
        *,
        producer: str,
        model: str,
        tool_call_ids: tuple[str, ...],
        _key: object = None,
    ) -> None:
        if _key is not _MINT_KEY:
            msg = "ModelTurn solo lo construye el adaptador del modelo (ADR-030)."
            raise TypeError(msg)
        self._payload = payload
        self._producer = producer
        self._model = model
        self._tool_call_ids = tool_call_ids

    def __init_subclass__(cls) -> None:
        msg = "ModelTurn no admite subclases."
        raise TypeError(msg)

    @property
    def producer(self) -> str:
        return self._producer

    @property
    def model(self) -> str:
        return self._model

    @property
    def tool_call_ids(self) -> tuple[str, ...]:
        return self._tool_call_ids

    def __repr__(self) -> str:
        return (
            f"ModelTurn(producer={self._producer!r}, model={self._model!r}, "
            f"tool_calls={len(self._tool_call_ids)})"
        )

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, ModelTurn)
            and other._payload == self._payload
            and other._producer == self._producer
            and other._model == self._model
        )

    def __hash__(self) -> int:
        return hash((self._payload, self._producer, self._model))

    def __reduce__(self) -> tuple[object, ...]:
        # Ni copy ni pickle crean uno sin pasar por el adaptador.
        msg = "ModelTurn no se copia ni se serializa."
        raise TypeError(msg)


def mint_model_turn(
    blocks: list[dict[str, object]],
    *,
    producer: str,
    model: str,
    tool_call_ids: tuple[str, ...],
) -> ModelTurn:
    """Uso exclusivo de los adaptadores de ``infrastructure.llm`` (import-linter).

    ``blocks`` son los bloques de la respuesta en el formato en que se
    devuelven a la API. Se guardan como JSON: inmutables y exactos.
    """
    payload = json.dumps(blocks, ensure_ascii=False, separators=(",", ":"))
    return ModelTurn(
        payload, producer=producer, model=model, tool_call_ids=tool_call_ids, _key=_MINT_KEY
    )


def model_turn_payload(turn: ModelTurn) -> list[dict[str, object]]:
    """Los bloques tal como se devuelven a la API. Uso exclusivo de ``infrastructure.llm``."""
    blocks: list[dict[str, object]] = json.loads(turn._payload)  # noqa: SLF001 - el módulo es su dueño
    return blocks
