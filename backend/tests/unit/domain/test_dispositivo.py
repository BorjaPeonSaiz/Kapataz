"""El navegador y el sistema de una sesión, de una lista cerrada (RF-AC-02, K7)."""

import pytest

from kapataz.domain.accounts.device import Device

pytestmark = pytest.mark.req("RF-AC-02")


_CASES = [
    ("Windows NT 10.0; Win64; x64", "Chrome/142.0 Safari/537.36", "Chrome", "Windows"),
    ("Windows NT 10.0", "Chrome/142.0 Safari/537.36 Edg/142.0", "Edge", "Windows"),
    ("Linux; Android 15", "SamsungBrowser/28.0 Chrome/130.0", "Samsung Internet", "Android"),
    ("X11; Linux x86_64", "Chrome/140.0 Safari/537.36 OPR/125.0", "Opera", "Linux"),
    ("X11; Linux x86_64; rv:145.0", "Gecko/20100101 Firefox/145.0", "Firefox", "Linux"),
    ("iPhone; CPU iPhone OS 18_5 like Mac OS X", "Safari/604.1", "Safari", "iPhone"),
    ("iPhone; CPU iPhone OS 18_5 like Mac OS X", "CriOS/142.0 Safari/604.1", "Chrome", "iPhone"),
    ("iPad; CPU OS 18_5 like Mac OS X", "FxiOS/145.0 Safari/605.1", "Firefox", "iPad"),
    ("Macintosh; Intel Mac OS X 10_15_7", "Version/18.5 Safari/605.1", "Safari", "Mac"),
    ("X11; CrOS x86_64 1", "Chrome/142.0 Safari/537.36", "Chrome", "ChromeOS"),
    ("otra cosa", "curl/8.9", None, None),
]


@pytest.mark.parametrize(("platform", "product", "browser", "system"), _CASES)
def test_se_reconocen_los_habituales(platform, product, browser, system):
    user_agent = f"Mozilla/5.0 ({platform}) AppleWebKit/537.36 (KHTML, like Gecko) {product}"
    assert Device.from_user_agent(user_agent) == Device(browser, system)


def test_sin_cabecera_no_se_reconoce_nada():
    assert Device.from_user_agent("") == Device()
