"""Aviso de progreso de la ingesta para el SSE: al confirmar y sin datos del documento (ADR-026).

Cada alta o cambio de estado de un documento avisa por ``NOTIFY
kapataz_documentos`` con la cuenta, el documento y el estado. Ni el nombre del
fichero ni nada del contenido: cualquiera que escuche el canal lo vería. Lo que
se deshace no avisa.
"""

import asyncio
import json

import pytest

from kapataz.domain.documents.source_document import TextSource
from tests.billing_support import create_account
from tests.documents_support import new_document
from tests.integration.conftest import APP_ROLE

pytestmark = pytest.mark.req("RF-IN-01")

CHANNEL = "kapataz_documentos"


@pytest.mark.owasp("A09")
def test_el_aviso_solo_lleva_cuenta_documento_y_estado(database, app_factory):
    tenant_id = asyncio.run(create_account(app_factory))
    document = new_document(tenant_id, filename="Factura Construcciones Ruiz 12345678Z.pdf")
    abandoned = new_document(tenant_id)

    async def scenario() -> list[dict[str, str]]:
        received: list[dict[str, str]] = []
        engine = database.engine(APP_ROLE)
        try:
            async with engine.connect() as listener:
                raw = await listener.get_raw_connection()
                connection = raw.driver_connection
                assert connection is not None
                await connection.add_listener(
                    CHANNEL, lambda *args: received.append(json.loads(args[-1]))
                )
                async with app_factory() as uow:
                    await uow.set_tenant(tenant_id)
                    await uow.documents.add(document)
                    await uow.commit()
                async with app_factory() as uow:
                    await uow.set_tenant(tenant_id)
                    await uow.documents.save(document.mark_read(TextSource.PDF_TEXT))
                    await uow.commit()
                async with app_factory() as uow:
                    await uow.set_tenant(tenant_id)
                    await uow.documents.add(abandoned)
                    # Sin commit: no hay aviso.
                for _ in range(100):
                    if len(received) >= 2:
                        break
                    await asyncio.sleep(0.02)
                await asyncio.sleep(0.1)
        finally:
            await engine.dispose()
        return received

    received = asyncio.run(scenario())

    mine = [notice for notice in received if notice["tenant_id"] == str(tenant_id)]
    assert mine == [
        {"tenant_id": str(tenant_id), "document_id": str(document.id), "status": status}
        for status in ("uploaded", "read")
    ]
