"""Un cambio de las cabeceras de seguridad llega también a quien tiene la app guardada (S10-50).

El service worker guarda ``index.html`` con sus cabeceras y solo lo renueva si cambia el fichero
(ADR-027). Por eso lleva una marca que resume las cabeceras: si cambian, hay que cambiarla.
"""

import hashlib
import re
from pathlib import Path

import pytest

from kapataz.api.middleware import CONTENT_SECURITY_POLICY, SECURITY_HEADERS

INDEX = Path(__file__).parents[3] / "frontend" / "index.html"


@pytest.mark.infra("cabeceras de seguridad en la app guardada en el dispositivo (ADR-027, S10-50)")
def test_index_html_cambia_con_las_cabeceras_de_seguridad() -> None:
    headers = (("Content-Security-Policy", CONTENT_SECURITY_POLICY), *SECURITY_HEADERS)
    expected = hashlib.sha256(repr(headers).encode()).hexdigest()[:12]

    mark = re.search(r"<!-- security-headers: (\w+) -->", INDEX.read_text(encoding="utf-8"))

    assert mark is not None
    assert mark[1] == expected, f"Pon {expected} en la marca de frontend/index.html"
