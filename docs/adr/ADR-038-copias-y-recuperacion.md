# ADR-038 — Copias de seguridad y recuperación

- **Estado:** Aceptado
- **Fecha:** 2026-12-27
- **Decide:** hilo principal (aprueba: Borja)
- **Requisitos relacionados:** RNF-01, RNF-12, RNF-15, RN-F-01, RN-F-07, RF-IN-10, RF-VO-03 (ADR-004, ADR-014, ADR-026, ADR-039)
- **Se cierra en:** Bloque 10 (fase 18), con el simulacro en local; el envío fuera del servidor y la medida en producción, en el Bloque 12

> Recoge la decisión D8 de la [propuesta 04](../propuestas/04-bloque-10-cuenta-pwa-y-produccion.md), aprobada por Borja el 27/12/2026. Lo que no venía en la propuesta está en «Confirmado por Borja» y se revisa en la fase 18, al programarlo.

## Contexto

RNF-15 pide copias cifradas, fuera del servidor y en la UE, con un RPO de 15 minutos como mucho y un RTO de 4 horas. Hoy `deploy/backup-db.sh` hace un `pg_dump` cifrado con `age` y lo deja en el mismo servidor. Eso no protege de perder el servidor, y entre dos volcados se pierde todo lo escrito.

Condiciones de partida:

- PostgreSQL 16 corre en `kapataz-db`, con la imagen de pgvector fijada por digest y sin salida a internet (RNF-12).
- Los ficheros están en el volumen `kapataz-uploads`. Las fotos sin convertir llevan la ubicación GPS y no pueden durar lo que dura una copia (RF-IN-10, S9b-13).
- El texto dictado vive en una tabla `UNLOGGED` y no puede entrar en ninguna copia (S9-04).
- Perder facturas ya emitidas rompe la numeración y la cadena de registros (RN-F-01, RN-F-07): tras restaurar, la app podría repetir un número que un cliente ya tiene.
- Lo opera una sola persona.

## Opciones consideradas

1. **Solo `pg_dump`, más a menudo.**
   - Ventajas: ya está hecho y es sencillo de restaurar.
   - Inconvenientes: no llega a un RPO de 15 minutos sin volcar la base entera cada poco; no permite volver a un momento concreto.
2. **pgBackRest.**
   - Ventajas: la herramienta habitual; copias incrementales, verificación y restauración resueltas.
   - Inconvenientes: su repositorio se archivó en abril de 2026 y se retomó semanas después; obliga a mantener una imagen propia de PostgreSQL y a dejar la clave de cifrado en el servidor.
3. **Lo que trae PostgreSQL (`archive_command` y `pg_basebackup`), cifrado con `age` y enviado por el servidor.**
   - Ventajas: sin dependencias nuevas; el servidor solo tiene la clave pública y no puede leer sus propias copias; `kapataz-db` sigue sin salida a internet.
   - Inconvenientes: los scripts de copia y de restauración son nuestros; sin copias incrementales.
4. **Instantáneas del proveedor del VPS.**
   - Ventajas: ningún trabajo.
   - Inconvenientes: en el mismo proveedor, sin nuestro cifrado, con un RPO de horas, y mezcladas con KronoQR.

## Decisión

Opción 3 (D8).

### Qué se copia

| Qué | Cómo | Cada cuánto |
|---|---|---|
| Base de datos, copia base | `pg_basebackup` dentro de `kapataz-db`, a la salida estándar, comprimida y cifrada en el servidor | Una vez al día |
| Base de datos, cambios | WAL archivado: `archive_command` deja cada segmento en un volumen propio, y `archive_timeout` cierra uno al menos cada 5 minutos si hay escrituras | Continuo; el servidor los cifra y los envía cada 5 minutos |
| Ficheros de `kapataz-uploads` | Cada fichero nuevo, cifrado por separado. Un fichero guardado no cambia nunca, así que no hace falta comparar contenidos | Los nuevos, cada 5 minutos; todos otra vez, una vez a la semana |
| Lista de cuentas borradas | Identificador y fecha, desde `platform_audit_events`, cifrada | Cada 5 minutos |
| Volcado `pg_dump` | El de hoy, antes de cada despliegue: sirve para probar la migración sobre una copia restaurada (ADR-014) | En cada despliegue |

El peor caso son 5 minutos para cerrar el segmento y 5 para enviarlo, dentro de los 15 de RNF-15.

**No se copian** las carpetas `fotos` ni `exportaciones` de cada cuenta (RF-IN-10, ADR-039) ni el audio dictado, que vive en memoria. `transcriptions` es `UNLOGGED`: PostgreSQL no escribe su contenido en el WAL ni lo incluye en la copia base, y al restaurar queda vacía. Una prueba lo comprueba.

### Cifrado y custodia (P-09)

- Todo se cifra con `age` **antes de salir del servidor**, que solo tiene la clave pública.
- La clave privada se guarda fuera del servidor, en dos sitios distintos. Si se pierde, las copias no sirven: el simulacro la usa cada vez, para comprobar que existe y funciona.
- El destino está en la UE. El servidor tiene credenciales que solo permiten escribir, o el destino tiene retención inmutable: quien entre en el servidor no puede borrar las copias. Se elige y se activa en el Bloque 12. En local, el destino es una carpeta.
- **Los secretos que no se pueden volver a generar** se guardan también fuera del servidor, separados de las copias. El principal es la clave que cifra el segundo factor (ADR-025): sin ella, tras perder el servidor no entraría nadie que lo use, tampoco el superadministrador. El simulacro la usa.
- Las copias las envía el servidor, no un contenedor: `kapataz-db` no gana ninguna red.

### Retención

Catorce días, como hoy, para las copias base y el WAL, y **21 para los ficheros**. El servidor no puede borrar en el destino: cada objeto caduca allí al cumplir su plazo desde que se subió. **Por eso todos los ficheros se vuelven a copiar cada semana**: uno en uso siempre tiene una copia reciente, y uno borrado desaparece solo, pero no antes de los 14 días en que se puede volver atrás. La lista de cuentas borradas dura 30 días, más que cualquier copia. Veintiún días es también, como mucho, lo que tarda en desaparecer del todo una cuenta borrada (ADR-039), y la política de privacidad lo dice.

### Restauración

1. Servidor vacío, con la imagen de la versión que corría.
2. Copia base y WAL hasta el último segmento, o hasta un momento anterior si se restaura por un error humano.
3. Ficheros.
4. Comprobaciones antes de abrir: `verify-billing-chain` en todas las cuentas, el siguiente número de cada serie y que cada documento tiene su fichero.
5. **Repetir los borrados de cuentas** posteriores al momento restaurado, que la copia resucita. La lista está en el destino de las copias, no en el servidor, que puede haberse perdido. Se hace con `kapataz-admin` y la app cerrada (ADR-039).
6. **Anular todas las sesiones, enlaces de email y accesos a medias**, también los de superadministración: la copia revive los que ya se habían cerrado o usado. Quien cambió la contraseña después del momento restaurado vuelve a tener la anterior, así que se avisa por email a todas las cuentas.
7. **Si se ha perdido algo de lo último, la emisión se queda bloqueada** en cada cuenta con facturas reales hasta que su titular confirma cuál fue la última que entregó. Si falta alguna, se sigue en una serie nueva: repetir un número que ya tiene un cliente, o encadenar sobre un registro que no está, no tiene arreglo después. La serie nueva no arregla la cadena de registros, que es una por cuenta (RN-F-07), y la serie `R` de las rectificativas es fija. Cómo dar de alta las facturas perdidas y seguir la cadena lo decide el asesor fiscal (K26). No hace falta mientras solo se emita en la demostración (RN-13).

El descifrado se hace fuera del servidor o en el servidor nuevo, con una clave que se retira al terminar.

### Vigilancia

`kapataz-admin check-alerts` (D9, fase 19) avisa si hace más de 15 minutos que no se archiva o no se envía el WAL habiendo escrituras, si la última copia base tiene más de 26 horas, si la semanal de ficheros tiene más de 8 días o si el volumen del WAL crece. Un archivado que falla no pierde datos, pero PostgreSQL guarda los segmentos hasta llenar el disco.

## Confirmado por Borja (27/12/2026)

Fijado al escribir este ADR; el número es el de `docs/11-diseno-cuenta-y-plataforma.md` §14.

- **K15:** copia base diaria, `archive_timeout` de 5 minutos, envío cada 5, copia semanal de todos los ficheros, y retención de 14 días para la base de datos y 21 para los ficheros.
- **K26:** tras una restauración con pérdida, emisión bloqueada hasta que el titular confirme su última factura, y serie nueva si falta alguna.

## Consecuencias

- **Positivas**
  - Se puede volver a cualquier momento de los últimos 14 días.
  - Un servidor robado o comprometido no da acceso a las copias.
  - Sin dependencias nuevas ni imagen propia de PostgreSQL.
- **Negativas y mitigación**
  - La restauración depende de scripts nuestros → simulacro con RPO y RTO medidos en la fase 18, y otra vez en la Parte II.
  - Cada segmento de WAL ocupa 16 MB aunque lleve poco → se comprime antes de cifrar, y el tamaño diario se mide en la fase 18.
  - La copia base es de todo el clúster y de la misma versión mayor de PostgreSQL → para cambiar de versión se usa `pg_dump`.
  - La base de datos y los ficheros no se copian en el mismo instante → la comprobación 4 encuentra un documento sin fichero, y el usuario lo vuelve a subir.
- **Qué haría reconsiderarla**
  - Que la copia base diaria tarde demasiado o no quepa: entonces, copias incrementales.
  - Que el simulacro no cumpla el RTO de 4 horas.

## Verificación

- Simulacro en local, sobre volúmenes vacíos: RPO y RTO medidos y anotados en `docs/operacion/` (`RNF-15`). Tras restaurar, facturas, ficheros, cadena de registros y siguiente número intactos, en varias cuentas.
- Prueba de que la copia restaurada no lleva texto dictado, fotos ni exportaciones (`RF-VO-03`, `RF-IN-10`).
- Simulacro de vuelta atrás: una cuenta borrada después del momento restaurado no vuelve, ninguna sesión anterior sirve y el segundo factor funciona con la clave custodiada (`RF-AC-06`, `RF-AC-04`).
- Prueba de que un segmento que no se puede archivar no se da por archivado, y de que la alerta salta.
- ShellCheck sobre los scripts de `deploy/`.
