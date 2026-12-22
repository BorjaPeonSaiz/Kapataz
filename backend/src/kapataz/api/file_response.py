"""Ficheros que genera la app: PDF de presupuestos y facturas, y el libro exportado."""

from typing import Any, Final

from fastapi import Response

PDF_MEDIA_TYPE: Final = "application/pdf"
XLSX_MEDIA_TYPE: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CSV_MEDIA_TYPE: Final = "text/csv"


def file_response(
    content: bytes, filename: str, media_type: str, *, inline: bool = False
) -> Response:
    """``filename`` es ASCII y sin datos personales: un número o un periodo."""
    disposition = "inline" if inline else "attachment"
    return Response(
        content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'{disposition}; filename="{filename}"',
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )


def file_openapi_response(description: str, *media_types: str) -> dict[str, Any]:
    binary = {"schema": {"type": "string", "format": "binary"}}
    return {"description": description, "content": dict.fromkeys(media_types, binary)}
