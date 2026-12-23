# HANDOFF

Memoria de continuidad entre sesiones. Lo actualiza solo el hilo principal (plan maestro, §6.3). Si Engram y este archivo se contradicen, vale este archivo.

## Estado y objetivo actual

- **Bloques 0 a 8 y PR de limpieza:** cerrados e integrados en `main`.
  - Bloque 5: PR #10 (`e9aae77`, 04/12/2026). Búsqueda híbrida; recall@5 de 0,793 con la búsqueda sola (ADR-007).
  - Bloque 6: PR #12 (`0bd455c`, 10/12/2026). Agente con consultas de lectura, seudonimización del chat y límites de uso.
  - Bloque 7: PR #15 (`a59c0ae`, 16/12/2026). Presupuestos, catálogo, propuesta de precios, PDF y compartir, propuesta del agente con el primer ejecutor de `PendingAction`, `audit_events` e indexado de los presupuestos enviados. ADR-023, 034 y 035 «Aceptado»; ADR-018, cerrado en su parte. Al cerrar: 4671 pruebas con PostgreSQL, 631 del frontend y cobertura de `domain/` del 99 %.
  - Bloque 8: PR #18 (`bba2918`, 22/12/2026). «Mis datos», emisión con registro encadenado, facturación por fases (ADR-033 «Aceptado»), saldo común, cobros y rectificativas (ADR-037 nuevo), PDF y libro de facturas, `proponer_factura`, `proponer_rectificativa` y `proponer_cobro`, y `kapataz-admin verify-billing-chain`. Un presupuesto ya no se envía sin «Mis datos». Migraciones 0021 a 0025 y dependencia `XlsxWriter`. Al cerrar: 5200 pruebas con PostgreSQL, 787 del frontend y cobertura de `domain/` del 99 %. En el PR, pip-audit pasó a ignorar CVE-2026-137940 de Pillow, sin corrección (`docs/pendientes.md`).
  - El detalle está en git, en los ADR, en `docs/07-diseno-presupuestos.md`, en `docs/08-diseno-facturas.md` y en Engram (`bloque-6/*`, `bloque-7/*`, `bloque-8/*`, `entorno/ci-seguridad`).
- **Excepciones aprobadas, abiertas** (en `docs/pendientes.md`):
  - Prueba del Bloque 1 con un móvil real, antes de la 1.0.0. Con ella, el menú de compartir del PDF del presupuesto, que solo se ha probado sustituido por uno de prueba.
  - Evaluaciones de pago: la fase 6 del Bloque 4 y la fase 3 del Bloque 6 (recall@5 ≥ 0,85 de extremo a extremo, coste medio por consulta, latencia, inyección con el modelo real), juntas en una campaña, antes de la 1.0.0 y con el presupuesto aprobado por Borja. Al prepararla, decidir el tope común y R6-03 a R6-05, e incluir `proponer_presupuesto`, `proponer_factura`, `proponer_rectificativa` y `proponer_cobro`, que no se han probado con Claude real.
  - Reindexado < 2 min en el servidor de referencia: Bloque 12.
- **Al desplegar el Bloque 7:** las cuentas con presupuestos enviados antes de la migración 0020 necesitan un `kapataz-admin reindex`.
- **`main`:** protegida desde el 17/11/2026: check `ci` obligatorio, rama al día, conversaciones resueltas, también para administradores y sin force push.
- **Demo de portafolio sin despliegue hasta el Bloque 12** (Borja, 17/11/2026; plan maestro §1.5, ADR-014): todo se construye y se prueba en local. La 1.0.0 es la demo que supera la Parte II, y publicarla no abre el registro mientras quede algún pendiente legal (RN-13).
- **README para reclutadores:** su tabla de estado se actualiza al cerrar cada bloque, en un PR de documentación aparte desde `main`.
- **Forma de trabajo (Borja, 15/12/2026; `CLAUDE.md` y plan maestro §6.3):** desarrolla el hilo principal; agentes solo para la revisión de seguridad y la de cierre, o para dos tareas grandes que no compartan ficheros; una fase por sesión, con `/clear` al cerrarla, y commit local al cerrar cada fase (`CLAUDE.md`). Medición: Engram `proceso/agentes-y-sesiones`.
- **Cierre documental del Bloque 7:** PR #16 integrada (`6ce74f8`, 16/12/2026). El del Bloque 8, en la PR de README y HANDOFF que sigue a la #18.
- **Bloque 9b nuevo:** fotos de documentos y compras a proveedores. Borja aprobó la propuesta `docs/propuestas/01-fotos-y-compras.md` el 16/12/2026, con D1 a D8 como se recomendaban. Va después del 9; la especificación y los ADR cambian en su fase 1. No bloquea el Bloque 8. Integrado en el plan con la PR #17 (`163ceb3`), que también arregló el fallo de Trivy del CI de `main` (falló el 55; el 57, en verde).
- **Al desplegar el Bloque 8:** `REAL_INVOICING_ENABLED` se queda en `false`; con `true`, la aplicación no arranca. Variables nuevas: `SYSTEM_PRODUCER_NAME`, `SYSTEM_PRODUCER_TAX_ID` (vacía, se usa un NIF ficticio) e `INSTALLATION_NUMBER`. Tras la migración 0024, un `kapataz-admin reindex` por cuenta para indexar las facturas ya emitidas.

## Siguiente acción

Bloque 9, voz, en la rama `bloque-09-voz`. Propuesta 03 aprobada por Borja el 22/12/2026 (D1 a D13). Fase 2.0 cerrada el 22/12/2026: RF-VO-01 a 03 y glosario en el plan y en `docs/01`; ADR-011, 022 y 026 con sus precisiones del Bloque 9; `docs/02` (contenedor `kapataz-voz`, tmpfs, cola «transcripcion», redes), `docs/03` (A-06, T-43 a T-45, P-05 retirada), `docs/04` §4.6; diseño `docs/09-diseno-voz.md`, y las 40 frases en `evals/speech/`.

Fase 2.1 cerrada el 22/12/2026: backend con `FakeTranscription`. Migración 0026 (`transcriptions`, RLS, una en curso por usuario), dominio `speech` (WAV canónico, estados, tope diario), casos de uso (subir, consultar, cancelar, transcribir, limpiar), `POST/GET/DELETE /api/transcriptions`, almacén del audio en tmpfs (`TmpfsAudioStore`), cola «transcripcion» y `python -m kapataz.voice_worker` (`run_voice_worker`, concurrencia 1, sin reintentos), limpieza cada 5 minutos en «mantenimiento», `docs/02` §5.3 y `docs/api/openapi.json`. Variables nuevas: `VOICE_AUDIO_DIR` y `VOICE_DAILY_AUDIO_SECONDS`. El servicio `kapataz-voz` de Compose aún no existe. Verificación: 5325 pruebas con PostgreSQL y 6 fallos de la primera pasada (la lista de tablas de RLS y de claves hacia `users`, y el filtro de dos pruebas del worker), corregidos y repasados aparte. Cobertura de `domain/` del 99 %. El job de seguridad (gitleaks, Trivy, Semgrep y los audits) queda para antes del push.

Fase 2.2a cerrada el 22/12/2026 (la 2.2 se parte: sin las grabaciones no hay medida). Dependencia `faster-whisper==1.2.1` (trae `ctranslate2` 4.9.4 y `av` 19.1.0). `infrastructure/pinned_files.py`, común al fijado de embeddings y de Whisper (refactor de `embeddings/pinning.py` sin cambiar su API). `speech/pinned_models.toml` con `base`, `small` y `large-v3-turbo` (revisión y SHA-256; el repo de turbo es ahora `dropbox-dash/faster-whisper-large-v3-turbo`). Adaptador `FasterWhisper` en `speech/whisper_transcription.py`: huella antes de cargar, int8, `es`, VAD, sin condicionar en el trozo anterior, `beam_size` 5, muestras a `float32` con numpy sin PyAV, hilo propio que para entre trozos al cancelar, e import perezoso (la api no carga faster-whisper). El vocabulario se cuenta con el tokenizador del modelo al arrancar (máximo 223; hoy 109 con `base` y 103 con turbo). Ajustes `VOICE_BACKEND` (`fake` por defecto), `VOICE_MODEL`, `VOICE_MODEL_DIR` y `VOICE_CPU_THREADS`; `build_transcriber(settings, prompt)` carga el modelo al arrancar `kapataz-voz`. Contratos de import-linter nuevos (faster-whisper solo en `speech`; nadie importa `ctranslate2` ni `av`). Probado con `base` real en local: carga en 0,7 s y el silencio da texto vacío. Verificación: estáticas en verde, 5368 pruebas con PostgreSQL (17 saltadas: las 14 de siempre, `small` y turbo, que no están en local) y cobertura de `domain/` del 99 %. Frontend sin cambios.

Fase 2.2b, primera parte, cerrada el 22/12/2026 (sin grabaciones, Borja eligió hacer la herramienta antes de medir): `tools/measure_speech.py` y `tools/speech_metrics.py`. Comprueba la huella de las referencias, convierte cada grabación en memoria con PyAV a WAV canónico (pasa por `parse_wav`), transcribe con `FasterWhisper.from_pinned` y el mismo tratamiento del resultado que `RunTranscription`, con y sin prompt y `--repeat` 2 (anota lo que cambia), y da WER del corpus con S/D/I (con y sin cifras a letra), por condición y por grabación, acierto en términos y tiempos: por grabación, factor de tiempo real, larga sola y larga con 2 en cola (V11, en el anfitrión). Deja el JSON en `evals/speech/results/`. Normalización propia sin dependencias: cifras, decimales, miles, `60x60`, unidades tras cifra (`A`, `mA`, `mm2`, `m²`, `ml`…), `€`, `%`, ordinales, e iguala el género de los numerales (`1 hora` = «una hora»). El adaptador pasa `initial_prompt=None` con un prompt vacío (con `""` faster-whisper mete un espacio). Contrato de import-linter ampliado y `docs/04` §4.6 (pasos 3 y 5) y `evals/speech/README.md` («Cómo medir»). Ensayado con `base` real y tonos sintéticos de 28 s: funciona de punta a punta. Verificación: estáticas en verde, 5437 pruebas con PostgreSQL (17 saltadas, las mismas) y cobertura de `domain/` del 99 %. Frontend sin cambios. Borja confirmó el 22/12/2026 las cuatro decisiones de la herramienta: los JSON de `evals/speech/results/` se versionan (texto transcrito, nunca audio); la normalización conserva las tildes e iguala el género de los numerales; entre alineaciones con los mismos errores gana la de menos sustituciones (solo cambia el reparto S/D/I), y la evaluación usa el adaptador y el filtro del caso de uso, sin la base de datos ni el tmpfs (`docs/04` §4.6, paso 3).

Siguiente, fase 2.2b, medida (cuando Borja haya grabado las 40 frases en `evals/speech/audio/`): `uv run python tools/measure_speech.py --model base --model small --model large-v3-turbo --threads 1 --threads 2`; antes, descargar los `model.bin` de `small` y turbo de su revisión fijada. Con las cifras: el tiempo máximo de la transcripción (hoy 120 s, `run_transcription.py`) y `docs/04` §4.6 y §7 con el registro. Borja elige el modelo. Los modelos van en `models/speech/<directory>/` (git los ignora); hoy están los ficheros pequeños de los tres y el `model.bin` de `base`.

Fase 2.4a cerrada el 22/12/2026 (SPA de la voz, adelantada porque aún no hay grabaciones; sin el E2E, que pasa a la 2.4b). En `frontend/src/features/chat/voice/`: `VoiceButton`, `VoiceStrip` y `VoiceNotice`; `useVoice` (estados, 60 s, cuenta atrás, pestaña oculta, consulta cada segundo, «tarda» a los 20 s, cancelar con `DELETE`, reintento de la subida con el mismo audio y cancelación al salir o cerrar sesión), y en `engine.ts`, cargado con `import()` al pulsar «Dictar» (trozo propio de 1,8 KB en gzip): `recorder.ts`, `wav.ts` y `transcription.ts`. `ChatView` pone el botón a la izquierda, la franja en lugar del campo y el aviso de la voz entre los del chat y el de uso. El store del chat gana `blockAssistant` (CA-VO-21). `schema.d.ts` regenerado (no tenía `/api/transcriptions`), y `PROBLEM` y `errors.problem` con los 9 tipos de la voz: `problem.test.ts` fallaba desde la 2.1 sin que se viera, porque el frontend no se pasó. `docs/09` §9 (`busyLabel`) y §10 (piezas reales). Cubiertos con pruebas de Vitest CA-VO-01 a 27 salvo 13 (comprobada en el código fuente y en el build) y 26 (solo clases; a 320 px, en la 2.5). Verificación: estáticas del backend en verde (sin cambios en el backend, sin repetir pytest), type-check, eslint, Prettier, 843 pruebas del frontend y build.

El E2E de CA-VO-28 se va al Bloque 11, con el resto de Playwright (Borja, 22/12/2026; `docs/pendientes.md`): no hay fase 2.4b.

Fase 2.3 cerrada el 22/12/2026 (imagen y Compose; Borja eligió `base` como modelo provisional de la imagen). Dockerfile: `ARG VOICE_MODEL=base` (argumento de construcción y variable de la imagen a la vez; con `_KEY`, Docker avisaba de un posible secreto), una etapa `speech-<modelo>` por modelo de `speech/pinned_models.toml` con `ADD --checksum`, generadas por `deploy/speech_dockerfile.py` (`--write` y `--check`, reutiliza el troceado de `embeddings_dockerfile.py`), y la final copia el elegido a `/opt/kapataz/models/speech` (`VOICE_MODEL_DIR`) debajo de la app y comprueba su huella en el build. Compose: servicio `kapataz-voz` (`python -m kapataz.voice_worker`, `VOICE_BACKEND=whisper`, solo `kapataz-internal`, latido en `/tmp/kapataz-voz.heartbeat`, 1 CPU y 1024m) **sin el `.env`**: `VoiceWorkerSettings` nueva, base de `Settings`, con solo `APP_ENV`, `DATABASE_URL` y las `VOICE_*` (D1: ni `SECRET_KEY`, ni `PENDING_ACTION_SECRET`, ni Claude, ni SMTP). Volumen `kapataz-audio`, tmpfs de 64 MiB (uid 10001, 0700) que solo montan la api y `kapataz-voz`. `check_compose_env.py` comprueba lo que recibe `kapataz-voz`, su red y el tmpfs compartido; `deploy.sh`, `rollback.sh` y `local-up.sh` arrancan también `kapataz-voz`; CI: `speech_dockerfile.py --check`, las pruebas LLM03 de Whisper dentro de la imagen sin red y `kapataz-voz` sin secretos en marcha. `docs/operacion/despliegue.md` §1, 5, 6, 7 y §13 nueva; `docs/02`; `docs/pendientes.md` (Bloque 12: memoria y swap). Memoria medida con voz sintética de Windows (las frases de `evals/speech/`, solo para memoria y orientación del tiempo): pico del proceso de 526 MiB con `base`, 911 con `small` y 1.766 con turbo; 30 s de audio en 3,8 s, 12,2-12,8 s y 17,9 s con 1 CPU (§13.5). De punta a punta con la pila local y `base`: 59,5 s de audio, texto en 10,3 s, tmpfs vacío y el log sin texto. Verificación: estáticas en verde (también ShellCheck, actionlint y `check-compose-env.sh` en los dos modos), 5448 pruebas con PostgreSQL (17 saltadas, las mismas) y cobertura de `domain/` del 99 %. Frontend sin cambios. El job de seguridad, para antes del push. En la base local queda la cuenta de prueba `voz-prueba-2-3@example.test` (contraseña aleatoria no guardada), y la pila local corre con `kapataz:medir-voz-base`.

Fase 3, revisión de seguridad (`seguridad-ia`, 23/12/2026, sobre `b4e502f`), adelantada a la 2.2b y la 2.5 porque las dos esperan a Borja; sin cambios de código. Ni críticos ni altos. Los dos medios, comprobados también por el hilo principal. Detalle, observaciones y lo comprobado, en Engram `bloque-9/revision-seguridad`.

- S9-01 (medio): `kapataz-voz` usa la `DATABASE_URL` de la api (rol `kapataz_app`). Comprometido por un fallo nativo de CTranslate2 u onnxruntime, fijaría cualquier cuenta y sacaría los datos por el `text` de su transcripción. T-44 y D1 dicen «sin secretos», y no es así.
- S9-02 (medio): cancelar no borra el audio ni para a Whisper, y la subida no mira el espacio libre. Una cuenta llena el tmpfs de 64 MiB, y a partir de ahí todas reciben un 500.
- Bajos: S9-03 (el tope diario es por espacio, así que la demostración lo dobla, y la suma tiene una carrera), S9-04 (el texto queda en el WAL, en el heap y en las copias más allá de los 15 minutos de RF-VO-03), S9-05 (un trozo nativo colgado para la voz sin que nadie lo detecte; patrón S5-01), S9-06 (`VOICE_BACKEND=fake` por defecto también en producción) y S9-07 (las subidas de audio no tienen tope global de lecturas a la vez).

Reparto aprobado por Borja (23/12/2026). Se arregla en este bloque:

- S9-01: rol propio `kapataz_voice` (`SELECT` y `UPDATE` de columnas solo en `transcriptions`, y lo mínimo de `procrastinate`), con su URL en `kapataz-voz`, `deploy/postgres-init` y `check_compose_env.py`.
- S9-04: `transcriptions` como tabla `UNLOGGED`, y `--no-unlogged-table-data` anotado para las copias del Bloque 10.
- S9-02: cancelar borra el audio; con poco espacio o ENOSPC, 503 `voz-ocupada` con `Retry-After`.
- S9-03: el tope cuenta la cuenta entera, con su demostración, y lleva un advisory lock.
- S9-06: un validador no deja arrancar en producción con `fake`, y el worker vuelve a pasar `parse_wav` (observación 2).
- S9-07: semáforo global y por cuenta para las subidas de audio.

Van a `docs/pendientes.md`: S9-05 (junto a S5-01) y las observaciones (`ON DELETE` de `transcriptions` para el borrado de cuenta; RGPD y asesoría sobre el audio, y que la voz no identifica a nadie; PyAV y FFmpeg presentes e inactivos, en ADR-022; el prompt devuelto tal cual con silencio). T-43 («reparto justo de la cola») y T-44 se ajustan a lo que hace el código.

Siguiente, la fase 3 de arreglos, en dos sesiones:

- 3a: S9-01 y S9-04, migración 0027, roles y despliegue.
- 3b: S9-02, S9-03, S9-06, S9-07, la observación 2 y los pendientes.

Después, la 2.2b (con las grabaciones), la 2.5 (con los móviles) y la 4 (cierre). Si en la 2.2b Borja elige `small` o turbo, en el mismo PR van `ARG VOICE_MODEL`, el límite de `kapataz-voz` de §13.5 y el `--memory` del paso de Whisper del job `imagen`.

## Pendiente

Solo lo del bloque en curso. Lo de bloques futuros y lo que depende de terceros está en `docs/pendientes.md` (Borja, 24/11/2026). Lo nuevo que no sea de este bloque se apunta allí.

- De `docs/pendientes.md`, «Bloque 9» (ya pasado aquí): la memoria del worker con Whisper. La resuelve D1; la de `kapataz-voz`, medida en la fase 2.3 (`despliegue.md` §13.5), se revisa con el modelo definitivo de la 2.2b.
- Con D13, la prueba del Bloque 1 con un móvil real (con el menú de compartir del PDF) se hace en la fase 2.5. Sigue en `docs/pendientes.md` hasta hacerla.
- Borja confirmó V1 a V11 de `docs/09-diseno-voz.md` §12 el 22/12/2026. Le queda grabar las 40 frases de `evals/speech/` antes de la fase 2.2b, y decir qué móviles hay para la 2.5.
- Decisiones de la fase 2.1 que Borja tiene que confirmar (no estaban en `docs/09`):
  - 6 subidas por minuto y usuario (`MAX_TRANSCRIPTIONS_PER_MINUTE`).
  - El tope diario cuenta todo audio aceptado, también el cancelado y el fallido.
  - Las filas se borran cuando se crearon antes del día anterior (hora de Madrid).
  - Solo se admite la cabecera WAV canónica de 44 bytes.
  - El 409 `asistente-no-disponible` lleva `reason` (`limit_reached`, `unavailable`, `subscription_inactive`) y `period_end`.
  - Cancelar una transcripción ya terminada entrega su texto y lo descarta; una fallida también se entrega una sola vez.
  - Si el worker muere y la tarea vuelve a la cola, la transcripción queda fallida (`fallo-de-transcripcion`) en vez de repetirse.
  - Lista de alucinaciones conocidas de Whisper (`application/use_cases/speech/hallucinations.py`), que cuentan como `no-se-ha-entendido`.
  - `VOICE_AUDIO_DIR` por defecto `/run/kapataz-audio`.
- Decisiones de la fase 2.2a que Borja tiene que confirmar:
  - `VOICE_BACKEND=fake` por defecto, como `LLM_BACKEND`. En el Compose de la fase 2.3, `kapataz-voz` lleva `whisper`.
  - numpy se usa directamente (pasar las muestras a `float32`) sin declararlo en `pyproject.toml`: llega con faster-whisper y fastembed.
  - `beam_size` 5, el de faster-whisper; la evaluación lo anota y podría bajarse si no se llega a RNF-14.
- Decisiones de la fase 2.4a que Borja tiene que confirmar:
  - `asistente-no-disponible` con `reason: unavailable` (tope global o modelo caído) da el aviso de la voz «No se ha podido transcribir»: el del chat lleva un «Volver a intentarlo» que reenvía el último mensaje.
  - Un 429 sin `Retry-After` dice «Espera 60 s».
  - Un corte de red al consultar el estado no se da por fallo: se sigue preguntando cada segundo hasta que el servidor responde (o la caduca) o el usuario cancela.
  - Un error del micrófono que no es permiso, falta de dispositivo ni dispositivo ocupado da «No se ha podido preparar el audio».
  - Se puede dictar mientras el asistente responde: el texto cae en el campo y se envía después.
- Decisiones de la fase 2.3 que Borja tiene que confirmar:
  - `kapataz-voz` no recibe el `.env`, sino solo `APP_ENV`, `DATABASE_URL` y las `VOICE_*` (`VoiceWorkerSettings`, base de `Settings`): era la única forma de cumplir D1 («no recibe secretos que no necesita») sin que `Settings` exigiera `SECRET_KEY`.
  - El argumento de construcción se llama `VOICE_MODEL` y no `VOICE_MODEL_KEY` como el de embeddings: es a la vez el valor de la variable de la imagen, y con `KEY` Docker avisaba de un posible secreto.
  - tmpfs del audio de 64 MiB (unas 33 grabaciones de 60 s en cola). Lleno, la subida da un 500 genérico y no un problema con tipo propio.
  - `kapataz-voz` con 1 CPU, 1024m (reserva de 128m), 128 procesos, `start_period` de 60 s y `stop_grace_period` de 30 s.
  - La imagen lleva los dos modelos (embeddings y Whisper) en todos los contenedores, aunque solo `kapataz-voz` cargue Whisper (D1: misma imagen).
- Comprobar en la 2.5 con Safari en iOS que `OfflineAudioContext` de 16 kHz decodifica el MP4 grabado, y CA-VO-26 a 320 px y zoom 200 % a mano (el automático, en el Bloque 11).
- Precisiones de ADR-022 «Bloque 9» al cerrar el bloque: las muestras se leen del WAV con la biblioteca estándar y se pasan a `float32` con numpy; la huella de Whisper la cubre `test_llm03_huella_modelos_whisper` y en el job `imagen`, dentro de la imagen y sin red (fase 2.3); la del Dockerfile, `RUN` con `verify_whisper_files`; `ctranslate2` y `av` no los importa nadie, tampoco `speech`.
- `docs/02` §5.3, «Agente»: dice que la de `conversations` es la única clave de una tabla de negocio hacia `users`, y ya no lo es (también `agent_runs`, `transcriptions` y otras). Corregir al cerrar el bloque.
- Al empezar la próxima sesión, comprobar que se cargan `.claude/settings.json` (`/permissions`) y las reglas de `.claude/rules/` (`/memory`), que no se cargan en la sesión que los creó.

Además:

- CI, job `imagen`: el paso «Logs de Compose si algo falla» ya no falla si el job cae antes del arranque (en `main` desde `0bd455c`). Aún no se ha visto en una ejecución fallida con el arreglo; el fallo del 09/12/2026 fue en `deps-vue-i18n`, que no lo tenía.

## Trampas del entorno

Las de la verificación (vitest, Prettier, mypy, puertos, PostgreSQL de pruebas, gitleaks y Trivy) están solo en la skill `kapataz-verificar`, y la del reloj parado, en `.claude/rules/pruebas.md`.

- **Python en Windows:** `python` puede ser el del `.venv` del backend (si el terminal lo activa) y `python3`, un 3.14 de uv; no te fíes de ninguno. En `backend/`, todo va con `uv run …`; fuera, con `uv run --no-project --python 3.12 python …`.
- **Docker Desktop:** hay que arrancarlo a mano antes de las pruebas de integración o de `deploy/local-up.sh`.
- **HTTPS local:** entrar por `https://localhost:8443` deja HSTS fijado para `localhost` y rompe `http://localhost:8000`; se entra por la IP o por `127.0.0.1`. Mezclar órdenes de Compose a mano con `local-up.sh` recrea `kapataz-db` sin perder datos (la ruta del proyecto llega escrita de dos formas).
- **psycopg y el worker en Windows:** psycopg no funciona con el bucle de eventos por defecto de Windows. Las pruebas de la cola usan `SelectorEventLoop`; el worker solo corre en el contenedor Linux.
- **Logs de procrastinate:** escribe los argumentos de cada tarea. Hoy solo son identificadores y así debe seguir (nada de datos personales en logs).
- **Red `kronoqr-app` en el portátil:** existe y es la del entorno de desarrollo de KronoQR (`kronoqr-nginx`, `kronoqr-postgres`). Kapataz se une a ella en local igual que en el servidor. No hay que borrarla nunca.
- **Migración nueva con una restricción:** las pruebas bajan la base hasta `base` antes de cada una de migraciones, y `tests/integration/conftest.py` limpia antes lo que la versión anterior no admite. Una migración que añade datos con un CHECK necesita allí su limpieza (`_DROP_BILLING_OF_0025`), o fallan todas las pruebas de migraciones.
- **Finales de línea:** `.gitattributes` fuerza LF en `*.sh`, `Dockerfile` y `*.yml`. Con CRLF fallan el init de PostgreSQL y los scripts de despliegue.
- **Escapes Unicode con Write y Edit:** las herramientas convierten `\u00a0`, `\u2028` y otros escapes del contenido en el carácter literal (también en Markdown). En ficheros con expresiones regulares, usa `\N{NO-BREAK SPACE}` o escribe esas partes con un script de Python, y comprueba después que no han entrado caracteres invisibles.
- **ShellCheck en PowerShell:** no expande `deploy/*.sh`; hay que lanzarlo desde Bash.
- **`git show rama:ruta` en Git Bash:** convierte la ruta a formato Windows y falla; hay que exportar `MSYS_NO_PATHCONV=1`.
- `docs/consultas/` está en `.gitignore`: las consultas a profesionales son privadas y solo existen en local.
- `docs/01-especificacion.md` se genera desde §1 y §3 del plan: si cambia un RF, RN o RNF, se cambia en el plan y se regenera, o se editan los dos a la vez.
- Los diagramas Mermaid de `docs/02` y `docs/03` no se han renderizado; solo se ha revisado la sintaxis a mano.
- markdownlint avisa de MD060 en todas las tablas (estilo compacto `|---|`, el mismo del plan). No es un error.
