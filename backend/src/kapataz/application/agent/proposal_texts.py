"""Lo que no puede llevar el texto libre de una propuesta (RN-15, ADR-018, ADR-036).

El asunto, la descripción, los conceptos y las unidades que escribe el modelo
acaban en un documento del cliente. Los precios van por otro camino, que pone
la aplicación (RN-06); un importe escrito en el texto se lo saltaría, y podría
ser un precio de coste. El prompt lo prohíbe; aquí se comprueba.
"""

from collections.abc import Iterable
from typing import Final

from kapataz.application.agent.executors import ToolContext
from kapataz.application.agent.figures import CLOSE, OPEN, amounts_in, prices_in
from kapataz.application.agent.results import ToolExecutionError
from kapataz.application.ports.pseudonymizer import ALIAS_PATTERN

UNRESOLVED_ALIAS: Final = (
    "Hay una etiqueta entre corchetes que no se puede usar en un presupuesto: "
    "escribe solo nombres o lugares que haya dicho el autónomo, o quítala."
)
AMOUNT_IN_TEXT: Final = (
    "No pongas importes ni precios en los textos: los pone la aplicación en su sitio. Quítalos "
    "y vuelve a prepararlo."
)


def reject_aliases(texts: Iterable[str | None]) -> None:
    """Un seudónimo que queda sin restituir no se puede guardar en un documento."""
    if any(ALIAS_PATTERN.search(text) for text in texts if text):
        raise ToolExecutionError(UNRESOLVED_ALIAS)


def reject_amounts(context: ToolContext, texts: Iterable[str | None]) -> None:
    """Ni un marcador de cifra ni un importe que no haya escrito el autónomo.

    Una cifra sin moneda solo se rechaza si es un precio de coste que ha salido
    en este turno, también redondeado. Una medida no lo es, aunque coincida:
    «tubo de 20 mm» es un concepto normal.
    """
    for text in texts:
        if not text:
            continue
        amounts = amounts_in(text) | prices_in(text, context.cost_prices)
        if OPEN in text or CLOSE in text or amounts - context.user_amounts:
            raise ToolExecutionError(AMOUNT_IN_TEXT)
