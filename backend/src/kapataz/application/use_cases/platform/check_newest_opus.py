"""La comprobación diaria de si hay un Opus nuevo (ADR-005, «Último Opus, con aviso»)."""

from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.application.ports.platform import ModelCatalog


class CheckNewestOpus:
    """Solo lo apunta para que la zona avise. Nunca cambia el modelo ni la lista permitida."""

    def __init__(self, uow_factory: UnitOfWorkFactory, catalog: ModelCatalog) -> None:
        self._uow_factory = uow_factory
        self._catalog = catalog

    async def execute(self) -> bool:
        """Si hay un Opus que revisar."""
        newest = await self._catalog.newest_opus()
        if newest is None:
            return False
        async with self._uow_factory() as uow:
            await uow.platform.record_newest_opus(newest.name, newest.released_at)
            settings = await uow.platform.settings()
            await uow.commit()
        return settings.opus_to_review is not None
