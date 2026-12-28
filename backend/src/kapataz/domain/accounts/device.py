"""Con qué se abrió una sesión, para reconocerla en la lista (RF-AC-02, K7).

De la cabecera ``User-Agent`` solo se guardan dos nombres de una lista cerrada:
ni la cabecera entera ni nada que escriba el cliente.
"""

from dataclasses import dataclass
from typing import Final, Self

# En orden: casi todos los navegadores dicen además «Chrome» y «Safari».
_BROWSERS: Final = (
    (("Edg/", "EdgA/", "EdgiOS/"), "Edge"),
    (("SamsungBrowser/",), "Samsung Internet"),
    (("OPR/", "OPT/"), "Opera"),
    (("Firefox/", "FxiOS/"), "Firefox"),
    (("Chrome/", "CriOS/"), "Chrome"),
    (("Safari/",), "Safari"),
)
_SYSTEMS: Final = (
    (("iPhone",), "iPhone"),
    (("iPad",), "iPad"),
    (("Android",), "Android"),
    (("Windows NT",), "Windows"),
    (("CrOS",), "ChromeOS"),
    (("Macintosh",), "Mac"),
    (("Linux",), "Linux"),
)


@dataclass(frozen=True, slots=True)
class Device:
    """Lo que no se reconoce queda en ``None``."""

    browser: str | None = None
    system: str | None = None

    @classmethod
    def from_user_agent(cls, user_agent: str) -> Self:
        return cls(browser=_first(_BROWSERS, user_agent), system=_first(_SYSTEMS, user_agent))


def _first(names: tuple[tuple[tuple[str, ...], str], ...], user_agent: str) -> str | None:
    return next((name for marks, name in names if any(m in user_agent for m in marks)), None)


UNKNOWN_DEVICE: Final = Device()
