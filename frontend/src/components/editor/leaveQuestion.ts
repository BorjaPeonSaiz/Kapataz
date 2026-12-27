// La pregunta «¿salir sin guardar?» de una pantalla. Si llega otra navegación con la hoja abierta
// («atrás» en el móvil), la primera termina con un «no»: si no, quien la espera se queda colgado
// (cerrar sesión, S10-24).
export function leaveQuestion(open: () => void) {
  let resolve: ((leave: boolean) => void) | null = null;

  function ask(): Promise<boolean> {
    resolve?.(false);
    open();
    return new Promise((r) => {
      resolve = r;
    });
  }

  /** Contesta; devuelve si había una navegación esperando. */
  function answer(leave: boolean): boolean {
    const waiting = resolve;
    resolve = null;
    waiting?.(leave);
    return waiting !== null;
  }

  return { ask, answer };
}
