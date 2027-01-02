"""Check the actual pixel size of a split PDF without accessing a study library."""
import io
import os
from pathlib import Path
import sys
import tempfile

import pymupdf
from PIL import Image


def check(root):
    os.environ["KB_HOME"] = str(root)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from core import study_coach
    file = root / "slide.pdf"
    with pymupdf.open() as pdf:
        for w, h in [(249.12, 233.28), (2200, 3600)]:
            pg = pdf.new_page(width=w, height=h)
            pg.insert_text((15, 22), "1 + 2 = 3")
        pdf.save(file)
    version = ":".join(map(str, study_coach._version(file)))

    def get(page=1, **kw):
        return study_coach.source_pdf_page(file.name, page, version, raw_dir=root, log_dir=root, **kw)

    def size(data):
        with Image.open(io.BytesIO(data)) as im:
            return max(im.size)

    old = get(preview=True)
    legacy = get()
    assert size(old) == size(legacy) == 364
    for page in (1, 2):
        preview = get(page, preview=True, reader=True)
        assert 1279 <= size(preview) <= 1281
        assert preview == get(page, preview=True, reader=True)
        assert 1799 <= size(get(page, reader=True)) <= 1801
    assert old == get(preview=True) and legacy == get()
    crop = [0.1, 0.1, 0.7, 0.7]
    assert get(crop=crop) == get(crop=crop, reader=True)
    print("OK: 364px split PDF, 1280px reader preview, 1800px full reading, cache isolation, unchanged crops")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="reader-pdf-") as tmp:
        check(Path(tmp))
