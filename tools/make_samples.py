"""Create synthetic test inputs. This script never reads a user document."""

from pathlib import Path

from docx import Document
from openpyxl import Workbook
from PIL import Image, ImageDraw, ImageFont
from pptx import Presentation
from pptx.util import Inches

OUT = Path(__file__).resolve().parents[1] / "examples"


def make_word(path: Path) -> None:
    doc = Document()
    doc.add_heading("문서 변환 테스트", level=1)
    doc.add_paragraph("첫 번째 문단입니다. 한글과 English를 함께 확인합니다.")
    doc.add_paragraph("WORD_HIDDEN_TOKEN").runs[0].font.hidden = True
    doc.add_heading("점검 항목", level=2)
    table = doc.add_table(rows=3, cols=2)
    table.style = "Table Grid"
    for row, data in zip(table.rows, [("항목", "결과"), ("텍스트", "가 | 나"), ("줄 바꿈", "위\n아래")]):
        for cell, value in zip(row.cells, data):
            cell.text = value
    doc.add_paragraph("표 다음 문단입니다.")
    doc.add_paragraph("첫 번째 항목", style="List Bullet")
    doc.add_paragraph("두 번째 항목", style="List Bullet")
    doc.save(path)


def make_excel(path: Path) -> None:
    book = Workbook()
    sheet = book.active
    sheet.title = "테스트 집계"
    sheet.append(["대상", "수량", "비고", "숨김"])
    sheet.append(["가", 12, "한글 | English", "COL_HIDDEN_TOKEN"])
    sheet.append(["나", 0, "위\n아래"])
    sheet.append(["계", "=SUM(B2:B3)", True])
    sheet.append(["ROW_HIDDEN_TOKEN"])
    sheet.row_dimensions[5].hidden = True
    sheet.column_dimensions["D"].hidden = True
    sheet.column_dimensions["C"].width = 23
    book.create_sheet("단일 셀")["C4"] = "단일 값"
    book.create_sheet("숨김 시트")["A1"] = "SHEET_HIDDEN_TOKEN"
    book.worksheets[-1].sheet_state = "hidden"
    book.save(path)


def make_slides(path: Path) -> None:
    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "문서 점검"
    slide.placeholders[1].text = "첫 번째 문장\n두 번째 문장"
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "테스트 결과"
    table = slide.shapes.add_table(2, 2, Inches(1), Inches(2), Inches(8), Inches(1.5)).table
    for i, row in enumerate([("항목", "상태"), ("표 | 본문", "완료")]):
        for j, value in enumerate(row):
            table.cell(i, j).text = value
    group = slide.shapes.add_group_shape()
    group.shapes.add_textbox(Inches(1), Inches(4), Inches(8), Inches(1)).text = "그룹 안의 텍스트"
    slide = deck.slides.add_slide(deck.slide_layouts[5])
    slide.shapes.title.text = "SLIDE_HIDDEN_TOKEN"
    slide._element.set("show", "0")  # python-pptx has no public hidden-slide setter.
    deck.save(path)


def make_png(path: Path) -> None:
    canvas = Image.new("RGB", (950, 240), "white")
    draw = ImageDraw.Draw(canvas)
    font = ImageFont.truetype("malgun.ttf", size=54)
    draw.text((44, 28), "문서 변환 테스트", fill="black", font=font)
    draw.text((44, 128), "한글 인식 12345", fill="black", font=font)
    canvas.save(path)


if __name__ == "__main__":
    OUT.mkdir(exist_ok=True)
    for suffix, create in [
        ("docx", make_word),
        ("xlsx", make_excel),
        ("pptx", make_slides),
        ("png", make_png),
    ]:
        dest = OUT / f"sample.{suffix}"
        if dest.exists():
            print(f"skip existing {dest.name}")
        else:
            create(dest)
            print(f"created {dest.name}")
