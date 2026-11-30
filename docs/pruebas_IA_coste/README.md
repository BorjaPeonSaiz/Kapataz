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

## Paso 1: preparar la clave de la API (una sola vez)

La clave es tuya y es secreta. Nunca se pega en el chat con Claude, ni en una orden escrita, ni en ningún fichero del repositorio. El script la pide sin mostrarla y solo vive en la ventana de PowerShell mientras está abierta.

Recomendado, para que sea imposible gastar de más aunque algo falle:

1. En la consola de Anthropic (console.anthropic.com), crea un **espacio de trabajo solo para evaluaciones**, por ejemplo «kapataz-evaluaciones».
2. Ponle un **límite de gasto** de unos 90 $.
3. Crea una **clave de API en ese espacio de trabajo** y cópiala en un sitio seguro, como tu gestor de contraseñas.
4. Comprueba que la cuenta tiene saldo o un método de pago activo.

Si usas una clave que ya tienes, funciona igual, pero sin esa segunda barrera de gasto.

## Paso 2: lanzar la prueba corta (5 documentos)

Antes de empezar:

- **Docker Desktop** arrancado. Espera a que diga que está en marcha.
- Repositorio en la rama `bloque-04-ingesta` **sin cambios sin confirmar**. La evaluación los rechaza para que el resultado quede ligado a un commit concreto. Si `git status` muestra cambios, pide a Claude que haga el commit.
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
   4. te pide la clave. **Pégala cuando salga «Clave de la API» y pulsa Intro** (no se verá nada al pegar);
   5. lanza los 5 documentos.
4. Cuando termine verás «5/5 Hecho». **No cierres la ventana.**

El resultado queda en `backend\tests\evals\runs\00-prueba-medium.json`. Esa carpeta está fuera de git y el fichero no lleva datos personales ni la clave.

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
Remove-Item Env:ANTHROPIC_API_KEY
Get-ChildItem Env:KAPATAZ_EVAL_* | Remove-Item
```

Después:

- Cierra la ventana de PowerShell.
- Si creaste una clave solo para evaluaciones, **revócala** en la consola de Anthropic.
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
| Se ha cerrado la ventana a medias | Vuelve a lanzar el script: borra los restos del intento anterior y empieza de nuevo. |
| La ejecución termina como «parcial» | Ha llegado a su tope de gasto. Díselo a Claude antes de seguir. |

## Seguridad

- La clave solo existe en la ventana de PowerShell. No queda en el historial, porque se pega en una petición que no la muestra, y el contenedor la recibe por nombre de variable, sin que aparezca en las órdenes.
- El contenedor de la evaluación solo ve `backend\`, `samples\` y `evals\`, de solo lectura, y nunca los ficheros `.env` del repositorio.
- Mientras corre la evaluación, `docker inspect` en tu portátil puede mostrar la clave. Es un riesgo local aceptado. Por eso conviene la clave de un espacio de trabajo solo para evaluaciones y revocarla al terminar.
