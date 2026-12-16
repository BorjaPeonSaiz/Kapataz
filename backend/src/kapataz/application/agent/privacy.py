"""Seudonimización y restitución de un turno del chat (RN-11, ADR-030, P-06).

Una ``ChatPrivacy`` por petición, con su tabla de equivalencias, que nace al
empezar el turno y muere con él (Borja, 04/12/2026): **nunca se guarda**. Se
reconstruye desde la conversación guardada (texto real) y el diccionario de
la cuenta, en el mismo orden cada vez, así que el mismo cliente recibe el
mismo seudónimo en todo el turno.

Todo lo que va al modelo pasa por aquí y sale como ``SanitizedPrompt``: el
historial, el mensaje (con la fecha de hoy delimitada) y cada resultado de
herramienta. Si el seudonimizador falla, lanza ``PseudonymizationError`` y no
se envía nada (fallo cerrado).

Lo que se ha tapado una vez se tapa en el resto del turno (``reuse_aliases``):
el nombre de un cliente nuevo vuelve, ya restituido, en el resultado de la
propuesta, y ahí el reconocimiento de nombres suele no verlo (S7-01).

La restitución tiene dos caras (P-06):

- **lo que lee el usuario** (``StreamRestorer``): todos los seudónimos de la
  tabla, mientras llega el texto;
- **lo que manda el modelo a una herramienta**: solo los tipos que admite
  cada campo (``ToolSchema.restore``). Un ``[NIF_1]`` en un campo de nombre
  se queda como está, igual que un seudónimo que no es de esta petición.
"""

from collections.abc import Mapping, Sequence
from datetime import date
from typing import Final

from kapataz.application.agent.results import RESULT_TAG, TODAY_TAG, neutralize_tags
from kapataz.application.ports.agent import MessageRole, StoredMessage
from kapataz.application.ports.llm import ChatTurn
from kapataz.application.ports.pseudonymizer import (
    AccountDictionary,
    AliasKind,
    AliasTable,
    PseudonymizationError,
    PseudonymizerPort,
    SanitizedPrompt,
    StreamRestorer,
)

_WEEKDAYS: Final = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


class ChatPrivacy:
    """La seudonimización de un turno. La tabla no sale de aquí ni se registra."""

    def __init__(self, pseudonymizer: PseudonymizerPort, dictionary: AccountDictionary) -> None:
        self._pseudonymizer = pseudonymizer
        self._dictionary = dictionary
        self._aliases = AliasTable()

    def __repr__(self) -> str:
        return f"ChatPrivacy(aliases={len(self._aliases)})"

    async def history(self, messages: Sequence[StoredMessage]) -> tuple[ChatTurn, ...]:
        """El historial seudonimizado. Empieza siempre por un mensaje del usuario.

        Sus etiquetas que imitan las nuestras se neutralizan como en el mensaje
        nuevo (S6-09): un mensaje guardado, o una respuesta del modelo que copió
        algo de un documento, no puede abrir ni cerrar un bloque de datos.
        """
        turns: list[ChatTurn] = []
        for message in messages:
            if not turns and message.role is not MessageRole.USER:
                continue
            text = await self._sanitize(neutralize_tags(message.content))
            if message.role is MessageRole.USER:
                turns.append(ChatTurn(role="user", text=text))
            else:
                turns.append(ChatTurn(role="assistant", text=text))
        return tuple(turns)

    async def message(self, text: str, *, today: date) -> SanitizedPrompt:
        """El mensaje del usuario, con la fecha de hoy delimitada delante (fuera del caché)."""
        weekday = _WEEKDAYS[today.weekday()]
        header = f"<{TODAY_TAG}>{today.isoformat()} ({weekday})</{TODAY_TAG}>\n"
        sanitized = await self._sanitize(header + neutralize_tags(text))
        if not sanitized.text.startswith(header):
            # La etiqueta es nuestra: si el seudonimizador la toca, algo va mal.
            msg = "La fecha del mensaje no ha llegado intacta."
            raise PseudonymizationError(msg)
        return sanitized

    async def tool_result(self, rendered: str) -> SanitizedPrompt:
        """Un resultado ya delimitado (``render_result``), seudonimizado entero."""
        sanitized = await self._sanitize(rendered)
        opening = rendered.split("\n", 1)[0]
        if not (sanitized.text.startswith(opening) and sanitized.text.endswith(f"</{RESULT_TAG}>")):
            # Si el seudonimizador cambia los delimitadores, el resultado ya no
            # va marcado como dato: no se envía (fallo cerrado).
            msg = "El resultado de la herramienta ha perdido sus delimitadores."
            raise PseudonymizationError(msg)
        return sanitized

    async def fixed(self, text: str) -> SanitizedPrompt:
        """Un texto nuestro, sin datos (un error de herramienta); pasa igual por la puerta única."""
        return await self._sanitize(text)

    def restorer(self) -> StreamRestorer:
        """Para lo que lee el usuario: restituye todos los seudónimos de la tabla."""
        return StreamRestorer(self._aliases)

    def restore_arguments(
        self, arguments: Mapping[str, object], kinds_by_field: Mapping[str, frozenset[AliasKind]]
    ) -> dict[str, object]:
        """Los parámetros de una llamada con los seudónimos restituidos según su campo (P-06).

        El campo de una lista de objetos se nombra con su ruta («lineas.concepto»).
        """
        return self._restored(arguments, kinds_by_field, "")

    def _restored(
        self,
        arguments: Mapping[str, object],
        kinds_by_field: Mapping[str, frozenset[AliasKind]],
        prefix: str,
    ) -> dict[str, object]:
        restored: dict[str, object] = {}
        for key, value in arguments.items():
            path = prefix + key
            kinds = kinds_by_field.get(path)
            match value:
                case str() if kinds:
                    restored[key] = self._aliases.restore(value, kinds=kinds)
                case list() | tuple():
                    restored[key] = [
                        self._restored(item, kinds_by_field, f"{path}.")
                        if isinstance(item, Mapping)
                        else item
                        for item in value
                    ]
                case _:
                    restored[key] = value
        return restored

    async def _sanitize(self, text: str) -> SanitizedPrompt:
        return await self._pseudonymizer.pseudonymize(
            text, dictionary=self._dictionary, aliases=self._aliases, reuse_aliases=True
        )
