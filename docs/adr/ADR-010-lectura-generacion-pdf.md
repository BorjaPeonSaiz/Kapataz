# ADR-010 — Lectura y generación de PDF

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Modificado:** 2026-11-29. Espacio de una subida (S4-01): 2 PDF por petición, 4 subidas a la vez y `TMPDIR` de 192 MiB; los huecos piden sesión y son como mucho 2 por cuenta (S4-13). Tope de texto enviado a Claude y tiempo máximo de la ingesta (S4-02).
- **Modificado:** 2026-12-16. Borja aprueba que el PDF de un documento emitido o enviado no cambie después (D11 de la propuesta 02). Ver «Generación: precisiones del Bloque 8». Sigue aceptado.
- **Modificado:** 2026-12-23. Fotos de documentos (Bloque 9b, fase 1): formatos, límites, conversión a PDF en el worker y borrado del original. Ver «Lectura de fotos: precisiones del Bloque 9b». Sigue aceptado.
- **Modificado:** 2026-12-23. Lo que fijó la programación de las fotos (Bloque 9b, fase 3): ver «Lectura de fotos: lo que fijó la fase 3». Sigue aceptado.
- **Modificado:** 2026-12-25. Los nombres de las pruebas citadas pasan a ser los reales. La decisión no cambia.
- **Modificado:** 2026-12-25. Borrado de las fotos y subida repetida tras un fallo (S9b-01 y S9b-02, revisión del PR de las fases 1 a 3b; aprobado por Borja): ver «Lectura de fotos: lo que fijó la fase 3». Sigue aceptado.
- **Modificado:** 2026-12-26. Enderezado de las fotos y Sauvola (fase 3c, decidida por Borja el 23/12/2026), y propuesta, pendiente de que Borja la confirme, del umbral de «Repite la foto» y de no saltar las hojas en blanco: ver «Lectura de fotos: lo que fijó la fase 3». Sigue aceptado.
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RF-IN-01, RF-IN-03, RF-IN-04, RF-IN-05, RF-IN-06, RF-IN-10, RF-PR-06, RF-FA-07, RN-11, RN-F-09, RNF-01, RNF-05, RNF-06

## Contexto

**Lectura.** El usuario importa sus facturas y presupuestos antiguos en PDF (RF-IN-01). Algunos tienen texto y tablas; otros son escaneados. Claude extrae los datos estructurados (RF-IN-03), pero a Claude nunca llega un PDF, una imagen ni un audio: solo texto seudonimizado (RN-11). Un PDF puede ser malicioso, estar cifrado o ser enorme. La ingesta de una página debe tardar menos de 30 s (RNF-05).

**Generación.** La app genera el PDF de presupuestos (RF-PR-06) y facturas (RF-FA-07) con los datos obligatorios, el logotipo opcional, la marca de demostración solo en ese espacio (RN-F-09) y, desde el Bloque 12, el QR de Verifactu (RF-VF-02). La imagen Docker debe ser sencilla de construir y de auditar.

## Opciones consideradas

**Lectura**

1. **pdfplumber para texto y tablas, Tesseract para escaneados, en nuestro servidor**
   - Ventajas: el PDF no sale del servidor; el texto pasa por la seudonimización antes de llegar a Claude; `OcrPort` sirve después para fotos de tiques (§1.4).
   - Inconvenientes: se pierde parte de la maquetación; el OCR consume CPU.
2. **Enviar el PDF a Claude**
   - Ventajas: el modelo ve la maquetación completa.
   - Inconvenientes: incumple RN-11; nombres, NIF y direcciones saldrían sin seudonimizar.
3. **OCR en un servicio en la nube**
   - Ventajas: más rápido y sin CPU propia.
   - Inconvenientes: otro proveedor que trata datos personales (RNF-01).

**Generación**

4. **ReportLab**
   - Ventajas: sin dependencias nativas; control fino de la página.
   - Inconvenientes: la maquetación se escribe en código, más largo que una plantilla HTML.
5. **HTML y CSS convertidos a PDF**
   - Ventajas: plantillas fáciles de diseñar.
   - Inconvenientes: el conversor necesita librerías nativas en la imagen.

## Decisión

Opciones 1 y 4.

- `PdfTextPort` → `PdfPlumberReader`; `OcrPort` → `TesseractOcr`, con el idioma español.
- Se rechazan con un motivo claro los PDF cifrados o enormes (Bloque 4). Límites aprobados por Borja el 24/11/2026: 20 MiB por fichero, 50 páginas, 512 MiB de memoria para el proceso aislado que lee el PDF, 30 s para leer el texto y 60 s para el OCR. Un documento que los supera queda fallido con su motivo y no se reintenta.
- **Texto que llega a Claude** (S4-02, LLM10; la corrección y la cifra, propuesta por `ingeniero-ia`, las aprobó Borja el 29/11/2026). Además de los 50.000 caracteres por página de la lectura, el documento entero que se envía, ya seudonimizado y delimitado, tiene un tope de **60.000 caracteres** (`MAX_DOCUMENT_CHARS`, en `application/interpretation/interpreter.py`). Se comprueba antes de seudonimizar y otra vez sobre lo que se enviaría. Si lo supera, el documento queda fallido con `too_large`, sin llamar a Claude, y no se reintenta. Los 156 PDF del dataset tienen entre 546 y 3.979 caracteres (15 veces por debajo del tope); una página A4 densa, unos 6.000. Sin este tope, 50 páginas de 50.000 caracteres serían cientos de miles de tokens en cada llamada.
- **Tiempo máximo de la tarea de ingesta** (S4-02): 15 minutos para la tarea entera del worker (`INGESTION_TIMEOUT_SECONDS`, ADR-026), por encima de la suma de los tiempos de cada paso que caben en un documento normal. Si se agota, el documento queda fallido con el motivo interno, sin reintento automático; el usuario puede reintentarlo a mano.
- **Espacio de una subida** (S4-01, aprobado por Borja el 29/11/2026). Tres cifras que van juntas, comprobadas por `tests/security/test_subida_cabe_en_disco_temporal.py`:
  - **2 PDF por petición** y un cuerpo de 41 MiB como mucho (2 × 20 MiB + 1 MiB de cabeceras de las partes). La api lo corta sin leerlo si lo pasa (413). Cabe en los 50 MiB del nginx (ADR-014). Para subir más, el frontend envía tandas de 2 en secuencia.
  - **4 subidas a la vez** en la api. El parser multipart de Starlette pasa al disco temporal cada fichero de más de 1 MiB, así que las subidas en curso ocupan como mucho 4 × 41 = 164 MiB. Las demás esperan su turno sin leer el cuerpo; si no lo tienen en 30 s, 429 con `Retry-After`.
  - **Los huecos, solo para cuentas y como mucho 2 por cuenta** (S4-13). El parser lee el cuerpo entero antes de que FastAPI compruebe la sesión, así que `UploadSlotsMiddleware` la comprueba antes de tomar hueco, con el mismo `AuthenticateSession` que `CurrentUser` (que luego reutiliza el usuario). Sin sesión, 401 sin leer el cuerpo. El CSRF ya lo ha comprobado su middleware, que va por fuera; no basta solo, porque la cookie se obtiene gratis con `GET /api/auth/csrf`. Una cuenta tiene como mucho 2 subidas en curso, entre las que leen y las que esperan; la tercera recibe 429 al momento. El frontend sube sus tandas de una en una: una pestaña usa un hueco y caben dos pestañas o dispositivos, y una cuenta sola deja libres la mitad de los huecos. El listado (`GET /api/documents`) no toma hueco. Para varias cuentas o muchas conexiones desde la misma IP, la propuesta de `limit_req`/`limit_conn` en el nginx (`docs/operacion/despliegue.md` §10), que decide el administrador.
  - **`TMPDIR` en un tmpfs de 192 MiB** (`/var/tmp` del servicio `kapataz`), aparte del `/tmp` de 64 MiB, para que las subidas no dejen sin espacio temporal al resto del proceso.
  - Descartado: subir los 50 MiB del nginx o dejar 10 PDF por petición, porque cada subida podría ocupar 201 MiB y obligaría a pedir al administrador un límite mayor en un proxy compartido, y un tmpfs de casi 1 GiB que cuenta en la memoria del contenedor. Si hiciera falta mantener 10 PDF por petición, la alternativa es limitar el total de la petición y que el frontend agrupe por tamaño.
- El texto leído pasa por `PseudonymizerPort`; `LlmPort` solo acepta `SanitizedPrompt`, que es texto.
- La lectura y el OCR corren en el worker (ADR-026).
- `PdfRenderPort` → `ReportLabRenderer`, con el sistema visual de `ui-ux`.

### Generación: precisiones del Bloque 7 (15/12/2026)

La decisión no cambia. Al escribir `ReportLabRenderer` se ha fijado esto:

- **Solo el lienzo (`Canvas`), nunca `Paragraph`.** `Paragraph` interpreta etiquetas: un concepto con `<img src=…>` podría leer un fichero del servidor o pedir una URL. Con el lienzo, los textos del usuario se dibujan letra a letra (RN-05).
- **Fuentes incrustadas:** Inter y Poppins, las de la app (SIL OFL 1.1, con su licencia al lado), en `infrastructure/pdf/fonts`. Las genera a mano `tools/build_pdf_fonts.py`, con las cifras tabulares por defecto, porque ReportLab no aplica funciones de OpenType.
- **Fuera del bucle de eventos:** maquetar es CPU; va en un hilo, con dos documentos a la vez como mucho.
- **El PDF no se guarda:** se genera en cada petición, también el de un presupuesto enviado. Si después cambian los datos del cliente o del profesional, el PDF cambia. Para los presupuestos se revisa en `docs/pendientes.md`; la factura se genera desde la copia de las partes que guarda al emitirse.
- **Límite de accesibilidad:** ReportLab no genera etiquetas de estructura (PDF/UA). El PDF lleva texto real, título e idioma, y la alternativa accesible es la ficha del presupuesto en la app (`docs/07` §10.8).

### Generación: precisiones del Bloque 8 (16/12/2026)

La decisión no cambia. Lo que se fija, antes de programarlo en la fase 2.5:

- **Un PDF emitido no cambia.** Al emitir, la factura copia también el nombre comercial, el teléfono, el email y el IBAN del profesional, además de las partes. Al enviar un presupuesto, la versión copia los datos del profesional y los del cliente. El PDF se sigue generando en cada petición, pero solo desde esas copias.
- **Documentos anteriores a la migración 0021:** no tienen copia de esos datos. El de una factura sale sin ellos; el de un presupuesto, con los datos actuales, como hasta ahora.
- **Sin menciones que aún no son ciertas.** Hasta el Bloque 12 no hay código QR ni la frase de VERI*FACTU. La maquetación deja el sitio, sin dibujar nada en él.
- **La factura al 10 %** imprime las formas de pago con las que se conserva ese tipo (RN-F-13).
- El aspecto está en `docs/07` §10.7 y `docs/08` §11.

### Lectura de fotos: precisiones del Bloque 9b (23/12/2026)

La decisión no cambia: una foto se convierte en PDF en nuestro servidor y sigue el camino de los escaneados (OCR, seudonimización, extracción y revisión). A Claude solo llega texto (RN-11). Recoge la §5 de la [propuesta 01](../propuestas/01-fotos-y-compras.md), aprobada por Borja el 16/12/2026; las cifras son de partida y se ajustan con la medida de la fase 3.

- **Captura:** el selector de ficheros del navegador, que en el móvil ofrece la cámara. No se usa la API de cámara, así que `Permissions-Policy: camera=()` no cambia.
- **Formatos:** JPEG y PNG, comprobados por el contenido, no por la extensión ni por el `Content-Type`. HEIC no se admite: Safari convierte a JPEG las fotos del iPhone cuando el campo solo acepta `image/jpeg` ([WebKit 303803](https://bugs.webkit.org/show_bug.cgi?id=303803)). La fuente es un informe de error, no documentación: se comprueba con un iPhone real (`docs/pendientes.md`).
- **Límites:** 5 fotos por documento y 8 MiB por foto. Una petición lleva un solo documento de fotos: 5 × 8 MiB + 1 MiB de cabeceras = 41 MiB, el mismo cuerpo máximo que 2 PDF. Los huecos de subida, las tandas y el `TMPDIR` de 192 MiB no cambian. Los PDF y las fotos no van en la misma petición.
- **Reducción en la SPA:** cada foto baja a 3.000 px de lado mayor antes de subirla, en JPEG. Son unos 250 ppp en un A4, por encima de los 150 que necesita el OCR.
- **Conversión en el worker**, dentro del proceso aislado que ya lee los PDF y con su límite de 512 MiB, con Pillow, que ya es dependencia de la app, detrás de un puerto nuevo (`PhotoConverterPort` → `PillowPhotoConverter`). Por orden:
  1. comprueba las dimensiones en la cabecera antes de decodificar y rechaza más de **50 megapíxeles** por foto (por debajo del aviso de bomba de descompresión de Pillow, 89 Mpx);
  2. aplica el giro de la etiqueta EXIF y reduce a 3.000 px si la foto llega mayor (por ejemplo, de una subida sin la SPA); desde la fase 3c, después la endereza («lo que fijó la fase 3»);
  3. pasa a escala de grises y ajusta el contraste;
  4. genera un PDF con una página por foto, en el orden en que el usuario las dejó, sin metadatos.
  - Tiempo máximo de la conversión: 30 s por documento, aparte de los 60 s del OCR. Los dos caben en los 15 minutos de la tarea (ADR-026).
- **Privacidad:** al recodificar se pierden los metadatos, incluida la ubicación GPS. Solo se conserva el PDF; las fotos se borran al convertirlas y también si el documento falla (el detalle, en «lo que fijó la fase 3»).
- **Duplicados:** el hash del documento (RF-IN-07) es el de sus fotos en orden, calculado al subirlas. Dos fotos de la misma factura son ficheros distintos, así que el motivo «posible duplicado» (RF-IN-05) es el que las detecta.
- **Calidad:** Tesseract da una confianza por palabra. Si la media de la página queda por debajo de un umbral, el documento queda fallido con el motivo `photo_unreadable` («Repite la foto»), sin llamar a Claude y sin reintento automático. El umbral se fija con la primera medida (fase 3), no antes.
- **Revisión:** un documento de fotos pasa siempre por la revisión completa, nunca por la confirmación rápida (D3), al menos hasta medir su acierto.
- **Sin corrección de perspectiva** (D7). Si la medida sale mal, se consulta a Borja la dependencia de OpenCV.
- **Aviso legal:** al subir la primera foto, la app avisa de que la copia no sustituye al papel (art. 7 de la Orden EHA/962/2007; pendiente del asesor, `docs/pendientes.md`).

### Lectura de fotos: lo que fijó la fase 3 (23/12/2026)

La decisión no cambia. Al programarla se ha fijado esto:

- **Subida:** `POST /api/documents/photos`, campo `photos`, de 1 a 5. Una foto que no vale (firma que no es JPEG ni PNG, más de 8 MiB) rechaza la subida entera con su problema (415, 413 o 422): sin una hoja, el documento estaría incompleto. Comparte los huecos de la subida de PDF (`UploadSlotsMiddleware` con `extra_paths`) y su cuerpo máximo es el mismo, así que el `TMPDIR` de 192 MiB sigue bastando.
- **Hasta convertirlas,** las fotos se guardan juntas en un solo fichero de la cuenta (espacio `fotos`, formato propio en `application/photo_bundle.py`), que se guarda de forma atómica y se borra de una vez. Desde el 25/12/2026:
  - **Entre los reintentos automáticos se conservan.** Un fallo pasajero (el disco, un corte) no pierde las fotos: el siguiente intento las convierte. Los rechazos de la conversión siguen siendo definitivos a la primera.
  - **Al dar el documento por fallido se borran siempre,** también si el worker murió o se agotó el tiempo (`IngestDocument.record_failure`), con el documento bloqueado. Si no llegó a haber PDF, el motivo es `photo_invalid`, porque un reintento no tendría de dónde leer.
  - **Barrido:** cada hora, `SweepOrphanPhotos` borra del espacio `fotos` de todas las cuentas lo que lleve más de 24 h, incluidos los ficheros a medio escribir. Recoge lo de una subida cortada antes de dar de alta el documento. Uno que no se deje borrar no detiene a los demás y queda en el log como error. Un documento que siga en la cola pasado ese tiempo queda en `photo_invalid`. Corre en el worker: si está parado, las fotos esperan hasta que vuelva.
  - **Volver a subirlas:** las mismas fotos de un documento fallido por ellas (`photo_unreadable`, `photo_too_large` o `photo_invalid`) no son un duplicado (RF-IN-07). Ese documento vuelve a la cola con las fotos nuevas y su PDF se hace otra vez. Si falló por otra cosa, ya tiene su PDF y se reintenta con su botón.
- **Proceso aislado:** la operación `photos` de `sandbox.py`, lanzada con el mismo cliente que la lectura de PDF (`sandbox_client.py`). Pillow solo abre JPEG y PNG (`formats=`), así que la CVE-2026-137940 de TIFF no se alcanza; los píxeles se miran en la cabecera, y una cabecera de más de 100 Mpx (`DecompressionBombError` al abrirla) también es `photo_too_large`. El tiempo agotado o el proceso muerto por sus límites son `photo_invalid`. El PDF sale de Pillow sin `/Info` (ni fechas) ni XMP, a 300 ppp por página, y con una imagen nueva hecha solo con los píxeles. Pillow pasa a la lista de import-linter: solo lo importa `infrastructure.pdf`.
- **Confianza:** la de una página es la media de la columna `conf` del TSV de Tesseract en las palabras con texto, y 0 si no reconoce ninguna. Solo se aplica a los documentos de fotos. El umbral es 79 (`MIN_PHOTO_OCR_CONFIDENCE`): sale de la regla de `docs/04` §4.8 con las fotos simuladas (§7.10). La regla la propuso el hilo principal y está pendiente de que Borja la confirme; la cifra se revisa con las fotos reales.
- **Enderezado y binarización** (fase 3c, 26/12/2026): la primera medida (`docs/04` §7.9) mostró que el giro y la sombra tumbaban la lectura sin bajar la confianza. El proceso aislado endereza cada foto con Pillow antes de hacer el PDF, hasta 15°, sin dependencias nuevas. `OcrPort.recognize` recibe `photo` y, solo entonces, Tesseract binariza por zonas (Sauvola). El PDF guardado es el enderezado, así que las cajas de las palabras (RF-IN-06) cuadran con él. La perspectiva sigue sin corregirse (D7).
- **Hoja en blanco** (propuesta de la fase 3c, pendiente de Borja): no se salta. Deja el documento en `photo_unreadable`, porque el OCR no la distingue de una foto con contenido que no se lee (R9b-12).
- **Fotos hostiles** (S9b-14 a S9b-16): una foto que agota los 60 s del OCR es `photo_unreadable` a la primera, porque repetirla costaría lo mismo. Tesseract corre con un límite de 512 MiB de memoria virtual, también con los escaneados. Una foto que, ya reducida, queda con menos de 100 px de lado menor es `photo_invalid`.
- **Origen:** `source_documents.origin` (`pdf`, `scan`, `photo`; migración 0029) y en el listado de la API. Nombre del documento: «Foto del 23-12-2026, 2 hojas», con guiones, porque el nombre no admite `/`.

Verificación, en el bloque: una foto con GPS en el EXIF genera un PDF sin metadatos y la foto ya no está en el almacenamiento, también tras un fallo, con el worker muerto a mitad o pasadas 24 h (`req("RF-IN-10")`); una foto de más de 50 Mpx y un PNG con una cabecera falsa se rechazan sin decodificarlos (`req("RF-IN-01")`); a `FakeLlm` solo llega texto también desde una foto (`req("RN-11")`); y una foto de una página se ingiere en menos de 30 s (`req("RNF-05")`). De la fase 3c: `test_una_foto_torcida_se_endereza`, `test_solo_las_fotos_se_binarizan_por_zonas`, `test_una_foto_muy_girada_o_con_sombra_se_lee`, `test_una_foto_que_agota_el_ocr_no_se_repite` y `test_tesseract_se_lanza_con_la_memoria_limitada`.

## Consecuencias

- **Positivas**
  - Ningún documento sale del servidor hacia Claude.
  - Imagen sin dependencias nativas para generar PDF.
- **Negativas y mitigación**
  - Pérdida de maquetación al leer → confianza por campo (RF-IN-04), validación aritmética por código (RF-IN-05) y revisión manual antes de contar (RF-IN-06). La precisión se mide con RNF-06.
  - CPU del OCR → cola en el worker con concurrencia limitada; RNF-05 medido en el Bloque 4.
  - Maquetación en código → un único renderizador para presupuestos y facturas.
- **Qué haría reconsiderarla**
  - No alcanzar RNF-06 por la calidad del texto extraído.
  - Que ReportLab no permita el diseño o el QR que exige el Bloque 12.

## Verificación

- **import-linter:** pdfplumber y ReportLab solo se importan desde `kapataz.infrastructure.pdf`.
- **mypy `--strict`:** `LlmPort` no acepta `bytes`, solo `SanitizedPrompt`.
- `tests/security/test_ingesta_sin_pdf_hacia_llm.py`: al importar un PDF de `samples/`, lo que captura `FakeLlm` es texto seudonimizado y no contiene el fichero. `@pytest.mark.req("RN-11")`.
- `test_cifrado_con_contrasena_se_rechaza` (`tests/unit/infrastructure/pdf/test_pdfplumber_reader.py`) y `test_un_fallo_definitivo_se_excluye_y_al_reabrirlo_vuelve_a_fallido` (`tests/e2e_api/test_documents_api.py`): un PDF cifrado se rechaza con motivo visible. `@pytest.mark.req("RF-IN-01")`.
- `tests/integration/pdf/test_pdf_factura.py`: se genera el PDF de una factura y, al leerlo con pdfplumber, contiene todos los datos obligatorios. `@pytest.mark.req("RF-FA-07")`.
- `tests/integration/pdf/test_marca_demo.py`: la marca «Documento de demostración» solo aparece en el espacio de demostración. `@pytest.mark.req("RN-F-09")`.
- **Medición** de RNF-05 y RNF-06 en el Bloque 4, con informe en `docs/04-evaluacion-ia.md`.
