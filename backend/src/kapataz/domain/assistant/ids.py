"""Identificadores del agente.

``NewType`` sobre ``UUID``, como en facturación: mypy impide pasar una
conversación donde se espera una traza o una propuesta, sin coste en ejecución.
"""

from typing import NewType
from uuid import UUID

ConversationId = NewType("ConversationId", UUID)
ConversationMessageId = NewType("ConversationMessageId", UUID)
AgentRunId = NewType("AgentRunId", UUID)
AgentStepId = NewType("AgentStepId", UUID)
PendingActionId = NewType("PendingActionId", UUID)
