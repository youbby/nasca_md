# Office 문서를 로컬에서 Markdown으로 변환하기

Windows에서 폴더를 선택하면 **모든 하위 폴더의 DOC, DOCX, PPT, PPTX**를 찾아 목록으로 보여 줍니다. 선택한 문서만 데스크톱 Word나 PowerPoint에서 읽기 전용으로 열고, 입력 폴더 안의 `output`에 UTF-8 Markdown으로 저장합니다. 저장 직후 바이트가 일치하는지 다시 읽어 확인합니다.

이번 사내 PoC의 범위는 파일 검색부터 Markdown 저장 및 검증까지입니다. 메모리 사용을 줄이기 위해 문서를 하나씩 처리합니다. 변환 프로그램은 외부 서버, watsonx, AI 에이전트, LLM, 임베딩 모델을 호출하지 않습니다.

실제 NASCA 보호 문서와 사내 8GB PC에서의 동작은 별도 검증이 필요합니다. 조회, 추출, 저장이 허용된 문서와 경로만 사용하세요. 성공 결과나 화면의 확인란은 권한을 부여하지 않습니다.

## 바로 실행하기

사내 Python 실행 도구에서 프로젝트 최상위의 **[run.py](run.py)** 를 선택하고 인자 없이 실행하세요. 가상환경 생성이나 활성화, 배치 파일 실행이 필요 없습니다. 터미널에서는 프로젝트 폴더에서 아래 한 줄로 같은 화면을 엽니다.

```powershell
python run.py
```

`run.py` 옆에 `nasca_md/` 폴더를 함께 두세요. 실행 시 패키지를 설치하거나 내려받지 않습니다. 화면에는 Tk가, Office 문서에는 `pywin32`와 해당 데스크톱 Office 앱이 필요합니다. **환경 정보**에서 설치 상태를 확인할 수 있습니다. 다른 PC에서 처음 실행한다면 [패키지 준비](#다른-pc에서-패키지-준비)를 참고하세요.

### 폴더 변환

1. 기본 탭인 **폴더 변환**에서 **입력 폴더 선택**을 누릅니다. 검색은 파일 이름, 경로, 크기 등 목록에 필요한 정보만 읽습니다.
2. 상대 경로를 클릭하거나 스페이스 키로 변환할 문서를 체크하세요. 처음에는 아무것도 선택되지 않습니다. **전체 선택**과 **선택 해제**도 사용할 수 있습니다. 긴 경로는 가로로 스크롤하세요.
3. PPT 좌우 배치를 이미지로도 확인하고 싶다면 임시 이미지 저장이 허용된 경우에만 **PPT 배치 OCR 보조**를 켜세요. 기본값은 꺼짐입니다.
4. **선택한 문서의 추출 및 저장이 허용됩니다**를 확인하고 **선택 N개 변환**을 누릅니다. 선택이나 OCR 설정을 바꾸면 다시 확인해야 합니다.
5. **output 열기**에서 결과를 확인하세요. 각 행의 상태 또는 저장 파일을 클릭하면 처리 단계와 중첩 표, 좌우 분할, OCR 확인 건수를 볼 수 있습니다.

| 입력 폴더 안의 선택 항목 | 처음 저장되는 경로 |
| --- | --- |
| `품질기준.doc` | `output\품질기준.md` |
| `본사\영업\비교.pptx` | `output\본사\영업\비교.md` |
| `지사\영업\비교.ppt` | `output\지사\영업\비교.md` |

- 입력 폴더 바로 아래의 `output`, Office 임시 파일(`~$`로 시작), 하위 폴더의 심볼릭 링크와 정션은 건너뜁니다. 접근할 수 없는 항목은 건수로 알립니다.
- 저장 위치에 같은 이름이 이미 있으면 `비교 (2).md`, `비교 (3).md`처럼 번호를 붙입니다. 원본과 기존 결과를 덮어쓰지 않습니다.
- **중지**를 누르면 검색을 취소하거나 진행 중인 문서까지 처리하고 멈춥니다. 파일 하나가 실패해도 다음 선택 항목을 계속 처리합니다. **실패만 선택**으로 재시도할 수 있습니다.
- 목록을 읽은 뒤 변경되거나 사라진 파일은 `CHANGED`로 표시됩니다. **새로고침**하면 선택을 해제하고 목록과 이력을 다시 읽습니다.

### 재변환 확인과 이력 지우기

같은 폴더에서 작업할 때는 **신규·변경만 선택**을 누르면 됩니다. 문서를 다시 열지 않고 상대 경로, 파일 크기, 마지막 수정 시각과 저장 결과의 존재 여부를 확인합니다. 새로고침 후 목록의 상태를 클릭하면 현재 원본과 변환 당시의 크기, 수정 시각, 이전 결과 경로를 볼 수 있습니다.

| 상태 | 판정 기준 | 신규·변경만 선택 |
| --- | --- | --- |
| 대기 | 기록이 없거나 이력을 직접 지움 | 포함 |
| 변환됨 | 저장 검증 당시와 크기 및 수정 시각이 같고 결과가 남아 있음 | 제외 |
| 기존 결과 | 처음 이력을 만들 때 같은 하위 폴더의 같은 이름 또는 번호가 붙은 MD가 원본과 같거나 더 최근 시각에 수정됨 | 제외 |
| 원본 변경 | 저장 이후 원본의 크기나 수정 시각이 달라짐 | 포함 |
| 결과 없음 | 이전 결과가 삭제되었거나 비어 있음 | 포함 |

**변환됨**이나 **기존 결과**까지 선택하면 작업 전 한 번 확인합니다. 기본값인 **아니요**는 해당 문서만 건너뛰고, **예**는 번호를 붙여 새로 저장합니다. **취소**를 누르면 전체 작업이 시작되지 않습니다. 이전 버전의 결과는 파일명과 시각으로 추정하므로 같은 이름의 다른 형식이 섞인 경우 결과를 확인하세요. 크기와 수정 시각이 모두 동일한 내용 변경도 자동으로 구분할 수 없습니다.

**이력 지우기**에서 **선택한 문서 이력 지우기** 또는 **현재 폴더 전체 이력 지우기**를 누르고 확인하세요. 원본과 MD는 모두 보존됩니다. 전체 삭제는 현재 입력 폴더를 기준으로 그 아래에서 처리한 문서에 적용됩니다. 삭제한 기록이 기존 MD로부터 다시 생기지 않도록 빈 이력 저장소는 유지합니다.

이력은 **폴더 변환**에만 적용합니다. 사용자별 `%LOCALAPPDATA%\nasca_md\history`에 입력 폴더별 SQLite 파일을 둡니다. 폴더와 상대 경로는 해시로 구분하며 문서 본문과 파일명 원문은 기록하지 않습니다. 개별 파일 점검, 직접 지정한 다른 저장 경로, 다른 PC의 이력은 공유하지 않습니다.

### 중첩 표와 PPT 좌우 분할

- **Word**는 [표 안의 표](https://learn.microsoft.com/en-us/office/vba/api/word.table.tables)를 [중첩 단계](https://learn.microsoft.com/en-us/office/vba/api/word.table.nestinglevel)별로 읽습니다. 바깥 셀의 앞 문장, 내부 표, 뒤 문장 순서를 유지합니다. 일반 표에는 Markdown 표 문법을, 내부 표가 있는 경우 해당 표 전체에는 중첩 HTML `<table>`을 사용합니다. HTML 표시를 제한하는 뷰어에서는 소스가 보일 수 있습니다.
- **PowerPoint**는 제목과 공통 문구, 도형·표의 위치 및 [텍스트 경계](https://learn.microsoft.com/en-us/office/vba/api/powerpoint.textrange.boundwidth)를 이용해 읽는 순서를 정합니다. 좌우 영역이 확인되면 `## 왼쪽` 다음에 `## 오른쪽`을 쓰고 각 영역은 위에서 아래로 읽습니다. 뒤에 오는 공통 구역은 `## 공통`으로 표시합니다. 다른 표의 한 셀에 완전히 들어가는 작은 표는 셀 안에 넣고, 경계가 모호하면 별도 표로 둡니다.
- **선택 사항인 PPT 배치 OCR**은 본문 객체가 두 개 이상인 표시 슬라이드를 [PowerPoint로 PNG 내보내기](https://learn.microsoft.com/en-us/office/vba/api/powerpoint.slide.export)한 뒤 Windows OCR의 단어 좌표로 열 사이의 여백을 확인합니다. 분할 판정 후 본문은 Office 객체에서 가져옵니다. 이미지로만 만든 슬라이드의 글이나 표를 복원하지 않습니다. 3단, 겹친 도형, 복잡한 병합 표는 원본과 대조하세요.
- 이 옵션은 저장 폴더의 `.slide-…` 임시 폴더에 슬라이드 이미지를 한 장씩 씁니다. 처리 후 삭제하며 작업 프로세스 시간 초과 시에도 상위 프로세스가 정리를 시도합니다. 앱 강제 종료나 삭제 차단 시 임시 파일이 남을 수 있습니다. Office의 문서 접근 권한 확인을 통과한 뒤에만 이미지를 만듭니다.
- **완료 · 좌표**는 OCR 보조만 중단되고 Markdown이 정상 저장된 경우입니다. 임시 폴더 준비, PNG 내보내기 또는 Windows OCR에서 오류가 나면 해당 문서에서 더 이상 이미지를 만들지 않고 PowerPoint 좌표로 판별합니다. 상태를 클릭하면 실패 단계와 확인 가능한 오류 번호가 보입니다. 본문을 읽지 못하거나 임시 파일 삭제에 실패한 경우는 중단합니다.

### 개별 파일 점검

**개별 파일 점검** 탭에서는 문서 한 개의 진단, 미리보기, 저장 위치 선택을 지원합니다. XLSX와 PNG, JPG, JPEG는 이 탭 또는 명령줄에서 처리할 수 있습니다.

1. **파일 선택**에서 조회가 허용된 문서나 이미지를 엽니다. 로컬에 `examples/`가 있으면 **예제 선택**도 표시됩니다.
2. **조회 점검**을 누릅니다. 이 과정에서도 본문을 메모리에서 읽습니다. 화면과 진단 결과에는 본문 대신 글자 수와 구조가 표시됩니다.
3. 예제처럼 추출과 저장이 승인된 파일은 확인란을 체크한 뒤 **미리보기**를 누릅니다. **추출 원문**에서 텍스트를, **Markdown**에서 변환된 소스를 볼 수 있습니다. 원래 Office 화면을 재현하지는 않습니다.
4. **Markdown 저장**에서 승인된 폴더와 새 `.md` 파일명을 지정합니다. 다음 단계의 읽기 예제에서는 `sample.docx`의 결과를 `examples/word.md`로 저장합니다. 기존 파일은 덮어쓰지 않습니다. 저장 후 같은 사용자로 다시 읽어 UTF-8 바이트가 일치하는지 확인합니다.
5. 필요하면 **진단 JSON 저장**을 사용합니다. 확인란을 해제하거나 **지우기**를 누르면 직전 미리보기가 화면에서 사라집니다.

## 저장한 Markdown을 후속 Python 프로그램에서 읽기

변환기는 저장 직후 같은 프로세스에서 생성한 내용과 디스크에서 다시 읽은 바이트를 비교합니다. 실제 후속 프로그램에서 사용할 수 있는지 확인하려면 **해당 프로그램을 실행하는 Python 환경과 계정**에서 [read_md.py](read_md.py)를 실행하세요. Python 표준 라이브러리만 사용합니다.

```powershell
python .\read_md.py .\examples\word.md
```

성공하면 `{"ok": true, "python": "3.14.6", "code": "OK", "characters": 155, "lines": 15}`처럼 결과가 나옵니다. 본문과 경로는 출력하지 않습니다. 종료 코드는 성공 시 0, 읽기 실패 시 1입니다. 글자 수에는 제목 기호, 표 구분선, 줄바꿈 등 Markdown 문법도 포함됩니다.

실제 처리 코드에서는 `read_md.py`를 같은 폴더에 두고 아래처럼 호출합니다. 반환값은 Python 문자열입니다.

```python
from read_md import read_markdown

markdown = read_markdown("examples/word.md")
```

`ACCESS_DENIED`는 읽기 거부, `INVALID_UTF8`은 UTF-8 디코딩 실패, `EMPTY`는 공백뿐인 파일, `NUL_IN_TEXT`는 널 문자가 있는 경우입니다. 오류가 나면 다른 경로로 내용을 가져오지 않습니다. 성공은 해당 Python이 그 시점에 텍스트를 읽었다는 의미입니다. DRM 적용 여부와 내용의 완전성은 이 독립 검사만으로 판정할 수 없습니다.

## 사내 검증 순서

우선 승인된 시험본으로 아래 기능을 한 가지씩 확인하세요.

| 점검 항목 | 확인할 결과 |
| --- | --- |
| 폴더 검색 | 하위 폴더의 네 가지 형식만 표시되고 `output`과 `~$` 임시 파일은 제외됨 |
| 선택 변환 | 서로 다른 폴더의 동명 문서 중 선택한 쪽만 저장되고, 다시 실행하면 기존 결과가 유지됨 |
| 중복과 이력 | 새로고침 후 변경되지 않은 문서는 건너뛰고 재변환을 승인하면 번호가 붙음. 이력을 지워도 MD는 그대로 남음 |
| Word 중첩 표 | 내부 표의 숫자, 단위, 셀 전후 문장이 원래 순서로 한 번씩 표시됨 |
| PPT 좌우 판별 | 비교 슬라이드에서 왼쪽 제목과 수치가 오른쪽 제목보다 먼저 나오고 단일 열에는 좌우 제목이 붙지 않음 |
| OCR 보조 | 허용된 시험본에서 옵션을 켠 결과와 끈 결과의 텍스트를 대조하고 이미지 삭제를 확인함 |
| 오류 처리 | 접근 거부 문서의 본문은 저장되지 않고 나머지 선택 문서의 결과를 확인할 수 있음 |

아래는 로컬에서 만든 회귀 테스트용 예제의 기준값입니다. 사내에서는 일반 시험본으로 Office 연결을 확인한 뒤 보안 담당 부서가 승인한 **동일 내용의 NASCA 시험본**과 결과를 비교하세요.

| 시험 파일 | 이 PC의 조회 결과 | 변환 결과 파일명 |
| --- | --- | --- |
| `sample.docx` | 본문 93자, 제목 2개, 문단 4개, 표 1개 | `word.md` |
| `sample.xlsx` | 기본 옵션 38자, 표시 시트 2개, 표 2개, 표시 셀 13개 | `excel.md` |
| `sample.pptx` | 본문 46자, 표시 슬라이드 2개, 표 1개, 그룹 도형 포함 | `powerpoint.md` |
| `sample.png` | 한국어 OCR 2줄, 20자 | `ocr.md` |

- 두 파일의 진단 결과에서 `completed`와 `counts`를 비교하세요. 동일한 수치만으로 문구까지 같다고 판단할 수 없습니다. 승인을 받은 경우 미리보기로 원문과 대조하세요.
- 일반 예제도 실패하면 Office 설치, 로그인, 사용 중인 창, 파일 상태부터 확인하세요. 보호 문서에서만 중단되면 실패 단계와 오류 번호를 보안 담당자에게 전달해 COM 사용 및 저장 위치 허용 여부, 공식 API나 프로그램 등록 가능성을 확인하세요.
- `write`가 완료되고 `verify`까지 성공하면 이 실행 환경에서 쓴 내용을 즉시 다시 읽을 수 있었다는 뜻입니다. 다른 계정의 접근 가능 여부, 저장 매체에서의 암호화 상태, 외부 반출 허용 여부는 판정하지 않습니다.

## 진단 결과 읽기

`ok`는 요청한 작업의 성공 여부입니다. `probe`의 성공에는 파일 저장이 포함되지 않습니다. `completed`는 완료된 단계이고, 실패한 경우 `stage`와 `code`가 중단 지점을 알려 줍니다. 오류 문장에 문서 내용이 포함될 수 있어 COM 원문 대신 숫자 코드와 정해진 안내문을 남깁니다.

| 중단 위치 또는 코드 | 확인할 내용 |
| --- | --- |
| `validate` | 지원 확장자, 입력 파일 존재 여부, 새 출력 이름, 승인 확인 |
| `start` / `connect` / `BUSY` | 같은 Python으로 작업 프로세스 실행 가능 여부, 패키지, 데스크톱 Office의 COM 등록, 로그인, 해당 앱의 다른 창 |
| `open` / `check` | 읽기 전용 열기, 보호된 보기, Office 권한 제한, 사내 문서 접근 정책 |
| `read` / `NO_TEXT` | 텍스트 객체 접근 가능 여부, 이미지로만 이루어진 문서 또는 빈 문서인지 확인 |
| `ACCESS_DENIED` | 해당 단계에서 접근이 거부됨. 오류 번호만으로 NASCA가 원인인지 확정할 수 없음 |
| `TIMEOUT` | 개별 파일 기본 120초, 폴더 변환 파일당 300초, 배치 OCR 옵션 사용 시 파일당 600초 대기 초과. 작업용 Python 프로세스만 종료하며 남은 Office 창이나 인증 안내는 직접 확인 |
| `write` / `EXISTS` | 저장 권한, 기존 파일과 이름 충돌, 디스크 상태, 저장 정책 |
| `verify` / `MISMATCH` | 쓰기는 완료됐으나 다시 읽지 못했거나 내용이 다름. 생성된 파일은 보존됨 |
| `MISSING_DEPENDENCY` / `OCR_DEPENDENCY` | **환경 정보**에서 실제 실행 중인 Python의 `pywin32` 및 OCR 패키지를 확인하고 [패키지 준비](#다른-pc에서-패키지-준비)를 참고 |
| `SKIPPED` | 기존 결과가 있어 다시 변환하지 않은 문서. 재변환하려면 선택 후 확인창에서 **예**를 선택 |
| `OCR_CLEANUP` | 저장 위치의 임시 PNG나 폴더를 삭제하지 못함. 임시 파일 상태를 확인 |
| `CHANGED` / `OUTPUT_LINK` | 원본 변경 여부와 출력 위치에 연결된 폴더가 있는지 확인 |
| `LIMIT` / `TABLE_LAYOUT` / `REVISIONS` | 문서 크기 제한, 셀 위치를 확정할 수 없는 표, 미확정 변경 내용으로 중단. 부분 결과를 저장하지 않음 |

### 권한 정보의 한계

[Office Permission.Enabled](https://learn.microsoft.com/en-us/office/vba/api/office.permission.enabled)는 Office 자체 권한 제한을 나타냅니다. 이 값이 참이면 처리를 중단합니다. 이 PC에서는 직접 생성한 예제 3종에서도 Office의 `Permission` 객체 조회가 `0x80004005`로 실패했습니다. 이 경우에 한해 `office_irm=unavailable`과 경고를 표시하고, 이미 허용된 사용 범위에서 Office의 본문 객체 조회를 시험합니다. 명시적 접근 거부, 보호된 보기, 읽기 전용 미확인 시에는 중단합니다. `not_enabled`도 NASCA 승인을 의미하지 않습니다.

- NASCA 암호 분석, 보호 해제, 원본 바이너리 파싱, 화면 캡처, 클립보드 자동화, 우회 재시도를 하지 않습니다. Office 본문 조회가 거부되면 중단하며 이미지를 이용해 본문을 복원하지 않습니다.
- 진단 JSON에는 입력·출력 경로, 문서명, 시트명, 본문, 수식 문자열을 담지 않습니다. 형식, 엔진, 버전, 글자 수, 구조 통계, 처리 단계, 경고와 오류 번호는 포함됩니다. 공유 전 사내 기준을 확인하세요.
- 변환 코드는 별도 서버로 내용을 보내지 않습니다. Office와 보안 에이전트의 자체 통신, 임시 파일, 최근 기록 및 명령줄 기록은 이 도구의 통제 범위 밖입니다. 경로 노출이 우려되면 GUI를 사용하세요.
- [매크로 보안 설정](https://learn.microsoft.com/en-us/office/vba/api/office.msoautomationsecurity)을 문서를 여는 동안 `ForceDisable`로 지정하고 기존 값으로 돌립니다. Excel의 외부 통합 문서 링크는 업데이트하지 않습니다. 이 처리는 악성 파일 격리 기능이 아닙니다. [Excel 4.0 매크로 예외](https://learn.microsoft.com/en-us/office/vba/api/excel.application.automationsecurity)도 있으므로 출처가 확인된 시험 문서를 사용하세요.

## 지원 범위

| 형식 | 읽는 정보와 제한 |
| --- | --- |
| [Word DOC / DOCX](https://learn.microsoft.com/en-us/office/vba/api/word.documents.open) | 기본 제목 스타일, 개요 제목, 본문, 목록, 본문 순서의 표. [숨김 텍스트](https://learn.microsoft.com/en-us/office/vba/api/word.textretrievalmode.includehiddentext), 필드 코드, 머리글·바닥글, 주석, 삽입 그림과 별도 도형은 제외 |
| [Excel XLSX](https://learn.microsoft.com/en-us/office/vba/api/excel.workbooks.open) | 보이는 시트와 [표시 셀](https://learn.microsoft.com/en-us/office/vba/api/excel.xlcelltype)의 [서식 적용 문자열](https://learn.microsoft.com/en-us/office/vba/api/excel.range.text). 시트당 하나의 표로 구성. 열이 좁으면 `###`가 표시될 수 있음. 수식은 명시적으로 선택할 때만 표시하며 보호 시트와 빈 표시값은 제외 |
| [PowerPoint PPT / PPTX](https://learn.microsoft.com/en-us/office/vba/api/powerpoint.presentations.open) | 슬라이드 번호와 제목, 텍스트, 목록, 그룹 도형, 표. 좌우 배치를 구분하고 나머지는 위에서 아래로, 같은 높이는 왼쪽부터 읽음. [숨긴 슬라이드](https://learn.microsoft.com/en-us/office/vba/api/powerpoint.slideshowtransition.hidden), 발표자 노트, 그림·차트 내부 내용은 제외 |
| PNG / JPG / JPEG | 별도로 선택한 허용 이미지 한 장만 [Windows OCR](https://learn.microsoft.com/en-us/uwp/api/windows.media.ocr.ocrengine)로 로컬 인식. 기본 언어 `ko`. 숫자와 띄어쓰기 수동 검토 필요. 표·다단 레이아웃은 복원하지 않음 |

일반 Markdown 표는 첫 줄을 헤더로 사용합니다. 복잡한 병합 셀, 서식과 도형 배치는 원본과 다를 수 있습니다. PDF 전용 인터페이스, XLS, DOCM, PPTM, XLSM, NASCA 공식 API 연동은 이번 PoC에 포함하지 않았습니다.

PoC는 본문 200만 자, 표 합계 25,000칸, 표 너비 256열, 중첩 깊이 16단계, Word 문단 12,000개, 이미지 2,500만 화소를 상한으로 둡니다. Excel은 서식만 있는 셀도 사용 범위에 포함될 수 있습니다. 제한을 넘으면 잘린 결과를 저장하지 않고 중단합니다.

## 명령줄에서 실행

인자 없이 실행하면 GUI가 열립니다. 파일 경로는 현재 작업 폴더를 기준으로 지정합니다. 아래 예제 파일은 [개발 및 회귀 테스트](#개발-및-회귀-테스트)에서 생성할 수 있습니다.

```powershell
python run.py doctor
python run.py probe '.\examples\sample.docx' --json
python run.py probe '.\examples\sample.pptx' --report '.\slides-check.json'
python run.py convert '.\examples\sample.docx' --approved -o '.\word-test.md'
python run.py convert '.\examples\sample.pptx' --approved --layout-ocr --lang ko -o '.\slides-test.md'
python run.py convert '.\examples\sample.xlsx' --approved --formulas -o '.\sheet-test.md'
python run.py convert '.\examples\sample.png' --approved --lang ko -o '.\ocr-test.md'
```

`--layout-ocr`는 임시 이미지 저장이 허용된 PPT, PPTX 변환에만 지정하세요. `doctor`는 설치 정보만 확인하며 문서를 열지 않습니다. `probe`와 `convert`는 한 번에 한 파일만 받습니다. `--timeout 240`으로 대기 시간을 초 단위로 지정할 수 있습니다. `--report`는 새 JSON 파일을 만듭니다. 종료 코드는 `0` 성공, `1` 작업 실패, `2` 인자 오류, `3` 별도 진단 파일 저장 실패입니다.

## 다른 PC에서 패키지 준비

사내 Python에 필요한 패키지가 이미 있다면 바로 `run.py`를 실행하세요. 문서 처리 시 시간 제한과 Office 작업 격리를 위해 **같은 Python으로 `run.py --worker`를 실행하는 하위 프로세스**가 필요합니다. 문서 경로는 이 프로세스의 명령줄에 넣지 않습니다.

- **Office와 OCR의 실행 패키지는 [requirements.txt](requirements.txt) 하나로 설치합니다.** Windows에서 이 목록을 설치하면 Office용 `pywin32`와 Python 3.11 이상에서 사용할 수 있는 [Windows OCR용 winrt](https://pypi.org/project/winrt-runtime/4.2.1/) 패키지가 함께 준비됩니다. 기본 문서 변환은 `pywin32`만 있어도 동작합니다. OCR을 쓰려면 해당 언어의 Windows OCR 구성 요소도 필요합니다.
- **사내 관리 환경**에서는 해당 Python 버전에 맞는 패키지를 승인된 경로로 준비하세요. 직접 설치할 수 없다면 담당자에게 `requirements.txt` 한 개를 전달하세요. `requirements-dev.txt`는 개발용이므로 실행할 때 필요하지 않습니다.
- **오프라인 준비**는 Windows용 CPython 3.14 x64와 pip, 같은 `requirements.txt`에 맞는 승인된 `wheelhouse/`가 있을 때만 사용합니다. [setup_offline.py](setup_offline.py)를 한 번 실행하면 로컬 휠의 해시를 검증하고 `vendor/cp314-win_amd64/`에 패키지를 둡니다. 시스템 Python의 설치 폴더는 변경하지 않습니다. 이미 준비한 `vendor/`를 같은 환경으로 옮길 때는 `run.py`와 같은 폴더에 두세요.

Git 저장소에는 `vendor/`, `wheelhouse/`, `examples/`가 포함되지 않습니다. 기존 `run.cmd`와 `setup_offline.cmd`는 각각 같은 이름의 Python 파일을 실행하는 선택 사항입니다.

## 개발 및 회귀 테스트

기본 테스트는 예제 파일 없이 실행할 수 있습니다. `NASCA_MD_LIVE=1`로 통합 테스트를 실행하려면 [위 표](#사내-검증-순서)의 원본 4개와 내용을 검토한 비교용 Markdown 4개를 표에 적힌 이름으로 `examples/`에 준비하세요. 원본은 `requirements-dev.txt`의 개발 패키지와 맑은 고딕 글꼴을 준비한 뒤 `python tools/make_samples.py`로 생성할 수 있습니다.

```powershell
python -m unittest discover -s tests -v

$env:NASCA_MD_LIVE = '1'
python -m unittest discover -s tests -v
Remove-Item Env:\NASCA_MD_LIVE
```

기본 테스트는 모의 Office 객체와 임시 파일을 사용하며 별도 Python 프로세스의 Markdown 읽기도 검사합니다. `NASCA_MD_LIVE=1`은 추가로 예제만 실제 Office와 한국어 OCR으로 읽고 저장 결과와 원본 보존, GUI의 하위 폴더 선택 변환과 미리보기·저장·초기화를 확인합니다. Office 언어, 지역 설정, OCR 버전에 따라 예제 출력이 다를 수 있습니다.

폴더 검색과 선택 변환은 `nasca_md/batch.py`, 변환 이력은 `history.py`, 화면은 `folder_gui.py`와 `gui.py`에서 처리합니다. `office.py`는 Office 연결과 열기 옵션, `readers.py`는 Word와 Excel, `powerpoint.py`와 `layout.py`는 슬라이드 구조와 읽기 순서, `markdown.py`는 출력 형식, `service.py`는 작업 격리와 저장 검증을 담당합니다.
