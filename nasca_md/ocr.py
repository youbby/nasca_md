"""Local Windows OCR for approved single images and optional slide geometry."""

from __future__ import annotations

import asyncio
from pathlib import Path

from .layout import Box
from .markdown import MAX_CELLS, Builder, check_size
from .model import Report, Stop


def languages() -> list[str]:
    from winrt.windows.media.ocr import OcrEngine

    return [lang.language_tag for lang in OcrEngine.available_recognizer_languages]


async def _recognize(path: Path, language: str, report: Report | None = None):
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import (
        BitmapAlphaMode,
        BitmapDecoder,
        BitmapPixelFormat,
    )
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage import StorageFile

    if language not in languages():
        raise Stop("OCR_LANGUAGE", "해당 Windows OCR 언어가 없습니다. doctor로 설치 언어를 확인하세요.")
    engine = OcrEngine.try_create_from_language(Language(language))
    if engine is None:
        raise Stop("OCR_UNAVAILABLE", "Windows OCR 엔진을 초기화하지 못했습니다.")
    if report is not None:
        report.version = engine.recognizer_language.language_tag
        report.advance("open")
    image = await StorageFile.get_file_from_path_async(str(path))
    with await image.open_read_async() as stream:
        decoder = await BitmapDecoder.create_async(stream)
        width, height = decoder.pixel_width, decoder.pixel_height
        check_size(max(width, height), OcrEngine.max_image_dimension)
        check_size(width * height, 25_000_000)
        if decoder.frame_count != 1:
            raise Stop("MULTIFRAME", "한 장의 PNG 또는 JPEG만 지원합니다.")
        if report is not None:
            report.advance("ocr")
        with await decoder.get_software_bitmap_async(
            BitmapPixelFormat.BGRA8, BitmapAlphaMode.IGNORE
        ) as bitmap:
            return await engine.recognize_async(bitmap), width, height


def read_image(path: Path, builder: Builder, language: str) -> None:
    result, _, _ = asyncio.run(_recognize(path, language, builder.report))
    for line in result.lines:
        builder.text(line.text, kind="lines")
    builder.report.warn("OCR 결과의 띄어쓰기와 숫자를 확인하세요. 이미지의 표 구조는 복원하지 않습니다.")


def slide_words(slide, workspace: Path, aspect: float, language: str, report: Report) -> list[Box] | None:
    """Inspect only OCR word positions. Never use OCR as substitute Office text."""
    width = round(1600 * min(1.0, aspect))
    height = round(1600 * min(1.0, 1.0 / aspect))
    number = int(slide.SlideIndex)
    # PowerPoint can open a presentation but fail to export a longer PNG path.
    path = workspace / f"{number}.png"
    if path.exists() or path.is_symlink():
        raise FileExistsError
    step = "임시 PNG 내보내기"
    try:
        slide.Export(str(path), "PNG", width, height)
        step = "Windows OCR 인식"
        result, w, h = asyncio.run(_recognize(path, language))
        step = "인식된 글자 위치 확인"
        boxes = []
        for line in result.lines:
            for word in line.words:
                check_size(len(boxes) + 1, MAX_CELLS)
                rect = word.bounding_rect
                boxes.append(Box(rect.x / w, rect.y / h, (rect.x + rect.width) / w, (rect.y + rect.height) / h))
        return boxes
    except Exception as exc:  # noqa: BLE001 - isolate native PNG/OCR errors, never Office text or policy checks
        report.skip_layout_ocr(f"슬라이드 {number} · {step}", exc)
        return None
    finally:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            raise Stop("OCR_CLEANUP", "임시 PNG를 삭제할 수 없습니다. 저장 폴더를 확인하세요.") from None
