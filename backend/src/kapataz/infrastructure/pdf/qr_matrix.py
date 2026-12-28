"""El QR del segundo factor, como matriz: lo dibuja la SPA (docs/11 §5.4).

Con el codificador de ReportLab, que ya está para los PDF (D11).
"""

from reportlab.graphics.barcode import qrencoder


class ReportLabQrEncoder:
    def matrix(self, text: str) -> tuple[str, ...]:
        code = qrencoder.QRCode(None, qrencoder.QRErrorCorrectLevel.M)
        code.addData(text)
        code.make()
        return tuple("".join("1" if dark else "0" for dark in row) for row in code.modules)
