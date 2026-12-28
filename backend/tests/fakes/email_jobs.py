"""Los emails que ha encolado la app, para que el arnés haga de worker (F-03).

En memoria salen del estado de la unidad de trabajo; con PostgreSQL, de la
tabla de procrastinate. El worker de verdad se prueba en
``tests/integration/test_emails_por_la_cola.py``.
"""

from uuid import UUID

from sqlalchemy import text

from kapataz.application.ports.email import AccountEmailKind
from kapataz.application.ports.persistence import UnitOfWorkFactory
from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory
from kapataz.infrastructure.queue.sql_queue import EMAIL_QUEUE
from tests.fakes.memory_uow import MemoryUnitOfWorkFactory

type Job = tuple[AccountEmailKind, UUID]


class EmailJobs:
    def __init__(self, uow_factory: UnitOfWorkFactory) -> None:
        self._factory = uow_factory
        self._last = 0

    async def skip_queued(self) -> None:
        """Lo que dejó encolado otra prueba no es de esta."""
        await self.take()

    async def take(self) -> list[Job]:
        """Los encolados desde la última vez, en orden."""
        jobs = await self._queued()
        self._last = max((job_id for job_id, _ in jobs), default=self._last)
        return [job for _, job in jobs]

    async def _queued(self) -> list[tuple[int, Job]]:
        if isinstance(self._factory, MemoryUnitOfWorkFactory):
            queued = self._factory.state.queued_emails
            return [(job_id, job) for job_id, job in queued.items() if job_id > self._last]
        assert isinstance(self._factory, SqlAlchemyUnitOfWorkFactory)
        async with self._factory._sessionmaker() as session:
            rows = await session.execute(
                text(
                    "SELECT id, args->>'kind', args->>'reference' "
                    "FROM procrastinate.procrastinate_jobs "
                    "WHERE queue_name = :queue AND status = 'todo' AND id > :last ORDER BY id"
                ),
                {"queue": EMAIL_QUEUE, "last": self._last},
            )
            return [(row[0], (AccountEmailKind(row[1]), UUID(row[2]))) for row in rows]
