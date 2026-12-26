"""Ayudas de las pruebas de la API de la ingesta: cuentas con sesión, PDF y el intérprete doble.

El intérprete doble (``ScriptedInterpreter``) hace de Claude en la cola: no
llama a ninguna IA y devuelve la extracción de ``document_factories`` (la
factura del escenario «Extracción que no cuadra», cuadrando), o lo que la
prueba le pida. La cola se procesa llamando a ``IngestDocument`` con la misma
unidad de trabajo y el mismo almacenamiento que la API.
"""

import asyncio
from dataclasses import replace
from uuid import UUID, uuid4

from kapataz.application.ports.ingestion import ExtractedDocument, Interpretation
from kapataz.application.ports.photos import PhotoConverterPort
from kapataz.application.use_cases.ingest_document import IngestDocument, IngestionResult
from kapataz.application.use_cases.read_document_text import ReadDocumentText
from kapataz.domain.accounts.model import TenantId
from kapataz.domain.documents.extraction import DocumentKind, Extraction
from kapataz.domain.documents.ids import ExtractionId, SourceDocumentId
from kapataz.infrastructure.pdf.fake_pdf import FakeOcr, FakePdfText, FakePhotoConverter
from tests.billing_support import save_issuer
from tests.support import Harness
from tests.unit.domain.document_factories import extraction, supplier_extraction

# Datos personales sintéticos que no pueden aparecer en ningún log (RNF-01).
PERSONAL_FILENAME = "Factura Marta Ejemplo Prueba 12345678Z.pdf"
PERSONAL_NAME = "Marta Ejemplo Prueba"
PERSONAL_NIF = "12345678Z"


def pdf_bytes(marker: str | None = None) -> bytes:
    """Un PDF (por la firma) distinto cada vez: el hash no se repite entre pruebas."""
    return f"%PDF-1.7\n% {marker or uuid4()}\n%%EOF\n".encode()


def jpeg_bytes(marker: str | None = None) -> bytes:
    """Una foto JPEG (por la firma) distinta cada vez. No se decodifica en la API."""
    return b"\xff\xd8\xff\xe0" + f"{marker or uuid4()}".encode()


def png_bytes(marker: str | None = None) -> bytes:
    """Una foto PNG (por la firma) distinta cada vez."""
    return b"\x89PNG\r\n\x1a\n" + f"{marker or uuid4()}".encode()


def log_in(h: Harness, email: str) -> TenantId:
    h.register_and_verify(email)
    assert h.log_in(email).status_code == 204
    return TenantId(UUID(h.client.get("/api/auth/me").json()["tenant_id"]))


def switch_to(h: Harness, email: str) -> TenantId:
    """Cierra la sesión actual y entra con otra cuenta en el mismo cliente."""
    assert h.post("/api/auth/logout").status_code == 204
    return log_in(h, email)


def upload_one(h: Harness, name: str = "Factura.pdf", content: bytes | None = None) -> str:
    response = h.upload((name, content if content is not None else pdf_bytes()))
    assert response.status_code == 200, response.text
    [item] = response.json()["items"]
    assert item["outcome"] == "imported", item
    return str(item["document"]["id"])


def model_extraction(**changes: object) -> Extraction:
    return replace(extraction(**changes), id=ExtractionId(uuid4()))  # type: ignore[arg-type]


def model_supplier_extraction(
    kind: DocumentKind = DocumentKind.SUPPLIER_INVOICE, **changes: object
) -> Extraction:
    return replace(supplier_extraction(kind, **changes), id=ExtractionId(uuid4()))


class ScriptedInterpreter:
    """El intérprete doble: devuelve lo que se le da, una vez por llamada."""

    def __init__(self, *outcomes: Interpretation | Exception | None) -> None:
        self._outcomes = list(outcomes)

    async def interpret(self, document, text):
        outcome = self._outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


async def _ensure_professional(h: Harness, tenant_id: TenantId) -> None:
    async with h.uow_factory() as uow:
        await uow.set_tenant(tenant_id)
        known = await uow.professional.get()
    if known is None:
        await save_issuer(h.uow_factory, tenant_id)


def process(
    h: Harness,
    tenant_id: TenantId,
    document_id: str,
    outcome: Interpretation | Exception | None = None,
    *,
    photos: PhotoConverterPort | None = None,
    pdf: FakePdfText | None = None,
    with_professional: bool = True,
) -> IngestionResult:
    """Hace lo que haría el worker con la tarea del documento.

    Antes rellena «Mis datos» si la cuenta no los tiene: sin NIF, todo
    documento es de emisor dudoso (RN-14).
    """
    if with_professional:
        asyncio.run(_ensure_professional(h, tenant_id))
    interpreted = outcome if outcome is not None else ExtractedDocument(model_extraction())
    ingest = IngestDocument(
        h.uow_factory,
        h.storage,
        ReadDocumentText(pdf or FakePdfText(["FACTURA 2025-0042", "Total 1.210,00"]), FakeOcr()),
        ScriptedInterpreter(interpreted),
        photos=photos or FakePhotoConverter(),
    )
    return asyncio.run(
        ingest.execute(tenant_id, SourceDocumentId(UUID(document_id)), final_attempt=True)
    )
