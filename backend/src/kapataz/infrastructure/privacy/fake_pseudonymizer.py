"""FakePseudonymizer: seudonimizador determinista para CI y pruebas (ADR-008).

Aplica las mismas capas deterministas que ``PresidioPseudonymizer``
(diccionario de la cuenta y patrones) y sustituye el reconocimiento de nombres
de spaCy por una lista fija (``extra_names``). ``fail`` simula un fallo para
comprobar el fallo cerrado (RN-11).
"""

import re
from collections.abc import Sequence

from kapataz.application.ports.pseudonymizer import (
    AccountDictionary,
    AliasKind,
    AliasTable,
    PseudonymizationError,
    SanitizedPrompt,
)
from kapataz.application.ports.sanitized_prompt import mint_sanitized_prompt
from kapataz.infrastructure.privacy.rules import Layer, Span, pseudonymize_text, text_key


class FakePseudonymizer:
    def __init__(self, *, extra_names: Sequence[str] = (), fail: bool = False) -> None:
        self._extra = tuple(
            re.compile(r"(?<!\w)" + re.escape(name) + r"(?!\w)") for name in extra_names
        )
        self._fail = fail
        self.calls = 0

    async def pseudonymize(
        self,
        text: str,
        *,
        dictionary: AccountDictionary,
        aliases: AliasTable,
        ocr: bool = False,
        reuse_aliases: bool = False,
    ) -> SanitizedPrompt:
        self.calls += 1
        if self._fail:
            raise PseudonymizationError("FakePseudonymizer: fallo simulado.")
        output = pseudonymize_text(
            text,
            dictionary,
            aliases,
            extra_spans=self._extra_spans,
            ocr_tolerant=ocr,
            reuse_aliases=reuse_aliases,
        )
        return mint_sanitized_prompt(output)

    def _extra_spans(self, text: str) -> list[Span]:
        return [
            Span(match.start(), match.end(), AliasKind.PERSON, Layer.NER, text_key(match.group()))
            for pattern in self._extra
            for match in pattern.finditer(text)
        ]
