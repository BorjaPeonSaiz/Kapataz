# ADR-039 — Exportación y borrado de los datos de una cuenta

- **Estado:** Aceptado
- **Fecha:** 2026-12-27
- **Decide:** hilo principal (aprueba: Borja)
- **Requisitos relacionados:** RF-CF-03, RF-CF-04, RF-AC-06, RF-PG-03, RF-SA-05, RN-08, RN-10, RN-12, RN-13, RN-F-02, RN-F-07 (ADR-012, ADR-016, ADR-024, ADR-035, ADR-038)
- **Se cierra en:** Bloque 10: la exportación en la fase 7 y el borrado en la fase 8

> Recoge las decisiones D2 (cerrar la cuenta no es cancelar la suscripción), D3 (los eventos se borran con la cuenta) y D4 (contenido de la exportación) de la [propuesta 04](../propuestas/04-bloque-10-cuenta-pwa-y-produccion.md), aprobadas por Borja el 27/12/2026. Lo que no venía en la propuesta está en «Confirmado por Borja» y se revisa al programarlo. Lo que ya existe en el código, en «Precisiones de la fase 8».

## Contexto

Hay tres situaciones en las que se borran datos de golpe:

- el usuario **cierra su cuenta** (RF-AC-06);
- terminan los **90 días de solo lectura** sin suscripción (RN-12);
- el usuario **vacía su demostración** (RF-CF-04).

Las tres chocan con lo mismo. La base de datos impide borrar facturas emitidas y sus registros (`KZF00` a `KZF12`), presupuestos enviados (`KZQ02`), histórico (`KZF08`), compras (`KZC01`) y eventos (`KZA01`), también para el propietario de las tablas. Además, varias claves foráneas a `tenants` no tienen cascada, los ficheros están fuera de la base de datos, y el rol de la aplicación no tiene permiso de `DELETE` sobre esas tablas.

Esa protección sostiene la inmutabilidad fiscal (RN-F-02). Un camino que la salte es el punto más delicado del bloque: si se puede usar para borrar una factura suelta, el sistema permite el doble uso que la ley prohíbe.

Antes de borrar hay que devolver los datos (art. 28.3.g del RGPD), y hoy solo existe el libro de facturas (RF-FA-09).

## Opciones consideradas

**Para el borrado:**

1. **Marcar la cuenta como borrada y conservar los datos.**
   - Ventajas: no toca los triggers.
   - Inconvenientes: incumple RF-AC-06 y RN-12, y el derecho de supresión.
2. **Desactivar los triggers durante el borrado** (`session_replication_role` o `ALTER TABLE … DISABLE TRIGGER`).
   - Ventajas: poco código.
   - Inconvenientes: durante ese rato nada protege a las demás cuentas; exige superusuario o bloquea las tablas.
3. **Un permiso en una variable de la sesión que miran los triggers.**
   - Ventajas: sencillo.
   - Inconvenientes: cualquiera con una conexión de la app puede fijar esa variable.
4. **Una única función de mantenimiento que borra la cuenta entera y comprueba ella misma que se puede.**
   - Ventajas: los triggers siguen activos y solo dejan pasar el borrado de esa cuenta; la aplicación no puede borrar filas sueltas.
   - Inconvenientes: hay que tocar cada trigger y mantener el orden de borrado de todas las tablas.

**Para la exportación:** prepararla en la petición (se corta con cuentas grandes) o en el worker (tarda, pero no ocupa la API). Se elige el worker.

## Decisión

### Cancelar, cerrar y borrar (D2)

| | Cancelar la suscripción | Cerrar la cuenta |
|---|---|---|
| Qué quiere el usuario | Dejar de pagar | Que se borren sus datos |
| Dónde | Portal de la pasarela (RF-PG-03) | Ajustes, con la contraseña |
| Mientras tanto | App completa hasta el final del periodo pagado y 90 días de solo lectura | 7 días de solo lectura |
| Se deshace | Volviendo a pagar | «Anular el cierre», en esos 7 días |
| Después | Se borra la cuenta | Se borra la cuenta |

- Los 7 días protegen de un cierre por error o con una sesión robada: borrar facturas no tiene vuelta atrás. Al pedir el cierre sale un email que dice la fecha y cómo anularlo.
- **Al pedir el cierre se apaga la renovación** de la suscripción, para no cobrar durante esos días. Anularlo la vuelve a encender. **Antes de borrar, el worker cancela del todo las suscripciones en la pasarela y espera a que lo confirme**, y caduca el pago que quede abierto. Si no responde, no borra y lo repite al día siguiente: borrar antes perdería el identificador de cliente y se seguiría cobrando a alguien sin cuenta.
- La cuenta guarda dos fechas de borrado independientes: `closure_due_at`, del cierre, y `read_only_until`, del final de la solo lectura. Se borra al vencer la primera. Anular el cierre quita solo la suya, y volver a pagar, solo la otra: anular un cierre no regala más días de solo lectura.
- Los días se cuentan enteros, en la hora de España: la fecha guardada es el final del último día, y la app enseña ese día.
- El cierre no borra una cuenta con facturas pendientes de enviar a la AEAT: esa comprobación llega con el envío, en el Bloque 12. Entonces se añade también la única excepción de RN-12, la autorización firmada, que se conserva bloqueada.

### Una sola función de borrado

- **`delete_account_data(tenant_id)`**, `SECURITY DEFINER`, de `kapataz_owner`, con `search_path` fijo y `EXECUTE` solo para `kapataz_app`. Es la única que borra datos protegidos.
- **Comprueba ella misma que se puede**, con la fila bloqueada y la hora de la base de datos, sin fiarse de quien la llama:
  - un espacio de demostración, siempre que su cuenta padre sea la fijada en la transacción;
  - una cuenta normal o de cortesía, con el cierre pedido y su fecha vencida;
  - una cuenta sin suscripción, con la fecha de la solo lectura vencida **y** el estado `read_only`: una cuenta que paga no se borra por una fecha que se quedó puesta;
  - una cuenta que nunca ha pagado, en `pending_payment`, dada de alta hace más de 30 días y sin ninguna factura emitida (K24).
- **Quien ha vuelto a pagar no se borra** por fin de la solo lectura ni por impago. Un cierre pedido sí se cumple aunque quede mes pagado. En los dos primeros casos, el worker pregunta a la pasarela justo antes de llamar a la función, por si se perdió el aviso del pago. Si no hay respuesta, no borra.
- **La fecha no se puede adelantar:** un trigger rechaza, al insertar y al actualizar, una fecha de borrado a menos de 7 días. El rol de la aplicación no puede escribir esas columnas: las pone y las quita una función que no recibe ninguna fecha: la calcula con la hora de la base de datos, 7 días para el cierre y los de `platform_settings` para la solo lectura. Así, ni un fallo de la aplicación ni una llamada directa borran una cuenta en el momento. Por lo mismo, el plazo de solo lectura configurable no baja de 7 días.
- **Ni la función ni el trigger admiten una hora como parámetro.** El dominio decide con `Clock` cuándo cambia de estado una suscripción; las fechas de borrado son siempre de la base de datos. Las pruebas que necesitan una fecha vencida la preparan con un superusuario de la base de pruebas.
- **Los triggers no se desactivan.** La función anota en `account_deletions` la cuenta y la transacción en curso (`pg_current_xact_id()`), y cada trigger de protección deja pasar un `DELETE` solo si coinciden las dos. **El permiso muere con la transacción**: no vale después para la misma cuenta, y esto importa en la demostración, que reutiliza siempre su identificador. La función borra su fila al terminar, así que tampoco vale tras restaurar un volcado en otro servidor, donde los números de transacción empiezan de nuevo. El rol de la aplicación no puede escribir esa tabla. `UPDATE` y `TRUNCATE` siguen prohibidos siempre. Fuera de la función, un `DELETE` del propietario sigue fallando.
- **Todo o nada:** no recibe una factura, una serie ni un periodo, solo la cuenta. No existe el borrado de registros sueltos (T-51).
- Una cuenta arrastra su espacio de demostración, que se borra antes.
- También borra lo que no lleva `tenant_id`: el usuario y lo que cuelga de él (sesiones, enlaces, segundo factor), sus contadores de intentos, su email habilitado y las tareas que queden en la cola.

### Ficheros

La base de datos y el disco no comparten transacción. Primero se borran las filas y se confirma; después, la carpeta de la cuenta. Una segunda tabla, `account_file_purges`, conserva la carpeta pendiente hasta que no existe, y una tarea periódica lo reintenta. No da ningún permiso sobre las filas. Una demostración no se puede volver a cargar hasta que su carpeta ha desaparecido: si no, el reintento borraría los ficheros nuevos. Al revés, un fallo a medias dejaría facturas sin sus documentos.

### Quién la llama

| Caso | Quién | Cuándo |
|---|---|---|
| Vaciar la demostración | El usuario, desde la app | Al momento |
| Cierre de cuenta y fin de la solo lectura | Solo una tarea diaria del worker | Vencida una de las dos fechas, y después de la comprobación con la pasarela |
| Repetir un borrado tras restaurar una copia (ADR-038) | El operador, con `kapataz-admin` y la app cerrada | Usa otra función, que no mira la fecha. Solo puede llamarla `kapataz_operator` |

**`kapataz_operator` es un rol nuevo** (K28). Hoy `kapataz-admin` corre con el rol de la aplicación, y `check_compose_env.py` impide darle el del propietario, que podría desactivar triggers. El rol nuevo solo tiene `EXECUTE` sobre las funciones del operador (repetir un borrado y cambiar ajustes con autor «servidor», ADR-031) y corre en un servicio propio de un solo uso. Repetir un borrado también queda en `platform_audit_events` y deja la carpeta en `account_file_purges`.

Todas estas funciones llevan `REVOKE ALL … FROM PUBLIC`: PostgreSQL da `EXECUTE` a todos por defecto.

La superadministración no tiene ningún botón para borrar una cuenta.

### Qué queda después (D3)

- `audit_events` se borra con la cuenta.
- En `platform_audit_events` queda que se borró una cuenta, cuándo y por qué motivo (cierre pedido o fin de la solo lectura), con su identificador y sin datos personales. Con la cuenta borrada, ese identificador solo sirve para repetir el borrado si se restaura una copia anterior (ADR-038). Vaciar una demostración no se anota ahí: no es un cambio de la plataforma. Como esa tabla es solo de inserción, **nunca se escribe en ella un email**: habilitar uno anota el identificador de su fila. Única excepción (Borja, 28/12/2026): la dirección de soporte (RF-SA-08), que es un contacto público de la plataforma y no el dato de un cliente.
- Las copias de seguridad conservan lo borrado hasta que caducan: 14 días la base de datos y 21 los ficheros. La política de privacidad lo dice.
- Lo que la pasarela guarda de los cobros lo conserva ella, como responsable de esa parte (ADR-016).

### Documentos descartados (S4-11)

Un documento descartado o fallido que nunca tuvo histórico ni compra se puede borrar desde su ficha, con su PDF. No necesita la función: no está protegido. Uno aprobado se excluye (RN-08), no se borra.

### Exportación (D4)

- La pide el usuario en Ajustes y la prepara el worker, con todas las consultas en una misma instantánea de la base de datos (`REPEATABLE READ`) para que los datos cuadren entre sí.
- El ZIP lleva:
  - un Excel por tipo de dato: clientes, proveedores, catálogo, presupuestos, facturas, cobros, compras e histórico;
  - los mismos datos en JSON, con los importes como texto decimal, y los registros de facturación con su huella;
  - los PDF de las facturas emitidas y de los presupuestos enviados;
  - los documentos originales subidos;
  - un `LEEME.txt` que explica cada carpeta.
- **No lleva** contraseñas, sesiones, el secreto del segundo factor ni trazas internas.
- Las celdas que parecen una fórmula se tratan como en el libro de facturas (T-30). Los nombres de fichero dentro del ZIP los forma la app con el número y el tipo del documento, no con texto del usuario.
- El fichero se guarda aparte de los documentos (`exportaciones`), se descarga por la API con la sesión abierta, sin enlaces públicos, y se borra a las 24 horas (P-16). No entra en las copias.
- Funciona en solo lectura: es el momento en que más falta hace.

## Confirmado por Borja (27/12/2026)

Fijado al escribir este ADR; el número es el de `docs/11-diseno-cuenta-y-plataforma.md` §14.

- **K11:** al cerrar la cuenta se apaga la renovación y no se devuelve la parte no usada del mes.
- **K12:** una exportación en curso por cuenta y 3 al día. Incluye las conversaciones del chat que aún se guardan (90 días). En la demostración no se ofrece.
- **K13:** emails de aviso antes de borrar: al pedir el cierre y el día anterior; en la solo lectura, al empezar y a falta de 30, 7 y 1 días. Todos recuerdan que conservar las facturas es obligación del usuario (RN-12).
- **K16:** la función de borrado, que en ADR-024 solo actuaba sobre demostraciones, vale también para una cuenta vencida, y su lista cerrada gana siete tablas.
- **K24:** una cuenta que nunca llega a pagar se borra a los 30 días.
- **K28:** el rol `kapataz_operator`.
- **K25:** RN-F-02 dice que «ningún camino del código permite `UPDATE` ni `DELETE`» sobre una factura emitida, y este borrado es uno. Se le añade «La única excepción es borrar la cuenta entera (RF-AC-06, RN-12) o su espacio de demostración (RF-CF-04)».

## Precisiones de la fase 8 (29/12/2026)

La fase 8 se ha hecho sin el cierre de cuenta (propuesta 05). Migración 0038. Borja aprobó el 29/12/2026 lo que el ADR no decía: el consumo pasa a la cuenta, vaciar no pide la suscripción y borrar un documento sí, y la demostración no se vuelve a cargar hasta que su carpeta esté borrada.

- **De momento, `delete_account_data` solo borra una demostración** cuya cuenta padre sea la fijada. Los otros casos llegan con sus fechas de borrado. Cualquier otra cuenta, exista o no, da el mismo error, `KZD01`, para no decir si existe.
- **El consumo no se borra: pasa a la cuenta.** La demostración comparte con su cuenta el límite mensual de IA (ADR-028) y el tope diario de dictado (S9-03). Si `ai_usage` y `transcriptions` se borraran, vaciarla devolvería el límite, y se podría repetir sin fin. Pasan las cifras y las fechas, nunca el texto dictado. Una petición de IA en curso cuenta por lo que había reservado, porque ya nadie podrá cerrarla; un dictado en curso queda cancelado, y su audio lo borra la tarea de transcribir, que por eso no se quita de la cola. Al borrar una cuenta entera no hay a quién pasarlo y se borra.
- **Los eventos de una demostración ya no se pueden borrar fuera de la función.** Hasta la 0037, el trigger de `audit_events` dejaba al propietario.
- **Las sesiones que estaban dentro vuelven a la cuenta**, en la misma transacción.
- **La carpeta se intenta borrar al momento.** Si el disco falla, el vaciado se da por hecho igualmente, porque los datos ya no están, y la tarea `kapataz.purge_account_files` lo repite cada hora. Mientras, volver a cargarla falla con `DemoSpaceBeingEmptiedError`; la ruta de carga, que llega en la fase 9, responderá `409 demostracion-vaciandose`.
- **Una ingesta en curso** no guarda nada en una demostración vaciada: al ver que el documento ya no existe, borra los ficheros que haya dejado.
- **El propietario de las tablas** podría apuntarse él mismo el permiso y borrar una fila suelta. No gana nada nuevo, porque ya puede desactivar los triggers; ninguno de los roles con los que corre la aplicación puede escribir `account_deletions`.
- **La 0038 no se deshace con carpetas pendientes**: se perdería qué ficheros faltan por borrar.
- **Si se cruza con otra escritura en la demostración** (un documento que se está leyendo, una factura que se está emitiendo), PostgreSQL corta una de las dos transacciones. El vaciado se intenta hasta tres veces y, si no puede, responde `409 demostracion-en-uso`; la otra, si es la cortada, falla entera.
- **Vaciar no pide la suscripción activa** (no crea nada ni usa la IA). Borrar un documento descartado, sí (RN-12).
- **Documentos descartados:** el rol de la aplicación gana `DELETE` sobre `source_documents`, y una política restrictiva solo le deja borrar los descartados y los fallidos. Un excluido no se borra: puede volver a revisión. Los ficheros se borran antes de confirmar: si el disco falla, el documento sigue en la lista y se puede repetir.

## Consecuencias

- **Positivas**
  - Un solo camino de borrado para los tres casos, que se revisa y se prueba una vez.
  - La inmutabilidad sigue en pie para todo lo demás, también para el propietario.
  - Quien quiere irse se lleva sus datos y no espera 97 días.
- **Negativas y mitigación**
  - La función salta la protección de las facturas emitidas → comprueba en la base de datos el tipo de cuenta y la fecha, y `seguridad-ia` la revisa en una segunda pasada.
  - Una tabla nueva puede quedar fuera del borrado → una prueba recorre el catálogo de PostgreSQL y falla si queda una fila de la cuenta en cualquier tabla con `tenant_id`. Las globales (por usuario, por email y la cola) van en una lista escrita en la prueba, que falla si aparece una tabla global sin clasificar.
  - Quien cierra la cuenta y vuelve a registrarse con el mismo NIF empezaría otra vez en `F-2026-0001` → el primer arranque avisa de que use otra serie si ya ha emitido facturas con esa (K27). Queda para el asesor fiscal (`docs/pendientes.md`).
  - Restaurar una copia anterior resucita cuentas borradas → paso propio en el procedimiento de restauración (ADR-038).
  - Una exportación grande ocupa disco un día → una a la vez por cuenta, y el tamaño se mide en la fase 7.
- **Qué haría reconsiderarla**
  - Que el asesor o el abogado fijen que KodigoLab tiene que conservar algo más que la autorización firmada.
  - Que exista más de un usuario por cuenta: habría que decidir quién puede cerrarla.

## Verificación

- Borrado (`RF-AC-06`, `RN-12`, `RF-CF-04`), con PostgreSQL:
  - una cuenta con facturas emitidas, rectificativas, cobros, presupuestos enviados, histórico, compras, conversaciones y fragmentos queda sin una sola fila y sin ficheros, y otra cuenta igual no cambia;
  - la función rechaza una cuenta sin fecha de borrado, con la fecha sin vencer, y un espacio de demostración de otra cuenta;
  - no se puede fijar una fecha de borrado a menos de 7 días, ni con `INSERT` ni con `UPDATE`, y el rol de la aplicación no puede escribir esas columnas;
  - con la fecha de la solo lectura vencida pero la suscripción activa, no se borra; tampoco si la pasarela no responde;
  - el rol de la aplicación no puede ejecutar las funciones del operador;
  - acabada la transacción, el rol de la aplicación no puede borrar una factura emitida de una demostración que se ha vuelto a cargar;
  - fuera de la función, un `DELETE` de una factura emitida sigue fallando, también como propietario y también en la demostración;
  - si falla el borrado de los ficheros, la tarea lo repite.
- Cierre: solo lectura al pedirlo, anulación dentro de los 7 días, renovación apagada y encendida, y la fecha de la solo lectura intacta al anular (`RF-AC-06`).
- Exportación (`RF-CF-03`): contiene todo lo de la cuenta y nada de otra; se puede pedir en solo lectura; sin sesión o desde otra cuenta responde 404 o 401; a las 24 horas ya no existe; los totales del Excel y del JSON coinciden con los de la app.
