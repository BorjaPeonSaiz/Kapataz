# Propuesta 05 — Cierre de portafolio sin coste

- **Estado:** aprobada por Borja el 28/12/2026. G1, G2, G3, G5 y G6, según la recomendación; G4, con Claude real, en local y al final. Cambia el orden de las fases y D10 de la propuesta 04; el resto de la 04 sigue igual.
- **Fecha:** 28/12/2026
- **Qué es:** un punto de llegada que se pueda enseñar sin pagar nada, y qué queda para después.

## Resumen

Hoy la primera versión que se puede enseñar es la 1.0.0, y necesita un servidor, porque su verificación se hace en producción (ADR-032 y ADR-014). Borja no puede pagarlo ahora (28/12/2026).

Se propone un hito anterior, el **cierre de portafolio**: la aplicación terminada y probada en local, con datos de ejemplo, un vídeo y un arranque sencillo. Lo que cuesta dinero va después, en el orden de `docs/pendientes.md`, «Lo que cuesta dinero».

**Coste:** 0 € hasta el último paso, que es probar y grabar la demo en local con Claude real (G4). Su importe se calcula con las cifras del piloto y lo aprueba Borja antes de lanzarlo.

## Míralas con calma

- **G2, qué fases entran.** Deja nueve fases del Bloque 10 para después. Entre ellas está el pago con Stripe, que se puede probar gratis y también luce en un portafolio: se aplaza por alcance, no por dinero.
- **G5, qué ve un reclutador.** Sin Claude real, el chat contesta siempre la misma frase («Todavía no consulto tus datos») y la importación no extrae nada de los documentos. Por eso el vídeo se graba al final, con Claude (G4), y quien arranque la aplicación sin clave propia no verá la IA funcionando.

## Decisiones

| # | Pregunta | Recomiendo | Si eliges lo contrario |
|---|---|---|---|
| G1 | ¿Creamos un cierre de portafolio antes de la 1.0.0? | Sí. Se construye y se prueba todo en local. La 1.0.0 no cambia: llega cuando se pueda pagar el servidor | El proyecto no tiene un final que enseñar hasta que haya servidor |
| G2 | ¿Qué fases del Bloque 10 entran en ese cierre? | Nueve de las 18 que quedan, con la 8 y la 19 reducidas, y una pequeña nueva. Están en la tabla de abajo | Con las 18 fases que quedan, el cierre tarda más y enseña casi lo mismo |
| G3 | ¿Cuándo se hace el módulo VERI*FACTU del Bloque 12? | Después del cierre de portafolio. La cadena de registros ya existe y las facturas reales siguen bloqueadas | Se retrasa el cierre por un módulo que nadie puede usar hasta tener proveedor y asesor |
| G4 | ¿Con qué IA se enseña la demo? | **Decidida por Borja (28/12/2026):** con Claude real, en local y lo último de todo. No se construye un guion de respuestas simuladas. **Excepción (Borja, 31/12/2026):** un borrador del vídeo con la IA simulada, rotulado y sin publicar ([guion](../portafolio/guion-demo.md)). El 01/01/2027 pidió además un vídeo corto para redes, también simulado y rotulado. El 02/01/2027 quitó del vídeo la palabra «Borrador» y el capítulo «Cómo está hecho»; sigue el rótulo «IA simulada, datos inventados». El de redes dice solo «IA simulada» | — |
| G5 | ¿Qué ve un reclutador sin demo en línea? | Un arranque local con la demo ya cargada, probado desde cero, y capturas de lo que no usa IA. Al final, un vídeo de unos tres minutos con Claude real. El README dice que sin clave de API la IA es simulada | Solo código y documentos |
| G6 | ¿Adelantamos las pruebas de navegador (Playwright, ya aprobado en D11 de la propuesta 04)? | Sí, de la fase 14 a justo después de la fase 3, con cuatro recorridos: entrar, chat, presupuesto y factura | Hasta la fase 14, los fallos de pantalla solo los encuentra la prueba manual |

## Fases del cierre (G2)

| Orden | Fase | Qué se entrega |
|---|---|---|
| 1 | 3 | Acceso. Está en curso |
| 2 | 3b, nueva | Playwright, con los cuatro recorridos (G6) |
| 3 | 4 | Sesiones abiertas y segundo factor |
| 4 | 5 | Superadministración, servidor. Deja listo el piloto de pago para cuando toque |
| 5 | 8, reducida | Borrado: función de mantenimiento, vaciado de la demo y documentos descartados |
| 6 | 9 | Cargar y vaciar la demo desde la aplicación |
| 7 | 14 | PWA: instalación, sin conexión y versión nueva |
| 8 | 15 | Pantallas vacías, de carga y de error; en el chat, parar y reabrir conversaciones |
| 9 | 19, reducida | Arranque desde cero comprobado e imágenes identificadas por commit |
| 10 | 20 | Cierre: revisiones, móviles reales, README y capturas |
| 11 | Último paso, **de pago** | Piloto y, después, demo en local con Claude real y grabación del vídeo (G4) |

La prueba en un Android y un iPhone sigue sujeta a D12: lo que no se pueda probar queda como excepción.

## Fuera de esta propuesta

Lo que se aplaza no se cancela: queda después del cierre, y antes de la 1.0.0.

| Fase | Qué deja de estar en el cierre |
|---|---|
| 6 | Pantallas de superadministración. Se administra con `kapataz-admin` |
| 7 | Exportar los datos y gestionar proveedores (RF-CF-03) |
| 8, en parte | Cerrar la cuenta (RF-AC-06), porque antes tiene que ofrecer la exportación de la fase 7 |
| 10 y 11 | Pago con Stripe y solo lectura (RF-PG, RN-12), con los escenarios «Acceso tras pagar la cuota» y «Suscripción terminada» |
| 12 | Asistente de primer arranque y logotipo (RF-CF-01). «Mis datos» ya permite configurar la cuenta |
| 13 | Catálogos de proveedor |
| 16 | Deuda aplazada del servidor |
| 17 | Prueba de carga (RNF-16) |
| 18 | Copia continua y simulacro de restauración (RNF-15). La demo solo tiene datos que se pueden volver a generar |
| 19, en parte | Métricas, alertas y ensayo del despliegue |

No cambia ningún RF, RN ni RNF, y la 1.0.0 los sigue exigiendo todos. El criterio de terminado del Bloque 10 tampoco cambia: el bloque queda abierto hasta hacer lo aplazado.

## Qué cambia en los documentos

Aplicado el 28/12/2026:

- Plan maestro: §1.5 (el hito nuevo) y el orden de las fases del Bloque 10. Los tres primeros puntos del Bloque 11 (README, guion y vídeo) se adelantan en lo que pide G5.
- ADR-027: Playwright entra antes que la PWA.
- `docs/pendientes.md`: lo aplazado, en una sección «Después del cierre de portafolio».
- ADR-014 y ADR-032 no cambian.

La aprobación no autoriza ningún gasto: cada uno se pide aparte, con su importe.
