---
paths:
  - "backend/src/kapataz/application/agent/**"
  - "backend/src/kapataz/application/interpretation/**"
  - "backend/src/kapataz/infrastructure/llm/**"
  - "backend/tests/evals/**"
---

# IA

Origen: `.claude/agents/ingeniero-ia.md`, que solo se carga si se lanza el agente.

- Si una respuesta del modelo contiene cifras que no vienen de una herramienta, es un fallo (RN-02).
- Todo adaptador tiene su gemelo Fake determinista para el CI (ADR-008).
- Antes de usar un modelo o un parámetro de la API, compruébalo en la documentación oficial vigente.
- Comprueba `stop_reason` antes de leer la respuesta y gestiona `refusal`, `max_tokens` y los errores 429 y 5xx. Que Claude no responda nunca rompe lo que no usa IA (RNF-08).
- El modelo se lee de `platform_settings`: nunca se fija en el código ni lo elige un cliente.
- No subas umbrales de evaluación para que pasen: si no se alcanzan, informa y propón opciones.
