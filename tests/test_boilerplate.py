import unittest
from unittest.mock import Mock

from nasca_md.markdown import escape
from nasca_md.organize import organize


class RepetitionTests(unittest.TestCase):
    def setUp(self):
        self.sent = []

    def body(self, rows, context):
        self.sent.extend(rows.values())
        return dict.fromkeys(rows, "본문")

    def test_page_labels_and_escaped_numbers_do_not_reach_qwen(self):
        numbers = [
            "Page 1 of 15", "PAGE 2 / 15", "3페이지", "4 쪽", "제 5 쪽", "6 / 15 페이지",
            "p. 7", "- 8 -", "– 9 –", "페이지 번호: 10", "[11 / 15쪽]", "12페이지 / 총 15페이지",
            "쪽 13", "PAGE NO. 14", "페이지 15/15",
        ]
        source = "정책\n\n" + "\n\n".join(map(escape, numbers)) + "\n\n총 15페이지를 참고하세요.\n"
        result = organize(source, self.body)
        self.assertEqual(result.markdown, "정책\n\n총 15페이지를 참고하세요.\n")
        self.assertEqual(result.pages_removed, len(numbers))
        self.assertEqual(result.repeats_removed, 0)
        self.assertEqual(self.sent, ["정책", "총 15페이지를 참고하세요."])

    def test_attributions_across_chunks_keep_first_spelling_and_each_new_value(self):
        intro = "작성자 : 김윤아\n\n발표자: 박준\n\n부서명: 물류팀\n\n[대외비]"
        body = "\n\n".join(f"주문 번호 A_{i} · 수량 {i}개" for i in range(58))
        end = "작성자: 주성호\n\n발표자: 김윤아\n\n부서명: 영업팀"
        source = (
            f"{intro}\n\n{body}\n\n작성자: 김윤아\n\n**발표자**： 박준\n\n부 서 명 : 물류팀\n\n"
            f"[대외비]\n\n{end}\n"
        )
        result = organize(source, self.body)
        self.assertEqual(result.markdown, f"{intro}\n\n{body}\n\n{end}\n")
        self.assertEqual(result.repeats_removed, 4)
        self.assertEqual(result.chunks, 3)
        self.assertEqual(self.sent, body.split("\n\n"))

    def test_slide_numbers_at_matching_margin_and_repeated_banners_only(self):
        source = "\n\n".join(
            f"# 슬라이드 {n} · 현황\n\n월간 물류 현황 보고\n\n## 왼쪽\n\n출고 {n}건\n\n"
            f"## 오른쪽\n\n확인 후 출고하세요.\n\n## 공통\n\n물류운영팀\n\n{n}"
            for n in (1, 2, 4)
        ) + "\n"
        result = organize(source, self.body)
        self.assertEqual(result.pages_removed, 3)
        self.assertEqual(result.repeats_removed, 4)
        self.assertEqual(result.markdown.count("월간 물류 현황 보고"), 1)
        self.assertEqual(result.markdown.count("물류운영팀"), 1)
        self.assertEqual(result.markdown.count("## 공통"), 1)
        self.assertEqual(result.markdown.count("확인 후 출고하세요."), 3)
        self.assertEqual(result.markdown.count("## 왼쪽"), 3)
        self.assertEqual(result.markdown.count("## 오른쪽"), 3)
        for n in (1, 2, 4):
            self.assertIn(f"# 슬라이드 {n} · 현황", result.markdown)
            self.assertIn(f"출고 {n}건", result.markdown)
        self.assertNotIn("\n\n\n", result.markdown)
        self.assertEqual(organize(result.markdown, self.body).markdown, result.markdown)

    def test_combined_footer_and_word_pagination(self):
        source = (
            "기준 1\n\n작성자: 한영 · 1 / 3\n\n기준 2\n\n작성자: 한영 · 2 / 3\n\n"
            "기준 3\n\n작성자: 한영 · 3 / 3\n"
        )
        result = organize(source, self.body)
        self.assertEqual(result.markdown, "기준 1\n\n작성자: 한영\n\n기준 2\n\n기준 3\n")
        self.assertEqual((result.pages_removed, result.repeats_removed), (3, 2))
        source = "A\n\n물류팀 | Page 1 of 2\n\nB\n\n물류팀 | Page 2 of 2\n"
        self.assertEqual(organize(source, self.body).markdown, "A\n\n물류팀\n\nB\n")

    def test_separate_caption_and_name_followed_by_another_speaker(self):
        source = (
            "발표자\n\n박준서\n\n담당 부서 : 시스템운영팀\n\n검수 규정 1\n\n"
            "발표자\n\n박준서\n\n담당부서: 시스템운영팀\n\n검수 규정 2\n\n"
            "발표자: 윤하진\n\n검수 규정 3\n\n발표자\n\n윤하진\n"
        )
        result = organize(source, self.body)
        self.assertEqual(result.markdown, (
            "발표자\n\n박준서\n\n담당 부서 : 시스템운영팀\n\n검수 규정 1\n\n검수 규정 2\n\n"
            "발표자: 윤하진\n\n검수 규정 3\n"
        ))
        self.assertEqual(result.repeats_removed, 3)
        self.assertEqual(self.sent, ["검수 규정 1", "검수 규정 2", "검수 규정 3"])

    def test_page_number_after_department_and_company_banner(self):
        source = "첫 장\n\n전략기획실\n\n1\n\n둘째 장\n\n전략기획실\n\n2\n"
        result = organize(source, self.body)
        self.assertEqual(result.markdown, "첫 장\n\n전략기획실\n\n둘째 장\n")
        self.assertEqual((result.pages_removed, result.repeats_removed), (2, 1))
        source = "첫 장\n\n한빛물류 | Page 1\n\n둘째 장\n\n한빛물류 | Page 2\n"
        result = organize(source, self.body)
        self.assertEqual(result.markdown, "첫 장\n\n한빛물류\n\n둘째 장\n")
        self.assertEqual((result.pages_removed, result.repeats_removed), (2, 1))

    def test_page_reference_and_ordinary_repeated_instructions_are_kept(self):
        source = (
            "참고 항목 - Page 3\n\n제출 양식을 확인하세요.\n\n담당자는 출고팀과 협의합니다.\n\n"
            "제출 양식을 확인하세요.\n\n담당자는 출고팀과 협의합니다.\n\n모델 P123에는 1/2 부품을 사용합니다.\n"
        )
        self.assertEqual(organize(source, self.body).markdown, source)

    def test_protected_structures_and_ambiguous_numbers_are_untouched(self):
        source = (
            "---\n작성자: 이수\n작성자: 이수\n---\n\n"
            "# 슬라이드 1 · 단가\n\n수량 1\n\n1/4\n\n2/4\n\n2026\n\n2026-12-30\n\n"
            "10페이지 참조\n\n- 1.5\n\n- 작성자: 이수\n- 작성자: 이수\n"
            "> Page 8\n\n    Page 7\n\n"
            "| 작성자 | 페이지 |\n| --- | --- |\n| 김가람 | Page 1 |\n| 김가람 | Page 1 |\n\n"
            "작성자 | Page 2\n--- | ---\n작성자 | Page 2\n작성자 | Page 2\n\n"
            "<table>\n<tr><td><table>\nPage 3\n</table>\nPage 4\n</td></tr>\n</table>\n\n"
            "~~~md\n페이지 1\n작성자: 이수\n작성자: 이수\n~~~\n\n"
            "물류팀에서 확인합니다.\n\n물류팀에서 확인합니다.\n\n"
            "# 슬라이드 2 · 수량\n\n1\n\n2\n\n수량 2\n\n# 슬라이드 3 · 비율\n\n3/4\n"
        )
        result = organize(source, self.body)
        self.assertEqual(result.markdown, source)
        self.assertEqual((result.pages_removed, result.repeats_removed), (0, 0))

    def test_repetitions_never_join_sentences_across_page_boundaries(self):
        source = "배송 중 발생하는\n\nPage 1\n\n사고 등\n\nPage 2\n"
        result = organize(source, lambda rows, _: {"1": "본문", "2": "연결"})
        self.assertEqual(result.markdown, "배송 중 발생하는\n\n사고 등\n")

    def test_no_model_calls_for_repeated_metadata_only_and_no_empty_result(self):
        model = Mock(side_effect=AssertionError("nothing to classify"))
        source = "작성자: 이수\n\nPage 1\n\n작성자: 이수\n\nPage 2\n"
        result = organize(source, model)
        self.assertEqual(result.markdown, "작성자: 이수\n")
        self.assertEqual(result.chunks, 0)
        self.assertEqual(organize("Page 1\n", model).markdown, "Page 1\n")
        model.assert_not_called()
