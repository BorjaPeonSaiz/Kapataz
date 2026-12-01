"""Del texto leído a las páginas seudonimizadas que verá el modelo (RN-11, ADR-030).

Lo usan el intérprete y la medición de RNF-17 (``tools/measure_ingestion.py``),
para que lo que se mide sea exactamente lo que se envía:

1. **Unir las celdas partidas** (``layout``): en una tabla, el concepto que no
   cabe en su celda sigue en la línea de abajo, después de los importes. Se
   junta con su fila antes de seudonimizar, para que un nombre partido en dos
   líneas se reconozca entero.
2. **Seudonimizar** cada página con el diccionario de la cuenta y una sola
   tabla de equivalencias para todo el documento. Las páginas del OCR se
   comparan con el diccionario con tolerancia a errores de lectura.
"""

from kapataz.application.interpretation.layout import join_cell_continuations
from kapataz.application.ports.pdf import DocumentText
from kapataz.application.ports.pseudonymizer import (
    AccountDictionary,
    AliasTable,
    PseudonymizerPort,
)
from kapataz.application.ports.structured_llm import DocumentPagePrompt
from kapataz.domain.documents.source_document import TextSource


async def pseudonymize_pages(
    pseudonymizer: PseudonymizerPort,
    text: DocumentText,
    *,
    dictionary: AccountDictionary,
    aliases: AliasTable,
) -> tuple[DocumentPagePrompt, ...]:
    """Lanza ``PseudonymizationError`` si falla cualquier página: no se devuelve ninguna."""
    pages: list[DocumentPagePrompt] = []
    for page in text.pages:
        prompt = await pseudonymizer.pseudonymize(
            join_cell_continuations(page),
            dictionary=dictionary,
            aliases=aliases,
            ocr=page.source is TextSource.OCR,
        )
        pages.append(DocumentPagePrompt(page.number, page.source, prompt))
    return tuple(pages)
