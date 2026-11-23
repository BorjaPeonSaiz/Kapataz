"""SanitizedPrompt: el único texto que podrá llegar a Claude (RN-11, ADR-030).

Este módulo está protegido por import-linter: solo lo importan
``application.ports.pseudonymizer`` (que reexporta ``SanitizedPrompt``) y los
adaptadores de ``infrastructure.privacy``, que son los únicos que acuñan uno con
``mint_sanitized_prompt``. El resto del código usa el tipo, nunca lo construye.
"""

from typing import Final, final

# Solo el seudonimizador tiene esta llave: sin ella no se construye un
# SanitizedPrompt. Es un objeto privado del módulo; el contrato de
# import-linter impide importarla fuera de infrastructure.privacy.
_MINT_KEY: Final = object()


@final
class SanitizedPrompt:
    """Texto ya seudonimizado: lo único que podrá aceptar ``LlmPort`` (ADR-030).

    No se construye directamente: ``SanitizedPrompt("...")`` lanza ``TypeError``.
    Solo lo crea un ``PseudonymizerPort`` a través de ``mint_sanitized_prompt``.
    """

    __slots__ = ("_text",)

    def __init__(self, text: str, *, _key: object = None) -> None:
        if _key is not _MINT_KEY:
            msg = "SanitizedPrompt solo lo construye el seudonimizador (ADR-030)."
            raise TypeError(msg)
        self._text = text

    def __init_subclass__(cls) -> None:
        msg = "SanitizedPrompt no admite subclases."
        raise TypeError(msg)

    @property
    def text(self) -> str:
        return self._text

    def __repr__(self) -> str:
        return f"SanitizedPrompt(chars={len(self._text)})"

    def __eq__(self, other: object) -> bool:
        return isinstance(other, SanitizedPrompt) and other._text == self._text

    def __hash__(self) -> int:
        return hash(self._text)

    def __reduce__(self) -> tuple[object, ...]:
        # Ni copy ni pickle crean uno sin pasar por el seudonimizador.
        msg = "SanitizedPrompt no se copia ni se serializa."
        raise TypeError(msg)


def mint_sanitized_prompt(text: str) -> SanitizedPrompt:
    """Uso exclusivo de los adaptadores de ``infrastructure.privacy`` (import-linter)."""
    return SanitizedPrompt(text, _key=_MINT_KEY)
