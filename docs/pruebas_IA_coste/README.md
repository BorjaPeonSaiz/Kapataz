# Pruebas con Claude real: configurar la clave y lanzar la evaluación

Guía para lanzar la evaluación de la fase 6 del Bloque 4 otro día, paso a paso. El detalle técnico completo está en [`backend/tests/evals/README.md`](../../backend/tests/evals/README.md) y el protocolo, en [`docs/04-evaluacion-ia.md`](../04-evaluacion-ia.md) §4.1.

## Qué se prueba y por qué

Hasta ahora, la importación de documentos se ha probado sin Claude: con respuestas simuladas o sin clave, y por eso los documentos se quedan en «Analizando». Falta comprobar con Claude real que lee bien las facturas y los presupuestos.

Se pasan por Claude los 156 PDF sintéticos del Bloque 3. Son inventados y de cada uno se sabe la respuesta correcta. El arnés compara lo que devuelve Claude con esa respuesta y mide:

| Qué | Umbral (aprobado el 29/11/2026) |
|---|---|
| Acierto en número, fecha, NIF, base, IVA y total (RNF-06) | ≥ 95 % |
| Clasificación: factura, presupuesto u otro (RF-IN-02) | ≥ 97 % y los 8 «otro» bien |
| Documentos con errores sembrados que van a revisión con su motivo (RF-IN-05) | todos |
| Campos erróneos marcados con confianza baja (RF-IN-04) | ≥ 50 % (si hay 10 o más erróneos) |
| Tiempo por PDF de una página (RNF-05) | el 95 % en menos de 30 s, ninguno por encima de 60 s |
| Coste por documento | se anota |

Sin esta medición el Bloque 4 no cumple su criterio de terminado y no se puede abrir su PR.

## Coste

Anthropic factura en dólares. Los euros son aproximados, a 0,9 € por dólar.

| Parte | Dólares | Euros (aprox.) | Tope de la ejecución |
|---|---|---|---|
| Paso 2: prueba corta (5 documentos) | 0,35 $ | 0,30 € | 2 $ |
| Paso 4: barrido de low, medium y high | 35 $ | 31 € | 16 + 23 + 37 $ |
| Paso 5: confirmación y variante sin seudónimos | 32 $ | 29 € | 46 + 23 $ |
| **Total estimado** | **67 $** | **≈ 60 €** | |
| Con el margen del 30 % (aprobado) | 87 $ | ≈ 78 € | |
| Peor caso calculado | 144 $ | ≈ 130 € | |

La horquilla es grande porque casi todo el coste es lo que Claude escribe y piensa, que no se sabe de antemano. Por eso va primero la prueba corta: con su coste real se ajusta la cifra antes de gastar más. Cada ejecución se para sola si llega a su tope.

### Registro acumulado del gasto

Desde el 09/12/2026, estas evaluaciones apuntan lo que gastan en el mismo registro que las del agente del Bloque 6: `backend/runs/gasto-evaluaciones.jsonl` (hallazgo S6-01). El registro se versiona, para que lo gastado no vuelva a cero en otra copia del repositorio.

- **Antes de empezar**, cada ejecución lee el registro y no se lanza si:
  - lo ya gastado en el Bloque 4 más su tope (`KAPATAZ_EVAL_MAX_USD`) pasa del presupuesto aprobado del bloque, **86,92 $** (Borja, 29/11/2026, opción A con el margen del 30 %);
  - lo ya gastado entre todos los bloques más su tope pasa del **tope duro de 70 $**, común con el Bloque 6 (es el límite del espacio de trabajo de evaluación);
  - el registro falta o no se puede leer, o su carpeta no llega al contenedor. Si falta, se recupera del historial de git; nunca se crea vacío, porque lo ya gastado volvería a contar 0.
- **Durante la ejecución**, antes de la primera llamada a Claude apunta su tope como reserva. Después apunta lo que cuesta cada documento en cuanto termina, y el total al acabar. Si no puede escribir en el registro, se para.
- **Si una ejecución se corta**, sigue contando su tope entero hasta que se apunte el gasto real que da la consola de Anthropic (ver «Si algo falla»).
- Las reproducciones y las combinaciones no gastan y no tocan el registro.

> **Decisión pendiente antes de lanzar.** Con el tope duro de 70 $, el plan de esta guía no cabe entero. Con las cifras centrales, tras los pasos 2 y 4 van gastados unos 35,5 $, y el paso 5 reserva 46 $: 81,5 $, por encima de 70 $. El registro rechaza ese paso aunque esté dentro de los 86,92 $ del bloque. Las evaluaciones del Bloque 6 (45 $ aprobados, unos 13 $ estimados) se suman en el mismo tope. Borja tiene que decidir antes de la campaña: subir el tope duro y el límite del espacio de trabajo, rebajar los topes de cada ejecución o recortar el plan.

## Paso 1: preparar la clave de la API (una sola vez)

La clave es tuya y es secreta. Nunca se pega en el chat con Claude, ni en una orden escrita, ni en ningún fichero del repositorio. El script la pide sin mostrarla y solo vive en la ventana de PowerShell mientras está abierta.

Obligatorio, para que sea imposible gastar de más aunque algo falle:

1. En la consola de Anthropic (console.anthropic.com), crea un **espacio de trabajo solo para evaluaciones**, por ejemplo «kapataz-evaluaciones». Es el mismo para las evaluaciones del Bloque 6.
2. Ponle un **límite de gasto** igual al tope duro del registro: 70 $, salvo que la decisión pendiente de «Coste» lo cambie.
3. Crea una **clave de API en ese espacio de trabajo** y cópiala en un sitio seguro, como tu gestor de contraseñas.
4. Comprueba que la cuenta tiene saldo o un método de pago activo.

La evaluación solo acepta la clave en la variable `KAPATAZ_EVAL_ANTHROPIC_API_KEY`, la misma que usan las evaluaciones del agente. Si coincide con la clave de la app (`ANTHROPIC_API_KEY`), se niega a empezar.

## Paso 2: lanzar la prueba corta (5 documentos)

Antes de empezar:

- **Docker Desktop** arrancado. Espera a que diga que está en marcha.
- Repositorio en la rama `bloque-04-ingesta` **sin cambios sin confirmar**. La evaluación los rechaza para que el resultado quede ligado a un commit concreto. Si `git status` muestra cambios, pide a Claude que haga el commit. El registro de gasto (`backend/runs/gasto-evaluaciones.jsonl`) no cuenta como cambio: lo modifica cada ejecución.
- Unos 20 minutos libres para el paso 2 y el paso 4 seguidos, sin cerrar la ventana.

Después:

1. Abre una ventana nueva de **PowerShell**. No sirve Git Bash.
2. Pega esta línea, con el punto y el espacio del principio, y pulsa Intro:

   ```powershell
   . 'D:\Trabajo\Trabajos\Kapataz\docs\pruebas_IA_coste\prueba-corta.ps1'
   ```

3. El script hace esto solo:
   1. comprueba Docker, la imagen de pruebas y que no haya cambios sin confirmar;
   2. crea una base de datos de evaluación desechable, aparte de la tuya de desarrollo, y le aplica las migraciones;
   3. fija el modelo `claude-opus-5-5` con `effort` medium, como haría el superadministrador;
   4. te pide la clave. **Pega la del espacio de trabajo de evaluación cuando salga «Clave de la API de evaluación» y pulsa Intro** (no se verá nada al pegar);
   5. lanza los 5 documentos. Antes de la primera llamada, la evaluación consulta el registro de gasto y apunta su reserva de 2 $ (`backend\runs` se monta con escritura en el contenedor).
4. Cuando termine verás «5/5 Hecho». **No cierres la ventana.**

El resultado queda en `backend\tests\evals\runs\00-prueba-medium.json`. Esa carpeta está fuera de git y el fichero no lleva datos personales ni la clave. El gasto queda en `backend\runs\gasto-evaluaciones.jsonl`, que sí se versiona y solo lleva importes, fechas y el identificador de la ejecución.

## Paso 3: revisar la prueba corta con Claude

Dile a Claude: «ha terminado la prueba corta». Leerá el resultado y comprobará:

- que los 5 documentos se han procesado sin errores;
- los tokens y el coste reales frente a la estimación. Si salen muy por encima, te dará la cifra corregida y no se sigue sin tu visto bueno.

## Paso 4: barrido de low, medium y high (unos 35 $)

Solo con el visto bueno del paso 3. **En la misma ventana de PowerShell**, pega estas líneas. Tardan bastante más: son los 156 documentos tres veces.

```powershell
Clear-EvalOptions; $env:KAPATAZ_EVAL_REPETITIONS = "1"
Set-EvalEffort low;    $env:KAPATAZ_EVAL_MAX_USD = "16"; $env:KAPATAZ_EVAL_OUTPUT = "/out/01-low.json";    Invoke-Evaluacion
Set-EvalEffort medium; $env:KAPATAZ_EVAL_MAX_USD = "23"; $env:KAPATAZ_EVAL_OUTPUT = "/out/02-medium.json"; Invoke-Evaluacion
Set-EvalEffort high;   $env:KAPATAZ_EVAL_MAX_USD = "37"; $env:KAPATAZ_EVAL_OUTPUT = "/out/03-high.json";   Invoke-Evaluacion
```

Al acabar, díselo a Claude. Con los tres resultados te propondrá qué nivel de `effort` elegir: el más barato que cumpla todos los umbrales.

## Paso 5: confirmación y variante sin seudónimos (unos 32 $)

Solo con tu visto bueno sobre los datos reales del paso 4. Claude te dará las órdenes exactas con el nivel elegido, que son las de `backend/tests/evals/README.md` §5, pasos 4 a 6:

- dos repeticiones más del nivel elegido, para comprobar que el resultado es estable;
- la combinación de las tres repeticiones, que no cuesta nada;
- una pasada de la variante sin seudónimos, aprobada el 29/11/2026, para medir cuánta precisión cuesta la privacidad. Solo usa datos sintéticos.

Si entre el paso 4 y el 5 cierras la ventana, no pasa nada: se vuelve a lanzar el script (repite la prueba corta, unos 0,35 $) y se sigue.

## Paso 6: al terminar

En la misma ventana:

```powershell
docker stop evaluacion-kapataz-pg; docker network rm evaluacion-kapataz
Get-ChildItem Env:KAPATAZ_EVAL_* | Remove-Item
```

La segunda línea borra también la clave (`KAPATAZ_EVAL_ANTHROPIC_API_KEY`).

Después:

- Cierra la ventana de PowerShell.
- Si creaste una clave solo para evaluaciones, **revócala** en la consola de Anthropic.
- Pide a Claude que haga el commit de `backend/runs/gasto-evaluaciones.jsonl`: así lo gastado cuenta en la siguiente ejecución, también desde otra copia del repositorio. Para ver lo apuntado, en `backend\`: `uv run python tools/measure_agent.py gasto`.
- Claude pasa los resultados a `docs/04-evaluacion-ia.md` (§6 y §7, con el coste real) y sigue con el PR del Bloque 4.

## Si algo falla

El script se para con un mensaje en cuanto algo va mal y no gasta nada en esas comprobaciones previas.

| Mensaje o síntoma | Qué hacer |
|---|---|
| «Docker no responde» | Arranca Docker Desktop, espera a que esté en marcha y vuelve a lanzar el script. |
| «No existe la imagen kapataz-pruebas-linux:bloque4b» | Pide a Claude que la reconstruya (receta en `backend/tests/evals/README.md`, «Reconstruir la imagen de pruebas»). |
| «El repositorio tiene cambios sin confirmar» | Pide a Claude que haga el commit y vuelve a lanzar el script. |
| «Han fallado las migraciones» o «Ha fallado: …» | Copia el mensaje y pégaselo a Claude. Nunca pegues la clave. |
| Error de la API (401, clave no válida) | Revisa que copiaste la clave entera y que el espacio de trabajo tiene saldo. Vuelve a lanzar el script. |
| Se ha cerrado la ventana a medias | Vuelve a lanzar el script: borra los restos del intento anterior y empieza de nuevo. Antes, cierra en el registro la ejecución cortada (fila siguiente). |
| La ejecución termina como «parcial» | Ha llegado a su tope de gasto. Díselo a Claude antes de seguir. |
| «No se lanza la evaluación de pago: … presupuesto aprobado» o «… tope duro» | Lo ya gastado más el tope de esta ejecución no cabe. No subas el tope ni toques el registro: díselo a Claude, que te propondrá opciones. |
| «… registro de gasto no se puede leer», «falta el registro de gasto» o «No existe la carpeta del registro de gasto» | No se ha gastado nada. No crees el fichero a mano: copia el mensaje y pégaselo a Claude, que lo recupera del historial de git. |
| Una ejecución se cortó (ventana cerrada, error, corte de red) | Sigue contando su tope entero. Mira su gasto real en la consola de Anthropic y apúntalo en `backend\`: `uv run python tools/measure_agent.py cerrar-ejecucion --ejecucion <id> --gastado-usd <importe> --aprobado "Borja, AAAA-MM-DD"`. El `<id>` está en el JSON de la ejecución (`registro.coste.registro_de_gasto.ejecucion`) y en `uv run python tools/measure_agent.py gasto`. |
| «No se puede apuntar el gasto en el registro» | La ejecución se ha parado. Ciérrala como en la fila anterior y díselo a Claude. |

## Seguridad

- La clave solo existe en la ventana de PowerShell. No queda en el historial, porque se pega en una petición que no la muestra, y el contenedor la recibe por nombre de variable, sin que aparezca en las órdenes.
- El contenedor de la evaluación solo ve `backend\`, `samples\` y `evals\`, de solo lectura, y nunca los ficheros `.env` del repositorio. La única carpeta con escritura, además de la de resultados, es `backend\runs`, para el registro de gasto.
- Mientras corre la evaluación, `docker inspect` en tu portátil puede mostrar la clave. Es un riesgo local aceptado. Por eso conviene la clave de un espacio de trabajo solo para evaluaciones y revocarla al terminar.
