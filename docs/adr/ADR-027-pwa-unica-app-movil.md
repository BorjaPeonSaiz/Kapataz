# ADR-027 — PWA como única app móvil

- **Estado:** Aceptado
- **Fecha:** 2026-11-12
- **Modificado:** 2026-12-27. Cómo se construye y con qué se prueba (D10 y D11 de la propuesta 04, aprobadas por Borja). 2026-12-28: Playwright se adelanta (G6 de la propuesta 05, aprobada por Borja). La decisión no cambia. 2026-12-30: cómo queda en la fase 14 (ver «Precisiones de la fase 14»).
- **Decide:** arquitecto-python (aprueba: Borja)
- **Requisitos relacionados:** RF-MO-01, RF-MO-02, RF-MO-03, RF-MO-04, RNF-02, RNF-09, RF-VO-01, RF-PR-08, RF-FA-13

## Contexto

El autónomo usa Kapataz en el portátil por la noche y en el móvil en la obra o en casa del cliente (HU-01). Todas las funciones deben estar en el móvil, incluidas la voz y la importación de PDF (RF-MO-02), en Android y en iOS (RF-MO-01). Del alta al primer uso deben pasar menos de 5 minutos sin instalar nada (RNF-02).

En la obra la cobertura falla. Una factura que parece guardada y no lo está es peor que un aviso de «sin conexión» (HU-18). Las escrituras tienen consecuencias fiscales: numeración sin huecos (RN-F-01), fecha de expedición (RN-F-04) y registro encadenado (RN-F-07). Hay un solo desarrollador.

## Opciones consideradas

1. **Apps nativas (Android e iOS).**
   - Ventajas: acceso completo al dispositivo y presencia en tiendas.
   - Inconvenientes: tres bases de código; revisión de tiendas y su comisión; incumple RNF-02 (hay que instalar).
2. **App híbrida empaquetada** a partir del mismo frontend.
   - Ventajas: un código y presencia en tiendas.
   - Inconvenientes: publicación y mantenimiento en dos tiendas; sigue exigiendo instalar.
3. **PWA con escrituras sin conexión encoladas y sincronizadas después.**
   - Ventajas: se puede trabajar sin red.
   - Inconvenientes: conflictos de sincronización; una factura emitida sin conexión no tiene número ni registro hasta volver la red; datos del usuario guardados en el dispositivo.
4. **PWA instalable que abre sin conexión, lo avisa y no permite ni encola escrituras.**
   - Ventajas: un solo código; sin tiendas; sin conflictos; el servidor es la única fuente de verdad.
   - Inconvenientes: sin red no se puede trabajar; limitaciones de iOS con las PWA.

## Decisión

Se elige la opción 4.

- PWA instalable con `vite-plugin-pwa`: manifiesto, service worker e instalación en Android y en iOS.
- Sin conexión, la PWA abre y muestra el aviso «sin conexión». No permite ni encola escrituras (RF-MO-03).
- El service worker guarda la aplicación, nunca respuestas de la API con datos del usuario. Al cerrar sesión no quedan datos en el dispositivo.
- Cuando hay versión nueva, la PWA lo avisa sin perder lo que el usuario está escribiendo (RF-MO-04), y muestra el número de versión (ADR-032).
- Voz con MediaRecorder en Chrome, Edge y Safari.
- Compartir el PDF con el menú de compartir del sistema en el móvil y con descarga en el portátil (RF-PR-08, RF-FA-13). La app no envía nada al cliente por su cuenta.
- Diseño pensado primero para el móvil: desde 360 px y objetivos táctiles de al menos 44 px (RNF-09).
- El frontend no depende de nada que impida empaquetarlo después como app nativa (§1.4).

### Precisiones del Bloque 10 (fase 1, 27/12/2026)

Se programan en la fase 14.

- **`vite-plugin-pwa` vuelve** como dependencia de desarrollo, en modo de aviso (`prompt`): la versión nueva espera a que el usuario pulse «Actualizar» (RF-MO-04).
- El service worker solo guarda los ficheros del build. **Ninguna regla para `/api`**, y las rutas `/api` y `/plataforma` quedan fuera de la página que devuelve sin conexión.
- Una versión nueva con cambios sin guardar pregunta antes de recargar, con la misma guarda que ya usan los editores.
- **`@playwright/test` entra en la fase 3b del Bloque 10**, con cuatro recorridos: entrar, chat, presupuesto y factura. La fase 14 añade los de la PWA: sin conexión, versión nueva y que no se guarde nada de la API. jsdom no ejecuta un service worker. El Bloque 11 lo amplía a los escenarios.
- En iPhone no se puede ofrecer la instalación: Ajustes explica el camino por el menú Compartir.
- La prueba en un Android y un iPhone reales va en una sola sesión, al final del bloque, con las que quedaron abiertas de los Bloques 1, 9 y 9b (D12).

### Precisiones de la fase 14 (30/12/2026)

- **Qué guarda el service worker:** los ficheros del build (2,6 MB, con el visor de PDF), y nada más. Aparte, como antes de esta fase, el navegador guarda el tema y alguna marca sin datos de nadie y, mientras hay sesión, la conversación del chat (`sessionStorage`, docs/06 §10), que se borra al cerrarla o al caducar. El service worker no tiene ninguna regla para la API, así que sus peticiones no pasan por él.
- **Registro propio** (`frontend/src/features/pwa/updates.ts`), no el que trae `vite-plugin-pwa`: aquel recarga todas las pestañas al activar una versión, también la que tiene algo a medio escribir. Con el nuestro, la otra pestaña solo avisa.
- **Actualizar** sale antes a una pantalla vacía (`/actualizando`), para que decida la misma guarda con la que se sale de un editor. Lo que no tiene guarda (el mensaje del chat, un alta, una subida en curso) se apunta en `lib/unsavedWork.ts` y hace que pregunte.
- **Sin conexión, el corte está en el cliente de la API:** ninguna escritura sale, venga de un botón, del guardado automático o de algo que ya estaba en marcha. Los botones que escriben llevan `write` y se apagan. El borrador de un editor sigue en pantalla, solo en memoria, y se guarda al volver la red: eso no es una cola, porque se pierde al cerrar la pestaña y el servidor lo valida como cualquier guardado.
- **«Sin conexión» es lo que dice el navegador** (`navigator.onLine`). Con una cobertura que no llega al servidor, lo dice cada pantalla al fallar su petición, como hasta ahora.
- **Al abrir la app sin poder preguntar quién es** (sin red, o con el servidor caído) sale su propia pantalla, no la de acceso: no contestar no es lo mismo que no tener sesión.
- **Chromium la da por instalable** en una prueba automática. En iPhone no hay forma de probarlo sin el móvil.
- La versión nueva se busca al abrir la app y, si sigue abierta, como mucho cada hora.
- **Las pestañas que se quedan en la versión anterior** no pueden abrir pantallas que no hubieran cargado: sus ficheros ya no están ni en el dispositivo ni en el servidor. Al intentarlo, actualizan y siguen hacia esa pantalla, y preguntan antes si hay algo a medias.
- **El aviso de IA con un texto nuevo** recarga con la última versión (`reloadLatest`). Una recarga normal devolvería la app guardada, con el texto anterior.
- **Cabeceras de seguridad:** `index.html` se guarda con las suyas, incluida la CSP, y solo se renueva si cambia el fichero. Por eso lleva una marca con el resumen de las cabeceras, y una prueba falla si cambian sin cambiarla.
- **Cerrar sesión en una ventana cierra las demás** de ese navegador (la app instalada y una pestaña): quitan la pantalla y van al acceso, también sin conexión.
- **Un cobro con la respuesta perdida** no se repite a ciegas: la hoja lee la factura y, si no puede, solo deja comprobarlo. Emitir ya lo hacía (CA-FA-24).
- **Aceptado:** en una pestaña que sigue en la versión anterior, la voz o el visor de PDF pueden no cargar si no se habían usado. El aviso de versión nueva está a la vista, con el botón que lo arregla.

## Consecuencias

- **Positivas:**
  - Un solo código para portátil y móvil.
  - Sin tiendas ni comisiones; las actualizaciones llegan al momento.
  - Ninguna factura se emite sin servidor, así que la numeración y la cadena no se rompen.
- **Negativas y mitigación:**
  - Sin red no se trabaja. Se mitiga con un aviso claro, para que el usuario nunca dé por guardado algo que no lo está (HU-18).
  - iOS limita algunas funciones de las PWA. Se prueba en móviles reales: en el Bloque 1, la voz en Android e iOS en el Bloque 9 y la PWA instalada en un Android y un iPhone en el Bloque 10.
- **Qué haría reconsiderarla:** que los usuarios necesiten de verdad trabajar sin conexión, o una función del dispositivo que el navegador no ofrezca.

## Verificación

Desde la fase 14, los tres primeros puntos están en `frontend/e2e/pwa.spec.ts`, en Chromium de escritorio y con emulación de móvil.

- Escenario «Sin conexión en el móvil» con `setOffline` de Playwright sobre la app ya cargada: la PWA abre, avisa y no permite emitir (`@pytest.mark.req("RF-MO-03")` o su equivalente en Playwright).
- Prueba de que el service worker no guarda respuestas de la API y de que al cerrar sesión no quedan datos (`req("RF-MO-03")`).
- Prueba de actualización: la versión nueva se avisa sin perder lo escrito (`req("RF-MO-04")`).
- Escenario «Compartir un presupuesto desde el móvil» (`req("RF-PR-08")`).
- E2E en Chromium, WebKit y emulación de móvil; instalación probada en un Android y un iPhone reales (criterio de terminado del Bloque 10).
- axe-core y comprobación de objetivos táctiles (RNF-09).
