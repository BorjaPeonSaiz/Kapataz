"""Las fotos de un documento, juntas en un fichero hasta convertirlas (RF-IN-10)."""

import pytest

from kapataz.application.photo_bundle import MAGIC, pack_photos, unpack_photos

pytestmark = pytest.mark.req("RF-IN-10")


def test_las_fotos_se_recuperan_tal_cual_y_en_orden():
    photos = (b"\xff\xd8\xff uno", b"\x89PNG\r\n\x1a\n dos", b"\xff\xd8\xff tres")

    assert unpack_photos(pack_photos(photos)) == photos


@pytest.mark.parametrize("photos", [[], [b"x"] * 6, [b"x", b""]], ids=["ninguna", "seis", "vacia"])
def test_no_se_juntan_cero_seis_ni_fotos_vacias(photos):
    with pytest.raises(ValueError, match=r"."):
        pack_photos(photos)


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"%PDF-1.7",
        MAGIC,
        MAGIC + bytes([0]),
        MAGIC + bytes([6]) + b"\x00" * 30,
        MAGIC + bytes([1]) + b"\x00\x00",
        MAGIC + bytes([1]) + b"\x00\x00\x00\x05abc",
        MAGIC + bytes([1]) + b"\x00\x00\x00\x02abc",
        MAGIC + bytes([1]) + b"\x00\x00\x00\x00",
    ],
    ids=[
        "vacio",
        "otro-fichero",
        "sin-numero",
        "cero-fotos",
        "seis-fotos",
        "cabecera-corta",
        "faltan-bytes",
        "sobran-bytes",
        "foto-vacia",
    ],
)
def test_un_fichero_que_no_cuadra_no_se_lee(data):
    with pytest.raises(ValueError, match=r"."):
        unpack_photos(data)
