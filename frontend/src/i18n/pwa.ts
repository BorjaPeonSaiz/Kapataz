// Textos de la app instalada: sin conexión, versión nueva e instalación (docs/11 §11, docs/02 §Diseño).
export default {
  pwa: {
    offline: {
      title: "Sin conexión",
      body: "Puedes mirar lo que ya has abierto, pero no guardar ni emitir nada hasta que vuelva.",
      back: "Ya tienes conexión",
      needed: "Necesitas conexión para continuar.",
      neededToSave: "Necesitas conexión para guardar.",
    },
    start: {
      offline: "Tus datos están en el servidor: vuelve a intentarlo cuando tengas cobertura.",
      unreachable: "No hemos podido conectar",
      unreachableBody: "Tus datos están en el servidor. Vuelve a intentarlo en un momento.",
      retry: "Volver a intentarlo",
    },
    update: {
      title: "Hay una versión nueva",
      version: "Versión {version}",
      action: "Actualizar",
      ask: "¿Actualizar ahora?",
      askBody: "Lo que no hayas enviado o guardado en esta pantalla se perderá.",
      later: "Ahora no",
    },
    install: {
      title: "Instalar Kapataz",
      body: "Ábrela desde tu pantalla de inicio, como cualquier otra app.",
      ios: "Pulsa Compartir y luego «Añadir a pantalla de inicio».",
      action: "Instalar",
      suggest: "Ten Kapataz a mano: instálala",
      suggestBody: "Si lo dejas para luego, está en Ajustes.",
      close: "Cerrar la sugerencia",
    },
  },
} as const;
