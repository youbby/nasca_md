# Office 문서를 Markdown으로 변환하고 로컬 LLM으로 정리하기

선택한 DOC, DOCX, PPT, PPTX를 Word 또는 PowerPoint에서 읽기 전용으로 열어 Markdown 원문을 만듭니다. 원문을 저장하고 다시 읽어 검증한 뒤, 이 PC의 로컬 모델로 제목·문단·목록을 정리합니다. 입력 폴더 아래의 상대 경로는 유지합니다.

| 입력 폴더에서 선택 | 변환 원문 | 정리본 |
| --- | --- | --- |
| `품질기준.doc` | `output\raw\품질기준.md` | `output\품질기준.md` |
| `본사\영업\비교.pptx` | `output\raw\본사\영업\비교.md` | `output\본사\영업\비교.md` |
| `지사\영업\비교.ppt` | `output\raw\지사\영업\비교.md` | `output\지사\영업\비교.md` |

**문구와 순서를 보존합니다.** 모델은 줄별 역할을 결정하고, Python이 원문의 문장·수치·표로 정리본을 작성합니다. 모델이 생성한 문장을 본문에 넣거나 내용을 요약하지 않습니다. 외부 LLM, watsonx, AI 에이전트, 임베딩 모델은 사용하지 않습니다.

실제 NASCA 보호 문서와 사내 8GB PC에서의 동작은 별도 검증이 필요합니다. 조회, 추출, 저장이 허용된 문서와 경로만 사용하세요. 성공 결과나 화면의 확인란은 권한을 부여하지 않습니다.

## 바로 실행하기

사내 Python 실행 도구에서 프로젝트 최상위의 **[run.py](run.py)** 를 선택하고 인자 없이 실행하세요. 가상환경 생성이나 활성화, 배치 파일 실행이 필요 없습니다. 터미널에서는 프로젝트 폴더에서 아래 한 줄로 같은 화면을 엽니다.

```powershell
python run.py
```

`run.py` 옆에 `nasca_md/` 폴더를 함께 두세요. 실행 시 패키지를 설치하거나 내려받지 않습니다. 화면에는 Tk가, Office 문서에는 `pywin32`와 해당 데스크톱 Office 앱이 필요합니다. **환경 정보**에서 설치 상태를 확인할 수 있습니다. 다른 PC에서 처음 실행한다면 [패키지 준비](#다른-pc에서-패키지-준비)를 참고하세요.

## 사내 PC에서 오프라인으로 실행하기

**복사용 폴더를 받았다면** `dist\nasca_md` 전체를 승인된 위치에 복사하세요. 예를 들어 `D:\nasca_md`에 옮겼다면 그 안의 `run.py`를 실행합니다. 복사용 폴더의 `vendor`는 Windows용 CPython 3.14 x64 기준입니다. 이 구성은 가상환경, pip 설치, 별도 Ollama 설치나 인터넷 연결이 필요 없습니다. PC에는 해당 Python과 Tk, 데스크톱 Word·PowerPoint, 선택한 언어의 Windows OCR 구성 요소가 필요합니다. OCR을 쓰지 않으면 언어 팩은 없어도 됩니다.

1. 사내 정책에서 허용하는 경로에 `run.py`, `nasca_md`, `vendor`, `llm`을 함께 둡니다. Python의 자식 프로세스와 로컬 실행 파일이 허용돼야 합니다.
2. **폴더 변환 → 모델 확인**으로 설치된 로컬 생성 모델을 확인합니다. 기본 모델은 `qwen3:4b`입니다. 다른 모델로 복사용 폴더를 준비했다면 `llm\model.txt`에 기록된 해당 모델을 기본으로 선택합니다.
3. **환경 정보**에서 Office와 OCR 설치 상태를 확인합니다. 먼저 내용이 알려진 일반 시험 문서로 원문과 정리본을 대조하세요.
4. 사내 PC에서 PowerShell을 사용할 수 있으면 아래 명령으로도 확인할 수 있습니다. `models --test`는 프로그램에 내장된 짧은 시험 문장만 처리합니다.

```powershell
python run.py doctor
python run.py models
python run.py models --test qwen3:4b
```

**이미 Ollama를 설치한 PC**에서는 `llm` 폴더 없이 실행할 수 있습니다. Ollama가 같은 PC의 `127.0.0.1:11434`에서 실행 중이어야 합니다. 별도의 Python용 Ollama 패키지는 필요 없습니다. [Ollama 오프라인 설정](https://docs.ollama.com/faq)을 참고해 클라우드 기능을 끄려면 Ollama 프로세스를 시작하기 전에 `OLLAMA_NO_CLOUD=1`을 적용하세요.

### 모델 다운로드와 반입 폴더 준비

인터넷 사용이 허용된 **준비 PC**에서만 진행합니다. 이미 설치한 모델은 `ollama list`로 확인하고 다시 받을 필요가 없습니다.

1. [Windows용 Ollama](https://ollama.com/download/windows)를 설치하고 실행합니다.
2. PowerShell에서 [Qwen3 4B](https://ollama.com/library/qwen3:4b) 모델을 [다운로드](https://docs.ollama.com/cli)합니다. 모델 파일은 약 2.5GB입니다.

```powershell
ollama pull qwen3:4b
ollama list
```

3. 소스 저장소에서 Windows용 CPython 3.14 x64와 pip를 사용해 아래 명령으로 준비합니다. 승인된 휠이 `wheelhouse`에 이미 있으면 첫 줄은 생략합니다.

```powershell
python -m pip download --only-binary=:all: --require-hashes -r requirements.txt -d wheelhouse
python tools\prepare_offline.py
```

준비 도구는 로컬 휠의 해시를 검증해 패키지를 `vendor`에 넣습니다. 설치된 Ollama의 CPU 실행 파일·라이브러리와 지정한 모델 하나의 구성·가중치를 복사하고 해시와 모델 인식을 확인합니다. 기존 폴더를 덮어쓰지 않습니다. 새 경로는 `--dest`, 다른 설치 위치는 `--ollama`와 `--models`로 지정하세요. ZIP, 문서, 이력, 예제, 사용자별 Ollama 키·설정은 복사하지 않습니다. `dist`, `llm`, `vendor`, `wheelhouse`는 Git에서 제외됩니다.

8GB PC에서는 한 번에 문서 한 개, 모델 한 개를 CPU로 처리합니다. 메모리가 부족하면 준비 PC에서 [Qwen3 1.7B](https://ollama.com/library/qwen3:1.7b)를 받아 별도 폴더를 준비할 수 있습니다. 작은 모델의 분류 결과는 시험 문서로 다시 확인하세요.

```powershell
ollama pull qwen3:1.7b
python tools\prepare_offline.py --model qwen3:1.7b --dest dist\nasca_md_small
```

`llm` 폴더가 있으면 프로그램은 그 안의 Ollama를 이 PC의 임시 루프백 포트에서 사용하고 작업 후 종료합니다. 이때 클라우드 기능은 끕니다. 모델을 자동으로 받지 않습니다. 사내에서 실행 파일 사용이 제한되면 **로컬 LLM 정리**를 해제하고 변환 원문만 만들 수 있습니다. 다른 Python 버전에는 [해당 버전의 패키지](#다른-pc에서-패키지-준비)를 준비하세요.

## 사용 방법

### 폴더 변환

1. 기본 탭인 **폴더 변환**에서 **입력 폴더 선택**을 누릅니다. 검색은 파일 이름, 경로, 크기 등 목록에 필요한 정보만 읽습니다.
2. 상대 경로를 클릭하거나 스페이스 키로 변환할 문서를 체크하세요. 처음에는 아무것도 선택되지 않습니다. **전체 선택**과 **선택 해제**도 사용할 수 있습니다. 긴 경로는 가로로 스크롤하세요.
3. PPT 좌우 배치를 이미지로도 확인하고 싶다면 임시 이미지 저장이 허용된 경우에만 **PPT 배치 OCR 보조**를 켜세요. 기본값은 꺼짐입니다.
4. 기본으로 켜진 **로컬 LLM 정리**와 모델을 확인합니다. 이 옵션을 끄면 `output\raw`에 원문만 저장합니다.
5. 선택한 문서의 처리가 허용되는지 확인하고 **선택 N개 변환**을 누릅니다. 문서나 모델, OCR 설정을 바꾸면 확인란이 초기화됩니다.
6. **저장 파일 열기 / 안내** 열을 누르면 정리본이 열립니다. 정리를 끄거나 정리만 실패했다면 변환 원문이 열립니다. **상태**에서 저장 경로, 정리 구간 수, 구조 변경 건수, 오류 원인을 확인합니다.

- 입력 폴더 바로 아래의 `output`, Office 임시 파일(`~$`로 시작), 하위 폴더의 심볼릭 링크와 정션은 건너뜁니다. 접근할 수 없는 항목은 건수로 알립니다.
- 저장 위치에 같은 이름이 이미 있으면 `비교 (2).md`, `비교 (3).md`처럼 번호를 붙입니다. 원본과 기존 결과를 덮어쓰지 않습니다.
- **중지**를 누르면 검색이나 모델 응답 대기를 중지합니다. 진행 중인 Office 추출은 안전하게 마치고 검증된 원문을 유지합니다. 파일 하나가 실패해도 다음 선택 항목을 계속 처리합니다. **실패만 선택**으로 재시도할 수 있습니다.
- 목록을 읽은 뒤 변경되거나 사라진 파일은 `CHANGED`로 표시됩니다. **새로고침**하면 선택을 해제하고 목록과 이력을 다시 읽습니다.

- `output\raw`는 원문 전용입니다. 입력 폴더 바로 아래 이름이 `raw`, `_raw`인 폴더의 정리본은 각각 `output\_raw`, `output\__raw`에 둡니다.

### 로컬 LLM 정리 방식

- 한 번에 최대 20줄씩 처리합니다. 한 구간의 입력 크기를 제한하고 긴 줄은 앞뒤 일부로 역할을 판단합니다. 저장할 때는 원래 줄 전체를 사용합니다.
- [구조화된 응답](https://docs.ollama.com/capabilities/structured-outputs)에서 번호별 제목, 절, 본문, 항목, 연결만 허용합니다. 제목과 목록 기호를 넣고 문장 중간에서 끊긴 줄은 이어 붙입니다. 기존 제목과 좌우 구분, 목록, Markdown 표, 중첩 HTML 표, 코드 블록은 유지합니다.
- 정리할 일반 본문이 없거나 변경할 구조가 없으면 두 파일의 내용이 같을 수 있습니다. 소제목이나 문장 연결 판단에는 오류가 있을 수 있으므로 변환 원문과 비교하세요.
- 모델이 없거나 응답이 누락·중단되면 부분 정리본은 만들지 않습니다. **실패만 선택** 또는 **신규·변경만 선택**으로 재시도합니다. 이력과 원문이 유효하면 Office를 다시 열지 않습니다. 저장한 파일의 사후 검증에 실패한 경우에는 해당 파일과 오류 안내를 확인하세요.
- 이후 검색용 문서를 수집할 때는 정리본과 같은 내용이 중복되지 않도록 `output\raw`를 제외하세요.

### MD 뷰어

1. **폴더 변환**에서 입력 폴더를 선택하고 **MD 뷰어** 탭을 엽니다. 기존 결과도 바로 볼 수 있습니다. 예를 들어 `D:\업무`를 선택하면 왼쪽에 `D:\업무\output` 아래의 폴더와 `.md` 파일이 표시됩니다. 입력 폴더를 선택하기 전에는 `run.py` 옆의 `output`을 확인합니다.
2. 왼쪽 **필터**에 파일명이나 하위 경로를 입력하세요. **＋**와 **－**로 폴더를 모두 펼치거나 접습니다. 가운데 경계선을 끌어 폭을 조절하고, 상단 **내비게이션**으로 탐색기를 숨기거나 다시 표시할 수 있습니다. 파일을 선택할 때만 본문을 읽습니다.
3. **읽기**는 GitHub의 밝은 문서 스타일로 제목, 인용문, 목록, 체크박스, 취소선, 코드, 정렬된 표와 중첩 표를 보여 줍니다. **MD 원문**은 파일에 저장된 문법을 보여 줍니다. **−**와 **+** 또는 Ctrl+마우스 휠로 확대·축소하고, 가운데 배율을 누르면 100%로 돌아갑니다.
4. `raw · 변환 원문` 폴더를 펼치면 원문을 볼 수 있습니다. 예전에 변환한 파일도 열고 **로컬 LLM 정리**를 누르면 폴더 변환 탭에서 선택한 모델로 새 파일을 만듭니다. `output\raw`의 파일은 `output`에 같은 하위 경로로, 기존 `output` 안의 파일은 같은 폴더에 새 이름으로, 외부 MD는 그 옆 `output`에 저장합니다.
5. 탭을 다시 열면 목록을 갱신합니다. **목록 새로고침**을 직접 누르면 목록과 함께 현재 열어 둔 `output`의 문서도 다시 읽습니다. 입력 폴더를 바꾸면 이전 문서와 목록을 비웁니다. **MD 파일 열기**로 다른 위치의 파일을 열어도 왼쪽의 연결 폴더는 유지됩니다.

| 단축키 | 동작 |
| --- | --- |
| Ctrl+O | MD 파일 선택 |
| Ctrl+F | 현재 보기에서 찾기 |
| Enter 또는 F3 / Shift+Enter 또는 Shift+F3 | 다음 / 이전 일치 항목 |
| F5 | 현재 폴더 새로고침 |
| Ctrl+Shift+S | HTML 저장 |
| Ctrl+W | 뷰어에서 열린 문서 닫기 |

### HTML 코드로 변환

- **HTML 코드**를 누르면 현재 열어 둔 MD를 변환해 전체 코드를 보여 줍니다. **HTML 복사**를 직접 눌러야 클립보드에 전체 코드가 복사됩니다. 복사가 허용된 문서에만 사용하세요.
- **HTML 저장**을 누르면 원본 MD 옆의 같은 이름을 제안합니다. 승인된 저장 위치를 선택하면 UTF-8 `.html` 파일을 만들고 다시 읽어 검증합니다. 같은 이름이 있으면 `결과 (2).html`처럼 새 이름을 제안합니다. 기존 파일은 덮어쓰지 않습니다.
- 스타일을 HTML 파일 안에 포함하므로 오프라인에서 파일 하나로 열 수 있습니다. 문서 안의 제목 링크는 이동할 수 있습니다. 외부 링크와 그림은 표시 문구만 보여 주고 주소는 툴팁으로 둡니다. 임의의 HTML과 스크립트는 실행하지 않습니다.
- **읽기**나 **MD 원문**에서도 바로 복사·저장할 수 있습니다. HTML 변환은 요청할 때만 수행하며 MD 원본과 Office 변환 이력을 수정하지 않습니다.

뷰어와 HTML 변환은 Python 표준 라이브러리와 Tk만 사용합니다. UTF-8(BOM 포함) Markdown을 16 MiB까지 열 수 있습니다. [GitHub Flavored Markdown](https://github.github.com/gfm/) 중 변환기가 만드는 문서와 자주 쓰는 문법을 지원합니다. 줄 수나 표 크기 한도로 원문만 표시하는 경우 HTML 변환도 비활성화됩니다.

### 변환할 때 문자 정리

저장 전에 Python으로 Office 제어 문자, 불필요한 공백과 문자 참조를 정리합니다. 예를 들어 `R&amp;D`는 `R&D`로, `A&#160;B`는 `A B`로 바꾸고 `A_01`, `2~8℃`, `3 < 5` 같은 표기는 유지합니다. 본문에서 직접 넣은 줄바꿈은 행 끝에 공백 두 칸을 넣어 보존합니다. Markdown 문법과 충돌하는 기호, 표 셀 안의 줄바꿈(`<br>`), 중첩 표의 HTML 표기는 구조를 보존하기 위해 남깁니다. 내용 요약이나 문장 재작성은 하지 않습니다.

기존 MD는 자동 수정하지 않습니다. 예전 파일의 문자 참조와 이스케이프 표기는 **읽기**에서 풀어서 볼 수 있습니다. 새 규칙으로 파일까지 저장하려면 원본을 다시 선택하고 재변환 확인에서 **예**를 누르세요. 기존 결과 옆에 번호가 붙은 파일을 만듭니다.

### 재변환 확인과 이력 지우기

같은 폴더에서 작업할 때는 **신규·변경만 선택**을 누르면 됩니다. 문서를 다시 열지 않고 상대 경로, 파일 크기, 마지막 수정 시각과 저장 결과의 존재 여부를 확인합니다. 새로고침 후 목록의 상태를 클릭하면 현재 원본과 변환 당시의 크기, 수정 시각, 이전 결과 경로를 볼 수 있습니다.

| 상태 | 판정 기준 | 신규·변경만 선택 |
| --- | --- | --- |
| 대기 | 기록이 없거나 이력을 직접 지움 | 포함 |
| 정리됨 | 원본 크기와 수정 시각이 같고 원문·정리본이 남아 있음 | 제외 |
| 원문 저장됨 | 변환 원문이 있고 정리 이력이 없거나 정리본이 사라짐 | 정리 켜짐일 때만 포함 |
| 변환됨 | 이전 버전의 변환 이력과 결과가 있음 | 제외 |
| 기존 결과 | 처음 이력을 만들 때 같은 하위 폴더의 같은 이름 또는 번호가 붙은 MD가 원본과 같거나 더 최근 시각에 수정됨 | 제외 |
| 원본 변경 | 저장 이후 원본의 크기나 수정 시각이 달라짐 | 포함 |
| 결과 없음 | 이전 결과가 삭제되었거나 비어 있음 | 포함 |

**정리됨**, **변환됨**, **기존 결과** 등 이미 작업이 끝난 문서를 선택하면 작업 전 한 번 확인합니다. 기본값인 **아니요**는 해당 문서만 건너뛰고, **예**는 번호를 붙여 새로 저장합니다. **취소**를 누르면 전체 작업이 시작되지 않습니다. 이전 버전의 결과는 파일명과 시각으로 추정하므로 같은 이름의 다른 형식이 섞인 경우 결과를 확인하세요. 크기와 수정 시각이 모두 동일한 내용 변경도 자동으로 구분할 수 없습니다.

**이력 지우기**에서 **선택한 문서 이력 지우기** 또는 **현재 폴더 전체 이력 지우기**를 누르고 확인하세요. 원본과 MD는 모두 보존됩니다. 전체 삭제는 현재 입력 폴더를 기준으로 그 아래에서 처리한 문서에 적용됩니다. 삭제한 기록이 기존 MD로부터 다시 생기지 않도록 빈 이력 저장소는 유지합니다.

이력은 **폴더 변환**에만 적용합니다. 사용자별 `%LOCALAPPDATA%\nasca_md\history`에 입력 폴더별 SQLite 파일을 둡니다. 폴더와 상대 경로는 해시로 구분하며 문서 본문과 파일명 원문은 기록하지 않습니다. 개별 파일 점검, 직접 지정한 다른 저장 경로, 다른 PC의 이력은 공유하지 않습니다.

### 중첩 표와 PPT 좌우 분할

- **Word**는 [표 안의 표](https://learn.microsoft.com/en-us/office/vba/api/word.table.tables)를 [중첩 단계](https://learn.microsoft.com/en-us/office/vba/api/word.table.nestinglevel)별로 읽습니다. 바깥 셀의 앞 문장, 내부 표, 뒤 문장 순서를 유지합니다. 일반 표에는 Markdown 표 문법을, 내부 표가 있는 경우 해당 표 전체에는 중첩 HTML `<table>`을 사용하고 첫 행에는 머리글 `<th>`를 적용합니다. HTML 표시를 제한하는 뷰어에서는 소스가 보일 수 있습니다.
- **PowerPoint**는 제목과 공통 문구, 도형·표의 위치 및 [텍스트 경계](https://learn.microsoft.com/en-us/office/vba/api/powerpoint.textrange.boundwidth)를 이용해 읽는 순서를 정합니다. 좌우 영역이 확인되면 `## 왼쪽` 다음에 `## 오른쪽`을 쓰고 각 영역은 위에서 아래로 읽습니다. 뒤에 오는 공통 구역은 `## 공통`으로 표시합니다. 다른 표의 한 셀에 완전히 들어가는 작은 표는 셀 안에 넣고, 경계가 모호하면 별도 표로 둡니다.
- **선택 사항인 PPT 배치 OCR**은 본문 객체가 두 개 이상인 표시 슬라이드를 [PowerPoint로 PNG 내보내기](https://learn.microsoft.com/en-us/office/vba/api/powerpoint.slide.export)한 뒤 Windows OCR의 단어 좌표로 열 사이의 여백을 확인합니다. 분할 판정 후 본문은 Office 객체에서 가져옵니다. 이미지로만 만든 슬라이드의 글이나 표를 복원하지 않습니다. 3단, 겹친 도형, 복잡한 병합 표는 원본과 대조하세요.
- 이 옵션은 저장 폴더의 `.slide-…` 임시 폴더에 슬라이드 이미지를 한 장씩 씁니다. 처리 후 삭제하며 작업 프로세스 시간 초과 시에도 상위 프로세스가 정리를 시도합니다. 앱 강제 종료나 삭제 차단 시 임시 파일이 남을 수 있습니다. Office의 문서 접근 권한 확인을 통과한 뒤에만 이미지를 만듭니다.
- **완료 · 좌표**는 OCR 보조만 중단되고 Markdown이 정상 저장된 경우입니다. 임시 폴더 준비, PNG 내보내기 또는 Windows OCR에서 오류가 나면 해당 문서에서 더 이상 이미지를 만들지 않고 PowerPoint 좌표로 판별합니다. 상태를 클릭하면 실패 단계와 확인 가능한 오류 번호가 보입니다. 본문을 읽지 못하거나 임시 파일 삭제에 실패한 경우는 중단합니다.

### 개별 파일 점검

**개별 파일 점검** 탭에서는 문서 한 개의 진단, 미리보기, 저장 위치 선택을 지원합니다. XLSX와 PNG, JPG, JPEG는 이 탭 또는 명령줄에서 처리할 수 있습니다.

1. **파일 선택**에서 조회가 허용된 문서나 이미지를 엽니다. 로컬에 `examples/`가 있으면 **예제 선택**도 표시됩니다.
2. **조회 점검**을 누릅니다. 이 과정에서도 본문을 메모리에서 읽습니다. 화면과 진단 결과에는 본문 대신 글자 수와 구조가 표시됩니다.
3. 예제처럼 추출과 저장이 승인된 파일은 확인란을 체크한 뒤 **미리보기**를 누릅니다. **추출 원문**에서 텍스트를, **Markdown**에서 변환된 소스를 볼 수 있습니다. 원래 Office 화면을 재현하지는 않습니다.
4. **원문·정리본 저장**을 누르면 선택한 파일 옆 `output\raw`와 `output`에 두 파일을 만듭니다. 모델은 폴더 변환 탭에서 선택합니다. 원문만 원하는 위치에 저장하려면 **직접 저장…**에서 새 `.md` 파일명을 지정합니다. 다음 단계의 읽기 예제에서는 `sample.docx`의 결과를 `examples/word.md`로 저장합니다. 기존 파일은 덮어쓰지 않습니다. 저장 후 같은 사용자로 다시 읽어 UTF-8 바이트가 일치하는지 확인합니다.
5. **저장본 보기**를 누르면 저장한 파일이 **MD 뷰어** 탭에서 열립니다. 필요하면 **진단 JSON 저장**을 사용합니다. 확인란을 해제하거나 **지우기**를 누르면 직전 미리보기가 화면에서 사라집니다.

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
| 로컬 LLM | 원문과 정리본의 문장, 번호, 수치와 표가 일치함. 모델 중지 후 원문이 남고 재개 시 Office를 다시 열지 않음 |
| MD 뷰어 | 연결 폴더와 왼쪽 하위 폴더가 일치하고 동명 파일을 구분할 수 있음. 다른 입력 폴더로 바꾸면 이전 본문이 사라짐 |
| HTML 변환 | HTML 코드와 저장 파일이 일치하고 네트워크 없이 제목, 한글, 표 안의 표가 표시됨 |
| 문자 정리 | 읽기와 MD 원문에서 숫자, 단위, 식별자, 중첩 표를 대조하고 검색할 수 있음 |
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
| `LLM_OFFLINE` / `LLM_BUNDLE` | 로컬 Ollama 실행 상태 또는 복사용 `llm` 폴더 구성과 사내 실행 권한을 확인 |
| `LLM_MODEL` / `LLM_REMOTE` | **모델 확인**을 눌러 로컬에 설치된 생성 모델을 선택. 클라우드 모델과 임베딩 모델은 제외 |
| `LLM_TIMEOUT` / `LLM_REQUEST` / `LLM_RESPONSE` | 메모리, 모델 호환성, 구간별 응답을 확인하고 변환 원문으로 재시도 |
| `SKIPPED` | 기존 결과가 있어 다시 변환하지 않은 문서. 재변환하려면 선택 후 확인창에서 **예**를 선택 |
| `OCR_CLEANUP` | 저장 위치의 임시 PNG나 폴더를 삭제하지 못함. 임시 파일 상태를 확인 |
| `CHANGED` / `OUTPUT_LINK` | 원본 변경 여부와 출력 위치에 연결된 폴더가 있는지 확인 |
| `LIMIT` / `TABLE_LAYOUT` / `REVISIONS` | 문서 크기 제한, 셀 위치를 확정할 수 없는 표, 미확정 변경 내용으로 중단. 부분 결과를 저장하지 않음 |

### 권한 정보의 한계

[Office Permission.Enabled](https://learn.microsoft.com/en-us/office/vba/api/office.permission.enabled)는 Office 자체 권한 제한을 나타냅니다. 이 값이 참이면 처리를 중단합니다. 이 PC에서는 직접 생성한 예제 3종에서도 Office의 `Permission` 객체 조회가 `0x80004005`로 실패했습니다. 이 경우에 한해 `office_irm=unavailable`과 경고를 표시하고, 이미 허용된 사용 범위에서 Office의 본문 객체 조회를 시험합니다. 명시적 접근 거부, 보호된 보기, 읽기 전용 미확인 시에는 중단합니다. `not_enabled`도 NASCA 승인을 의미하지 않습니다.

- NASCA 암호 분석, 보호 해제, 원본 바이너리 파싱, 화면 캡처, 클립보드 자동화, 우회 재시도를 하지 않습니다. Office 본문 조회가 거부되면 중단하며 이미지를 이용해 본문을 복원하지 않습니다.
- 진단 JSON에는 입력·출력 경로, 문서명, 시트명, 본문, 수식 문자열을 담지 않습니다. 형식, 엔진, 버전, 글자 수, 구조 통계, 처리 단계, 경고와 오류 번호는 포함됩니다. 공유 전 사내 기준을 확인하세요.
- 정리 기능은 같은 PC의 Ollama에만 연결합니다. 설치된 모델과 가중치 정보를 확인한 뒤 [로컬 채팅 API](https://docs.ollama.com/api/chat)에 문서의 일부 문구를 보냅니다. HTTP 프록시나 리디렉션을 사용하지 않습니다. Office와 보안 에이전트의 자체 통신, 임시 파일, 최근 기록 및 명령줄 기록은 이 도구의 통제 범위 밖입니다. 경로 노출이 우려되면 GUI를 사용하세요.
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
python run.py convert '.\업무\비교.pptx' --approved
python run.py convert '.\업무\기준.docx' --approved --raw-only
python run.py organize '.\업무\output\raw\기준.md' --model qwen3:4b --approved
python run.py probe '.\examples\sample.docx' --json
python run.py probe '.\examples\sample.pptx' --report '.\slides-check.json'
python run.py convert '.\examples\sample.docx' --approved -o '.\word-test.md'
python run.py convert '.\examples\sample.pptx' --approved --layout-ocr --lang ko -o '.\slides-test.md'
python run.py convert '.\examples\sample.xlsx' --approved --formulas -o '.\sheet-test.md'
python run.py convert '.\examples\sample.png' --approved --lang ko -o '.\ocr-test.md'
```

`convert`는 기본적으로 원문과 정리본을 만들고 `--raw-only`는 원문만 만듭니다. `-o`는 모델 호출 없이 새 MD 하나를 직접 저장하는 옵션입니다. `organize`는 이미 저장된 MD를 정리하며 기본 응답 제한 시간은 구간당 180초입니다. 개별 명령은 폴더 변환 이력을 갱신하지 않습니다.

`--layout-ocr`는 임시 이미지 저장이 허용된 PPT, PPTX 변환에만 지정하세요. `doctor`는 설치 정보만 확인하며 문서를 열지 않습니다. `probe`와 `convert`는 한 번에 한 파일만 받습니다. `--timeout 240`으로 대기 시간을 초 단위로 지정할 수 있습니다. `--report`는 새 JSON 파일을 만듭니다. 종료 코드는 `0` 성공, `1` 작업 실패, `2` 인자 오류, `3` 별도 진단 파일 저장 실패입니다.

## 다른 PC에서 패키지 준비

사내 Python에 필요한 패키지가 이미 있다면 바로 `run.py`를 실행하세요. 문서 처리 시 시간 제한과 Office 작업 격리를 위해 **같은 Python으로 `run.py --worker`를 실행하는 하위 프로세스**가 필요합니다. 문서 경로는 이 프로세스의 명령줄에 넣지 않습니다.

- **Office와 OCR의 실행 패키지는 [requirements.txt](requirements.txt) 하나로 설치합니다.** Windows에서 이 목록을 설치하면 Office용 `pywin32`와 Python 3.11 이상에서 사용할 수 있는 [Windows OCR용 winrt](https://pypi.org/project/winrt-runtime/4.2.1/) 패키지가 함께 준비됩니다. 기본 문서 변환은 `pywin32`만 있어도 동작합니다. OCR을 쓰려면 해당 언어의 Windows OCR 구성 요소도 필요합니다.
- **사내 관리 환경**에서는 해당 Python 버전에 맞는 패키지를 승인된 경로로 준비하세요. 직접 설치할 수 없다면 담당자에게 `requirements.txt` 한 개를 전달하세요. `requirements-dev.txt`는 개발용이므로 실행할 때 필요하지 않습니다.
- **오프라인 준비**는 Windows용 CPython 3.14 x64와 pip, 같은 `requirements.txt`에 맞는 승인된 `wheelhouse/`가 있을 때만 사용합니다. [setup_offline.py](setup_offline.py)를 한 번 실행하면 로컬 휠의 해시를 검증하고 `vendor/cp314-win_amd64/`에 패키지를 둡니다. 시스템 Python의 설치 폴더는 변경하지 않습니다. 이미 준비한 `vendor/`를 같은 환경으로 옮길 때는 `run.py`와 같은 폴더에 두세요.

Git 저장소에는 `vendor/`, `wheelhouse/`, `examples/`가 포함되지 않습니다. 평소에는 `run.py`만 실행하면 됩니다.

## 개발 및 회귀 테스트

기본 테스트는 예제 파일 없이 실행할 수 있습니다. `NASCA_MD_LIVE=1`로 통합 테스트를 실행하려면 [위 표](#사내-검증-순서)의 원본 4개와 내용을 검토한 비교용 Markdown 4개를 표에 적힌 이름으로 `examples/`에 준비하세요. 원본은 `requirements-dev.txt`의 개발 패키지와 맑은 고딕 글꼴을 준비한 뒤 `python tools/make_samples.py`로 생성할 수 있습니다.

```powershell
python -m unittest discover -s tests -v

$env:NASCA_MD_LIVE = '1'
python -m unittest discover -s tests -v
Remove-Item Env:\NASCA_MD_LIVE
```

실제 모델 연동 테스트를 추가하려면 `$env:NASCA_MD_LLM_LIVE = '1'`을 설정하세요. 기본 `qwen3:4b` 외의 모델은 `NASCA_MD_MODEL`에 지정합니다. 시험용으로 작성한 짧은 문서만 사용합니다.

기본 테스트는 모의 Office 객체와 임시 파일을 사용하며 별도 Python 프로세스의 Markdown 읽기도 검사합니다. `NASCA_MD_LIVE=1`은 추가로 예제만 실제 Office와 한국어 OCR으로 읽고 저장 결과와 원본 보존, GUI의 하위 폴더 선택 변환과 미리보기·저장·초기화를 확인합니다. Office 언어, 지역 설정, OCR 버전에 따라 예제 출력이 다를 수 있습니다.

### 주요 모듈

| 기능 | `nasca_md/` 안의 파일 |
| --- | --- |
| 하위 폴더 검색, 중복 파일명 처리, UTF-8 저장과 검증 | `files.py` |
| 선택한 문서 변환과 이력 관리 | `batch.py`, `history.py` |
| 작업 프로세스 실행과 결과 처리 | `service.py`, `worker.py` |
| Office 연결과 Word·Excel 읽기 | `office.py`, `readers.py` |
| 슬라이드 구조와 읽기 순서 판별, 선택적 OCR | `powerpoint.py`, `layout.py`, `ocr.py` |
| 문자 정리와 Markdown 생성 | `markdown.py` |
| 로컬 모델 실행과 분류, 원문·정리본 관리 | `local_llm.py`, `organize.py`, `md_jobs.py` |
| 기본 화면, 폴더 변환 탭, 공통 스타일 | `gui.py`, `folder_gui.py`, `theme.py` |
| MD 탐색과 분석, 읽기 화면, HTML 내보내기 | `viewer.py`, `md_view.py`, `reading.py`, `html_export.py` |
