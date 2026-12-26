"""El plan (EXPLAIN) de la consulta que lanza un repositorio, con el rol y la cuenta de la app."""

import json

from sqlalchemy import event, text

from kapataz.infrastructure.persistence.unit_of_work import SqlAlchemyUnitOfWorkFactory


async def query_plan(engine, tenant_id, marker, action):
    """Los nodos del plan de la consulta con ``marker`` que lanza ``action``."""
    captured = []

    def capture(_conn, _cursor, statement, parameters, _context, _many):
        if marker in statement:
            captured.append((statement, parameters))

    event.listen(engine.sync_engine, "before_cursor_execute", capture)
    async with SqlAlchemyUnitOfWorkFactory(engine)() as uow:
        await uow.set_tenant(tenant_id)
        await action(uow)
    event.remove(engine.sync_engine, "before_cursor_execute", capture)
    [(statement, parameters)] = captured
    async with engine.connect() as conn:
        await conn.execute(
            text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)}
        )
        driver = (await conn.get_raw_connection()).driver_connection
        plan = await driver.fetchval(f"EXPLAIN (FORMAT JSON) {statement}", *parameters)
    decoded = json.loads(plan) if isinstance(plan, str) else plan
    return list(plan_nodes(decoded[0]["Plan"]))


def plan_nodes(node):
    yield node
    for child in node.get("Plans", ()):
        yield from plan_nodes(child)
