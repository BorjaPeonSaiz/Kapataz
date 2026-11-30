"""PendingInterpreter: el ``DocumentInterpreterPort`` mientras no hay clasificación ni extracción.

La clasificación (RF-IN-02) y la extracción con Claude (RF-IN-03, RF-IN-04)
llegan en la fase 3 del Bloque 4, detrás del mismo puerto. Hasta entonces la
cola lee el PDF y deja el documento en ``read``; no se llama a ninguna IA.
"""

from kapataz.application.ports.ingestion import Interpretation
from kapataz.application.use_cases.read_document_text import DocumentText
from kapataz.domain.documents.source_document import SourceDocument


class PendingInterpreter:
    async def interpret(
        self, document: SourceDocument, text: DocumentText
    ) -> Interpretation | None:
        del document, text
        return None
