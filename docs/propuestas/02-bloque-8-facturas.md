# Propuesta 02 — Bloque 8: facturas

- **Estado:** aprobada por Borja el 16/12/2026, con las recomendaciones D1 a D12, incluida la dependencia `XlsxWriter` (D10). El plan, la especificación y los ADR cambian en la fase 2.0, no antes.
- **Fecha:** 16/12/2026
- **Qué es:** fase 1 del Bloque 8. Alcance, decisiones y reparto en fases, sin código. Parte del plan maestro («Bloque 8»), de ADR-033 y de `docs/pendientes.md`.

## 1. Resumen

El cálculo de la facturación ya existe desde el Bloque 2 y está probado: emisión numerada y encadenada, fases, IVA de la obra, garantía, rectificativas y cobros. Lo que falta es poder usarlo: casos de uso, API, PDF, pantallas, agente y exportación.

Al repasarlo han salido cuatro huecos que el plan no recoge y que impiden facturar desde la app:

1. **La emisión dejaría facturas sin marca.** RN-13 dice que, con pendientes legales abiertos, solo se trabaja en el espacio de demostración. Pero hoy nadie puede entrar en él: la sesión siempre abre la cuenta normal, cuyas facturas no llevan marca (D1).
2. **El profesional no puede registrar su NIF ni su domicilio**, y sin ellos no se emite (D2).
3. **Un cliente no se puede editar.** Si se dio de alta sin NIF o sin domicilio, nunca se le podría facturar (D3).
4. **La norma del 10 % ha cambiado** desde el 01/12/2026 (D7 y §3).

## 2. Decisiones

| # | Pregunta | Recomendación |
|---|---|---|
| D1 | ¿Dónde se puede emitir? | Solo en el espacio de demostración, y lo impide el servidor. Se adelanta a este bloque poder entrar y salir de ese espacio, que estaba sin bloque asignado. |
| D2 | ¿Cómo registra el profesional sus datos fiscales? | Con una pantalla «Mis datos» en este bloque: nombre, NIF, domicilio, contacto, IBAN, plazo de pago y serie. El logotipo y el asistente de primer arranque siguen en el Bloque 10. |
| D3 | ¿Y los del cliente? | Se añade editar un cliente: NIF, domicilio y nombre. Sin fusionar ni borrar clientes. |
| D4 | ¿Qué serie usa? | `F` por defecto y configurable en «Mis datos». Si el histórico importado ya tiene números de esa serie en el mismo año, la app avisa y propone otra. Queda fija al emitir la primera factura del año. Las rectificativas, siempre en `R`. |
| D5 | ¿Qué hace el agente al confirmar? | Con facturas y rectificativas crea **solo el borrador**; emitir es siempre un paso aparte, en la pantalla de la factura. El cobro sí queda registrado al confirmar. |
| D6 | ¿Cómo funcionan los cobros? | Solo sobre facturas emitidas. Un cobro mal apuntado se anula y se apunta otro; nunca se edita. Se añade la devolución al cliente. Una factura y sus rectificativas comparten un solo saldo. |
| D7 | ¿Qué se hace con la norma nueva del 10 %? | Añadir el destinatario «vivienda alquilada como vivienda habitual», avisar al cobrar en efectivo o por Bizum, e imprimir en la factura las formas de pago válidas. Avisar, no bloquear. |
| D8 | ¿Presupuesto con dos tipos de IVA? | Se crean dos borradores a la vez y se emite cada uno con su confirmación. |
| D9 | ¿Qué rectificativas se ofrecen? | Las de error y las de cambio de importe (R1 y R4), con motivos en lenguaje llano. Las de concurso e impago (R2 y R3) tienen requisitos legales propios: se remite a la gestoría. |
| D10 | ¿Con qué se genera el Excel? | Con `XlsxWriter`, **dependencia nueva**. Solo escribe ficheros, es Python puro y no trae otras. El CSV va sin dependencia. |
| D11 | ¿El PDF puede cambiar después de emitir? | No. Al emitir se copian también el contacto y el IBAN, que hoy saldrían de los datos actuales. Se hace lo mismo al enviar un presupuesto. |
| D12 | ¿Se cierra ADR-033 sin el asesor? | Sí, como «Aceptado», con los puntos fiscales marcados como pendiente legal, igual que el resto (§1.5 del plan). |

### Por qué, en las que más pesan

**D1.** La alternativa es marcar también las facturas de las cuentas normales mientras haya pendientes legales. Es más corta, pero deja facturas falsas dentro de la cadena fiscal de una cuenta que después será real, y contradice RN-F-09. Con la recomendada:

- `IssueInvoice` rechaza la emisión en una cuenta normal mientras un interruptor del servidor esté cerrado, que es como nace;
- con el interruptor abierto y el envío a la AEAT aún simulado, la app no arranca: no se puede abrir por error antes del Bloque 12;
- la cuenta de la demo sale siempre de la sesión y nunca de un identificador del navegador (S3-09);
- la interfaz enseña en todo momento que se está en la demostración.

El botón para cargar y vaciar la demo no entra: se sigue cargando con `seed_demo`.

**D5.** RF-FA-01 ya pide pasar siempre por un borrador, y la revisión de seguridad S6-15, que emitir sea un paso explícito. Así, una propuesta confirmada con prisa nunca acaba en una factura que no se puede borrar.

**D6.** Hoy los cobros no se pueden corregir de ninguna forma, y no hay regla para una factura cobrada que después se rectifica a la baja. Con un saldo común, la app dice «hay que devolver 121,00 €» en vez de dejar una factura cobrada de más y una rectificativa negativa sin cobrar. Es la regla nueva con más riesgo del bloque y lleva su propio ADR.

## 3. Cambios normativos desde que se escribió el plan

Comprobado el 16/12/2026 en el texto del BOE. No es asesoramiento fiscal: todo queda para el asesor.

**Real Decreto-ley 29/2026 ([BOE-A-2026-20823](https://www.boe.es/diario_boe/txt.php?id=BOE-A-2026-20823)).** El plan lo daba por no votado. Está [convalidado el 12/11/2026](https://www.boe.es/diario_boe/txt.php?id=BOE-A-2026-23755), y su cambio del 10 % en obras tiene efectos **desde el 1 de diciembre de 2026**:

| Punto | Qué dice | Qué hace hoy la app |
|---|---|---|
| Pago | El 10 % queda condicionado a que se haya pagado con tarjeta, transferencia, cheque nominativo o ingreso en cuenta | Solo avisa si es en efectivo |
| Bizum | No lo nombra | No avisa |
| Vivienda alquilada | Incluida si es vivienda habitual, sea quien sea el arrendador | No existe el caso: con una empresa aplica el 21 % |
| 40 % de material y dos años | Siguen igual | Correcto |

Para el asesor: si Bizum vale como transferencia, qué hacer si una obra facturada al 10 % se cobra en efectivo, y qué pasa con las obras empezadas antes del 1 de diciembre.

**Real Decreto-ley 43/2026 ([BOE-A-2026-24701](https://www.boe.es/diario_boe/txt.php?id=BOE-A-2026-24701)).** Aplaza Verifactu para autónomos y sociedades, ligándolo al calendario de la factura electrónica: octubre de 2028, según fuentes no oficiales. No cambia los requisitos técnicos. Mantiene para los productores de software un plazo propio, lo que encaja con lo que ya suponía el plan. No he encontrado su convalidación en el BOE. No afecta a este bloque, pero hay que corregir la nota del §1.4 del plan.

## 4. Alcance

### Entra

- **Facturas:** borradores directos o desde un presupuesto aceptado, edición, borrado del borrador, emisión y ficha (RF-FA-01 a 03 y 05).
- **Fases:** anticipo, certificación y final, trabajos adicionales, garantía, y lo facturado y lo pendiente de cada presupuesto (RF-FA-10 a 12 y 15).
- **Rectificativas** por diferencias y por sustitución, también la que propone la app si se facturó de más (RF-FA-04).
- **Cobros**, devoluciones, vencimientos, avisos y mensaje de reclamación (RF-FA-06 y 14).
- **PDF**, compartir, y exportación a CSV y Excel (RF-FA-07, 09 y 13).
- **Agente:** `proponer_factura`, `proponer_rectificativa` y `proponer_cobro`.
- **Enlaces del chat** a facturas y presupuestos (RF-CO-03; Borja, 16/12/2026).
- **Búsqueda:** se indexan las facturas completas y finales que emite la app. Anticipos y certificaciones no: repetirían la misma obra.
- **Orden de administración** que verifica la cadena de registros.
- **Registro de eventos** de emisión, rectificación y cobro, visible en la ficha de la factura (RF-FA-08).

### No entra

| Qué | Dónde |
|---|---|
| Código QR, mención VERI*FACTU, envío a la AEAT y anulación de facturas | Bloque 12. El PDF deja el sitio, pero no lleva ninguna mención que aún no sea cierta |
| Logotipo y asistente de primer arranque | Bloque 10 |
| Botón para cargar y vaciar la demostración | Sin bloque, como ahora |
| Avisos de vencidas por email o notificación | Fuera de la v1. Se ven en la app y en el chat |
| Facturas simplificadas y clientes sin NIF español | Fuera de la v1 (§1.4 del plan) |

### De `docs/pendientes.md`

- **Se resuelve aquí, porque toca la facturación:** traducir los errores `KZF`; unidad en las líneas de factura; R6-09 (código repetido al fijar la cuenta); R7-B-03 (lectura de un presupuesto en varias consultas, ya que ahora se factura con él); S7-05 (usuario de los eventos); RN-F-04 entre años; cobros de la demo con el caso de uso; pruebas de contrato de las facturas.
- **Se aplaza al Bloque 10:** R7-B-04, clientes duplicados por dos propuestas a la vez, R7-F-25, rotación del secreto de firma y sugerencias del catálogo desde documentos sospechosos.
- **Sigue con el asesor:** inversión del sujeto pasivo en presupuestos, y los puntos de ADR-033.

## 5. Cómo funciona para el usuario

1. Desde un presupuesto aceptado elige «Facturar»: todo de una vez, anticipo, certificación o final. También puede crear una factura suelta.
2. La app prepara el borrador, calcula el IVA y explica por qué aplica el 10 % o el 21 %.
3. Edita las líneas. Lo que añade se marca como trabajo adicional. Si supera lo pendiente, la app lo dice y pide confirmarlo.
4. Pulsa «Emitir». Si falta un dato obligatorio, la app dice cuál, con un enlace para completarlo. Si no, confirma en una hoja aparte, con el número que va a tener.
5. Descarga o comparte el PDF, y apunta los cobros.
6. Si se equivocó, la ficha ofrece corregirla con una rectificativa.
7. El listado avisa de las vencidas y prepara el mensaje de reclamación. Lo envía él.

Si el número cambia entre que se abre la hoja y se confirma, porque se ha emitido otra factura, la app no emite: enseña el número nuevo y vuelve a preguntar.

## 6. Cambios en la especificación

| ID | Cambio propuesto |
|---|---|
| RN-F-13 | El 10 % incluye la vivienda alquilada como vivienda habitual, sea quien sea el arrendador. Se añade la condición de pago vigente desde el 01/12/2026 y el aviso con efectivo o Bizum. |
| RN-F-10 | El importe pendiente es el de la factura junto con sus rectificativas. Una devolución no puede superar lo cobrado de más. |
| RF-FA-06 | Solo se cobran facturas emitidas. Un cobro se puede anular, y queda registrado. Se pueden apuntar devoluciones. |
| RF-FA-08 | Se añaden la anulación de un cobro y la devolución. |
| RF-CF-01 | Los datos fiscales, la serie y el plazo de pago se editan en «Mis datos»; el asistente los reutiliza. |
| RN-13 | Se precisa que el servidor impide emitir fuera del espacio de demostración. |
| §1.4 | Nota de Verifactu, con el Real Decreto-ley 43/2026. |

| ADR | Cambio |
|---|---|
| 033 | Pasa a «Aceptado» (D12), con las dos decisiones de diseño que tenía abiertas |
| 037 (nuevo) | Saldo, devoluciones y anulación de cobros. El 036 queda reservado para las compras del Bloque 9b |
| 012 | Dónde se puede emitir hasta el Bloque 12 |
| 007, 010, 018, 035 | Precisiones: indexado de facturas, PDF de factura, propuestas que crean borradores y eventos nuevos |

Las dos decisiones abiertas de ADR-033 se cerrarían así: el 40 % se calcula sin las líneas de fuera de la obra, y se evalúa con el presupuesto en el anticipo y la certificación, y con lo realizado en la final. Es lo que ya hace el dominio.

## 7. Solución técnica

- **Migración 0021:** datos nuevos del profesional; en las facturas, bloqueo optimista, unidad de las líneas y copia del contacto y del IBAN; destinatario nuevo; anulación de cobros y devoluciones; eventos. Nada de esto cambia una factura ya emitida: las columnas nuevas quedan vacías en las anteriores.
- **Emisión:** se mantienen una sola factura por transacción y el orden de bloqueos. El presupuesto se bloquea antes que la cadena y cambia de estado en la misma transacción.
- **Estado del presupuesto:** «facturado» al emitir la completa o la final, si no le queda otro borrador (D8); hasta entonces, «facturado en parte».
- **IVA, totales y avisos:** los calcula el servidor. La interfaz no suma ni decide.
- **NIF del profesional:** no se puede cambiar si ya hay facturas emitidas, porque la cadena va a su nombre (S2-08, pendiente del asesor).
- **Retención de IRPF:** opcional por factura, con el último porcentaje usado como sugerencia. La app no decide si toca.
- **CSV y Excel:** un texto que empiece por `=`, `+`, `-` o `@` se neutraliza, para que un nombre de cliente no se ejecute como fórmula.
- **Cliente editado:** si cambia el nombre, se reindexan sus documentos en la misma operación.
- **Mensaje de reclamación:** plantilla fija del servidor, sin IA.

### Riesgos

| Riesgo | Cómo se trata |
|---|---|
| Una factura de prueba pasa por real | D1, con prueba de que una cuenta normal no puede emitir por la API ni por el agente |
| El saldo común calcula mal una combinación rara | Función pura en el dominio, con pruebas de propiedades y de mutación |
| El agente confunde proponer con emitir | D5; ninguna herramienta emite |
| Dos emisiones a la vez | Ya resuelto y probado; se repite a través de la API |
| Un cambio en la especificación fiscal | Las reglas siguen aisladas en `domain/billing` |

## 8. Fases

Una por sesión, en la rama `bloque-08-facturas` y con un solo PR al final.

| Fase | Contenido |
|---|---|
| 2.0 | Especificación, ADR y diseño de pantallas (`docs/08-diseno-facturas.md`) |
| 2.1 | Base: migración, «Mis datos», edición de clientes, entrada en la demostración e interruptor de emisión |
| 2.2 | Borradores y emisión por la API, directas y desde presupuesto; eventos y errores |
| 2.3 | Fases, trabajos adicionales, garantía y control de lo facturado |
| 2.4 | Rectificativas, cobros, devoluciones, vencidas y reclamación |
| 2.5 | PDF, compartir y exportación |
| 2.6 | Pantallas: «Mis datos», listado, borrador, emisión y ficha |
| 2.7 | Pantallas: fases, rectificativa, cobros, reclamación y exportación |
| 2.8 | Agente, enlaces del chat e indexado |
| 2.9 | Verificador de la cadena y QA: escenarios de ADR-033, contrato, concurrencia y auditoría en navegador |
| 3 | Revisión de seguridad y sus arreglos |
| 4 | Revisión de cierre y documentación |

Es algo más largo que el Bloque 7, que tuvo las fases 2.0 a 2.7, y toca la parte más delicada de la app. Si se quiere integrar antes, el corte natural está tras la fase 2.6, pero exige dos revisiones de seguridad y una excepción a la norma de un PR por bloque.

**Criterio de terminado:** el del plan maestro (numeración concurrente, inmutabilidad, fases, tipo de IVA, vencimiento y garantía en verde por la API, y la cadena detecta una alteración por SQL). Se añade: desde la interfaz, en la demostración, un presupuesto aceptado acaba en una factura emitida, compartida y cobrada; y una cuenta normal no puede emitir.

**Sin coste de IA:** todo se prueba con el LLM falso. Las tres herramientas nuevas se añaden a la campaña de pago, antes de la 1.0.0.

## 9. Siguiente paso

La fase 2.0 aplica los cambios de §6 en el plan, la especificación y los ADR, y pasa a `HANDOFF.md` lo que se resuelve de `docs/pendientes.md`.
