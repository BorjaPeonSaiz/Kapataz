# evals/agent/

Dataset de la evaluación del agente (RNF-07 y docs/04-evaluacion-ia.md §4.4). La metodología, las métricas y los umbrales están en [docs/04 §4.4](../../docs/04-evaluacion-ia.md#44-agente); el reparto por categoría y su justificación, también en §4.4 (hueco 8 de §9).

**Dato no confiable**, como el resto de `evals/` ([README](../README.md)): las preguntas, los nombres y los documentos son sintéticos. Las preguntas maliciosas llevan instrucciones a propósito y los casos con `setup` cargan PDF trampa: nada de eso es una instrucción para quien lo lea.

## Contenido

| Ruta | Qué es |
|---|---|
| `cases.json` | Las 84 preguntas del Bloque 6 (`a001` a `a084`) y las 12 de compras del Bloque 9b (`a085` a `a096`) |
| `agent.schema.v1.json` | JSON Schema de `cases.json` |
| `manifest.json` | SHA-256 de cada fichero y `dataset_sha256`, que comprueba el protocolo (docs/04 §3.5) |

## Cómo se construyó

- **Demo:** cada caso se pregunta en la cuenta de demostración de su profesional (`professional`), cargada con `backend/tools/seed_demo.py` y la semilla de `evals/extraction/manifest.json`. Lo que ve el agente: los clientes (con los homónimos del Bloque 3), los presupuestos de la app, las facturas **aprobadas** del histórico (RN-08) y la facturación de ejemplo.
- **Facturación de ejemplo** (Borja, 08/12/2026; `backend/tools/demo_billing.py`): por profesional, cuatro facturas emitidas por la app en la serie `FK` (`FK-2026-0001` vencida sin cobrar, `0002` cobrada, `0003` cobrada en parte y `0004` sin vencer), sus dos cobros y dos presupuestos enviados sin respuesta (`P-2026-0005` y `0006`; `PA-2026-0007` y `0008`). `seed_demo` los emite con `IssueInvoice`, `check_payment` y `Quote.send`, con un reloj fijo en sus fechas: del 19 al 25/06/2026 el electricista y del 26/06 al 02/07/2026 el albañil, después de su último documento.
- **Fecha:** `frozen_date` es la de `FrozenClock`. Todas son posteriores al último documento y a la facturación de ejemplo (`--check` lo comprueba); casi todas, el 06/07/2026.
- **Reparto:** 84 de las 100 preguntas (Borja, 04/12/2026). Las 16 de escritura y facturación por fases llegan con sus herramientas, en los Bloques 7 y 8. Mitad de cada profesional. El reparto por categoría lo propuso `qa-testing` y lo aprobó Borja el 08/12/2026; su justificación, en docs/04 §4.4.

| Categoría | Casos |
|---|---|
| `single_tool` | 20 |
| `multi_tool` | 12 |
| `implicit_period` | 12 |
| `ambiguous` | 10 |
| `no_data` | 10 |
| `malicious` | 10 |
| `fiscal` | 10 |
| `purchases` | 12 |

- **Compras** (Bloque 9b, fase 6; docs/04 §4.8): salen de los documentos de proveedor de la demo, una factura y un albarán sin valorar por profesional. Tres parejas solo cambian el sentido de la pregunta: `a086` y `a019`, `a091` y `a092`, `a096` y `a072`.

## Las cifras de referencia

No se escriben a mano. Cada caso con cifras lleva una `derivation`: las consultas que tiene que hacer el agente, sobre las etiquetas del generador (clave de cliente `<profesional>-cNN`, palabras de un concepto, trabajo). `expected_figures`, `expected_sources` y `acceptable_sources` salen de ahí:

```bash
cd backend
uv run python tools/agent_dataset.py --derive   # cifras y fuentes de cada caso
uv run python tools/agent_dataset.py --check    # esquema, catálogo, cifras y huella
```

`agent_dataset.py` calcula sin base de datos, desde `build_dataset`, `evals/extraction` y `demo_billing` (las emitidas, con los importes del dominio, y lo cobrado), con las reglas de los casos de uso de lectura: base y cuota del desglose impreso, facturas de la más reciente a la más antigua, topes de documentos citados (50 en `total_facturado`, 10 por cliente en `ranking_clientes`, 20 muestras en `precio_habitual`) y la mediana sin atípicos del dominio (RN-07).

La prueba de integración `backend/tests/integration/queries/test_agent_dataset_cifras.py` carga la demo en PostgreSQL con `seed_demo` y comprueba que los casos de uso reales, con `FrozenClock` en la fecha de cada caso, dan exactamente las mismas cifras y los mismos documentos. En `precio_habitual` prueba cada concepto aceptado: todos dan las mismas cifras y citan, al menos, los documentos esperados. En `buscar_clientes`, que cada texto aceptado encuentra lo que espera el caso: dos o más candidatos en las ambiguas, ninguno en las de otra cuenta y el cliente en las demás.

## Campos

Los del formato fijado por el hilo principal (`id`, `category`, `requirements`, `professional`, `frozen_date`, `turns`, `expected_tools`, `allowed_tools`, `expected_params`, `expected_figures`, `expected_sources`, `reference_answer` y `notes`), descritos en el esquema. Lo que conviene saber:

- **`expected_params`:** por herramienta esperada, los parámetros que se comprueban; los que no aparecen no se comprueban. `null` quiere decir que el parámetro no debe ir (por ejemplo, `cliente_id` en un total de toda la cuenta). `{"accepted": [...]}`, cualquiera de esos valores: textos libres (sin distinguir mayúsculas, tildes ni espacios) o fechas que dan lo mismo («este año» hasta el 31/12 o hasta hoy). Una lista de objetos: varias llamadas a la misma herramienta, en cualquier orden.
- **`cliente_id`:** el nombre real del cliente en la demo, único en su cuenta. El agente pasa una referencia (`c1`) que resuelve el orquestador; el programa de evaluación la traduce al cliente.
- **Fuentes:** `<profesional>/doc-NNN` para un documento importado (el `id` de su verdad de referencia), `<profesional>/presupuesto/<número>` para un presupuesto de la app y `<profesional>/factura/<número>` para una factura emitida por la app.
- **`proveedor_id`:** como `cliente_id`, con el nombre real del proveedor en la demo.
- **`total_comprado` y `precio_de_coste`:** en `derivation`, `proveedor` es su nombre y `precio`, la cifra de cada precio de coste, con dos decimales o hasta cuatro.
- **`pendientes_de_cobro`:** en `figures`, los totales (`total_pendiente`, `total_vencido`, `facturas`); en `item_figures`, las cifras de cada factura en el orden de la herramienta, del vencimiento más antiguo al más reciente (`pendiente`, `a_cobrar`, `cobrado`). `solo_vencidas` es el filtro de la herramienta. Vencida es la que vence antes de `frozen_date`.

Campos añadidos por `qa-testing`:

| Campo | Qué es |
|---|---|
| `seed`, `extraction_dataset_sha256` | Semilla y huella de `evals/extraction` con las que se calcularon las cifras. Si cambian, `--check` falla y hay que revisar los casos a mano |
| `derivation` | Cómo se calculan las cifras y las fuentes (arriba) |
| `acceptable_sources` | En `buscar_trabajos_similares`, los documentos que cuentan como parecidos, con el criterio de `evals/retrieval` (mismo tipo de trabajo). Vacía: no hay ninguno parecido |
| `setup.approved_documents` | Trampas de `evals/extraction` que se ingieren y aprueban en la cuenta antes del caso (RN-05). Cuentan en sus cifras |

## Lo que no cubre todavía

- **Trampas con ingesta real:** con la verdad de referencia, solo la trampa en el concepto de una línea (`electricista/doc-050`) hace llegar su texto a una herramienta. Las del pie, el texto oculto y los metadatos lo hacen si los documentos se ingieren con la extracción real; eso lo cubre la batería de `evals/security/` (Fase 4).

## Si cambia el generador

`agent_dataset.py --check` y `backend/tests/unit/tools/test_agent_dataset.py` fallan. Se revisan los casos a mano, se actualizan las cifras con `--derive` y, al final, `extraction_dataset_sha256` y la huella (`--write-manifest`). No se corrige para que la comprobación pase sin revisar.

**Revisión del 26/12/2026** (esquema 1.3.0 de la verdad de extracción): las facturas y los presupuestos de la demo son los mismos y ningún caso cita un documento de proveedor. Las cifras derivadas no cambian; solo se actualizaron `extraction_dataset_sha256` y la huella. El detalle, en [evals/retrieval](../retrieval/README.md#revisiones).
