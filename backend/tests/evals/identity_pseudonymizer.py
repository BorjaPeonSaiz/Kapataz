"""IdentityPseudonymizer: ``FakePseudonymizer`` en modo identidad, SOLO para la evaluación 4.1.

Mide el coste de la seudonimización (docs/04 §4.1, Fase 4): la misma
evaluación con el texto sin seudónimos, para ver cuánta precisión se paga por
la privacidad. Devuelve el texto tal cual como ``SanitizedPrompt``, así que
deja pasar todo a Claude: rompe RN-11 a propósito.

Por eso:

- **Solo existe aquí**, en ``backend/tests/evals/``. ``bootstrap.py`` no lo
  conecta, ningún módulo de ``kapataz`` puede importar ``tests`` (contrato de
  import-linter) y ``test_extraction_eval.py`` comprueba que ningún fichero de
  ``src/`` ni de ``tools/`` lo nombra. Lo revisa ``seguridad-ia``.
- **Solo con datos sintéticos** del generador del Bloque 3 (ADR-020), en una
  ejecución con coste aprobado y ``KAPATAZ_EVAL_VARIANT=sin_seudonimos``.
"""

from kapataz.application.ports.pseudonymizer import AccountDictionary, AliasTable, SanitizedPrompt
from kapataz.application.ports.sanitized_prompt import mint_sanitized_prompt
from kapataz.infrastructure.privacy.fake_pseudonymizer import FakePseudonymizer


class IdentityPseudonymizer(FakePseudonymizer):
    """No sustituye nada: la tabla de equivalencias queda vacía y la restitución no cambia nada."""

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
        return mint_sanitized_prompt(text)
