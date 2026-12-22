"""Los ``Literal`` de /api/transcriptions son los valores del dominio (``docs/09`` §2).

``cancelled`` no está en el esquema a propósito: una cancelada responde 404.
"""

from typing import get_args

import pytest

from kapataz.api.errors import AssistantUnavailableProblem
from kapataz.api.schemas.transcriptions import TranscriptionFailureValue, TranscriptionStatusValue
from kapataz.application.use_cases.speech.start_transcription import UnavailableReason
from kapataz.domain.speech.transcription import TranscriptionFailure, TranscriptionStatus

pytestmark = pytest.mark.req("RF-VO-02")


def test_los_estados_son_los_del_dominio_menos_cancelada():
    assert set(get_args(TranscriptionStatusValue)) == {
        status.value for status in TranscriptionStatus
    } - {TranscriptionStatus.CANCELLED.value}


def test_los_motivos_son_los_del_dominio():
    assert set(get_args(TranscriptionFailureValue)) == {f.value for f in TranscriptionFailure}


def test_los_motivos_de_no_disponible_son_los_del_caso_de_uso():
    reason = AssistantUnavailableProblem.model_fields["reason"].annotation
    assert set(get_args(reason)) == set(get_args(UnavailableReason.__value__))
