"""Estrae le bounding box delle figure (PictureItem) via Docling.

Eseguito con l'interprete che ha Docling installato (lo stesso usato per
``pdf_engine = "docling"``):

    python -m everything2epub.docling_layout INPUT.pdf OUTPUT.json [MAX_PAGES]

Output JSON: lista di ``{page, box: [l, t, r, b], page_width, page_height}``
in punti PDF, origine in alto a sinistra, ordinate per pagina/lettura.
Serve al motore OCR per ritagliare le illustrazioni dalle pagine
renderizzate invece di perderle (il testo OCR del VL non le descrive).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path


def main(argv: list[str]) -> int:
    if len(argv) not in (3, 4):
        print(
            "uso: python -m everything2epub.docling_layout INPUT.pdf OUTPUT.json [MAX_PAGES]",
            file=sys.stderr,
        )
        return 2
    src, out = argv[1], Path(argv[2])
    max_pages = int(argv[3]) if len(argv) == 4 else 0
    from docling.datamodel.base_models import InputFormat
    from docling.datamodel.pipeline_options import PdfPipelineOptions
    from docling.document_converter import DocumentConverter, PdfFormatOption

    opts = PdfPipelineOptions()
    opts.do_ocr = False
    opts.generate_picture_images = True
    opts.images_scale = 1
    converter = DocumentConverter(
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=opts)}
    )
    kwargs = {}
    if max_pages and max_pages > 0:
        kwargs["page_range"] = (1, max_pages)
    result = converter.convert(src, **kwargs)
    doc = result.document
    figures = []
    for item, _level in doc.iterate_items():
        if type(item).__name__ != "PictureItem":
            continue
        for prov in item.prov:
            page = doc.pages[prov.page_no]
            size = page.size
            tl = prov.bbox.to_top_left_origin(size.height)
            figures.append(
                {
                    "page": prov.page_no,
                    "box": [round(float(tl.l), 1), round(float(tl.t), 1),
                            round(float(tl.r), 1), round(float(tl.b), 1)],
                    "page_width": float(size.width),
                    "page_height": float(size.height),
                }
            )
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(figures), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
