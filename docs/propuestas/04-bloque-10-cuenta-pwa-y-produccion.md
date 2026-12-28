# Propuesta 04 — Bloque 10: frontend completo, PWA y preparación de producción

- **Estado:** aprobada por Borja el 27/12/2026, con las recomendaciones D1 a D12, incluidas las dependencias de D11. Los cambios de §6 los aplicó la fase 1, salvo los de los catálogos, que van en la fase 13. El 28/12/2026, la [propuesta 05](05-cierre-sin-coste.md) cambia el orden de las fases y adelanta Playwright (D10).
- **Fecha:** 27/12/2026
- **Qué es:** alcance, decisiones y reparto en fases del Bloque 10, sin código. Parte del plan maestro («Bloque 10»), de los ADR 014, 016, 025, 027, 028 y 031, y de `docs/pendientes.md`.

## 1. Resumen

El bloque convierte lo construido en un servicio completo: cuenta, pago, zona de superadministración, primer arranque, PWA y operación. Son 12 puntos del plan y casi 50 entradas de `docs/pendientes.md`, así que propongo **20 fases en cinco grupos**, con un PR por fase.

El orden sale de tres dependencias:

1. **La superadministración va pronto.** La campaña de evaluación de pago necesita la orden que fija el modelo y el `effort` (ADR-005), y el pago necesita los emails habilitados y los plazos (RF-SA-03, RF-SA-07).
2. **El borrado va antes que la demo y que el pago.** Vaciar la demo, cerrar la cuenta y borrar a los 90 días (RN-12) chocan con los mismos triggers, que protegen las facturas emitidas, los presupuestos enviados y los eventos. Se resuelve una vez.
3. **La carga y la operación van al final**, con todas las rutas y tareas ya escritas.

El botón «Cargar datos de ejemplo» (RF-CF-04) no tenía bloque. Entra aquí, porque el escenario «Primer arranque» lo exige y, con el registro cerrado, las cuentas solo emiten en la demostración (RN-13).

## 2. Decisiones

### De producto

| # | Pregunta | Recomendación |
|---|---|---|
| D1 | ¿Cuánto cuesta la cuota? | 29 € al mes más IVA (35,09 €), un solo plan y sin periodo de prueba. Es la cuota de referencia de ADR-028. En el modo de pruebas no se cobra nada, y el precio se puede cambiar antes de abrir el registro. |
| D2 | ¿Qué pasa al cerrar la cuenta (RF-AC-06)? | Son dos cosas distintas. **Cancelar la suscripción** sigue RN-12: hasta el final del periodo pagado y 90 días de solo lectura. **Cerrar la cuenta** pide la contraseña, ofrece la exportación y borra a los 7 días. Hasta entonces la cuenta queda en solo lectura y se puede anular el cierre. |
| D3 | ¿Qué pasa con los eventos (`audit_events`) al borrar una cuenta? | Se borran con ella. Solo queda en `platform_audit_events` que se borró una cuenta, cuándo y por qué motivo, sin datos personales. |
| D4 | ¿Qué lleva la exportación (RF-CF-03)? | Un ZIP con un Excel por tipo de dato, los PDF emitidos, los documentos originales y los mismos datos en JSON. Lo prepara el worker, se descarga con la sesión abierta y se borra a las 24 horas. Funciona también en solo lectura. |
| D5 | ¿Cómo ve el usuario su consumo de IA (RF-UC-01)? | En Ajustes: porcentaje usado, fecha de renovación y, en pequeño, los tokens. El límite sigue siendo por mes natural, porque el tope global también lo es (ADR-028). |
| D6 | ¿Qué textos legales salen en la app? | Borradores nuestros de condiciones, privacidad y aviso de IA, marcados como «pendientes de revisión legal». Se guarda qué versión aceptó cada usuario y cuándo. La revisión del abogado sigue siendo un pendiente legal. |
| D7 | ¿Cómo se entra en la superadministración sin que exista para un cliente (ADR-031)? | Con una página aparte, `/plataforma`, fuera del JavaScript de los clientes, y con una sesión propia y corta. Sin esa sesión, toda la API de la zona responde 404, también cuando falla el acceso. Precisa ADR-031, porque la página de acceso sí carga. |

### Técnicas

| # | Pregunta | Recomendación |
|---|---|---|
| D8 | ¿Cómo se archiva el WAL (RNF-15)? | Con lo que trae PostgreSQL (`archive_command` y `pg_basebackup`) y el cifrado con `age` que ya se usa. |
| D9 | ¿Cómo se avisa de los fallos? | Una comprobación programada en el servidor lanza `kapataz-admin check-alerts` cada pocos minutos y envía un email. Sin Prometheus ni Grafana. |
| D10 | ¿Cuándo entra Playwright? | En la fase 14, solo para la PWA: sin conexión, versión nueva y que no se guarde nada de la API. jsdom no ejecuta un service worker. El Bloque 11 lo amplía. |
| D11 | ¿Qué dependencias entran? | `stripe` y `pyotp` en el backend; `vite-plugin-pwa` y `@playwright/test`, de desarrollo, en el frontend; k6 como imagen de Docker fijada por digest. El QR del TOTP sale de ReportLab, que ya está. |
| D12 | ¿Cuándo se prueba en móviles reales? | En una sola sesión al final del bloque, con la PWA instalada y las pruebas que quedaron abiertas de los Bloques 1, 9 y 9b. Lo que no se pueda probar sigue en su excepción, antes de la 1.0.0. |

### Por qué, en las que más pesan

**D2.** RN-12 dice que la baja voluntaria sigue el camino del impago, y RF-AC-06, que al cerrar la cuenta los datos se eliminan. Si las dos fueran lo mismo, quien pide borrar sus datos esperaría más de 90 días. El margen de 7 días protege de un cierre por error o con una sesión robada, porque borrar facturas no tiene vuelta atrás. Las copias de seguridad conservan lo borrado hasta que caducan (hoy, 14 días), y la política de privacidad tiene que decirlo.

**D8.** pgBackRest es la herramienta habitual, pero su repositorio se archivó en abril de 2026 y se retomó semanas después. Además obligaría a mantener una imagen propia de PostgreSQL y a dejar la clave de cifrado en el servidor. Con `age`, el servidor solo tiene la clave pública y no puede leer sus propias copias. A cambio, el script de restauración es nuestro, y por eso el simulacro mide el RPO y el RTO. `kapataz-db` sigue sin salida a internet: las copias las envía el servidor, no el contenedor.

**D9.** Si el aviso saliera del worker, un worker parado no avisaría de nada. Una comprobación externa ve los dos contenedores, y la caída del servidor entero la cubre el monitor externo del Bloque 12.

## 3. Alcance

### Entra

Los 12 puntos del plan, más:

- el botón «Cargar datos de ejemplo» y el vaciado (RF-CF-04), con ofertas de proveedor;
- los catálogos cortos de proveedor, aprobados el 27/12/2026;
- editar, fusionar y borrar proveedores (S9b-21);
- los aplazados de `docs/pendientes.md`, repartidos en §5.

### No entra

| Qué | Dónde |
|---|---|
| Pago real, y registro abierto | Pendiente legal (§1.5 del plan) |
| Factura de KodigoLab al suscriptor por su cuota | Pendiente del asesor. En el modo de pruebas bastan los recibos de Stripe |
| Despliegue, envío real de copias fuera del servidor y monitor externo | Bloque 12 |
| Evaluaciones con Claude real, también de los catálogos | Campaña de pago |
| Escenarios Gherkin automatizados | Bloque 11 |
| Mejoras de la importación P3, P6 y P7, y hallazgos S9b-14, S9b-25 a 27, S9b-30 y S9b-35 | Siguen sin bloque asignado |

## 4. Fases

Una por sesión, cada una en su rama (`bloque-10-fase-N-nombre`) y con su PR. Lo que aún no se pueda usar entero no se enlaza desde la interfaz.

| Fase | Contenido | Requisitos |
|---|---|---|
| **A · Cuenta** | | |
| 1 | Especificación, ADR, modelo de amenazas y diseño de pantallas (`docs/11-diseno-cuenta-y-plataforma.md`) | Todos |
| 2 | Menú completo y Ajustes: apariencia, consumo de IA, aviso de IA y prueba automática de contrastes | RF-CF-03 (navegación), RF-UC-01, RNF-01, RNF-10 |
| 3 | Acceso: límite de intentos por cuenta y por IP, emails por la cola, cambiar y recuperar la contraseña, y prueba que recorre todas las rutas | RF-AC-03 |
| 4 | Sesiones abiertas y segundo factor, con códigos de recuperación | RF-AC-02, RF-AC-04 |
| **B · Plataforma y datos** | | |
| 5 | Superadministración, servidor: rol y sesión, modelo y `effort`, límites, plazos, registro, cuentas de cortesía, costes y registro de cambios. **Desbloquea la campaña de pago** | RF-SA, RN-13 |
| 6 | Superadministración, pantallas | RF-SA |
| 7 | Exportación de datos y gestión de proveedores | RF-CF-03, RF-CM-02 |
| 8 | Borrado: función de mantenimiento, cierre de cuenta, vaciado de la demo y documentos descartados | RF-AC-06, RN-12 |
| 9 | Demostración: cargar y vaciar desde la app, con ofertas de proveedor | RF-CF-04, RN-13 |
| **C · Pago y arranque** | | |
| 10 | Stripe, servidor: pago, webhooks, estados de la suscripción, 14 días de gracia, solo lectura y borrado a los 90 días. Cierra ADR-016 | RF-PG, RN-12 |
| 11 | Stripe, pantallas: alta, pago pendiente, suscripción, avisos de solo lectura y textos legales | RF-PG, RN-12 |
| 12 | Asistente de primer arranque, con logotipo en la app y en los PDF | RF-CF-01, RNF-02 |
| **D · Aplicación** | | |
| 13 | Catálogos cortos de proveedor. Empieza por RF-IN-02, RF-CM-04 y ADR-036, en un commit propio | RF-IN-02, RF-CM-04 |
| 14 | PWA: instalación en Android e iOS, sin conexión y versión nueva | RF-MO |
| 15 | Estados de vacío, carga y error en todas las vistas; en el chat, «Parar» y reabrir conversaciones | RNF-09, RNF-10 |
| 16 | Deuda aplazada del servidor: duplicados con altas simultáneas, reglas que repite la SPA, rotación de la clave de firma y carácter nulo | Los de cada entrada |
| **E · Operación** | | |
| 17 | Prueba de carga y sus arreglos: topes por cuenta, consultas repetidas e hilos colgados | RNF-04, RNF-16 |
| 18 | Copias: WAL, ficheros, tarea programada y simulacro de restauración con RPO y RTO medidos | RNF-15 |
| 19 | Observabilidad y entrega: métricas, alertas con su runbook, tareas para todas las cuentas, SBOM y ensayo del despliegue | RNF-03, RNF-12 |
| 20 | Cierre: móviles reales, criterio de terminado de punta a punta y revisiones del bloque | Todos |

**Si hubiera que recortar**, las fases 13 y 16 no las necesita ninguna otra ni el criterio de terminado.

**Criterio de terminado:** el del plan maestro. La prueba en un Android y un iPhone reales queda sujeta a D12.

**Sin coste de IA:** todo se prueba con el LLM falso.

## 5. Reparto de `docs/pendientes.md`

| Fase | Entradas que resuelve |
|---|---|
| 2 | Consumo visible (`GET /api/usage`); S6-13, aviso de IA; contrastes automáticos de RNF-10 |
| 3 | F-02, F-03 y F-04; límite de intentos y bloqueo creciente; cambio y recuperación de contraseña; purga de los enlaces caducados; prueba que recorre todas las rutas |
| 5 | Límites, modelo y `effort` en `platform_settings` con su orden de administración; tipo de cuenta de cortesía |
| 7 | S9b-21, proveedores |
| 8 | S4-11, S5-09 y S7-04; transcripciones, triggers y fragmentos en el borrado; entradas del registro de actividades de tratamiento (RAT): fragmentos, audio y parámetros de las propuestas de cobro |
| 9 | Datos de la demo empaquetados, su carga, y ofertas de proveedor |
| 10 | Estado de la suscripción en la sesión |
| 12 | Validación del logotipo |
| 13 | «Catálogos de proveedor», entera |
| 14 | Service worker, sin guardar nada de `/api` |
| 15 | «Parar» en el chat; listar y reabrir conversaciones; S7-06, sesión caducada; R6-13, en la SPA |
| 16 | R7-B-04; clientes duplicados al confirmar dos propuestas; R7-F-25 y R8-F-25; S6-15; sugerencias desde documentos sospechosos; carácter nulo en búsquedas y textos (S9b-22 y observación del Bloque 7); `test_llm02_herramientas_minimizan_campos`; búsqueda de datos personales en los logs de toda la suite |
| 17 | S4-10, S5-01, S6-R-02, S7-03 y S9-05; R6-19 y R8-B-14; límites del chat con k6; un solo proceso de uvicorn |
| 18 | S9-04; WAL; copia de `kapataz-uploads` sin las fotos (S9b-13) |
| 19 | Alerta de cola atascada (S9b-11 y S9b-12) y de gasto de IA; `reindex` y `verify-billing-chain` para todas las cuentas; P-10, P-11, P-12, P-17 y el resto de P-16 (`docs/03` §8; añadidas por Borja el 27/12/2026) |

## 6. Cambios en la documentación

Los aplica la fase 1, con la propuesta aprobada. Los de los catálogos van en la fase 13.

| Documento | Cambio |
|---|---|
| Plan y especificación | RF-AC-06 y RN-12 (D2), RF-CF-03 (D4), RF-UC-01 (D5), RF-PG-01 (D1); el Bloque 10 pasa a las fases de §4 |
| ADR-016 | Precio, y diferencia entre cancelar la suscripción y cerrar la cuenta |
| ADR-025 | Límite de intentos, recuperación y segundo factor, en concreto |
| ADR-027 | `vite-plugin-pwa` y Playwright |
| ADR-028 | El periodo sigue siendo el mes natural |
| ADR-031 | Página y sesión propias de la zona (D7) |
| ADR-035 | Qué pasa con los eventos al borrar la cuenta (D3) |
| ADR-038, nuevo | Copias y recuperación (D8) |
| ADR-039, nuevo | Exportación y borrado de los datos de una cuenta (D2, D3 y D4) |
| `docs/03-modelo-amenazas.md` | Webhooks, superadministración, exportación, borrado y copias |

## 7. Riesgos

| Riesgo | Cómo se trata |
|---|---|
| ⚠ PayPal en Stripe para una cuenta española: Stripe activa los pagos recurrentes al activar PayPal, pero en algunas cuentas hay que pedirlo a mano | Borja lo comprueba en su panel antes de la fase 10. Si no se puede, se sigue con tarjeta y se revisa RF-PG-01 |
| La función de borrado es la única que salta la protección de las facturas emitidas | Solo actúa sobre un espacio de demostración o una cuenta con el cierre vencido, no la puede llamar una petición de usuario sin más, y `seguridad-ia` la revisa en una segunda pasada |
| Un borrado deja restos en una tabla nueva | Una prueba recorre el catálogo de PostgreSQL y falla si queda una fila de la cuenta en cualquier tabla con `tenant_id` |
| Webhooks repetidos, desordenados o perdidos | `payment_events` sin repetición, transiciones validadas en el dominio y una comprobación diaria contra Stripe |
| El portátil no equivale al servidor en la prueba de carga | Se mide con los límites de los contenedores y se repite en producción (Parte II) |

## 8. Qué hace falta de Borja

- **Antes de la fase 10:** una cuenta de Stripe en modo de pruebas, con PayPal activado, y sus claves en `.env.local`.
- **Antes de la fase 20:** un Android y un iPhone.
- **Antes del Bloque 12:** el almacenamiento en la UE para las copias. El simulacro local usa una carpeta.

## 9. Fuentes

- [Suscripciones con PayPal en Stripe](https://docs.stripe.com/billing/subscriptions/paypal)
- [Estado de pgBackRest, lista de correo de PostgreSQL](https://www.postgresql.org/message-id/agYo9iveYcCHeKGt%40momjian.us) y [Percona](https://www.percona.com/blog/keeping-pgbackrest-open-healthy-and-community-driven/)
- `vite-plugin-pwa` 2.0.0 admite Vite 8: comprobado en el registro de npm el 27/12/2026.
