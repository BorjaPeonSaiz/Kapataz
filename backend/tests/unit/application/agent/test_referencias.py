"""Lo que se sabe de cada entidad del turno, para las fuentes y los pasos (RF-CO-03, RF-CO-07)."""

from datetime import date
from uuid import UUID

import pytest

from kapataz.application.agent.references import (
    DocumentType,
    EntityInfo,
    EntityRef,
    RefKind,
    RefTable,
)

pytestmark = pytest.mark.req("RF-CO-03")

CUSTOMER = UUID(int=1)
DOCUMENT = UUID(int=2)


def test_la_misma_entidad_es_la_misma_referencia_con_mas_o_menos_detalle():
    refs = RefTable()
    bare = EntityRef(RefKind.CUSTOMER, CUSTOMER)
    named = EntityRef(RefKind.CUSTOMER, CUSTOMER, EntityInfo(customer_name="Marta López"))

    assert bare == named
    assert refs.ref_for(bare) == refs.ref_for(named) == "c1"
    assert refs.entities() == (bare,)
    [entity] = refs.entities()
    assert entity.info == EntityInfo(customer_name="Marta López")
    assert "Marta" not in repr(named)


def test_lo_ya_sabido_no_cambia_y_los_huecos_se_rellenan():
    refs = RefTable()
    first = EntityInfo(number="2025-014", customer_id=CUSTOMER)
    second = EntityInfo(number="otro", issue_date=date(2025, 3, 14))
    refs.ref_for(EntityRef(RefKind.DOCUMENT, DOCUMENT, first))
    refs.ref_for(EntityRef(RefKind.DOCUMENT, DOCUMENT, second))
    refs.ref_for(EntityRef(RefKind.DOCUMENT, DOCUMENT))

    entity = refs.entity("d1")

    assert entity is not None
    assert entity.info == EntityInfo(
        number="2025-014", issue_date=date(2025, 3, 14), customer_id=CUSTOMER
    )
    assert first.merged(None) is first


def test_el_cliente_del_documento_toma_el_nombre_que_dio_otra_herramienta():
    refs = RefTable()
    document = EntityRef(
        RefKind.DOCUMENT,
        DOCUMENT,
        EntityInfo(document_type=DocumentType.QUOTE, customer_id=CUSTOMER),
    )
    refs.ref_for(document)
    [before] = refs.entities()
    refs.ref_for(EntityRef(RefKind.CUSTOMER, CUSTOMER, EntityInfo(customer_name="Marta López")))

    after, _ = refs.entities()

    assert before.info is not None
    assert before.info.customer_name is None
    assert after.info is not None
    assert after.info.customer_name == "Marta López"
    assert refs.entity("p1") is None
    assert refs.entity(" d1 ") == document
