"""LocalFileStorage: ficheros separados por cuenta y escritura atómica.

Las claves no llevan nombres del usuario.
"""

import asyncio
import os
from datetime import timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from kapataz.application.ports.file_storage import (
    FileKey,
    FileNamespace,
    StoredFileAlreadyExistsError,
    StoredFileNotFoundError,
    SweepResult,
)
from kapataz.domain.accounts.model import TenantId
from kapataz.infrastructure.storage.local_file_storage import LocalFileStorage
from tests.billing_support import SEED_AT

pytestmark = pytest.mark.req("RF-IN-01")

PDF = b"%PDF-1.7 contenido de prueba"


def _key(tenant: UUID | None = None, file_id: UUID | None = None) -> FileKey:
    return FileKey(TenantId(tenant or uuid4()), FileNamespace.SOURCE_DOCUMENTS, file_id or uuid4())


def _files(base: Path) -> list[Path]:
    return sorted(path for path in base.rglob("*") if path.is_file())


def test_guarda_y_lee_el_fichero_en_la_carpeta_de_su_cuenta(tmp_path):
    storage = LocalFileStorage(tmp_path)
    key = _key()

    asyncio.run(storage.save(key, PDF))

    assert asyncio.run(storage.read(key)) == PDF
    assert _files(tmp_path) == [tmp_path / str(key.tenant_id) / "documentos" / str(key.file_id)]


@pytest.mark.req("RN-10")
@pytest.mark.owasp("A01")
def test_la_misma_clave_de_fichero_en_otra_cuenta_es_otro_fichero(tmp_path):
    storage = LocalFileStorage(tmp_path)
    file_id = uuid4()
    mine, other = _key(file_id=file_id), _key(file_id=file_id)

    asyncio.run(storage.save(mine, b"mio"))
    asyncio.run(storage.save(other, b"ajeno"))

    assert asyncio.run(storage.read(mine)) == b"mio"
    assert asyncio.run(storage.read(other)) == b"ajeno"
    # Cada cuenta en su carpeta: nada de una cuenta cuelga de otra.
    assert {path.relative_to(tmp_path).parts[0] for path in _files(tmp_path)} == {
        str(mine.tenant_id),
        str(other.tenant_id),
    }


@pytest.mark.owasp("A01")
@pytest.mark.parametrize(
    "malicious",
    ["../../etc/passwd", "..", "/etc/passwd", "C:\\Windows\\win.ini", "a/../../b", "x\x00y"],
)
def test_una_clave_que_no_es_un_uuid_no_forma_ruta(tmp_path, malicious):
    # La clave la compone la app con UUID: si un texto se colara en su lugar
    # (por ejemplo, el nombre que manda el usuario), no llega al disco.
    storage = LocalFileStorage(tmp_path)
    for key in (
        FileKey(TenantId(malicious), FileNamespace.SOURCE_DOCUMENTS, uuid4()),
        FileKey(TenantId(uuid4()), FileNamespace.SOURCE_DOCUMENTS, malicious),
        FileKey(TenantId(uuid4()), malicious, uuid4()),
    ):
        with pytest.raises(ValueError):  # noqa: PT011 - UUID y FileNamespace lanzan ValueError
            asyncio.run(storage.save(key, PDF))
    assert _files(tmp_path) == []
    assert list(tmp_path.iterdir()) == []


def test_un_fichero_guardado_no_se_sobrescribe(tmp_path):
    storage = LocalFileStorage(tmp_path)
    key = _key()
    asyncio.run(storage.save(key, PDF))

    with pytest.raises(StoredFileAlreadyExistsError):
        asyncio.run(storage.save(key, b"otro contenido"))

    assert asyncio.run(storage.read(key)) == PDF


def test_la_escritura_no_deja_temporales_ni_ficheros_a_medias(tmp_path, monkeypatch):
    storage = LocalFileStorage(tmp_path)
    ok_key, broken_key = _key(), _key()
    asyncio.run(storage.save(ok_key, PDF))

    def fail_link(*_args: object) -> None:
        msg = "disco lleno"
        raise OSError(msg)

    monkeypatch.setattr("kapataz.infrastructure.storage.local_file_storage.os.link", fail_link)
    with pytest.raises(OSError, match="disco lleno"):
        asyncio.run(storage.save(broken_key, PDF))

    # Ni el temporal ni un fichero incompleto con el nombre definitivo.
    saved = tmp_path / str(ok_key.tenant_id) / "documentos" / str(ok_key.file_id)
    assert _files(tmp_path) == [saved]
    with pytest.raises(StoredFileNotFoundError):
        asyncio.run(storage.read(broken_key))


def test_leer_lo_que_no_existe_falla_y_borrarlo_no(tmp_path):
    storage = LocalFileStorage(tmp_path)
    key = _key()

    with pytest.raises(StoredFileNotFoundError) as raised:
        asyncio.run(storage.read(key))
    # El error no lleva la ruta: se puede registrar.
    assert str(tmp_path) not in str(raised.value)
    asyncio.run(storage.delete(key))

    asyncio.run(storage.save(key, PDF))
    asyncio.run(storage.delete(key))
    with pytest.raises(StoredFileNotFoundError):
        asyncio.run(storage.read(key))


@pytest.mark.req("RF-IN-10")
def test_el_barrido_borra_lo_viejo_de_un_espacio_en_todas_las_cuentas(tmp_path):
    storage = LocalFileStorage(tmp_path)
    account = uuid4()
    old, recent, other_account = (
        FileKey(TenantId(tenant), FileNamespace.SOURCE_PHOTOS, uuid4())
        for tenant in (account, account, uuid4())
    )
    document = _key(account)
    for key in (old, recent, other_account, document):
        asyncio.run(storage.save(key, b"x"))
    half_written = tmp_path / str(account) / "fotos" / ".subida-cortada"
    half_written.write_bytes(b"x")
    before = (SEED_AT - timedelta(seconds=1)).timestamp()
    for path in _files(tmp_path):
        os.utime(path, (before, before))
    kept = tmp_path / str(account) / "fotos" / str(recent.file_id)
    os.utime(kept, (SEED_AT.timestamp(), SEED_AT.timestamp()))

    assert asyncio.run(storage.sweep(FileNamespace.SOURCE_PHOTOS, SEED_AT)) == SweepResult(3, 0)

    assert [asyncio.run(storage.exists(key)) for key in (old, recent, other_account, document)] == [
        False,
        True,
        False,
        True,
    ]
    assert not half_written.exists()


def test_el_barrido_sin_carpeta_no_hace_nada(tmp_path):
    storage = LocalFileStorage(tmp_path / "sin-crear")

    assert asyncio.run(storage.sweep(FileNamespace.SOURCE_PHOTOS, SEED_AT)) == SweepResult(0, 0)


def test_la_carpeta_base_tiene_que_ser_absoluta():
    with pytest.raises(ValueError, match="absoluta"):
        LocalFileStorage(Path("uploads"))


def test_varias_subidas_a_la_vez_en_una_cuenta_nueva(tmp_path):
    # Todas crean la carpeta de la cuenta a la vez. En Windows, Path.resolve()
    # devolvía otra forma de la ruta mientras otra subida creaba la carpeta, y
    # la comprobación de que la ruta no sale de la base rechazaba la subida.
    storage = LocalFileStorage(tmp_path)
    tenant = uuid4()
    keys = [_key(tenant) for _ in range(20)]

    async def save_all() -> list[object]:
        return await asyncio.gather(
            *(storage.save(key, PDF) for key in keys), return_exceptions=True
        )

    assert asyncio.run(save_all()) == [None] * len(keys)
    assert len(_files(tmp_path)) == len(keys)
