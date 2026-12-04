// Textos de usuario en español de España (RNF-11). Claves por funcionalidad.
export default {
  app: {
    name: "Kapataz",
    skipToContent: "Saltar al contenido",
    nav: {
      label: "Principal",
      chat: "Chat",
      documents: "Documentos",
    },
  },
  common: {
    loading: "Cargando…",
    optional: "opcional",
  },
  errors: {
    network: "No hay conexión. No se ha guardado nada. Inténtalo cuando vuelva.",
    server:
      "Algo ha ido mal por nuestra parte y no se ha guardado. Inténtalo de nuevo; si sigue igual, escríbenos.",
    // Mensajes por el `type` del error de la API (/problemas/...).
    problem: {
      badCredentials: "El correo o la contraseña no son correctos. Revísalos e inténtalo de nuevo.",
      registrationClosed:
        "El registro está cerrado por ahora. Todavía no se pueden crear cuentas nuevas.",
      subscriptionInactive:
        "Tu suscripción no está activa, así que el asistente está en pausa. Reactívala para volver a usarlo.",
      csrfInvalid: "No hemos podido comprobar tu sesión. Recarga la página e inténtalo de nuevo.",
      invalidData: "Hay datos que no son válidos. Revísalos e inténtalo de nuevo.",
      weakPassword:
        "La contraseña es demasiado débil. Usa una más larga y que no sea fácil de adivinar.",
      invalidEmail: "El correo electrónico no es válido. Revisa que lo has escrito bien.",
      invalidLink: "El enlace no es válido o ha caducado. Pide uno nuevo desde el registro.",
      notAuthenticated: "Tu sesión ha terminado. Entra de nuevo para continuar.",
      notFound: "No encontramos lo que buscas.",
      approvalBlocked:
        "El documento tiene puntos pendientes de revisar. Revísalos antes de aprobarlo.",
      notAPdf: "El fichero no es un PDF.",
      pdfTooLarge: "El PDF es demasiado grande.",
      tooManyRequests: "Hay muchas peticiones en curso. Inténtalo de nuevo en unos segundos.",
      internal:
        "Algo ha ido mal por nuestra parte y no se ha guardado. Inténtalo de nuevo; si sigue igual, escríbenos.",
      messageInvalid: "El mensaje no es válido. Revisa que no esté vacío ni sea demasiado largo.",
      conversationNotFound:
        "No encontramos esa conversación. Las conversaciones se borran a los 90 días; empieza una nueva.",
      emailTaken: "Ese correo ya tiene una cuenta. Entra con él o usa otro.",
      documentNotFound: "No encontramos ese documento.",
      documentInvalid: "El documento no es válido.",
      documentDuplicate: "Este PDF ya estaba importado.",
      tooManyFiles: "Se suben de uno a dos ficheros cada vez.",
      documentStateChange: "El documento no admite ese cambio en su estado actual.",
      extractionInvalid: "Los datos extraídos no son válidos. Revísalos e inténtalo de nuevo.",
      amountInvalid: "Un importe, una cantidad o un porcentaje no es válido.",
      historyInvalid: "Faltan datos para guardar el documento en el histórico.",
      historyReadOnly: "El histórico importado no se modifica: exclúyelo y vuelve a aprobarlo.",
      customerNotFound: "No encontramos ese cliente.",
      customerMismatch: "El documento trae el NIF de otro cliente.",
      customerInvalid: "Los datos del cliente no son válidos.",
      taxIdInvalid: "El NIF no es válido. Revisa que lo has escrito bien.",
      customerTaxIdTaken: "Ya tienes un cliente con ese NIF.",
      cursorInvalid: "No se ha podido cargar esa página de la lista. Vuelve a abrir la lista.",
      invoiceIssuedImmutable: "Una factura emitida no se modifica: se rectifica.",
      badRequest: "La petición no es válida. Inténtalo de nuevo.",
      forbidden: "No tienes permiso para hacer esto.",
      methodNotAllowed: "Esa acción no está disponible.",
      tooLarge: "Lo que envías es demasiado grande.",
      unknown:
        "No se ha podido completar la acción. Inténtalo de nuevo; si sigue igual, escríbenos.",
    },
  },
  account: {
    fields: {
      email: "Correo electrónico",
      password: "Contraseña",
    },
    validation: {
      emailRequired: "Escribe tu correo electrónico.",
      passwordRequired: "Escribe tu contraseña.",
    },
    login: {
      title: "Entra en Kapataz",
      submit: "Entrar",
      submitting: "Entrando…",
      noAccount: "¿Todavía no tienes cuenta?",
      goRegister: "Crear una cuenta",
    },
    register: {
      title: "Crea tu cuenta",
      submit: "Crear cuenta",
      submitting: "Creando cuenta…",
      haveAccount: "¿Ya tienes cuenta?",
      goLogin: "Entrar",
      done: "Te hemos enviado un correo para confirmar tu dirección. Ábrelo y pulsa el enlace para terminar.",
    },
    verify: {
      title: "Confirmar tu correo",
      working: "Estamos confirmando tu correo…",
      success: "Correo confirmado. Ya puedes entrar.",
      failure:
        "No hemos podido confirmar tu correo. El enlace puede haber caducado: pide uno nuevo desde el registro.",
      missingToken: "Falta el enlace de confirmación. Abre el enlace que te llegó por correo.",
      goLogin: "Entrar",
    },
  },
  chat: {
    title: "Asistente",
    logout: "Cerrar sesión",
    logoutWorking: "Cerrando sesión…",
    log: "Conversación con el asistente",
    empty: "Escribe lo que necesitas. Por ejemplo: «¿Cuánto me debe Ana Gil?»",
    input: "Tu mensaje",
    placeholder: "Escribe tu mensaje…",
    send: "Enviar",
    sending: "Enviando…",
    you: "Tú",
    assistant: "Asistente",
    typing: "El asistente está escribiendo",
    responding: "El asistente está respondiendo",
    errorBubble: "No se ha podido terminar la respuesta. Puedes volver a enviar el mensaje.",
    unavailable:
      "El asistente no está disponible ahora mismo. Todo lo demás funciona con normalidad.",
    unavailableHint: "Asistente en pausa",
    offline: "No hay conexión. No se ha enviado nada. Inténtalo cuando vuelva.",
    retry: "Volver a intentarlo",
  },
  // Microcopias de docs/05-diseno-importacion.md §9.
  documents: {
    title: "Documentos",
    upload: {
      title: "Importa tus documentos",
      choose: "Elegir PDF",
      dropHere: "Suelta aquí tus PDF o elige archivos",
      hint: "Puedes elegir varios a la vez. Máximo 20 MB cada uno.",
      uploading: "Subiendo 1 documento… | Subiendo {count} documentos…",
      batch: "Subiendo tanda {current} de {total}",
      imported: "{name}: subido. Ahora se lee.",
      duplicate: "{name} ya lo tenías: lo subiste el {date}. No se ha duplicado.",
      duplicateLink: "Ver el que ya está",
      rejected: {
        noPdf: "{name}: no es un PDF. Sube el archivo en formato PDF.",
        tooBig: "{name}: pesa más de 20 MB. Reduce el PDF o súbelo por partes.",
        other: "{name}: no se ha podido subir. Inténtalo de nuevo.",
      },
      busy: {
        waiting: "Hay muchas subidas en curso. Seguimos en unos segundos…",
        giveUp:
          "Hay demasiadas subidas en curso y no se han podido subir estos documentos. Inténtalo de nuevo en un minuto.",
      },
      tooMuch: "La subida es demasiado grande. Sube menos documentos a la vez.",
      summary: "Subidos {imported}, repetidos {duplicates}, rechazados {rejected}.",
      dismiss: "Cerrar el resultado de la subida",
      // Propuesta (P5): aviso fijo, no se guarda que la persona lo haya aceptado.
      aiNotice:
        "Para leer los documentos, Kapataz envía a Claude (IA de Anthropic) su texto con los datos personales sustituidos. El PDF original no sale de nuestros servidores.",
      reviewCount: "1 aviso | {count} avisos",
    },
    filter: {
      label: "Filtrar por estado",
      review: "Para revisar",
      processing: "En proceso",
      approved: "Aprobados",
      problems: "Con problemas",
      excluded: "Excluidos",
    },
    list: {
      label: "Lista de documentos",
      more: "Ver más",
      refresh: "Actualizar",
      reviewFirst: "Revisar el primero",
      uploadedAt: "Subido el {date}",
      open: "Abrir {name}",
    },
    progress: {
      running: "Leyendo {done} de {total} documentos",
      started: "Leyendo {count} documentos",
      done: "Terminado: {review} para revisar, {discarded} no importados, {failed} con problemas.",
    },
    empty: {
      none: {
        title: "Sube tus facturas y presupuestos antiguos",
        body: "Kapataz aprende de ellos quiénes son tus clientes y qué precios cobras.",
        privacy:
          "Los PDF no salen de nuestros servidores. A la IA solo llega el texto con los datos personales sustituidos.",
      },
      review: "No tienes documentos para revisar. Todo al día.",
      filter: "Aquí no hay nada todavía.",
    },
    loading: "Cargando documentos",
    error: {
      list: "No se han podido cargar tus documentos. No se ha perdido nada. Vuelve a intentarlo.",
      retry: "Reintentar",
      save: "No se han guardado los cambios. Revisa los datos marcados.",
      network: "No se ha podido completar la acción. No se ha guardado nada. Inténtalo de nuevo.",
    },
    offline:
      "Sin conexión. Puedes mirar lo que ya has abierto, pero no subir ni aprobar hasta que vuelva.",
    readOnly:
      "Tu suscripción ha terminado. Puedes ver tus documentos, pero no subir ni cambiar nada.",
    ai: {
      unavailable: {
        title: "La IA no está disponible ahora mismo",
        body: "Los documentos que subas se guardan y se leerán cuando vuelva.",
      },
      limit: {
        title: "Has usado todo el límite de IA de este mes",
        body: "Los documentos nuevos se guardan, pero no se leerán hasta que se renueve. Lo que ya está leído lo puedes revisar y aprobar con normalidad.",
        renews: "Se renueva el {date}.",
      },
      retryAll: "Reintentar los pendientes",
    },
    status: {
      uploaded: "Esperando",
      read: "Analizando",
      needs_review: "Para revisar",
      ready: "Listo para aprobar",
      approved: "Aprobado",
      discarded: "No importado",
      excluded: "Excluido",
      failed: "No se ha podido leer",
    },
    kind: {
      factura: "Factura emitida",
      presupuesto: "Presupuesto",
      otro: "Otro documento",
    },
    history: {
      badge: "Del histórico",
      note: "Este documento no lo ha emitido Kapataz: es de tu histórico y no se puede editar una vez aprobado.",
    },
    discard: {
      albaran_proveedor: "No se importa: es un albarán de un proveedor.",
      factura_proveedor:
        "No se importa: es una factura de un proveedor, recibida, no emitida por ti.",
      carta_comunidad: "No se importa: es una carta de una comunidad de propietarios.",
      hoja_de_pedido: "No se importa: es una hoja de pedido.",
      parte_de_trabajo: "No se importa: es un parte de trabajo.",
      desconocido: "No se importa: no es una factura emitida ni un presupuesto.",
    },
    reclassify: {
      ask: "Si no es así, dinos qué es:",
      invoice: "Es una factura",
      quote: "Es un presupuesto",
    },
    review: {
      back: "Documentos",
      tabs: "Documento y datos",
      tabData: "Datos",
      tabDocument: "Documento",
      viewDocument: "Ver el documento",
      documentHeading: "Documento original",
      dataHeading: "Datos extraídos",
      backToData: "Volver a los datos",
      processing: "Estamos leyendo este documento. Los datos aparecerán aquí en unos instantes.",
      loading: "Cargando el documento…",
      error: "No se ha podido cargar el documento. Inténtalo de nuevo.",
      notFound: "Este documento no existe o ya no está disponible.",
      stale: "Este documento ha cambiado mientras lo mirabas. Hemos cargado su estado actual.",
      pending: "Te queda 1 aviso por resolver | Te quedan {count} avisos por resolver",
      allClear: "Todo revisado. Puedes aprobarlo.",
      reasonsTitle: "Para revisar",
      goToField: "Ir al dato",
      seeOnPage: "Ver la página {page}",
      showInPdf: "Verlo en el documento",
      noLocation: "No hemos podido señalar este dato en el PDF; búscalo en el documento.",
      flag: "Revisa este dato",
      severity: {
        blocking: "Hay que corregirlo",
        needs_acknowledgment: "Corrígelo o déjalo así",
        informative: "Solo para que lo mires",
      },
      keep: "Lo dejo así",
      keepAll: "Lo dejo así (los {count} avisos de este tipo)",
      noExtraction: "Este documento no tiene datos extraídos.",
      unsaved: {
        title: "Tienes cambios sin guardar",
        save: "Guardar",
        leave: "Salir sin guardar",
        stay: "Seguir editando",
      },
    },
    action: {
      save: "Guardar cambios",
      saved: "Cambios guardados",
      approve: "Aprobar",
      approved: "Aprobado. Ya cuenta para tus consultas.",
      next: "Revisar el siguiente",
      backToList: "Volver a la lista",
      exclude: "Excluir",
      excluded: "Excluido. No cuenta para nada.",
      undo: "Deshacer",
      reopen: "Volver a revisar",
      retry: "Reintentar",
      retrying: "Reintentando…",
    },
    exclude: {
      title: "Quitar del histórico",
      body: "Dejará de contar para tus consultas y precios, y se recalculará lo que dependía de él. Podrás volver a revisarlo.",
      confirm: "Quitar del histórico",
      cancel: "Cancelar",
    },
    excluded: { note: "Este documento no cuenta para nada." },
    approvedOn: "Aprobado el {date}",
    approve: {
      blocked: {
        title: "No se puede aprobar todavía",
        body: "Te falta resolver:",
        first: "Ir al primero",
      },
    },
    reason: {
      linea_no_cuadra:
        "{Field} no coincide con cantidad por precio. En el documento pone {printed} y según la cuenta son {expected} (diferencia {difference}).",
      linea_no_cuadraGeneric:
        "El importe de una línea no coincide con cantidad por precio. En el documento pone {printed} y según la cuenta son {expected} (diferencia {difference}).",
      base_no_cuadra:
        "La base imponible no coincide con la suma de las líneas. En el documento pone {printed} y según las líneas son {expected} (diferencia {difference}).",
      cuota_iva_no_cuadra:
        "La cuota de IVA no coincide con la base por el tipo. En el documento pone {printed} y según la cuenta son {expected} (diferencia {difference}).",
      retencion_no_cuadra:
        "La retención de IRPF no coincide con la base por el porcentaje. En el documento pone {printed} y según la cuenta son {expected} (diferencia {difference}).",
      total_no_cuadra:
        "El total no coincide con la base más el IVA, menos la retención de IRPF si la hay. En el documento pone {printed} y según la cuenta son {expected} (diferencia {difference}).",
      garantia_no_cuadra:
        "La garantía retenida no coincide con el porcentaje indicado. En el documento pone {printed} y según la cuenta son {expected} (diferencia {difference}).",
      liquido_no_cuadra:
        "El líquido a cobrar no coincide con el total menos la garantía. En el documento pone {printed} y según la cuenta son {expected} (diferencia {difference}).",
      falta_nif_cliente:
        "Falta el NIF del cliente. Escríbelo si aparece en el documento. Sin él, no podremos reconocer a este cliente en otros documentos.",
      nif_no_valido:
        "{Field} no parece válido (el dígito de control no sale). Compáralo con el documento.",
      nif_no_validoGeneric:
        "Uno de los NIF no parece válido (el dígito de control no sale). Compáralo con el documento.",
      falta_dato: "Falta {field}. Complétalo para poder aprobar el documento.",
      falta_datoGeneric:
        "Falta un dato imprescindible. Complétalo para poder aprobar el documento.",
      confianza_baja: "No estamos seguros de haber leído bien {field}. Compáralo con el documento.",
      confianza_bajaGeneric:
        "No estamos seguros de haber leído bien este dato. Compáralo con el documento.",
      contenido_sospechoso:
        "Este documento contiene frases que parecen dirigidas a un sistema automático, no a una persona. Kapataz las ha tratado como un texto más y no les ha hecho caso. Mira el documento antes de aprobar. Si no te cuadra, exclúyelo.",
      contenido_sospechosoKeep: "Lo he mirado y lo dejo así",
      contenido_sospechosoKeepAll: "Lo he mirado y lo dejo así (los {count} avisos de este tipo)",
      unknown: "Hay un punto que revisar en este documento.",
    },
    suspicious: {
      text: "Estaba en el texto del documento.",
      ocr: "Estaba en una parte escaneada del documento.",
      metadata: "Estaba en los datos internos del PDF.",
    },
    customer: {
      title: "Cliente",
      existing: "Ya tienes a este cliente: {name} ({taxId}). Este documento se unirá a su ficha.",
      pick: "¿Es alguno de estos clientes?",
      new: "Es un cliente nuevo",
      willCreate: "Cliente nuevo: se creará al aprobar.",
      linked: "Cliente: {name}",
      refreshed: "Hemos vuelto a buscar clientes parecidos.",
      noTaxId: "sin NIF",
    },
    field: {
      issuer: "Quién emite",
      customer: "Cliente",
      name: "Nombre",
      taxId: "NIF",
      address: "Dirección",
      number: "Número",
      issueDate: "Fecha",
      validUntil: "Válido hasta",
      dueDate: "Vencimiento",
      subject: "Asunto",
      subjectHelp: "Lo que el documento dice del trabajo u obra, si consta",
      lines: "Líneas",
      concept: "Concepto",
      quantity: "Cantidad",
      unit: "Unidad",
      unitPrice: "Precio unitario",
      discount: "Descuento",
      amount: "Importe",
      vatRate: "IVA",
      addLine: "Añadir línea",
      removeLine: "Quitar la línea {n}",
      lineRemoved: "Línea quitada",
      line: "Línea {n}",
      vat: "Desglose de IVA",
      base: "Base",
      reverseCharge: "Con inversión del sujeto pasivo",
      withholdingRate: "Retención de IRPF (%)",
      withholdingAmount: "Retención de IRPF",
      guaranteeRate: "Garantía (%)",
      guaranteeAmount: "Garantía",
      total: "Total",
      amountDue: "Líquido a cobrar",
      empty: "No consta",
    },
    pdf: {
      region: "Documento original",
      page: "Página {page} de {total}",
      pageImage: "Página {page} de {total} del documento original",
      prev: "Página anterior",
      next: "Página siguiente",
      zoomIn: "Acercar",
      zoomOut: "Alejar",
      fit: "Ajustar al ancho",
      loading: "Cargando el documento…",
      error: "No se puede mostrar el PDF aquí.",
      download: "Descargar el PDF",
    },
    failure: {
      encrypted: "El PDF está protegido con contraseña. Quítale la contraseña y vuelve a subirlo.",
      unreadable:
        "No se ha podido leer este PDF: está dañado o es una imagen sin texto legible. Prueba con otra copia.",
      too_large: "El documento es demasiado grande para leerlo. Prueba a dividirlo.",
      pseudonymization_failed:
        "No hemos podido ocultar los datos personales del documento y, por eso, no se ha enviado a la IA. Inténtalo de nuevo; si sigue igual, escríbenos.",
      ai_unavailable:
        "La IA no está disponible ahora mismo. Se reintentará sola; también puedes probar ahora.",
      ai_limit_reached:
        "Has usado todo el límite de IA de este mes. Este documento está guardado y se leerá cuando se renueve.",
      invalid_extraction: "La IA no ha dado un resultado que podamos usar. Puedes probar de nuevo.",
      internal:
        "Algo ha ido mal por nuestra parte. Inténtalo de nuevo; si sigue igual, escríbenos.",
    },
  },
};
