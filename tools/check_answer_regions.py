"""Local regression for whole-answer crops. No OCR, API, user DB or network."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from io import BytesIO
import sys

import pymupdf
from PIL import Image, ImageDraw

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core import answer_regions as ar


def sheet(path, *, duplicate=False, rotated=False, marker=True):
    """Known glyph rows and delimiters, rendered as an image-only PDF."""
    image = Image.new('L', (1200, 1800), 255)
    paint = ImageDraw.Draw(image)
    def line(y, count, numbered=False):
        x = 115
        if numbered and marker:
            x += 50
            paint.rectangle((x,y+3,x+8,y+19), fill=0)
            paint.rectangle((x+12,y+17,x+15,y+19), fill=0)
            x += 30
        for j in range(count):
            paint.rectangle((x+j*25,y,x+j*25+20,y+23), fill=0)
    for base in ([300,900] if duplicate else [300]):
        line(base-40, 5)
        line(base, 35, True)
        line(base+40, 38)
        line(base+80, 21)
        line(base+120, 34, True)
    stream = BytesIO()
    image.save(stream, 'PNG')
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=600,height=900)
        page.insert_image(page.rect,stream=stream.getvalue())
        if rotated:
            page.set_rotation(90)
        pdf.save(path)


def fixture(path):
    st = path.stat()
    ref = dict(source="f1", file=path.name, kind="pdf", start=1, end=1,
               version=f"{st.st_size}:{st.st_mtime_ns}")
    lines = ["甲"*35, "乙"*38, "丙"*20+"。"]
    text = "参考答案\n四、问答题\n1."+"\n".join(lines)+"\n2.下一题"
    item = dict(type="short", number="1", coach_extracted=True, answer="".join(lines),
                coach_answer_refs=[ref], coach_figures=[{"crop":[.2,.1,.4,.3]}],
                coach_answer_check=dict(mode="numbered_span", start=1, end=1),
                coach_answer_figures=[dict(ref,crop=[.06,.125,.95,.18],figure_kind="image")])
    return {1:text},item


def check(directory):
    path = directory/"test.pdf"
    sheet(path)
    pages, q = fixture(path)
    original = deepcopy(q)
    revised = ar.refine_answer_crops(path,pages,q)
    assert q == original
    crop = revised[0]["crop"]
    assert crop[0] == .06 and crop[2] == .95
    assert 284 < 1800*crop[1] <= 300 and 404 <= 1800*crop[3] < 420
    assert ar.refine_answer_crops(path,pages,dict(q,coach_answer_figures=revised)) == revised
    with pymupdf.open(path) as doc:
        visible = ar.crop_guard.refine(doc[0],pymupdf.Rect(36,900*crop[1],570,900*crop[3]))
        assert 284 < 2*visible.y0 <= 300 and 404 <= 2*visible.y1 < 420
    fig = q["coach_answer_figures"][0]
    tests = [
        dict(type="choice"), dict(number=3), dict(answer=q["answer"][:-2]),
        dict(answer=q["answer"]+"2.下一题"), dict(coach_answer_check={}),
        dict(coach_extracted=False), dict(coach_answer_refs=[]),
        dict(coach_answer_figures=[]), dict(coach_answer_figures=[fig,fig]),
        dict(coach_answer_refs=[dict(q["coach_answer_refs"][0],end=2)]),
        dict(coach_answer_figures=[dict(fig,figure_kind="table")]),
        dict(coach_answer_figures=[dict(fig,crop=[.1,.1,.3,.3])]),
        dict(coach_answer_figures=[dict(fig,crop=[.1,.55,.98,.9])]),
        dict(coach_answer_figures=[dict(fig,version="old")]),
        dict(coach_answer_figures=[dict(fig,file="other.pdf")]),
    ]
    for args in tests:
        trial = dict(q,**args)
        assert ar.refine_answer_crops(path,pages,trial) == trial["coach_answer_figures"], args
    for text in ["", pages[1].replace("2.下一题",""), pages[1].replace("2.","3."),
                 pages[1].replace("问答题","选择题"), pages[1].replace("甲\n乙","甲乙")]:
        assert ar.refine_answer_crops(path,{1:text},q) == q["coach_answer_figures"]
    for flag, value in [("duplicate",True), ("rotated",True), ("marker",False)]:
        other=directory/(flag+".pdf")
        sheet(other,**{flag:value})
        page, item = fixture(other)
        assert ar.refine_answer_crops(other,page,item) == item["coach_answer_figures"]
    assert q == original
    print("answer_regions OK: image page, rendered padding, idempotence, 23 rejection cases")


if __name__ == "__main__":
    with TemporaryDirectory() as folder:
        check(Path(folder))
