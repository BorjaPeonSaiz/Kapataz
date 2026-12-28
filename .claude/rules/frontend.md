---
paths:
  - "frontend/src/**/*.{ts,vue}"
---

# Frontend

Origen: `.claude/agentes-archivados/arquitecto-vue.md`, que no se carga.

- Los importes vienen de la API ya calculados: el frontend no recalcula totales.
- Ningún literal de texto en los componentes: todo va por vue-i18n.
- Los tipos de la API salen de `docs/api/openapi.json` (`npm run gen:api`); nada de tipos escritos a mano que dupliquen el contrato.
- Estados de vacío, carga y error en cada vista.
- El JS inicial no pasa de 200 KB en gzip.
- El service worker nunca guarda respuestas de la API con datos del usuario.
