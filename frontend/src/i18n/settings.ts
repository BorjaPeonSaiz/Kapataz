// Textos de Ajustes y del aviso de IA (docs/11 §4, docs/02 «Microcopias clave»). Si cambia lo que
// dice `aiNotice`, cambia también su versión (stores/aiNotice.ts).
export default {
  settings: {
    title: "Ajustes",
    usage: {
      title: "Uso de la IA este mes",
      percent: "{percent} %",
      renews: "Se renueva el {date}.",
      near: "Te queda poco",
      spent: "Has usado toda la IA de este mes",
      spentBody:
        "Se renueva el {date}. Mientras tanto puedes crear facturas y presupuestos con los formularios.",
      tokens: "{used} de {limit} tokens",
      shared: "Tu cuenta y la demostración comparten este límite.",
      loading: "Cargando el uso de la IA",
      error: "No se ha podido cargar el uso de la IA.",
      retry: "Volver a intentarlo",
    },
    theme: {
      title: "Apariencia",
      system: "Como el sistema",
      light: "Claro",
      dark: "Oscuro",
      hint: "Solo cambia en este dispositivo.",
    },
    security: {
      title: "Seguridad",
      hint: "Cambia tu contraseña.",
      password: {
        title: "Cambiar la contraseña",
        current: "Contraseña actual",
        closesOthers: "Se cerrará tu sesión en los demás dispositivos. En este sigues dentro.",
        submit: "Cambiar la contraseña",
        submitting: "Cambiando…",
        done: "Contraseña cambiada",
        doneBody: "Hemos cerrado tu sesión en los demás dispositivos.",
      },
    },
    ai: {
      title: "Inteligencia artificial",
      read: "Cómo usa Kapataz la IA",
      accepted: "Lo aceptaste el {date}.",
      pending: "Todavía no lo has aceptado. Te lo preguntaremos antes de usar la IA.",
    },
    version: "Versión {version}",
  },
  logoutPending: {
    title: "No hemos podido cerrar la sesión en el servidor",
    body: "Se cerrará cuando vuelva la conexión. Si compartes este dispositivo, no lo dejes hasta que desaparezca este aviso.",
    retry: "Volver a intentarlo",
  },
  aiNotice: {
    title: "Antes de empezar: cómo usa Kapataz la inteligencia artificial",
    what: "Para responderte y para leer tus documentos, Kapataz envía a Claude, de Anthropic (Estados Unidos), tus mensajes y el texto de los documentos que subes.",
    masked:
      "Antes sustituye por etiquetas como «[CLIENTE_1]» los nombres, NIF, direcciones y datos de contacto que reconoce, tuyos y de tus clientes y proveedores. Alguna vez puede escaparse un nombre que no tengas guardado.",
    files:
      "Los ficheros no se envían: tus PDF, tus fotos y tus audios no salen de nuestros servidores.",
    amounts:
      "Los totales los calcula Kapataz, no la IA. Los datos de tus documentos los lee la IA y puede equivocarse: revisa siempre antes de confirmar.",
    accept: "Entendido, continuar",
    decline: "Ahora no",
    failed: "No se ha podido guardar. Inténtalo de nuevo.",
    stale: {
      title: "Ha cambiado cómo usa Kapataz la IA",
      body: "Hay un texto nuevo que tienes que aceptar antes de seguir usándola. Recarga la página para leerlo. Lo que no hayas enviado o subido se perderá.",
      reload: "Recargar la página",
    },
  },
} as const;
