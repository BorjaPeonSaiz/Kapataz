# ADR-026 — Cola de tareas en PostgreSQL

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RN-10, RNF-05, RNF-14, RNF-16, RF-IN-01, RF-VO-02, RF-VO-03
- **Se cierra en:** Bloque 4
- **Modificado:** 2026-12-22. Borja aprueba que la transcripción vaya en su propia cola, `transcripcion`, atendida por un worker aparte, `kapataz-voz` (D1 de la propuesta 03, ADR-011). Ver «Precisiones del Bloque 9». Sigue aceptado.
- **Modificado:** 2026-12-23. Cierre del Bloque 9: `kapataz-voz` con su propio rol y su propia app de procrastinate (S9-01), y el tiempo máximo de la transcripción, 120 s, provisional hasta la medida con grabaciones (excepción aprobada por Borja, `docs/pendientes.md`). Sigue aceptado.
- **Modificado:** 2026-12-25. Tarea periódica nueva en «mantenimiento»: `kapataz.sweep_photos`, cada hora, borra las fotos sin convertir de más de 24 h (ADR-010). Sigue aceptado.
- **Modificado:** 2026-12-28. Cola nueva, «correo», para los emails de la cuenta (F-03, ADR-025), y su limpieza cada hora. Ver «Precisiones del Bloque 10». Sigue aceptado.

## Contexto

Varias operaciones no caben en una petición HTTP: leer y extraer PDFs (con OCR si son escaneados), calcular embeddings, transcribir audio con Whisper y, más adelante, enviar registros a Verifactu con reintentos. Todas consumen CPU o esperan a servicios externos.

Hay que ejecutarlas en segundo plano sin bloquear la API, con reintentos, con progreso visible (SSE) y sin romper el aislamiento entre cuentas (RN-10). Un PDF que falla no puede detener los demás, y una cuenta que sube cien PDFs no puede acaparar el worker.

El despliegue es un VPS con Docker Compose operado por una persona (ADR-014). Cada servicio más es algo más que vigilar, copiar y actualizar.

## Opciones consideradas

1. **Tareas en segundo plano de FastAPI** (dentro del proceso de la API).
   - Ventajas: nada que añadir.
   - Inconvenientes: se pierden si el proceso se reinicia; compiten por CPU con las peticiones; sin reintentos ni reparto.
2. **Celery o RQ con Redis.**
   - Ventajas: maduros y muy usados.
   - Inconvenientes: añaden Redis, otro servicio con su persistencia, sus copias y su seguridad; el estado de la tarea queda fuera de la transacción de PostgreSQL.
3. **Cola en PostgreSQL con procrastinate y un proceso worker.**
   - Ventajas: sin servicios nuevos; la tarea se encola en la misma transacción que el dato que la origina; copias y RLS ya resueltos.
   - Inconvenientes: menos rendimiento que Redis a gran escala; añade carga a la base.

## Decisión

Se elige la opción 3.

- Cola en PostgreSQL con **procrastinate** y un proceso worker en su propio contenedor.
- Cada tarea lleva su `tenant_id` y fija la cuenta en su transacción igual que una petición (ADR-024). Una tarea sin cuenta no toca datos de negocio.
- La tarea se encola en la misma transacción que crea el dato del que depende.
- Un PDF que falla queda marcado con su motivo y no detiene la cola.
- Ninguna cuenta acapara la cola: el reparto justo entre cuentas se concreta y se prueba en el Bloque 4.
- La transcripción tiene concurrencia limitada para no agotar la CPU (ADR-011): desde el Bloque 9, en su propia cola y su propio worker. El audio se borra al terminar, también si falla (RF-VO-03).
- El progreso se informa al frontend por SSE.
- El health check comprueba que el worker está vivo; hay alerta de cola atascada.

## Consecuencias

- **Positivas:**
  - Sin Redis: menos piezas que operar y que asegurar.
  - Encolado transaccional: no hay tareas huérfanas ni datos sin su tarea.
  - El aislamiento entre cuentas se aplica igual en la API y en el worker.
- **Negativas y mitigación:**
  - La cola compite con la carga de la base. Se mide en la prueba de carga (RNF-16) y en los tiempos de ingesta (RNF-05).
  - procrastinate es menos conocido que Celery. Se mitiga encapsulando el encolado detrás de una interfaz pequeña de la aplicación.
- **Qué haría reconsiderarla:** que la carga de la cola degrade las consultas de la API, o un volumen que exija varios workers en máquinas distintas.

## Verificación

- Prueba de aislamiento del worker: cada tarea corre en el contexto de su cuenta y no ve datos de otra (`@pytest.mark.req("RN-10")`).
- Prueba de que una tarea sin `tenant_id` se rechaza.
- Prueba de reparto: con muchas tareas de una cuenta en cola, la tarea de otra cuenta no espera a que terminen todas.
- Prueba de ingesta: un PDF que falla no bloquea la cola y su motivo se ve en la interfaz.
- Prueba de caos: worker parado con tareas en cola; al volver, se procesan.
- Prueba de borrado del audio tras transcribir, también si falla (`req("RF-VO-03")`).
- Tiempos de RNF-05 y RNF-14 medidos en el servidor de referencia.

## Precisiones del Bloque 9 (Borja, 22/12/2026)

Propuesta 03 del Bloque 9, D1 ([`docs/propuestas/03-bloque-9-voz.md`](../propuestas/03-bloque-9-voz.md)).

- **Cola `transcripcion` en un worker aparte.** La atiende solo `kapataz-voz`, con la misma imagen, la misma base de datos y una tarea a la vez. El worker general sigue con «ingesta», «indexado» y «mantenimiento» y no la atiende: así una transcripción no espera detrás de un PDF con OCR, y Whisper no compite por la CPU y la memoria del worker general. `kapataz-voz` usa su propio rol, `kapataz_voice`, y su propia app de procrastinate, con solo las tareas de la voz y ninguna periódica: el rol puede tomar y terminar tareas, pero no encolarlas (S9-01, migración 0027; ADR-024).
- **Sin cerrojo de la cuenta.** La transcripción no comparte el cerrojo `cuenta:<tenant_id>` de la ingesta y el indexado: no toca sus datos y no debe esperar a que acabe un PDF de la misma cuenta. El reparto lo dan los límites de ADR-011 (una en curso por usuario, ritmo por minuto y tope diario por cuenta).
- **Solo identificadores.** La tarea lleva el `tenant_id` y el id de la transcripción, y fija la cuenta en su transacción como las demás. El audio no viaja en la tarea: espera en el tmpfs (ADR-011, D3).
- **Sin reintentos automáticos.** Un fallo deja la transcripción como fallida, con su código, y el usuario vuelve a dictar: el audio se borra en el `finally`, así que no queda nada que reintentar. Tiempo máximo por tarea: 120 s (`DEFAULT_TIMEOUT_SECONDS`), muy por encima de los 15 s de RNF-14 para 30 s de audio, así que solo salta si algo se cuelga. Es provisional: se fija con el modelo medido, antes de la 1.0.0 (excepción del Bloque 9).
- **Mantenimiento.** Una tarea periódica de la propia cola `transcripcion`, que la encola el worker general y la corre `kapataz-voz`, porque es el único worker que ve el tmpfs, barre el audio que deje un contenedor muerto a mitad. El texto no recogido lo borra una tarea periódica de la cola «mantenimiento», cada pocos minutos y cuenta por cuenta; además, la api no entrega un texto de más de 15 minutos (RF-VO-03).
- **Latido.** `kapataz-voz` tiene su propio latido, como el worker general.

## Precisiones del Bloque 10 (fase 3, 28/12/2026)

- **Cola «correo» en el mismo proceso, con su propio worker.** `kapataz-worker` lanza dos workers de procrastinate: el de siempre, y otro que solo atiende «correo». Un enlace no espera a que acabe un PDF con OCR, y no hace falta otro contenedor. Si uno de los dos se para, se para el otro y termina el proceso: Compose lo reinicia.
- **Sin cuenta ni cerrojo.** El email se pide antes de saber qué cuenta es, o cuando no la hay. La tarea lleva solo el tipo y el identificador de la petición, y no toca datos de negocio. Es la única excepción a «toda tarea lleva su `tenant_id`», junto con las periódicas.
- **Se encola siempre**, haya o no algo que enviar, para que la respuesta tarde lo mismo (F-03).
- **Reintentos:** 4 después del primero, a los 5, 25, 125 y 625 s. Si se agotan, el usuario pide otro enlace.
- **Limpieza:** `kapataz.purge_access_data`, cada hora, en «mantenimiento» (ADR-025).
