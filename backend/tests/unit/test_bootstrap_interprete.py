"""El worker usa Claude solo con clave; sin ella, el documento se queda leído (ADR-008, RNF-08)."""

import asyncio

import pytest
from pydantic import SecretStr

from kapataz.application.interpretation.interpreter import LlmDocumentInterpreter
from kapataz.bootstrap import build_interpreter
from kapataz.infrastructure.llm.pending_interpreter import PendingInterpreter
from kapataz.infrastructure.persistence.database import create_engine
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from tests.support import make_settings


def _build(**overrides):
    settings = make_settings(**overrides)
    engine = create_engine(settings.database_url)
    try:
        return build_interpreter(settings, engine, SqlAlchemyUnitOfWorkFactory(engine))
    finally:
        asyncio.run(engine.dispose())


@pytest.mark.req("RNF-08")
def test_sin_clave_no_se_llama_a_ninguna_ia():
    # Explícito: una ANTHROPIC_API_KEY en el entorno de quien prueba no cuenta.
    assert isinstance(_build(anthropic_api_key=None), PendingInterpreter)


@pytest.mark.req("RN-11")
@pytest.mark.req("RF-SA-02")
def test_con_clave_se_interpreta_con_claude_y_el_modelo_de_platform_settings():
    interpreter = _build(anthropic_api_key=SecretStr("clave-de-prueba-no-real"))

    assert isinstance(interpreter, LlmDocumentInterpreter)
    assert "clave-de-prueba-no-real" not in repr(vars(interpreter))
