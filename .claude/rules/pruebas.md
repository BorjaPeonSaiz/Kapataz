---
paths:
  - "backend/tests/**/*.py"
  - "frontend/src/**/*.test.ts"
---

# Pruebas

Origen: `.claude/agents/qa-testing.md`, que solo se carga si se lanza el agente.

- Cero pruebas intermitentes: si una lo es, se arregla o se escala; no se marca como skip.
- Ninguna prueba depende de la fecha real: el reloj, con `FrozenClock`. Con el reloj parado, dos filas creadas seguidas tienen el mismo instante y su orden depende del UUID; con `issued_at`, eso decide qué factura lleva el saldo. Adelanta el reloj o compara sin orden.
- No bajes umbrales de cobertura ni de mutación para que pasen.
- Cada endpoint, herramienta y tarea se prueba también desde otra cuenta.
