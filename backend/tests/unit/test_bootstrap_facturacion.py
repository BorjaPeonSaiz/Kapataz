"""La emisión real no se puede abrir por error (RN-13, ADR-012)."""

import pytest
from pydantic import ValidationError

from kapataz import bootstrap
from kapataz.domain.customers.tax_id import TaxId
from kapataz.infrastructure.fiscal.null_submission import NullBillingRecordSubmission
from synthetic.people import SYSTEM_PRODUCER_TAX_ID
from tests.support import harness, make_settings

pytestmark = [pytest.mark.req("RN-13"), pytest.mark.req("RF-VF-01")]


def test_por_defecto_la_emision_real_esta_cerrada():
    settings = make_settings()

    assert settings.real_invoicing_enabled is False
    assert isinstance(bootstrap.build_billing_submission(settings), NullBillingRecordSubmission)


def test_con_la_emision_real_abierta_y_sin_envio_la_app_no_arranca():
    settings = make_settings(real_invoicing_enabled=True)

    with pytest.raises(ValueError, match="REAL_INVOICING_ENABLED"):
        bootstrap.build_container(settings)


@pytest.mark.req("RN-F-07")
def test_el_sistema_de_los_registros_sale_de_los_ajustes():
    settings = make_settings(
        system_producer_name="KodigoLab",
        system_producer_tax_id="b-12345674",
        installation_number="vps-1",
        git_commit="a" * 60,
    )
    system = bootstrap.build_system_info(settings)

    assert (system.system_name, system.system_id) == ("Kapataz", "KZ")
    assert system.producer_tax_id == TaxId("B12345674")
    assert system.installation_number == "vps-1"
    # La AEAT admite 50 caracteres en la versión.
    assert system.version == "a" * 50


@pytest.mark.req("RN-F-07")
def test_sin_nif_del_productor_se_usa_uno_ficticio_y_nunca_con_facturas_reales():
    fictitious = bootstrap.build_system_info(make_settings()).producer_tax_id

    assert str(fictitious) == SYSTEM_PRODUCER_TAX_ID
    with pytest.raises(ValueError, match="SYSTEM_PRODUCER_TAX_ID"):
        bootstrap.build_system_info(make_settings(real_invoicing_enabled=True))
    with pytest.raises(ValidationError, match="SYSTEM_PRODUCER_TAX_ID") as error:
        make_settings(system_producer_tax_id="B00000000")
    assert "B00000000" not in str(error.value)


def test_can_issue_sigue_el_interruptor():
    # La pantalla solo lo enseña; quien decide es IssueInvoice.
    settings = make_settings(real_invoicing_enabled=True, system_producer_tax_id="B12345674")
    with harness(settings) as h:
        h.register_and_verify("ana@example.com")
        h.log_in("ana@example.com")
        assert h.client.get("/api/auth/me").json()["can_issue"] is True
