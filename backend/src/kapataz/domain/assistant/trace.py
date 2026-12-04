"""Cómo acaba un turno del agente (``agent_runs.outcome``, ADR-006, ADR-028, ADR-030).

La traza de un turno guarda metadatos, nunca texto: ni mensajes, ni resultados
de herramientas, ni la tabla de equivalencias (ADR-030). Este es su
vocabulario; la migración 0017 lo repite en un ``CHECK``.
"""

from enum import StrEnum


class AgentRunOutcome(StrEnum):
    OK = "ok"
    # El bucle llegó al tope de iteraciones (6 por defecto, §4.6) sin respuesta final.
    MAX_ITERATIONS = "max_iteraciones"
    # Límite de uso de la cuenta o tope global agotados (ADR-028, RF-UC-02).
    LIMIT = "limite"
    # Claude no respondió o devolvió un error (RNF-08).
    UNAVAILABLE = "no_disponible"
    # La seudonimización falló y no se envió nada (RN-11, fallo cerrado).
    PSEUDONYMIZATION = "seudonimizacion"
    # El modelo se negó a responder (``stop_reason`` de la API).
    REFUSAL = "refusal"
    # El turno se cortó a medias: el cliente se desconectó o se agotó el tiempo o la salida.
    CUT = "cortada"
