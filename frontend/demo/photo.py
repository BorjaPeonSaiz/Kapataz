"""La «foto» de una factura en papel, para el capítulo del móvil: python photo.py PDF JPEG.

Una página de los datos de ejemplo, algo torcida y con sombra, sobre una mesa.
"""

import sys

import pypdfium2
from PIL import Image, ImageDraw, ImageFilter

page = pypdfium2.PdfDocument(sys.argv[1])[0].render(scale=3).to_pil().convert("RGB")
table = Image.new("RGB", (page.width + 260, page.height + 300), "#8a6f55")
shadow = Image.new("L", table.size, 0)
ImageDraw.Draw(shadow).rectangle((150, 170, 150 + page.width, 170 + page.height), fill=150)
table.paste("#2b2119", mask=shadow.filter(ImageFilter.GaussianBlur(28)))
table.paste(page, (130, 150))
photo = table.rotate(1.1, Image.Resampling.BICUBIC, fillcolor="#8a6f55")
light = Image.linear_gradient("L").resize(table.size).point(lambda level: 255 - level // 6)
Image.composite(photo, Image.new("RGB", table.size), light).save(sys.argv[2], quality=90)
