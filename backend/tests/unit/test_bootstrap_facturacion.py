"""La emisión real no se puede abrir por error (RN-13, ADR-012)."""

import pytest

from kapataz import bootstrap
from kapataz.infrastructure.fiscal.null_submission import NullBillingRecordSubmission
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


def test_can_issue_sigue_el_interruptor():
    # La pantalla solo lo enseña; quien decide es IssueInvoice.
    with harness(make_settings(real_invoicing_enabled=True)) as h:
        h.register_and_verify("ana@example.com")
        h.log_in("ana@example.com")
        assert h.client.get("/api/auth/me").json()["can_issue"] is True
