# Pruebas manuales para la 1.0.0

Aquí se guardan los manuales de todas las pruebas que solo puede hacer una persona y siguen pendientes. Borja las hace juntas al final, antes de publicar la 1.0.0 (Borja, 01/01/2027). Cada fase que cambie algo visible añade aquí su manual.

- **Coste:** 0 €. En local, la IA y los correos son simulados: una respuesta que se repite o un correo que no llega no son un fallo.
- **Antes de empezar, pídele a Claude** «prepara las pruebas manuales». Tiene que reconstruir el entorno, recorrer cada manual y corregir lo que haya cambiado: los textos y los valores son los del día en que se escribió.
- **Al terminar**, el resultado se apunta en `HANDOFF.md`, y el manual que haya salido bien se borra de aquí.

| Nº | Manual | Tiempo | Necesita |
|---|---|---|---|
| 1 | [Zona de superadministración](#1-zona-de-superadministración) | 10 min | App de códigos en el móvil |
| 2 | [Demasiados intentos al entrar](#2-demasiados-intentos-al-entrar) | 3 min | Nada |
| 3 | [«Guardar» cuando falla el servidor](#3-guardar-cuando-falla-el-servidor) | 5 min | Nada |
| 4 | [«Guardar» en una rectificativa](#4-guardar-en-una-rectificativa) | 3 min | Nada |
| 5 | [Aviso de versión nueva](#5-aviso-de-versión-nueva) | 5 min | Que Claude publique otra versión en local |
| 6 | [Recuperar la contraseña](#6-recuperar-la-contraseña) | 5 min | Correo de verdad: en el servidor |
| 7 | [Proveedores](#7-proveedores) | 8 min | Nada |
| 8 | [Móvil real, Android](prueba-moviles.md) | 25 min | El Android de Borja |
| 9 | [Móvil real, iPhone](prueba-moviles.md) | 15 min | Un iPhone: más adelante, sin fecha |

Las fotos y las grabaciones reales no son pruebas de pantalla, sino medidas: siguen en [`pendientes.md`](../pendientes.md), en las excepciones de los Bloques 9 y 9b.

## Preparar el entorno

1. Abre Docker Desktop y espera a que diga que está en marcha.
2. Abre Git Bash en la carpeta del repositorio (`D:\Trabajo\Trabajos\Kapataz`) y ejecuta:

   ```sh
   sh deploy/local-up.sh
   ```

   - ✅ Acaba con «para entrar con datos de ejemplo».
3. Para los manuales 2 a 5 hace falta una cuenta con datos de ejemplo:

   ```sh
   sh deploy/local-demo.sh pruebas@example.com
   ```

   - ✅ Enseña un email y una contraseña. Apúntala: sale una sola vez.
4. Abre `http://127.0.0.1:8000` en Chrome.
   - ✅ Sale «Entra en Kapataz».
   - ❌ Si ves una versión antigua, pulsa «Actualizar» o recarga la página.

## 1. Zona de superadministración

Fase 6 del Bloque 10 (PR #51), con el código en las cuentas de cortesía. Comprueba que se entra con el segundo factor, que los cambios delicados piden el código y que todo queda apuntado.

1. **Crea tu superadministrador.** Abre PowerShell y pega estas dos líneas:

   ```powershell
   Set-Location D:\Trabajo\Trabajos\Kapataz
   docker compose --env-file .env.local -f docker-compose.yml -f docker-compose.local.yml run --rm kapataz-operator kapataz-admin create-platform-admin
   ```

   Escribe el email y la contraseña, de 12 caracteres o más. Añade la clave a tu app de códigos y escribe el código que salga.
   - ✅ «Superadministrador creado.»
2. **Entra.** Abre `http://127.0.0.1:8000/plataforma`. Espera a que cambie el código, porque cada uno sirve una sola vez, y rellena los tres campos.
   - ✅ Se abre «Resumen».
   - ❌ «No se ha podido entrar.»: espera al código siguiente y repite.
3. **Cambia un plazo.** En «Plazos», apunta los «Días de gracia» que pone en «Ahora». Escribe `20`, pulsa «Cambiar» y luego «Hacer el cambio».
   - ✅ No pide código y sale «Cambiado: Días de gracia.»
4. **Sube un límite.** En «IA», apunta el valor de «Límite de IA al mes por cuenta», escribe uno mayor y pulsa «Cambiar».
   - ✅ La hoja pide el código.
   - Escribe uno nuevo y pulsa «Hacer el cambio». ✅ «Cambiado: Límite de IA al mes por cuenta.» Si repites uno ya usado, lo rechaza.
5. **Crea una cuenta de cortesía.** En «Cuentas», abajo, escribe `cortesia@example.com` y una contraseña de 12 caracteres o más, y pulsa «Crear cuenta de cortesía».
   - ✅ La hoja pide el código. Al confirmarlo, la cuenta sale en la lista.
6. **Habilita un correo.** En «Registro», escribe `invitado@example.com`, pulsa «Habilitar» y luego «Hacer el cambio».
   - ✅ La hoja no pide código, y el correo sale en la lista. Quítalo después con «Quitar» y «Hacer el cambio».
7. **Intenta romperlo.** En «Registro», pulsa «Abrir el registro» y no marques la casilla.
   - ✅ «Hacer el cambio» está apagado y dice por qué. Pulsa «Cancelar».
8. **Mira «Cambios».**
   - ✅ Salen los pasos 3 a 6, con tu correo. Los de los pasos 3 y 4, con los valores de antes y después.

**Para dejarlo como estaba:** vuelve a poner los días de gracia y el límite que apuntaste. La cuenta de cortesía se queda; en local no molesta.

## 2. Demasiados intentos al entrar

1. En `http://127.0.0.1:8000/acceso`, en una ventana de incógnito, escribe `pruebas@example.com` y una contraseña inventada. Pulsa «Entrar».
   - ✅ «El correo o la contraseña no son correctos. Revísalos e inténtalo de nuevo.»
2. Repítelo hasta que cambie el mensaje.
   - ✅ En el sexto intento sale «Demasiados intentos. Espera … y vuelve a probar, o recupera la contraseña.», y «Entrar» se apaga.
3. Espera el tiempo que dice, sin recargar.
   - ✅ «Entrar» se enciende solo, y con la contraseña buena se entra.

## 3. «Guardar» cuando falla el servidor

1. Entra con `pruebas@example.com`, ve a la demostración y abre un presupuesto en borrador.
2. En Git Bash, para la base de datos local:

   ```sh
   docker stop kapataz-kapataz-db-1
   ```

3. Cambia la descripción de una línea y pulsa «Guardar».
   - ✅ Dice que no se ha podido guardar y ofrece volver a intentarlo. Lo que has escrito sigue en la pantalla.
   - Si el mensaje dice «escríbenos» y hay una dirección de soporte, es un enlace de correo.
4. Vuelve a arrancarla y espera medio minuto:

   ```sh
   docker start kapataz-kapataz-db-1
   ```

5. Reintenta desde el mismo aviso y recarga la página.
   - ✅ Sale «Guardado», y el cambio sigue después de recargar.

## 4. «Guardar» en una rectificativa

1. En la demostración, abre una factura emitida y prepara su rectificativa.
   - ✅ Se abre el borrador de la rectificativa, con el botón «Guardar» abajo.
2. Cambia algo que se pueda cambiar y pulsa «Guardar».
   - ✅ Sale «Guardado» en el propio botón.
3. Recarga la página.
   - ✅ El cambio sigue. No la emitas: vacía la demostración al terminar.

## 5. Aviso de versión nueva

1. Abre la app en Chrome, entra y deja la pestaña abierta.
2. Pídele a Claude que publique otra versión en local.
3. Recarga la pestaña con F5. Sin recargar, la app solo busca versiones cada hora.
   - ✅ Sale «Hay una versión nueva».
4. Escribe algo en el chat sin enviarlo y pulsa «Actualizar».
   - ✅ Pregunta «¿Actualizar ahora?» y avisa de que lo que no hayas enviado se pierde.
5. Acepta.
   - ✅ La app se recarga y sigues dentro.

## 6. Recuperar la contraseña

En local no sale ningún correo, así que esta se hace en el servidor, con el primer despliegue (Bloque 12) y una cuenta de prueba con un correo tuyo.

1. En el acceso, pulsa «He olvidado mi contraseña», escribe el correo y pulsa «Enviar el enlace».
   - ✅ «Si hay una cuenta con ese correo, te hemos enviado un enlace. Caduca en una hora.»
2. Abre el enlace del correo, escribe una contraseña nueva y pulsa «Guardar la contraseña».
   - ✅ Vuelve al acceso y dice «Contraseña cambiada. Entra con la nueva.»
3. Abre otra vez el mismo enlace, escribe una contraseña y pulsa «Guardar la contraseña».
   - ✅ Dice que el enlace ya no sirve y ofrece pedir otro.
4. Entra con la contraseña nueva.
   - ✅ Entra, y te ha llegado otro correo que avisa del cambio, con la dirección de soporte.

## 7. Proveedores

La cuenta de `local-demo.sh` no trae compras: aquí hace falta una sin datos de ejemplo, o vaciarlos antes con «Vaciar datos de ejemplo».

1. En «Más» o «Cuenta», pulsa «Probar con datos de ejemplo», elige «Electricista» y pulsa «Preparar y entrar».
   - ✅ Sale la banda «Demostración».
2. Ve a «Compras» y pulsa «Proveedores».
   - ✅ Salen los proveedores por orden alfabético, con su NIF.
3. Escribe parte de un nombre en el buscador, sin acentos.
   - ✅ Quedan solo los que lo llevan.
4. Abre uno y pulsa «Corregir datos». Cambia el nombre y pulsa «Guardar».
   - ✅ La ficha enseña el nombre nuevo y «Datos del proveedor guardados.»
5. Pulsa «Ver sus compras», abre una y mira el documento.
   - ✅ En la lista sale el nombre nuevo. El documento conserva el que lleva impreso.
6. Vuelve a la ficha y pulsa «Fusionar con otro». Elige otro proveedor.
   - ✅ Se ven los datos de los dos, cuántas compras se mueven y que no se puede deshacer. Si los NIF son distintos, lo avisa.
7. Elige con cuál te quedas y pulsa «Fusionar».
   - ✅ Se abre la ficha del que se queda, con las compras de los dos. El otro ya no está en la lista.
8. Mira un proveedor con compras.
   - ✅ No ofrece borrarlo, y dice por qué.
9. En «Ver sus compras», abre la única compra de un proveedor que no hayas fusionado, exclúyela y vuelve a su ficha.
   - ✅ Ahora sale «Borrar proveedor». Al confirmarlo, vuelve a la lista sin él.

## Contestar

```text
1 Superadministración, pasos 1 a 8: bien / mal (paso y qué ha salido)
2 Demasiados intentos: bien / mal
3 Guardar con fallo del servidor: bien / mal
4 Guardar en una rectificativa: bien / mal
5 Versión nueva: bien / mal
6 Recuperar la contraseña: bien / mal
7 Proveedores: bien / mal (paso y qué ha salido)
8 Android: la lista de prueba-moviles.md
9 iPhone: la lista de prueba-moviles.md
```
