"""Esporta un PDF in HTML via Docling (usato dal motore pdf_engine=docling).

Va eseguito con un interprete che ha docling installato:
    python -m everything2epub.docling_export input.pdf output.html

Scelte: niente OCR (i PDF born-digital hanno testo vero; l'OCR resta lavoro
di pdf2epub-ai), immagini generate a scala 3 per non perdere dettaglio.
Le immagini finiscono come data-URI nell'HTML: Pandoc le estrae in media
file artigianali quando converte in EPUB.
"""

from __future__ import annotations

import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("uso: python -m everything2epub.docling_export INPUT.pdf OUTPUT.html", file=sys.stderr)
        return 2
    src, out = argv[1], Path(argv[2])
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    opts = PdfPipelineOptions()
    opts.do_ocr = False
    opts.generate_picture_images = True
    opts.images_scale = 3
    converter = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)}
    )
    result = converter.convert(src)
    # image_mode=EMBEDDED e' obbligatorio: il default (PLACEHOLDER) scarta le
    # immagini dall'HTML (misurato: 0 <img> con picture rilevate).
    try:
        from docling_core.types.doc.base import ImageRefMode

        html = result.document.export_to_html(image_mode=ImageRefMode.EMBEDDED)
    except Exception:
        html = result.document.export_to_html()
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(html, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
