# Prueba en móviles reales

Una sola sesión para lo que quedó pendiente de un móvil de verdad en los Bloques 1, 7, 9, 9b y 10. La hace Borja con un Android (Chrome), que ya tiene, y un iPhone (Safari), más adelante (Borja, 01/01/2027). Mientras tanto, el iPhone sigue como excepción (D12 de la [propuesta 04](../propuestas/04-bloque-10-cuenta-pwa-y-produccion.md)). Las demás pruebas a mano están en [`pruebas-manuales.md`](pruebas-manuales.md).

- **Tiempo:** unos 15 minutos por móvil, más 10 de preparación la primera vez.
- **Coste:** 0 €. La IA es simulada: contesta siempre lo mismo y no lee los documentos que subas. No es un fallo.
- **Qué no se puede probar así:** que una foto acabe en compras o que lo dictado acabe en un presupuesto. Necesitan a Claude real y van con la demo de pago.

## 1. Preparar el portátil

El detalle de cada paso está en [`https-local.md`](https-local.md).

1. **Red privada.** En Windows: Configuración > Red e Internet > Ethernet > «Tipo de perfil de red» > **Privada**. El 31/12/2026 estaba en «Pública», y así la regla del cortafuegos no se aplica.
2. **Bitdefender.** Sustituye al cortafuegos de Windows, y fue lo que cortó el paso en el Bloque 1. En Protección > Cortafuegos > Configuración > Adaptadores de red, pon la Ethernet en **Hogar/Oficina** y desactiva el **modo oculto**. Los nombres pueden cambiar según la versión.
3. **La IP del portátil.** En PowerShell, `ipconfig`: la «Dirección IPv4» de la Ethernet. El 31/12/2026 era `192.168.4.54`.
4. **Arrancar.** En Git Bash, desde la raíz del repositorio, con esa IP:

   ```sh
   sh deploy/local-up.sh --https 192.168.4.54
   sh deploy/local-demo.sh movil@example.com
   ```

   - ✅ El primero acaba con `listo: https://192.168.4.54:8443`. El segundo enseña un email y una contraseña: apúntala, sale una sola vez.
5. **Comprobar en el portátil.** En Chrome, abre `https://192.168.4.54:8443`.
   - ✅ Sale «Entra en Kapataz», con candado y sin avisos.

## 2. Preparar el móvil

1. Conéctalo a la misma red que el portátil, no a la de invitados.
2. Instala el certificado de prueba: [`https-local.md`](https-local.md), §5 para Android y §6 para iPhone. En el iPhone no te saltes «Ajustes de confianza de certificados».

## 3. La prueba

Los mismos pasos en los dos móviles. Donde cambian, lo dice.

1. **Entrar.** Abre `https://192.168.4.54:8443` en Chrome (Android) o Safari (iPhone) y entra con la cuenta de antes. Después, «Más» > «Demostración» > «Entrar en la demostración».
   - ✅ Sin aviso de certificado. Arriba sale «Demostración: datos inventados, sin validez fiscal.»
   - ❌ Si se queda cargando, es la red: repasa §1, pasos 1 y 2.
2. **Chat.** En «Chat», escribe «hola» y pulsa «Enviar». Acepta el aviso de IA.
   - ✅ La respuesta aparece palabra a palabra, no de golpe.
3. **Dictar.** Pulsa «Dictar», da permiso al micrófono, di «tres puntos de luz en la cocina» y pulsa «Parar y transcribir».
   - ✅ El texto cae en la caja del chat y no se envía solo.
4. **Compartir un PDF.** En «Presupuestos», abre `P-2026-0006` y pulsa «Compartir PDF».
   - ✅ Se abre el menú de compartir del móvil, con el PDF.
5. **Hacer una foto.** «Más» > «Documentos» > «Hacer foto», y fotografía cualquier papel sin datos personales.
   - ✅ Se abre la cámara, y la foto se puede subir. El documento se queda sin datos: la IA es simulada.
6. **Instalar.** En Android, «Más» > «Ajustes» > «Instalar». En iPhone, el botón Compartir de Safari > «Añadir a pantalla de inicio».
   - ✅ Kapataz queda en la pantalla de inicio y se abre sin la barra del navegador.
7. **Dictar con la app instalada.** Repite el paso 3 desde el icono.
   - ✅ Funciona igual. En iPhone puede volver a pedir que entres y el permiso: es normal.
8. **Sin conexión.** Pon el modo avión, cierra la app y ábrela desde el icono.
   - ✅ Se abre y dice «Sin conexión». No sale el error del navegador.
   - Quita el modo avión: ✅ vuelve a cargar.
9. **Versión nueva.** Deja la app abierta. En el portátil hay que publicar otra versión: pídesela a Claude en ese momento. Después, cierra Kapataz del todo en el móvil y vuelve a abrirla: sin eso, solo busca versiones cada hora.
   - ✅ Sale «Hay una versión nueva». «Actualizar» la recarga y sigues dentro.

## 4. Contestar

Copia esto por cada móvil:

```text
Móvil, sistema y navegador:
1 Entrar: bien / mal
2 Chat: bien / mal
3 Dictar: bien / mal
4 Compartir PDF: bien / mal
5 Foto: bien / mal
6 Instalar: bien / mal
7 Dictar instalada: bien / mal
8 Sin conexión: bien / mal
9 Versión nueva: bien / mal
```

El resultado se apunta en `HANDOFF.md`, y lo que haya salido bien se quita de `docs/pendientes.md`.

## 5. Dejarlo como estaba

1. En Git Bash, `sh deploy/local-up.sh`: quita el HTTPS y vuelve a `http://localhost:8000`.
2. En el móvil, desinstala Kapataz y quita el certificado ([`https-local.md`](https-local.md), §5, paso 5, y §6, paso 4).
3. En Bitdefender y en Windows, vuelve a poner la red como la tenías.
