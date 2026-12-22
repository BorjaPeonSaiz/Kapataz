"""Identificadores de la voz."""

from typing import NewType
from uuid import UUID

TranscriptionId = NewType("TranscriptionId", UUID)
