"""Optional standalone Windows OCR reader for user-selected image files."""

from __future__ import annotations

import asyncio
from pathlib import Path

from .markdown import Builder, check_size
from .model import Stop


def languages() -> list[str]:
    from winrt.windows.media.ocr import OcrEngine

    return [lang.language_tag for lang in OcrEngine.available_recognizer_languages]


async def _recognize(path: Path, builder: Builder, language: str) -> None:
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import (
        BitmapAlphaMode,
        BitmapDecoder,
        BitmapPixelFormat,
    )
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage import StorageFile

    report = builder.report
    if language not in languages():
        raise Stop("OCR_LANGUAGE", "해당 Windows OCR 언어가 없습니다. doctor로 설치 언어를 확인하세요.")
    engine = OcrEngine.try_create_from_language(Language(language))
    if engine is None:
        raise Stop("OCR_UNAVAILABLE", "Windows OCR 엔진을 초기화하지 못했습니다.")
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
        report.advance("ocr")
        with await decoder.get_software_bitmap_async(
            BitmapPixelFormat.BGRA8, BitmapAlphaMode.IGNORE
        ) as bitmap:
            result = await engine.recognize_async(bitmap)
            for line in result.lines:
                builder.text(line.text, kind="lines")
    report.warn("OCR 결과의 띄어쓰기와 숫자를 확인하세요. 이미지의 표 구조는 복원하지 않습니다.")


def read_image(path: Path, builder: Builder, language: str) -> None:
    asyncio.run(_recognize(path, builder, language))
