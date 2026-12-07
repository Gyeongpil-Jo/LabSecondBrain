# 02. 볼트 코어

이 문서는 볼트 파일을 읽고 쓰는 규칙을 소유한다: 경로 해석, 노트 파일 모델과 frontmatter 패처, `VaultWriter`와 정책 표, `config/rules.yaml`, 기계 소유 파일의 해시, 감사 로그, Git 스냅샷과 롤백, 동시성, 색인 스키마, 상태 저장 위치.
필드 타입과 파일 이름 규칙은 `01-profiles.md`, 워커·알림·생성 노트의 형식은 `03-workers.md`, HTTP 형식과 오류 응답은 `05-api.md`가 소유하고 여기서는 가리키기만 한다.

## 1. 경로 해석

### 1.1 볼트 경로

볼트 안의 파일을 여는 코드(노트 API, 첨부 서빙, 캔버스의 `file` 노드, 워커, `VaultWriter`)는 `backend/core/paths.py`의 `resolve_vault_path()`가 돌려준 `abs_path`만 연다. 요청 문자열을 `VAULT_PATH`에 직접 이어 붙이는 코드는 두지 않는다. 색인기의 전체 순회만 예외이고 같은 제외 규칙(9.5)을 쓴다.

```python
@dataclass(frozen=True)
class ResolvedPath:
    rel: str        # 볼트 기준, "/" 구분, NFC. 색인·정책·API·감사 로그의 키
    disk_rel: str   # 디스크에 저장된 표기(NFD일 수 있다). 아직 없는 성분은 NFC
    abs_path: Path  # realpath(VAULT_PATH) / disk_rel
    exists: bool; ext: str   # ext는 소문자, 점 포함. 없으면 ""
@dataclass(frozen=True)
class VaultPathConfig:      # root는 만들 때 한 번 realpath로 푼다
    root: Path; attachment_dirs: tuple[str, ...] = ()   # 모든 프로파일의 {attachments} 폴더(3.4의 합집합)
    writable_anywhere: frozenset[str] = frozenset({".md", ".canvas"}); writable_in_attachments: frozenset[str] = frozenset({".png"})
def resolve_vault_path(rel: str, *, purpose: Literal["read", "write", "create"] = "read", config: VaultPathConfig) -> ResolvedPath: ...
def is_safe_name(name: str) -> bool: ...   # 아래 "새 이름" 규칙의 판정. 공개 함수다
```

거부는 `VaultPathError(code, rel)`이다. 쓰기 요청에서 난 거부는 감사 로그에 남긴다(5장). `create`는 대상이 이미 있어도 거부하지 않고 `exists=True`를 돌려준다. 배타 생성의 판정은 `VaultWriter`가 한다(6.3).

| `code` | 거부 조건 | 적용 |
|---|---|---|
| `path_empty`, `path_too_long` | 빈 문자열. 전체가 1024바이트 또는 한 성분이 255바이트를 넘음(NFC로 바꾼 뒤의 UTF-8 바이트) | 전부 |
| `path_control_char`, `path_backslash` | U+0000–U+001F나 U+007F가 있음. `\`가 있음 | 전부 |
| `path_absolute` | `/`나 `~`로 시작하거나 `X:` 드라이브 접두가 있음 | 전부 |
| `path_traversal` | 성분이 `.` 또는 `..`, 빈 성분(`a//b`), 끝의 `/` | 전부 |
| `path_dot_component` | 성분이 `.`으로 시작(`.git`, `.obsidian`, `.trash`, `.labsb`, 숨김 파일). 모든 주체에 적용한다 | 전부 |
| `path_symlink`, `path_outside_root` | 존재하는 성분 중 하나가 심링크(성분마다 `lstat`). `realpath(abs_path)`가 `realpath(VAULT_PATH)` 밖(이중 검사) | 전부 |
| `path_ambiguous` | 같은 폴더에 NFC가 같은 이름이 둘 이상 | 전부 |
| `path_not_found` | 대상이 없음(`read`, `write`에서만). 파일을 디렉터리 성분으로 씀(`a.md/b.md`) | 전부 |
| `path_is_directory` | 대상이 디렉터리 | 전부 |
| `ext_not_writable` | 쓰기 확장자가 아님 | `write`, `create` |
| `path_unsafe_name`, `path_case_conflict` | 새 성분이 아래 이름 규칙을 어김. 새 성분과 NFC+casefold가 같고 표기가 다른 형제가 있음 | `create` |

- **심링크**는 읽기에서도 따라가지 않는다. 색인기도 건너뛰고 점검 보고서가 개수를 알린다. `VAULT_PATH` 자체가 심링크인 것은 허용하고 기동 시 한 번 `realpath`로 푼다. 쓰기는 마지막 성분을 `O_NOFOLLOW`로 연다.
- **NFC와 디스크 표기**(D-08): `rel`, 색인 키, 링크 대상, 정책 판정은 NFC로 한다. 앱이 만드는 이름은 항상 NFC다. 기존 파일은 디스크 표기로 연다. 성분마다 부모 폴더의 목록을 읽어 NFC가 같은 이름을 찾고 색인은 쓰지 않는다. 그래서 대소문자를 구분하지 않는 파일 시스템에서도 요청 경로의 대소문자가 디스크 표기와 같아야 하고, NFC가 같은 이름이 둘이면 `path_ambiguous`다. 대소문자를 무시하는 것은 정책 판정(3.2)과 링크 해석(9.3)뿐이다. NFD 이름을 NFC로 바꾸는 기능은 v1에 없고(D-30) 점검 보고서가 개수만 알린다.
- **쓰기 확장자**: `.md`, `.canvas`(볼트 어디든)와 `.png`(`{attachments}` 아래)다. 3.3의 `writable_extensions`가 `VaultPathConfig`로 들어온 값이다. v1에는 사용자 첨부 업로드가 없어 `.png`를 쓰는 것은 워커뿐이다.
- **새 이름**: 새로 만드는 성분(파일과 폴더)에는 금지 문자(`< > : " / \ | ? * # ^ [ ]`, 제어 문자)가 없어야 하고, `.`·`-`·공백으로 시작하거나 공백·`.`으로 끝나면 안 되며, Windows 장치 이름이면 안 된다. 이미 있는 파일은 이 규칙을 어겨도 읽고 고칠 수 있다. 외부 문자열(PPT 파일 이름, 웹 페이지 제목)로 이름을 만드는 코드는 `safe_filename(text: str, *, fallback: str = "untitled") -> str`을 거친다. NFC로 바꾸고, 금지 문자를 공백으로 바꾸고, 이어진 공백을 하나로 줄이고, 앞의 `.`·`-`·공백을 뗀 뒤 UTF-8 120바이트에서 코드 포인트 경계로 자르고 끝의 공백과 `.`을 뗀다. 비었거나 장치 이름이면 `fallback`을 돌려준다. 이 이름 규칙과 함수는 이 문서가 소유하고 `01` 4장의 파일 이름 생성이 그대로 쓴다.

### 1.2 원본 루트 아래의 경로 (D-13)

`path` 타입 필드(`raw_path`, `data_path`)와 생성 파일의 `source_path`는 `resolve_external_path(root: Literal["raw", "ppt_watch"], value: str, *, roots: ExternalRoots) -> ExternalPath`로만 연다. `ExternalRoots(raw, ppt_watch)`의 두 값은 `ExternalRoot(path, host_display)`다. 값은 루트 기준 상대 경로, `/` 구분, NFC다. `.` 성분과 빈 성분(`a//b`, `./a`)은 거부하지 않고 지운다. 결과는 `ExternalPath(rel, abs_path, kind, display)`이고 `kind`는 `file` 또는 `dir`, `display`는 호스트 루트 문자열에 `rel`을 붙인 화면 표시용 경로다. 루트 안에서 끝나는 심링크는 허용한다. 두 루트 아래를 쓰기 모드로 여는 코드는 없다.

호스트 루트 문자열(`host_display`)은 환경 변수 `RAW_DATA_HOST_PATH`와 `PPT_WATCH_HOST_PATH`에서 읽는다. 화면 표시용 호스트 경로 변수는 `VAULT_HOST_PATH`, `USER_PROFILES_HOST_PATH`까지 넷이고, compose가 env 파일의 `VAULT_PATH`, `RAW_DATA_PATH`, `PPT_WATCH_PATH`, `USER_PROFILES_PATH` 값을 이 이름으로 컨테이너에 넘긴다(개요 6장, D-13). 값은 env 파일에 적힌 문자열 그대로라서 상대 경로일 수 있고(기본값 `./sample_raw_data`) 화면은 받은 대로 보여 준다. 값이 없으면(로컬 실행) 그 루트의 절대 경로를 쓴다. 이 문자열은 경로 표시(`05` 3.1의 `Capabilities.roots`, 3.14의 `Settings.paths`, `raw_path` 배지)에만 쓰고 파일을 여는 데는 쓰지 않는다. `display`는 호스트 루트 문자열에 `\`가 있고 `/`가 없으면(Windows 경로) `rel`의 구분자를 `\`로 바꿔 붙인다.

| `ExternalPathError.code` | 조건 | 처리 |
|---|---|---|
| `raw_missing` | 빈 값, 공백만, `⟦?⟧`, `.`과 빈 성분뿐인 값 | 분석하지 않고 알림에 확인 요청을 올린다(D-18) |
| `raw_absolute` | `/`, `~`, `X:`(드라이브 접두, 뒤 문자와 무관), `\\`로 시작 | 값을 그대로 표시하고 경고한다. 분석은 실행하지 않는다 |
| `raw_backslash`, `raw_traversal`, `raw_control_char` | `\`가 있음, `..` 성분, 제어 문자 | 거부하고 경고한다 |
| `raw_outside_root` | `realpath`가 루트의 `realpath` 밖 | 거부하고 경고한다 |
| `raw_not_found` | 파일도 폴더도 없음(NFC로 없으면 1.1처럼 목록에서 찾는다) | 경고한다 |

## 2. 노트 파일 모델

### 2.1 분리와 안전 로딩

노트는 바이트로 읽어 엄격한 UTF-8로 디코딩하고 다섯 조각으로 나눈다(`backend/core/note_file.py`). 다섯 조각을 이으면 어떤 입력이든 원래 문자열과 같다.

```python
@dataclass(frozen=True)
class NoteParts:
    bom: str               # "" 또는 "\ufeff"
    open_fence: str        # "---" + 뒤 공백 + 줄바꿈. frontmatter가 없으면 ""
    yaml_text: str | None  # 두 울타리 사이의 원문. 없으면 None, 비어 있으면 ""
    close_fence: str       # "---" + 뒤 공백 + 줄바꿈(파일 끝이면 줄바꿈 없음)
    body: str              # 나머지 전부
def split_note(text: str) -> NoteParts: ...
def join_note(parts: NoteParts) -> str: ...   # bom + open_fence + (yaml_text or "") + close_fence + body
def decode_note(data: bytes) -> str: ...      # 엄격한 UTF-8. 실패하면 NoteEncodingError(fm_error "encoding")
def parse_note(text: str, *, types: Mapping[str, str] | None = None) -> ParsedNote: ...
# ParsedNote(parts, fm_state, fm_error, properties, body, body_offset, note_type)
#   .get(key), .values(), .with_types(types): 선언 타입으로 다시 읽은 ParsedNote
```

- 노트를 읽는 코드(색인기, 노트 API, `check_rendered()`(`03` 2.1), `01`의 시험 렌더링, 편입 미리보기의 frontmatter 오류 수)는 모두 `parse_note()`를 쓴다. `types`는 2.2의 선언 타입(키 → 타입 이름)이고 `None`이면 선언이 없는 키의 규칙으로 읽는다.
- frontmatter는 BOM 바로 뒤 첫 줄이 `---`(뒤에 공백·탭만 허용)일 때만 있다. 첫 줄이 빈 줄이면 frontmatter가 아니다. 닫는 울타리는 그 뒤에 처음 나오는, 0열에서 시작하는 `---` 줄이다. 본문의 수평선 `---`, CRLF, 섞인 줄바꿈, 줄 끝 공백은 조각 안에 그대로 남는다.
- YAML은 `yaml.compose(…, Loader=yaml.CSafeLoader)`(libyaml이 없으면 `yaml.SafeLoader`)로 노드 트리만 만들고 `yaml.load()`의 값 변환은 쓰지 않는다. 값은 스칼라 노드의 원문 구간에서 2.2의 규칙으로 읽는다.
- 값이 매핑이거나 목록 안에 컬렉션이 있는 속성은 파일 전체가 아니라 그 속성만 `unsupported`로 표시한다. 따옴표 없는 `sample: [[S-001]]`이 이 경우이고 `issue="unquoted_wikilink"`를 붙인다.
- 아래 경우는 `fm_state="error"`다. 본문은 정상적으로 보여 주고, 사람은 에디터에서 원문을 고쳐 저장할 수 있다. Properties 편집과 사람이 아닌 주체의 쓰기는 거부한다.

| `fm_error` | 조건 |
|---|---|
| `encoding` | UTF-8로 디코딩되지 않음. 이 경우만 읽기 전용이고 어떤 주체도 쓰지 않는다 |
| `unterminated_fence` | 여는 울타리만 있고 닫는 울타리가 없음(`---` 한 줄뿐인 파일 포함). 전체를 본문으로 다룬다 |
| `yaml_syntax` | 파싱 실패 |
| `not_block_mapping` | 최상위가 0열에서 시작하는 블록 매핑이 아님(목록, `{…}` 흐름 매핑, 전체 들여쓰기). 최상위 키가 스칼라가 아닌 경우도 여기다 |
| `duplicate_key` | 최상위 키 중복(NFC로 바꾼 뒤 비교). 마지막 값을 쓰지 않고 거부한다(뒤에 붙인 `decision: approved`로 위조하는 것을 막는다) |
| `alias_or_tag` | 앵커, 별칭, 병합 키(`<<`, 깊이와 무관), 명시 태그(`!!…`)가 있음 |

### 2.2 값 읽기

타입의 이름과 뜻은 `01` 3.1이 소유한다. 노트의 `type`으로 `ProfileRegistry.entity_for_type()`을 찾아 필드 선언이 있으면 그 타입으로, 없으면 아래 표의 "선언이 없는 키" 열로 읽는다. 여기서는 값을 원문에서 읽는 어휘 규칙과 선언이 없는 키의 추론을 정한다. PyYAML의 YAML 1.1 추측(`yes`→불리언, `9:30`→570, `1e-3`→문자열)은 쓰지 않는다.

| 타입 | 따옴표를 벗긴 원문이 그 타입으로 읽히는 조건 | 선언이 없는 키 |
|---|---|---|
| `number` | 전체가 `[+-]?(숫자(.숫자*)?\|.숫자)([eE][+-]?숫자)?`이고 실수로 유한하다(`1e-3` 포함). `0x1F`, `1_000`, `.inf`는 아니다. 309자리(`float` 최댓값의 자릿수)를 넘거나 `float`로 바꿀 수 없는 정수도 아니다 | 따옴표 없는 값만. `007`처럼 0으로 시작하는 두 자리 이상 정수는 `text` |
| `bool` | `true`, `false`(대소문자 무시). `yes`, `no`, `on`, `off`는 아니다 | 따옴표 없는 값만 |
| `date` | 전체가 `YYYY-MM-DD`이고 실제 날짜다 | 따옴표와 무관하다 |
| `datetime` | `YYYY-MM-DD` + `T` 또는 공백 + `HH:MM[:SS]`. 읽은 값은 `T` 구분, 초 포함으로 맞춘다 | 추론하지 않는다(`text`) |
| `link`, `link_list`의 항목 | 전체가 `[[…]]` | 따옴표 있는 값 전체가 `[[…]]`. 목록은 모든 항목이 따옴표 있는 `[[…]]`일 때만 `link_list`, 아니면 `list` |
| `text`, `enum`, `path`, `list`의 항목 | 항상 | 위에 해당하지 않는 모든 값 |

- 빈 값은 `01` 3.1대로 키 없음, 값 없음, `~`, `null`, `""`, `[]`, `⟦?⟧`다. `⟦?⟧`에는 `issue="uncertain"`을 붙인다. 선언 타입으로 읽히지 않는 값은 `text`로 내리고 `issue="type_mismatch"`를 붙인다(선언이 없는 키의 큰 정수는 그냥 `text`다). 파일은 고치지 않는다. 빈 값은 선언 타입을 그대로 갖는다.
- 빈 값의 `value`는 따옴표 없는 빈 값·`~`·`null`·`Null`·`NULL`이 `null`, `""`가 `""`, `[]`가 `[]`, `⟦?⟧`가 `"⟦?⟧"`(목록이면 `["⟦?⟧"]`)다.
- 목록의 항목은 숫자 모양이어도 항상 NFC 문자열로 읽는다. 그래서 `[1]`과 `["1"]`은 같은 값이다.
- `multiline`(블록 스칼라, 여러 줄 스칼라) 값도 읽어서 돌려준다. 고치는 것만 원문 편집으로 한다.
- 따옴표 없는 위키링크만 담은 블록 목록(`- [[S-001]]` 줄들)도 `unsupported`이고 `issue="unquoted_wikilink"`다.
- 값의 문자열은 NFC로 돌려주고 `raw`는 손대지 않는다. 코드와 API에서 날짜는 항상 문자열이다.

노트 읽기 응답과 Properties 편집 요청이 쓰는 속성 하나의 형태는 아래와 같고 순서는 파일의 키 순서다. `type`은 `01`의 열 가지 이름 또는 `unsupported`다. `value`는 문자열, 숫자, 불리언, `null` 또는 그 배열이고 `link`는 대괄호를 포함한다. `issue`는 `null`, `type_mismatch`, `uncertain`, `unquoted_wikilink`, `nested`, `multiline` 중 하나이고 뒤의 셋은 원문 편집으로만 고친다.

```json
{"key": "system", "type": "link", "value": "[[SYS-001]]", "raw": "\"[[SYS-001]]\"", "declared": true, "issue": null}
```

### 2.3 줄 단위 패처와 바이트 동일성

기존 노트의 frontmatter는 `patch_frontmatter()`로만 고친다. 바꾸는 키의 줄 범위만 교체하고 나머지 바이트(BOM, 울타리, 다른 키의 줄, 주석, 본문)는 그대로 둔다.

```python
DELETE: Final = _Delete()
PatchValue = str | int | float | bool | None | list[str | int | float | bool] | _Delete
def patch_frontmatter(text: str, changes: Mapping[str, PatchValue], *, types: Mapping[str, str]) -> str: ...
```

| 연산 | 동작 |
|---|---|
| 스칼라 값 교체 | 콜론 뒤부터 값 끝까지만 바꾼다. 같은 줄의 뒤 주석은 남는다 |
| 스칼라↔목록, 목록 교체 | 그 키의 줄 범위를 바꾼다. 교체되는 목록 항목 줄의 주석은 사라진다 |
| 키 추가 | 닫는 울타리 바로 앞에 요청 순서대로 붙인다. 줄바꿈은 YAML의 마지막 줄바꿈(없으면 여는 울타리의 것)을 따른다 |
| 키 삭제(`DELETE`) | 그 키의 줄만 지운다. 없는 키의 삭제는 아무것도 하지 않는다 |
| frontmatter가 없는 노트에 추가 | BOM 뒤 맨 앞에 블록을 만든다. 줄바꿈은 본문이 전부 CRLF면 CRLF, 아니면 LF다 |
| 값이 같은 요청 | 선언 타입으로 읽은 값이 현재와 같으면 그 키는 건드리지 않는다. 숫자는 실수로, 목록 항목은 문자열로 비교한다. 없는 키는 `None`과 같지 않으므로 없는 키에 `None`을 주면 `key:`가 추가된다. 모든 키가 같으면 입력을 그대로 돌려준다 |

- 쓰는 형식은 `01` 3.1의 템플릿 표기가 만드는 형식과 같다. 문자열 계열(`text`, `enum`, `path`, `date`, `datetime`, `link`)은 `json.dumps(value, ensure_ascii=False)`의 큰따옴표 형식, `bool`은 `true`·`false`, `None`은 `key:`, 목록은 `  - 항목` 블록 형식이고 빈 목록은 `[]`다. 숫자는 정수면 그대로, 실수면 `repr()`에 가수의 `.`과 지수의 부호를 채운 형식(`1.0e-10`, `6.02e+23`)으로 쓴다(`1e-10`은 YAML 1.1 파서가 문자열로 읽는다). 그래서 값을 바꿨다 되돌리면 원래 바이트가 된다.
- 문자열은 원래 따옴표 형식과 상관없이 항상 큰따옴표로 쓴다. 따옴표 없이 적힌 문자열 값(예: 후보 레코드의 `decision: pending`, `03` 5.3)은 한 번 패치하면 `decision: "approved"`가 되고, 되돌려도 원래의 따옴표 없는 바이트로 돌아가지 않는다. 바이트 동일성 테스트는 이런 키를 `PLAIN_STYLE_KEYS`로 따로 둔다.
- `⟦?⟧`는 선언 타입과 상관없이 모든 키에 쓸 수 있다(10.2).
- 키 이름 바꾸기, 순서 바꾸기, 주석 편집, 중첩 값 쓰기는 지원하지 않는다. 손상 위험이 있으면 쓰지 않고 `FrontmatterPatchError(code)`를 낸다.

| `code` | 거부 조건 |
|---|---|
| 2.1의 `fm_error` 값 | 노트가 오류 상태다 |
| `target_multiline` | 바꾸려는 키의 현재 값이 블록 스칼라(`\|`, `>`)이거나 여러 줄에 걸친 스칼라·흐름 컬렉션 |
| `target_nested` | 바꾸려는 키의 현재 값이 블록 매핑이거나 컬렉션을 담은 목록(한 줄짜리 흐름 형식 `[[S-001]]`만 교체·삭제할 수 있고, 따옴표 없는 위키링크의 블록 목록은 여기다) |
| `comment_between_key_and_value` | 키의 콜론과 값 시작 사이에 `#` 주석이 있음(블록 목록의 첫 항목 앞 줄 전체 주석 포함) |
| `invalid_key` | 새 키가 비었거나 100자를 넘거나, 공백·제어 문자·YAML 지시 문자(``: # , [ ] { } & * ! \| > ' " % @ ` ``)를 포함하거나 `-`·`?`로 시작함. 요청한 키끼리 NFC로 같음 |
| `invalid_value` | 새 값이 중첩, 줄바꿈 포함, NaN·무한대, `float`로 바꿀 수 없는 정수, YAML이 담지 못하는 문자(CR, LF, U+0085, U+2028, U+2029, DEL과 C1 제어 문자, 서로게이트, BOM, U+FFFE, U+FFFF) 포함, 목록 타입인데 문자열 목록이 아님, 또는 타입과 맞지 않는 Python 타입 |
| `verification_failed` | 결과를 다시 나누고 읽었을 때 (1) BOM·울타리·본문이 입력과 다르거나 (2) 키 순서가 "원래 순서에서 삭제분을 빼고 추가분을 뒤에 붙인 것"이 아니거나 (3) 건드리지 않은 키의 원문 구간이 달라졌거나 (4) 건드린 키가 요청한 값으로 읽히지 않음 |

바이트 동일성 코퍼스는 파일이 아니라 `backend/tests/note_corpus.py`의 바이트 리터럴이다(Git의 줄바꿈 변환과 에디터가 픽스처를 바꾸지 못한다). 들어가는 것은 다음과 같다: LF·CRLF·섞인 줄바꿈, 마지막 줄바꿈 없음, 빈 파일, BOM(frontmatter 있음·없음), frontmatter 없음, 빈 frontmatter, 본문 없음, 첫 줄이 빈 줄, 본문의 `---` 수평선, 블록 스칼라 안의 `---`, 주석(줄 전체·줄 끝), YAML 안의 빈 줄, 울타리와 값 뒤의 공백, 세 가지 따옴표 형식, `quality: ""`, `0.50`·`1e-3`·`007`·`1_000`·`yes`·`9:30`, 블록 목록(들여쓴 것·0열), 흐름 목록, `[]`, 한글 키와 값, `⟦?⟧`, BMP 밖 문자, NFD 텍스트, 중첩 매핑, 따옴표 없는 위키링크, 2.1의 오류 여섯 가지, `sample_vault/`의 모든 노트, 내장 템플릿을 렌더링한 결과 전부(필드 타입별 예시 값으로 한 번, 빈 값 `{}`으로 한 번).

- `test_split_join_any_input_byte_identical`: 모든 항목에서 `join_note(split_note(t)) == t`다. `test_patch_empty_or_same_value_returns_input`: `changes`가 비었거나 키마다 현재 값을 넣으면 결과가 입력과 같다.
- `test_patch_one_key_changes_only_its_lines`: 줄 단위 diff가 그 키의 줄뿐이다. `test_patch_set_then_revert_restores_bytes`: 위 형식으로 적힌 값은 바꿨다 되돌리면 원래 바이트다. `test_patch_refusal_writes_nothing`: 거부 표의 경우마다 예외가 나고 파일이 그대로다.

## 3. `WriteOrigin`과 정책 표

### 3.1 주체와 연산

`WriteOrigin`은 `human_edit`, `human_triggered`, `agent`이고 어느 경로가 어느 값인지는 개요 D-04의 표가 정한다. `origin_detail`은 배치마다 하나인 `<접두어>:<이름>` 문자열(`^[a-z]+:[a-z0-9_.\-]+$`)이다. 접두어는 `api`(`api:notes.save`, `api:approvals.unlink`), `worker`(`worker:ppt_watcher`), `plugin`(`plugin:trajectory_summary`), `llm`(`llm:track_b`), `system`(`system:rollback`, `system:bootstrap`)이다. 정책에서 뜻을 갖는 것은 둘이다. `llm:`은 `candidate` 생성만 할 수 있고, `system:rollback`만 `restore`를 쓸 수 있다. 나머지는 기록용이고 생성 파일의 `generated_by` 값이 된다. 연산은 `create`(C), `overwrite`(O), `patch_frontmatter`(P), `trash`(T), `write_attachment`(A), `write_canvas`(W)와 롤백 전용 `restore`다. unlink, 이동, 이름 바꾸기 연산은 `VaultWriter`에 없다.

### 3.2 정책 표

경로 하나는 정확히 한 클래스에 속한다. 클래스의 패턴과 순서는 3.3의 `path_classes`가 정하고, 위에서부터 처음 일치하는 것이 그 경로의 클래스다. 일치 판정은 패턴과 경로를 모두 NFC+casefold로 바꿔서 한다(`40_literature/@x.md`도 `lit_human`이다). 표에 없는 조합은 거부한다(D-05).

| 클래스 | `human_edit` | `human_triggered` | `agent` |
|---|---|---|---|
| `template`, `lit_human`, `project_hub`, `other_note` | C O P T | 없음 | 없음 |
| `lit_import` | C O P T | C, O(미편집), P(기계 키) | 없음 |
| `candidate` | C(`decision` 값 제한 없음) O P T | C(`decision: pending`), P(기계 키) | C(`decision: pending`), P(기계 키) |
| `ppt_import`, `ppt_knowledge`, `audit_report` | C O P T | C, O(미편집), P(기계 키) | C, O(미편집), P(기계 키) |
| `inbox_note` | C O P T | C | 없음 |
| `entity_note` | C O P T | C, P(선언 키) | P(선언 키) |
| `canvas` | W T | 없음 | 없음 |
| `generated_attachment` | 없음 | A | A |
| `attachment` | 없음 | 없음 | 없음 |

- **배타 생성**: 모든 C와 새 파일 W는 대상이 이미 있으면 `NoteExistsError`다. 덮어쓰기로 바꾸는 옵션은 없다. A는 `PPT_Imports` 아래에서는 배타 생성이고 `Analysis_Plots` 아래에서는 같은 이름의 PNG를 교체한다(6.1).
- **삭제**: T는 `human_edit`만 하고 `.trash/`로 옮기는 것이다(D-30). `restore`는 `system:rollback` 배치가 되돌리는 경로에만 허용한다(7.4).
- **O(미편집)**: 4장의 검사를 통과해야 한다. 실패하면 새 내용을 `.labsb/pending/`에 두고 `generated_file_edited`를 낸다.
- **P(기계 키)**: 파일에 `generated_by`가 있어야 하고, 키가 사람 소유 키(4장), `never_keys`, 스탬프 키가 아니어야 한다. 본문을 바꾸지 않으므로 사람이 본문을 고친 파일에도 허용한다.
- **P(선언 키)**: 노트의 `type`을 `entity_for_type()`으로 찾은 프로파일에서 그 타입이 `analysis.entity`여야 하고, 모든 키가 그 프로파일의 `analysis.state_field`, `analysis.quality_field`, `analysis_plugins[].output_fields` 안에 있어야 한다. 이 집합은 `ProfileRegistry.agent_patch_keys(note_type)`(`01` 1.2)와 같고 `EffectivePolicy.agent_patch_keys(note_type)`가 그대로 돌려준다. 출력 필드, 상태 필드, 품질 필드가 전부이고 그 밖의 엔티티에서는 비어 있다. 플러그인 id와 버전, 입력 해시, 실행 시각은 노트에 쓰지 않으므로(D-18) 이 집합에 넣을 키가 없다.
- **`llm:` 제한**: `origin_detail`이 `llm:`로 시작하는 배치는 `candidate`의 C만 한다. LLM 출력이 `entity_note`의 P에 닿는 길이 없다(`test_llm_origin_patch_entity_note_denied`).
- **위조 방지**: 사람이 아닌 주체가 만드는 `candidate`는 `decision: pending`이어야 한다. 사람이 아닌 주체가 쓰는 `.md` 내용은 2.1의 오류가 없고 중첩 값이 없어야 한다.
- **연결 해제**: `human_edit`의 `candidate` 생성에는 `decision` 제한이 없다. 자동 연결을 풀 때(관련 슬라이드 패널의 "연결 해제", `06` 6.2) `POST /api/approvals/unlink`(`origin_detail`은 `api:approvals.unlink`)가 `decision: rejected`인 후보 레코드를 `human_edit`으로 만든다(D-17, `03` 5.2). 자동 연결 자체는 파일이 아니므로 지울 것이 없다.
- **후보와 가져오기 노트의 기계 키**: 후보 레코드의 키는 개요 6장의 것이고 `slide_hash`를 포함한다. 사람 소유 키는 `decision` 하나다. 워커는 P(기계 키)로 `invalidated`와, 후보를 다시 유효로 돌릴 때의 `slide_hash`, `source_sha256`, `content_hash`를 바꾼다(`03` 5.3). 가져오기 노트의 `source_missing`도 `agent`가 P(기계 키)로 바꾼다(`03` 4.6).
- **`{projects}` 아래**: 사람이 아닌 주체는 frontmatter도 본문도 쓰지 못하고 새 파일도 만들지 못한다(D-05). `.md`는 `project_hub`, `.canvas`는 `canvas`이고 둘 다 `human_edit`만 쓴다.
- **그 밖**: 롤백 보류가 걸린 경로의 `agent` 쓰기는 거부한다(7.4). `human_edit`의 O, P, T와 기존 파일 W는 `if_match`가 필수다(6.4). 크기는 `limits` 이하여야 한다.

### 3.3 `config/rules.yaml`

정책 표의 원본이다. 앱 저장소에 있고(이미지에서는 `/app/config/rules.yaml`) 웹에서 고칠 수 없다. `extra="forbid"`인 Pydantic 모델로 읽는다.

```yaml
version: 1
read_only_roots: [{id: raw, container_path: /data/raw}, {id: ppt_watch, container_path: /data/ppt_watch}]
writable_extensions: {anywhere: [".md", ".canvas"], attachments: [".png"]}
path_classes:                     # 위에서 아래로, 첫 일치. 보호 클래스가 기계 소유 클래스보다 먼저다
  - {id: template, patterns: ["{templates}/**"]}                      # 보호
  - {id: lit_import, patterns: ["{literature}/**/@*.import.md"]}      # 기계 소유
  - {id: lit_human, patterns: ["{literature}/**/*.md"]}               # 보호(사람 해석)
  - {id: project_hub, patterns: ["{projects}/**/*.md"]}               # 보호(frontmatter, 본문, 새 파일)
  - {id: candidate, patterns: ["{ppt_review}/**/*.md"]}               # 기계 소유, 사람 키 decision
  - {id: ppt_import, patterns: ["{ppt_imports}/**/*.import.md"]}      # 기계 소유
  - {id: ppt_knowledge, patterns: ["{ppt_knowledge}/**/*.md"]}        # 기계 소유
  - {id: audit_report, patterns: ["{dashboards}/Weekly_Audit_*.md"]}  # 기계 소유
  - {id: canvas, patterns: ["**/*.canvas"]}                           # 사람
  - {id: generated_attachment, patterns: ["{attachments}/PPT_Imports/**/*.png", "{attachments}/Analysis_Plots/**/*.png"]}
  - {id: attachment, patterns: ["{attachments}/**"]}                  # 사람. 앱은 쓰지 않는다
  - {id: inbox_note, patterns: ["{inbox}/**/*.md"]}                   # 사람
  - {id: entity_note, patterns: ["{entity:*}/**/*.md"]}               # 사람 + 선언된 기계 필드
  - {id: other_note, patterns: ["**/*.md"]}                           # 사람
human_edit: {ops: [create, overwrite, patch_frontmatter, trash, write_canvas], classes_excluded: [generated_attachment, attachment], require_if_match: [overwrite, patch_frontmatter, trash, write_canvas]}
allow:                            # human_edit이 아닌 주체의 허용 목록. 여기 없으면 거부
  - {id: create.machine, origins: [agent, human_triggered], op: create, classes: [candidate, ppt_import, ppt_knowledge, audit_report]}
  - {id: create.by_request, origins: [human_triggered], op: create, classes: [lit_import, inbox_note, entity_note]}
  - {id: overwrite.generated, origins: [agent, human_triggered], op: overwrite, classes: [ppt_import, ppt_knowledge, audit_report], when: [generated_unedited]}
  - {id: overwrite.lit_import, origins: [human_triggered], op: overwrite, classes: [lit_import], when: [generated_unedited]}
  - {id: patch.machine_keys, origins: [agent, human_triggered], op: patch_frontmatter, classes: [candidate, ppt_import, ppt_knowledge, audit_report], when: [machine_keys]}
  - {id: patch.lit_import, origins: [human_triggered], op: patch_frontmatter, classes: [lit_import], when: [machine_keys]}
  - {id: patch.declared_keys, origins: [agent, human_triggered], op: patch_frontmatter, classes: [entity_note], when: [declared_agent_keys]}
  - {id: attach.generated, origins: [agent, human_triggered], op: write_attachment, classes: [generated_attachment]}
  - {id: restore.rollback, origins: [human_triggered], details: ["system:rollback"], op: restore, classes: ["*"], when: [rollback_scope]}
origin_detail_limits: [{prefix: "llm:", only_rules: [create.machine], only_classes: [candidate]}]
content_checks: {candidate_initial: {decision: pending}}   # human_edit이 아닌 주체의 생성에만 적용
generated:
  classes: [lit_import, candidate, ppt_import, ppt_knowledge, audit_report]
  stamp_keys: [generated_by, body_sha256]
  human_owned_keys: {"*": [tags, aliases, cssclasses], candidate: [decision], ppt_import: [project, target], lit_import: [status]}
patch: {never_keys: [type, decision, tags, aliases, cssclasses]}
limits: {max_note_bytes: 5242880, max_attachment_bytes: 20971520}
```

- `{role}`은 `ProfileRegistry.role_paths(role)`의 모든 값으로(3.4의 합집합), `{entity:*}`는 유효한 모든 프로파일의 엔티티 `folder`에서 첫 `{필드키}` 세그먼트 앞까지(예: `20_Measurements`)로 펼친다. `**`는 0개 이상의 폴더, `*`는 한 성분 안의 임의 문자열이다. `PPT_Imports`, `Analysis_Plots`, `Weekly_Audit_`는 코어 상수다. `when`의 값은 코드에 있는 조건 판정기의 이름이고 예시의 넷이 전부다. 모르는 이름은 로드 오류다. `content_checks`의 키도 코드에 있는 것(`candidate_initial`: `candidate`의 `create`, 위반 코드 `candidate_decision_forged`)만 받는다.
- 캔버스와 노트의 연산 구분은 표가 아니라 코드 규칙이다. `.canvas`는 W, T, `restore`만 받고 `.md`는 W를 받지 않는다. 그래서 `human_edit.ops`가 모든 클래스에 걸쳐 있어도 캔버스에 C·O·P가, 노트에 W가 허용되지 않는다.
- `human_owned_keys`의 `project`, `target`은 `03`이 정하는 가져오기 노트의 키를 따르고, `lit_import`의 `status`는 `01` 2.5가 `literature.import_entity`에 허용하는 하나뿐인 사람 소유 필드다. `limits`는 5 MiB와 20 MiB다. (검토 필요)

### 3.4 유효 정책은 합집합이다

- 기동할 때와 `ProfileRegistry.reload()` 뒤에 `EffectivePolicy`를 다시 만든다. 패턴을 유효한 모든 프로파일(내장 + `USER_PROFILES_PATH`)의 값으로 펼쳐 합치므로 활성 프로파일이 무엇이든 결과가 같다. 어느 한 프로파일에서라도 보호 클래스에 걸리는 경로는 보호된다. 검증에 실패한 사용자 프로파일도 `folders` 블록을 읽을 수 있으면 그 역할 폴더 값을 합집합에 넣는다(D-06). 엔티티 폴더와 선언 키는 유효한 프로파일의 것만 쓴다. 프로파일이 정책에 주는 것은 역할의 폴더 값, 엔티티 폴더, 분석 대상 엔티티의 선언 키뿐이고 허용 규칙은 더하지 못한다.
- 로더는 다음을 어기는 `rules.yaml`을 거부한다: `human_edit`이 아닌 주체에게 `template`, `lit_human`, `project_hub`, `other_note`, `attachment`에 대한 연산이나 `trash`를 주는 규칙(`rollback_scope` 조건이 붙은 `restore`는 예외다), `never_keys`에서 `type`이나 `decision`을 뺀 설정.
- 순서도 검사한다. 보호 클래스 `template`, `lit_human`, `project_hub`는 `allow` 규칙이 여는 모든 클래스보다 `path_classes`에서 먼저 나와야 한다. `lit_import`만 `lit_human`, `project_hub`보다 앞에 둘 수 있다(`@*.import.md`를 먼저 가르기 위해서다).
- 그 밖에 로드 오류인 것: `version`이 1이 아님, 중복된 클래스·규칙 id, 잘못된 패턴이나 확장자, `allow`의 `origins`에 `human_edit`, `human_edit.ops`에 `restore`, `require_if_match`에 `ops`에 없는 연산, `stamp_keys`에 `generated_by`나 `body_sha256`이 없음, 기계 소유 클래스가 아닌 클래스의 `human_owned_keys`, 모르는 `content_checks`, `rollback_scope` 조건이 붙은 `restore` 밖의 `"*"` 클래스, `rollback_scope`나 `details: ["system:rollback"]`이 없는 `restore` 규칙.
- 로드에 실패하면 앱은 뜨되 사람이 아닌 주체의 쓰기를 모두 `writes_suspended`(`details.reason: policy_error`)로 거부한다. `human_edit`은 확장자만으로 판정한다: `.md`는 C O P T, `.canvas`는 W T, 그 밖은 없음이고 클래스는 `None`, 크기 한도는 걸지 않는다. `EffectivePolicy.describe()`가 읽기 전용 루트, 펼친 패턴별 허용 연산, 보호 클래스를 돌려주고(로드에 실패했으면 빈 객체) 설정 화면이 이것과 로드 오류를 보여 준다.

### 3.5 `GuardrailViolationError`

필드는 `code`, `path`, `op`, `origin`, `origin_detail`, `path_class`, `rule`(일치한 규칙 id 또는 `None`), `details`다. HTTP 상태로의 대응은 `05`가 정한다.

| `code` | 뜻 |
|---|---|
| `default_deny`, `human_area` | (주체, 연산, 클래스)에 맞는 허용 규칙이 없다. 대상이 `template`, `lit_human`, `project_hub`면 `human_area`다 |
| `delete_forbidden` | 사람이 아닌 주체의 `trash` |
| `generated_file_edited` | 사람이 고친 기계 소유 파일을 덮어쓰려 했다. `details`는 `{reason, pending_id}`이고 `reason`은 `stamp_missing`, `body_edited`, `not_checked` 중 하나다 |
| `patch_key_not_allowed`, `patch_unknown_type`, `not_generated` | 허용되지 않은 키(`details.keys`). 노트에 `type`이 없거나 엔티티가 아니다. P(기계 키)의 대상에 `generated_by`가 없다 |
| `llm_origin_forbidden` | `llm:` 주체가 `candidate` 생성이 아닌 쓰기를 시도했다. `human_edit` 배치에 `llm:`을 붙여도 같다 |
| `candidate_decision_forged` | 사람이 아닌 주체가 `decision`이 `pending`이 아닌 후보를 만들려 했다 |
| `frontmatter_invalid` | 쓰려는 내용의 frontmatter가 오류 상태이거나 평면이 아니다. `details`는 `{fm_error}`, 중첩 값의 `{keys}`, 텍스트가 없으면 `{reason: "text_missing"}`이다 |
| `rollback_hold`, `restore_out_of_scope` | 롤백 보류가 걸린 경로에 대한 `agent` 쓰기. `restore` 대상이 되돌리는 배치의 경로가 아니다 |
| `size_limit` | 크기 한도 초과(`human_edit` 포함). `details`는 `{size, limit}`이다 |
| `writes_suspended` | 정책 로드 실패, 볼트 편입 대기나 읽기 전용(8장), Git 상태 이상(7.5), 감사 로그 기록 불가(5장) 중 하나. `details.reason`이 아래 값이다 |

- `writes_suspended`의 `details.reason`은 `vault_<볼트 상태>`(`vault_read_only` 등. 볼트가 `initialized`가 아니면 `human_edit`에도 적용), `policy_error`, `audit_degraded`(배치 진입 때 `AuditLog.retry()`도 실패), `git_<git 상태>` 또는 `git_<GitError 코드>`(`git_timeout` 등)다. 원인은 배치에 들어갈 때 한 번 정하고(6.2), 그 배치의 쓰기는 경로 해석 뒤 하나씩 이 코드로 거부되어 `denied` 감사 레코드를 남긴다.
- 사람이 아닌 주체의 쓰기를 거부하는 판정 순서는 `llm:` 제한 → `delete_forbidden` → `human_area`·`default_deny` → `rollback_hold`(`agent`만) → `restore_out_of_scope`이다. `origin_detail`이 3.1의 형식이 아니면 거부 코드가 아니라 `ValueError`다(호출 코드의 오류).

## 4. 기계 소유 파일

대상은 `generated.classes`의 다섯 클래스다(D-08).

- **스탬프**: 사람이 아닌 주체가 이 클래스에 C나 O를 하면 `VaultWriter`가 frontmatter에 `generated_by`(값은 `origin_detail`)와 `body_sha256`을 넣는다(없으면 끝에 추가). 호출자는 해시를 계산하지 않는다.
- **정규화**: 해시 대상은 닫는 울타리 뒤의 본문이다. CRLF와 CR을 LF로 → NFC → 줄마다 끝의 공백·탭 제거 → 앞뒤의 빈 줄 제거 → 비어 있지 않으면 끝에 LF 하나 → UTF-8 바이트의 SHA-256(소문자 16진 64자). Git의 줄바꿈 변환, 동기화 도구, 에디터의 마지막 줄바꿈 차이는 사람 편집으로 잡히지 않는다.
- **사람 소유 키**: frontmatter는 해시 밖이다. 덮어쓸 때 기존 파일의 사람 소유 키 값을 새 내용에 옮겨 적고, 나머지 키는 새 내용으로 바뀐다. 사람 소유 키는 `generated.human_owned_keys`의 `"*"`와 그 클래스의 키다(`lit_import`의 `status`는 `01` 2.5의 `literature.import_entity`가 갖는 사람 소유 필드다). 프로파일의 엔티티 선언에서 따로 읽는 키는 없다. 디스크에서 사람이 지운 사람 소유 키는 새 내용에서도 지운다(삭제가 이긴다). 패처가 쓸 수 없는 값(`multiline`)은 원래 줄을 그대로 옮겨 적고, 중첩 값(`unsupported`)은 옮기지 않는다. `test_regenerated_literature_import_keeps_human_status`: 사람이 `status`를 `annotated`로 올린 가져오기 노트를 다시 만들면 본문은 새 내용이고 `status`는 `annotated`다.
- **덮어쓰기 전 검사**: (1) 기존 파일의 frontmatter가 정상이고 `generated_by`가 비어 있지 않고 `body_sha256`이 64자 16진수여야 한다. 아니면 `reason="stamp_missing"`이다. (2) 현재 본문의 정규화 해시가 `body_sha256`과 같아야 한다. 아니면 `reason="body_edited"`다. (3) 통과하면 사람 소유 키를 옮기고 스탬프를 찍은 뒤, 결과 바이트가 디스크와 같으면 쓰지 않는다(`changed=False`, 감사 기록 없음). 60초 루프가 같은 내용을 다시 쓰지 않게 하는 장치다.
- **막힌 쓰기**: 검사에 실패하면 원본은 두고 새 내용 전체를 `.labsb/pending/<pending_id>.md`에, 메타데이터 `{id, path, reason, created_at, origin, origin_detail, batch_id, action, current_sha256, new_sha256, dismissed}`를 `<pending_id>.json`에 저장한 뒤 `generated_file_edited`를 낸다. `pending_id`는 NFC 경로의 SHA-256 앞 16자라서 경로 하나에 대기 항목은 하나이고, 더 새로운 내용이 오면 교체한다.
- **알림**: `(path, new_sha256)`이 처음일 때만 감사 로그에 `blocked`를 남기고 `generated_blocked` 알림을 올린다. 같은 내용으로 다시 막히면 반복하지 않는다. 이 문서가 올리는 알림은 `generated_blocked`, `writes_suspended`, `snapshot_failed`, `batch_commit_failed` 넷이고, 모두 `03` 8.1의 `NotificationService.notify(type, params, fingerprint, path=…)`로 올린다(종류, 수준, `params`는 `03` 8.2). `fingerprint`는 `generated_blocked`가 `new_sha256`, 나머지 셋이 원인 코드(`params.reason`)다. `path`는 `generated_blocked`가 막힌 파일의 경로, 나머지 셋이 `None`이다. 나머지 셋은 원인이 사라진 것을 확인하면 `NotificationService.resolve(type, None)`으로 닫는다(7.5). `VaultWriter`가 받는 알림 창구 `Notifier`(`vault_writer.py`)는 `notify`와 `resolve(type, path) -> int` 두 메서드이고, 알림을 올리거나 닫다가 난 오류는 로그에만 남고 쓰기를 실패시키지 않는다.
- **해소**: "내 것 유지"는 `PendingStore.dismiss(pending_id)`로 `dismissed: true`를 적고 같은 `new_sha256`에 대해 더 묻지 않는다. "새 것 채택"은 `WriteBatch.adopt_pending()`(`human_edit`, `if_match` 필수)으로 대기 내용을 써서 파일을 다시 기계 소유 상태로 돌리고 항목을 지운다. 병합은 에디터에서 직접 저장하는 것이고 그 파일은 사람 편집 상태로 남는다. 읽기는 `PendingStore.list()`와 `PendingStore.get(pending_id)`다.

## 5. 감사 로그

위치는 볼트의 `.labsb/audit_log.jsonl`이다(D-11). 한 줄에 JSON 객체 하나, UTF-8, LF다. 노트 내용, 속성 값, 비밀은 넣지 않는다.

| 필드 | 타입 | 내용 |
|---|---|---|
| `seq`, `ts` | int, string | 1부터 증가하는 번호(기동 시 마지막 줄에서 이어 간다). `now_local()`의 ISO-8601, 밀리초와 오프셋 포함 |
| `result` | string | `allowed`, `denied`, `blocked`, `batch_committed`, `batch_commit_failed`, `snapshot_failed`, `rollback`, `stale_lock_removed` 중 하나 |
| `origin`, `origin_detail`, `batch_id`, `action` | string \| null | 3.1과 6.1의 값 |
| `op`, `path`, `path_class` | string \| null | 3.1의 연산 이름, NFC 볼트 경로, 3.2의 클래스 |
| `rule`, `code` | string \| null | 일치한 규칙 id, 거부 코드 |
| `keys` | string[] \| null | P에서 바꾼 키 이름(값은 넣지 않는다) |
| `before_sha256`, `after_sha256` | string \| null | 파일 바이트의 해시. 생성은 `before`가, 휴지통 이동은 `after`가 `null`이다 |
| `commit`, `details` | string \| null, object \| null | 커밋 sha(`batch_committed`, `rollback`). 커밋할 경로가 남지 않은 배치는 `null`이다(7.3). 건수와 원인(아래) |

- **`details`**: `batch_committed`는 `{paths, excluded, git_excluded}`(커밋한 경로 수, 사람 편집으로 뺀 수, Git 제외로 뺀 수, 7.3), `batch_commit_failed`는 `{reason, paths}`, `snapshot_failed`는 `{reason}`, `rollback`은 `{reverts, paths, skipped, conflicts}`(되돌린 batch id와 건수), `stale_lock_removed`는 `{path, age_s}`, 거부 레코드는 3.5의 `details`(`pending_id` 등)다. 롤백은 요약 레코드 하나와 함께 되돌린 경로마다 연산 `restore`의 `allowed` 레코드를 남긴다.
- **기록 대상**: 성공한 모든 쓰기(`human_edit` 포함, `allowed`), 모든 `GuardrailViolationError`와 쓰기 요청의 `VaultPathError`(`denied`), 막힌 생성 파일 쓰기(`blocked`), 배치 커밋과 그 실패, 스냅샷 실패, 롤백 요약, 오래된 잠금 제거다. 내용이 같아 쓰지 않은 no-op과 `If-Match` 충돌은 기록하지 않는다.
- **쓰기**: `backend/core/audit_log.py`의 `AuditLog`가 `.labsb/audit_log*.jsonl`을 직접 쓴다(D-03의 허용 모듈, 6.3). 전용 잠금 안에서 `O_RDWR|O_APPEND|O_CREAT|O_NOFOLLOW`로 연 파일에 한 레코드를 한 번의 `write()`로 쓴다. 마지막 줄이 줄바꿈 없이 끊겨 있으면 LF를 앞에 붙인다. `denied`, `blocked`, `batch_committed`, `batch_commit_failed`, `snapshot_failed`, `rollback` 레코드는 `fsync`한다. 기록에 실패하면 이미 끝난 쓰기는 되돌리지 않고, 상태를 `audit: degraded`로 바꿔 다시 기록할 수 있을 때까지 사람이 아닌 배치를 `writes_suspended`로 거부한다.
- **기록 실패와 인코딩**: `append()`는 예외를 내지 않는다. 쓰지 못한 레코드는 메모리의 대기열에 두고, 다음 `append()`나 `retry()`(사람이 아닌 배치가 들어올 때 부른다, 6.2)가 순서대로 먼저 쓴다. 다 쓰면 `ok`로 돌아온다. UTF-8로 인코딩할 수 없는 문자열(짝 없는 서로게이트)이 있으면 그 레코드는 ASCII `\u` 이스케이프 JSON으로 쓰고, JSON이 모르는 값은 `<타입 이름>`으로 쓴다. 그래도 인코딩할 수 없는 레코드는 로그에 남기고 버려서 뒤 레코드를 막지 않는다.
- **접근**: `.labsb/`는 점 폴더라 노트 API로 닿지 않는다(1.1). 읽기는 `AuditLog.tail(limit: int = 200, *, before_seq: int | None = None, result: str | None = None, origin: str | None = None) -> list[AuditRecord]` 하나이고 설정 화면이 쓴다. 회전된 파일과 대기열의 레코드도 읽는다. 고치거나 지우는 API는 없다. 해시 체인은 두지 않는다(로컬 단일 사용자 파일이라 조작을 막지 못한다).
- **회전**: 현재 크기에 쓸 레코드를 더한 값이 10 MB(10,000,000바이트)를 넘으면 `audit_log.<YYYYMMDD-HHMMSS>.jsonl`로 이름을 바꾸고 새 파일을 시작한다. 같은 초에 이름이 겹치면 `-1`, `-2`를 붙인다. 앱은 회전된 파일을 지우지 않는다. (검토 필요)

## 6. `VaultWriter`

### 6.1 인터페이스

`backend/core/vault_writer.py`. 동기 API이고 스레드 안전하다. 파일 입출력, `fsync`, `git`이 블로킹이므로 비동기 라우트는 `run_in_threadpool`로 부른다. 모든 쓰기는 배치 안에서 한다.

```python
class VaultWriter:
    def __init__(self, *, paths: VaultPathConfig, policy: EffectivePolicy, profiles: ProfileRegistry, index: Indexer,
                 git: GitSnapshotManager, audit: AuditLog, pending: PendingStore,
                 vault_state: VaultState | None = None, notifier: Notifier | None = None) -> None: ...
    def batch(self, origin: WriteOrigin, origin_detail: str, action: str) -> ContextManager[WriteBatch]: ...
    def is_held(self, path: str) -> bool: ...          # 롤백 보류 여부(7.4)
    def peek_sequence(self, scope: SequenceScope) -> int: ...   # 쓰지 않고 다음 순번만(10.3)
    def commit_human_edits(self, *, wait_s: float | None = None) -> SnapshotInfo | None: ...   # 배치 뮤텍스 안에서 [human] 커밋(7.3). wait_s 안에 뮤텍스를 못 잡으면 None
    def rollback_preview(self, batch_id: str) -> RollbackResult: ...
    def rollback(self, batch_id: str) -> RollbackResult: ...    # system:rollback 배치로 7.4를 실행
    def set_policy(self, policy: EffectivePolicy) -> None: ...  # 프로파일 변경 뒤 새 정책(3.4)
    def refresh_attachment_dirs(self) -> None: ...     # VaultPathConfig.attachment_dirs를 다시 펼친다
    def set_notifier(self, notifier: Notifier | None) -> None: ...   # Notifier: notify(type, params, fingerprint, *, path), resolve(type, path) -> int
    def resolve_suspension_if_recovered(self) -> bool: ...   # 사람이 아닌 배치가 지금 허용되면 writes_suspended를 닫고 True(7.5)
class WriteBatch:
    id: str                                            # "YYYYMMDDTHHMMSS-<6 hex>", now_local() 기준
    def create(self, path: str, text: str) -> WriteResult: ...
    def create_with_sequence(self, scope: SequenceScope, render: Callable[[int], tuple[str, str]]) -> WriteResult: ...
    def overwrite(self, path: str, text: str, *, if_match: str | None = None,
                  envelope: Literal["keep", "as_is"] = "as_is") -> WriteResult: ...
    def write_generated(self, path: str, text: str) -> WriteResult: ...   # 없으면 create, 있으면 overwrite
    def patch_frontmatter(self, path: str, changes: Mapping[str, PatchValue], *, if_match: str | None = None) -> WriteResult: ...
    def trash(self, path: str, *, if_match: str) -> WriteResult: ...
    def write_attachment(self, path: str, data: bytes) -> WriteResult: ...
    def write_canvas(self, path: str, text: str, *, if_match: str | None = None) -> WriteResult: ...
    def adopt_pending(self, pending_id: str, *, if_match: str) -> WriteResult: ...   # human_edit 전용(4장)
    def restore_batch(self, batch_id: str) -> RollbackResult: ...   # VaultWriter.rollback이 부른다(7.4)
# WriteResult(path, op, changed, before_sha256, after_sha256, filled_keys=(), trashed_to=None)
#   filled_keys: ⟦?⟧로 채운 필수 키(10.2). trashed_to: trash()가 옮긴 ".trash/<이름>"(NFC)
```

- 오류는 모두 `VaultWriteError`의 하위 클래스다: `NoteExistsError`(`note_exists`), `NameConflictError`(`name_conflict`), `WriteConflictError`(`write_conflict`), `IfMatchRequiredError`(`precondition_required`), `CanvasInvalidError`(`canvas_invalid`), `SequenceExhaustedError`, 닫힌 배치에 쓰면 `BatchClosedError`. 정책 거부는 3.5의 `GuardrailViolationError`, 경로 거부는 1.1의 `VaultPathError`다.

- `action`은 사람이 읽는 한 줄 설명이고 커밋 제목과 감사 로그에 쓴다. 줄바꿈과 제어 문자를 지우고 72자로 자른다. `overwrite`의 `envelope="keep"`은 에디터 저장용이다. 기존 파일의 BOM을 다시 붙이고, 기존 줄바꿈이 전부 CRLF면 새 텍스트의 LF를 CRLF로 바꾼다.
- `write_canvas`는 `if_match=None`이면 배타 생성, 아니면 덮어쓰기다. JSON 객체로 파싱되는지만 본다. JSON Canvas 스키마 검증은 `05` 5.2의 캔버스 백엔드가 호출 전에 한다. 디스크에 이미 있던 위반은 그대로 통과시키고 새로 생긴 위반만 거부한다(D-22). `write_attachment`는 같은 바이트면 no-op이고, `PPT_Imports` 아래는 배타 생성(다른 바이트면 `NoteExistsError`), `Analysis_Plots` 아래는 교체를 허용한다.
- `trash`는 `.trash/<basename>`으로 옮기고, 같은 이름이 있으면 `.trash/<stem> <YYYYMMDD-HHMMSS><ext>`, 그것도 있으면 `<stem> <YYYYMMDD-HHMMSS> 2<ext>`, `3`, …으로 옮긴다. 이름 고르기와 이동은 `git_manager.move_to_trash()`가 롤백(7.4)과 같은 프로세스 전역 잠금 안에서 한다. 대상이 이미 없으면 `WriteConflictError`다. 옮긴 위치는 `WriteResult.trashed_to`로 돌려준다. `.trash/`는 API로 닿지 않으므로 복원은 파일 관리자나 Obsidian에서 한다.
- `write_generated`는 생성과 덮어쓰기 모두에서 10.2의 필수 필드 채우기를 한다. `adopt_pending`은 대기 내용을 `if_match`와 함께 덮어쓰고 `PendingStore.remove()`로 항목을 지운다.

### 6.2 배치의 수명

- **진입**: 사람이 아닌 배치는 배치 뮤텍스를 잡는다(한 번에 하나). 볼트 상태(8.3), 정책, 감사 로그(`degraded`면 `retry()`를 한 번 해 본다), Git 상태(7.5)를 이 순서로 확인해 이상이 있으면 그 배치의 쓰기는 모두 `writes_suspended`다(원인은 3.5). 이때 `writes_suspended` 알림을 원인 코드를 `fingerprint`로 올리고, 이상이 없으면 열린 `writes_suspended` 알림을 닫는다(7.5). `human_edit` 배치는 뮤텍스 없이 들어오고 볼트 상태만 본다.
- **스냅샷**: 사람이 아닌 배치가 디스크를 실제로 바꾸는 첫 쓰기 직전에, 작업 트리에 변경이 있으면 `[agent-snapshot] <action>`을 커밋한다. 실패하면 `SnapshotFailedError`를 내고 그 배치는 아무것도 쓰지 않는다.
- **스냅샷 뒤의 외부 변경**: 스냅샷을 이미 만든 배치가 다른 경로를 쓸 때, 그 경로가 HEAD와 다르면(스냅샷 뒤 Obsidian에서 저장했다) 쓰기 전에 그 경로 하나만 담은 `[agent-snapshot] <action>`을 커밋해 사람의 편집을 `[agent]` 커밋 밖에 둔다(`snapshot_paths`). 이 배치가 이미 쓴 경로의 디스크 해시가 배치가 쓴 해시와 다르면 다시 쓰지 않고 `WriteConflictError`다.
- **종료**: 바뀐 경로 가운데 Git이 추적하는 것이 있으면 `[agent]` 커밋을 만든다(7.3). 예외로 끝나도 이미 쓴 파일은 되돌리지 않고, 그때까지 쓴 경로로 `[agent]` 커밋을 만들어 롤백할 수 있게 한 뒤 예외를 다시 던진다. 커밋이 실패하면 예외를 내지 않고 감사 `batch_commit_failed`와 알림만 남긴다(7.5). `human_edit` 배치는 바뀐 파일이 있을 때 유휴 타이머만 다시 시작한다(7.3).
- **범위**: 배치는 쓰기 단계만 감싼다. 렌더링, 플러그인 실행, Claude 호출 같은 느린 계산은 배치를 열기 전에 끝낸다. 배치가 열려 있는 동안 다른 배치는 기다리지만 사람의 저장은 기다리지 않는다.

### 6.3 쓰기 한 건의 순서

1. `resolve_vault_path()`로 경로를 검증한다.
2. 클래스를 정하고 (주체, 연산, 클래스)로 정책을 판정한다.
3. 경로 잠금을 잡는다. 키는 NFC+casefold 경로(`path:` 접두)이고 여러 개면 정렬 순서로 잡는다. 이 쓰기가 새로 만들 폴더마다 `dir:`+그 폴더의 NFC+casefold 경로를, 배타 생성인 `.md`는 `name:`+노트 이름(`.md`를 뗀 basename)의 NFC+casefold를 같은 잠금 표에서 함께 잡는다. 새 폴더가 있었으면 잠금 안에서 경로를 다시 해석한다(그 사이 다른 쓰기가 같은 폴더를 다른 표기로 만들었을 수 있다).
4. 현재 바이트를 `O_NOFOLLOW`로 읽어 `before_sha256`을 구한다. 배타 생성과 이름 유일성을 먼저 판정하고(대상이 있으면 `NoteExistsError`), 그다음 `if_match`를 검사한다. 없는 파일을 덮어쓰려 하면 `WriteConflictError`다.
5. 새 바이트를 만든다. 순서는 필수 필드 채우기(10.2) → 사람 소유 키 옮기기(덮어쓰기만, 4장) → 스탬프다. 패처의 거부(2.3)는 판정이 끝난 뒤에 낸다.
6. 내용에 의존하는 판정을 한다(`EffectivePolicy.check_content`): 4장의 미편집 검사, 패치 키, 후보의 `decision`, 평면 YAML, 크기. 그다음 미뤄 둔 패처 거부를 낸다. 결과가 디스크와 같으면 `changed=False`로 끝낸다.
7. 사람이 아닌 배치의 첫 유효 쓰기면 스냅샷을 만든다. 이미 만들었으면 6.2의 외부 변경 처리를 한다.
8. 같은 폴더에 임시 파일 `.lsb-<16 hex>.tmp`를 `O_CREAT|O_EXCL|O_NOFOLLOW`로 만들어 쓰고 `fsync`한 뒤 `os.replace()`로 교체하고 디렉터리를 `fsync`한다(지원하지 않는 파일 시스템의 오류는 무시한다). 모드는 기존 파일의 모드, 새 파일은 `0644`다. 없는 상위 폴더는 `0755`로 만든다.
9. 잠금 안에서 `Indexer.apply_own_write()`(9.5)를 부르고 감사 레코드를 쓴다. 이 경로에 롤백 보류가 걸려 있고 배치가 `human_triggered`면 보류를 푼다. 색인 갱신이 실패하면 로그에 남기고 `request_reconcile()`을 부른다(쓰기는 성공이다).

배타 생성은 8단계에서 `os.replace()` 대신 `os.link(tmp, target)`을 쓰고 임시 파일을 지운다. 대상이 있으면 `NoteExistsError(path)`다. hard link가 `EPERM`, `ENOTSUP`, `EOPNOTSUPP`, `EXDEV`, `EMLINK`로 실패하는 마운트에서는 대상을 `O_CREAT|O_EXCL`로 직접 열어 쓴다.

새 노트의 basename이 볼트 전체의 `.md` 가운데 유일해야 한다는 규칙(`01` 4장)은 `VaultWriter`가 강제한다. 주체와 상관없이 `.md`를 새로 만드는 모든 쓰기(`create`, `create_with_sequence`, `write_generated`의 생성)가 4단계에서 `Indexer.find_by_name()`(9.6)으로 색인의 `name_key`가 같은 `.md`를 찾고, 있으면 쓰지 않고 `NameConflictError(name, existing_path)`를 낸다(`05`의 409 `name_conflict`). 앱 자신의 쓰기는 색인에 바로 반영되므로(9.5) 방금 만든 노트도 잡힌다. 색인이 `building`이면 검사할 수 없으므로 `IndexNotReadyError`다. 폼과 일괄 가져오기의 미리보기는 같은 조회로 미리 알려 줄 뿐이고 판정은 이 검사다. 이미 있는 중복은 고치지 않는다.

D-03의 테스트는 `backend/tests/test_vault_writes_only_through_writer.py`다. 볼트 아래를 바꿀 수 있는 모듈은 `vault_writer.py`, `git_manager.py`(롤백, 휴지통 이동, 롤백 보류 기록), `vault_state.py`(`.labsb/`의 상태 파일과 첫 기동의 시드 복사), `audit_log.py`(`.labsb/audit_log*.jsonl`만) 넷이다. 검사는 둘이다. `backend/` 전체의 AST를 훑어 다른 모듈에 파일 쓰기 호출이 없는지 보는 정적 검사(`test_vault_writes_only_through_writer`)와, `sys.addaudithook`으로 쓰기 모드 `open`, `os.rename`(`os.replace` 포함), `os.remove`(`os.unlink` 포함), `os.mkdir`, `os.rmdir`, `os.link`, `os.symlink`, `os.truncate`, `shutil.rmtree` 이벤트를 받아 볼트 루트 아래를 바꾸는 호출의 모듈을 보는 실행 검사다. 실행 검사는 `VaultWriter`의 쓰기 시나리오(`test_writer_scenario_touches_vault_only_from_allowed_modules`)와, 시드 복사부터 워커의 첫 틱까지 앱 전체(`test_seed_first_tick_touches_vault_only_from_allowed_modules`)에서 돈다.

### 6.4 `If-Match`, 충돌, 잠금

- `if_match`는 읽을 때 받은, 파일 전체 바이트의 SHA-256(소문자 16진)이다. 색인의 `sha256`과 같은 값이다(D-09).
- `human_edit`의 O, P, T와 기존 파일 W는 `if_match`가 없으면 요청 오류다. 워커는 선택이다. 워커의 패치는 잠금 안에서 다시 읽고 선언 키의 줄만 바꾸므로 필요 없고, 읽은 내용을 바탕으로 전체를 다시 쓰는 워커는 넘겨야 한다.
- 디스크의 해시가 다르면 쓰지 않고 `WriteConflictError`를 낸다. 필드는 `path`, `expected_sha256`, `actual_sha256`(파일이 없어졌으면 `None`), `actual_mtime`이다. API는 409로 돌려주고 현재 내용을 붙여 화면이 차이를 보여 준다(`05`). 워커는 다시 읽어 최대 3회 재시도한다.
- Obsidian 같은 외부 프로세스와는 잠금을 공유하지 못한다. 교체 직전의 재확인(4단계)으로 창을 줄일 뿐이고, 그 창 안의 외부 쓰기는 다음 읽기의 해시 차이로 드러난다.
- `actual_mtime`은 오프셋을 포함한 로컬 ISO-8601이다.
- **잠금 순서**: 배치 뮤텍스(볼트 전체: 사람이 아닌 배치, `[human]` 커밋, 롤백) → 순번 잠금(`create_with_sequence`) → 경로 잠금(쓰기 한 건의 `path:`·`dir:`·`name:` 키(6.3), 배치 커밋 때는 그 배치의 경로 전부, 롤백 때는 되돌릴 범위 전부) → Git 큐(모든 `git` 호출을 직렬로) → 색인 쓰기 잠금 → 감사 잠금. 여러 잠금은 이 순서로만 잡는다.

## 7. `GitSnapshotManager`

### 7.1 호출 규칙

`backend/core/git_manager.py`. 모든 호출은 셸 없이 인자 배열로 띄운 짧은 `git` 프로세스 하나다(D-10). 고정 접두는 다음과 같다.

```text
git -C <vault> -c safe.directory=<vault> -c core.quotepath=false -c core.hooksPath=/dev/null
    -c core.fsmonitor=false -c core.autocrlf=false -c commit.gpgsign=false
    -c user.name="Lab Second Brain" -c user.email=labsb@localhost <명령>
```

- **환경**은 허용 목록으로 새로 만든다: `PATH`, `TZ`(없으면 `Asia/Seoul`), `HOME`(`<STATE_PATH>/home`), `XDG_CACHE_HOME`과 `MPLCONFIGDIR`(그 아래, 8.2), `LANG`과 `LC_ALL`(`C.UTF-8`), `NO_COLOR=1`, `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`, `GIT_CEILING_DIRECTORIES`(볼트의 부모), `GIT_LITERAL_PATHSPECS=1`, `GIT_TERMINAL_PROMPT=0`, 읽기 명령에는 `GIT_OPTIONAL_LOCKS=0`, 커밋에는 `GIT_AUTHOR_DATE`와 `GIT_COMMITTER_DATE`(`now_local()`, 10.1). `PATH`부터 `NO_COLOR`까지는 모든 자식 프로세스에 공통인 `backend/core/proc.py`의 `run_tool()`이 만들고 `GIT_`으로 시작하는 것은 이 모듈이 더한다. API 키를 포함해 다른 변수는 넘기지 않는다.
- **명령을 실행하게 하는 저장소 설정**: 고정 접두로 막지 못하는 저장소 로컬·작업 트리 설정(`filter.*`, `diff.*.textconv`, `diff.*.command`, `diff.external`, `include.*`, `includeIf.*`, `core.attributesFile`, `core.sshCommand`, `core.pager`, `core.editor`, `core.askPass`)은 `git config --list -z --show-scope --no-includes`로 읽어 찾는다(설정 파일의 stat이 같으면 다시 읽지 않는다). 하나라도 있으면 상태가 `git: unsafe_config`이고 사람이 아닌 쓰기는 `writes_suspended`다(7.5). 편입할 때는 첫 `status`보다 먼저 검사해 거절한다(7.2). 설정을 읽지 못하면 `unsupported_layout`이다.
- **식별자와 `safe.directory`**: 사용자와 시스템 설정을 읽지 않으므로 어느 호스트에서나 동작이 같다. 그래서 둘 다 호출마다 `-c`로 준다(저장소 로컬 설정으로는 소유권 검사를 풀 수 없다). 사용자 설정 파일은 고치지 않는다. `GIT_CEILING_DIRECTORIES`는 바깥 저장소에 커밋하는 일을 막는다.
- **경로와 한글 이름**: 경로는 인자가 아니라 `--pathspec-from-file=- --pathspec-file-nul`로 표준 입력에 넘기고 출력은 `-z`로만 파싱한다. `GIT_LITERAL_PATHSPECS`는 `[그룹미팅] 발표.md`의 대괄호가 glob으로 읽히는 것을 막는다. 한글, 공백, 대괄호, `-`로 시작하는 이름이 이 방식으로 커밋되는 것을 확인했다. 넘기는 경로는 `disk_rel`이다. `core.quotepath=false`는 사람이 호스트에서 로그를 볼 때를 위한 것이다.
- **커밋 주체는 앱 하나다**: 호스트의 macOS git(`core.precomposeunicode=true`)과 컨테이너의 git이 NFD 이름의 파일을 번갈아 커밋하면 같은 파일이 두 경로로 들어갈 수 있다. 호스트 git은 읽기(`log`, `diff`)와 `push`에만 쓰도록 README로 안내한다.
- 쓰지 않는 명령은 `reset`, `rebase`, `checkout`, `stash`, `clean`, `push`, `pull`, `fetch`, `gc`, 그리고 브랜치·원격·사용자 설정을 바꾸는 명령이다. 훅은 `core.hooksPath=/dev/null`과 `--no-verify`로 실행하지 않는다. 시간 제한은 60초, `add`와 `commit`은 300초다. (검토 필요) 시간 초과, 실행 파일 없음, 실패는 `GitError`의 코드 `git_timeout`, `git_unavailable`, `git_failed`다.

### 7.2 초기화, 편입, 추적 제외

| `<vault>/.git` | 동작 |
|---|---|
| 없음 | `git init -q -b main`. 저장소 로컬 설정에 `core.autocrlf=false`, `core.quotepath=false`를 쓴다. 제외 블록을 쓰고 `git add -A -- .` 뒤 `git commit -q --no-verify --allow-empty -m "[agent-snapshot] bootstrap"`으로 HEAD를 만든다. 이미 초기화된 볼트(`vault.yaml`이 있음)에서 `.git`이 없어졌으면 기동할 때 같은 초기화를 한다. 초기화 전의 상태는 `git: unsupported_layout`이다 |
| 디렉터리 | 편입한다. `rev-parse --show-toplevel`이 볼트와 같아야 하고, 명령을 실행하게 하는 저장소 설정(7.1)이 없어야 하고, 작업 트리가 깨끗해야 한다(D-10). 설정 검사는 첫 `status`보다 먼저 하고(정리 필터는 `status`에서 이미 실행된다), 걸리면 `adoption_unsafe_git_config`로 거절한다(8.3). 깨끗함의 판정은 아래 제외 블록의 내용을 `<STATE_PATH>/tmp/`의 임시 파일에 쓰고 `-c core.excludesFile=<그 파일>`을 더한 `status --porcelain=v1 -z --untracked-files=all`의 출력이 비어 있는 것이다. 이때 저장소에는 아무것도 쓰지 않는다. 앱이 편입 뒤 제외할 경로의 추적되지 않은 파일(`.DS_Store`, `.trash/`)은 변경으로 세지 않고, 추적 중인 파일의 수정은 센다. 깨끗하지 않으면 아무것도 쓰지 않고 `adoption_dirty_worktree`로 거절한다(8.3). 커밋하지 않은 변경이 첫 스냅샷에 섞이지 않게 하기 위해서다. 통과하면 제외 블록만 더하고 설정, 브랜치, 원격, 사용자의 `.gitignore`는 건드리지 않는다. 현재 브랜치에 커밋한다. 첫 커밋은 만들지 않는다 |
| 파일(서브모듈, 연결된 작업 트리) | 지원하지 않는다. 상태 `git: unsupported_layout`. `.git`이 디렉터리여도 볼트가 저장소의 최상위가 아니면 같다. 이런 폴더의 편입 자체는 막지 않고(`vault.yaml`만 쓴다) Git 상태가 `unsupported_layout`으로 남아 사람이 아닌 쓰기가 멈춘다 |

추적 제외는 `.git/info/exclude`의 `# >>> labsb`와 `# <<< labsb` 표식 사이 블록으로 관리하고 기동할 때마다 블록 안만 다시 쓴다(내용이 같으면 쓰지 않는다). 내용은 `.labsb/`, `.trash/`, `.obsidian/workspace*.json`, `.lsb-*.tmp`, `.DS_Store`, 그리고 `vault.yaml`의 `git.track_generated_attachments`가 `false`(기본, 개요 9장 2번)일 때 3.4의 합집합과 같은 프로파일(유효한 모든 프로파일과 `folders`를 읽을 수 있는 무효 사용자 프로파일)의 `<attachments>/PPT_Imports/`와 `<attachments>/Analysis_Plots/`다. 폴더 이름의 glob 문자(`\ * ? [ ]`)는 `\`로 이스케이프해 글자 그대로 맞게 쓴다. `.lsb-*.tmp`와 `.DS_Store`는 D-10의 목록에 이 문서가 더한 것이다. (검토 필요)

프로파일이 바뀌면(3.4) `AppContext.apply_profile_change()`가 `VaultState.refresh_git_excludes(registry)`를 불러 첨부 폴더 목록을 다시 펼치고, 초기화된 볼트이면 제외 블록을 바로 다시 쓴다. 편입 전에는 편입 판정에 쓸 목록만 바뀐다. 7.3의 거름도 이 목록을 쓴다(`is_git_excluded`: NFC+casefold 접두 비교).

편입 판정의 테스트는 `test_adopt_repo_with_only_app_excluded_untracked_files_is_clean`과 `test_adopt_repo_with_modified_tracked_file_is_refused`다. 임시 제외 파일의 이름은 `<STATE_PATH>/tmp/labsb-exclude-*`이고 판정이 끝나면 지운다.

### 7.3 커밋 방식

| 커밋 | 시점 | 담는 것 | 명령 |
|---|---|---|---|
| `[agent-snapshot] <action>` | 사람이 아닌 배치의 첫 유효 쓰기 직전, 작업 트리에 변경이 있을 때 | 작업 트리 전체(제외 규칙 적용) | `status --porcelain=v1 -z --untracked-files=all` → `add -A -- .` → `commit -q --no-verify -m` |
| `[agent-snapshot] <action>`(경로 단위) | 스냅샷을 만든 배치가 HEAD와 다른 경로를 처음 쓰기 직전(6.2) | 그 경로 하나 | `[agent]`와 같은 명령, 트레일러 없음 |
| `[agent] <action> (batch <id>)` | 배치 종료, 커밋할 경로가 남을 때 | 그 배치가 쓴 경로 가운데 Git이 추적하는 것만 | `status --porcelain=v1 -z --ignored=matching --untracked-files=all` → `add -A --pathspec-from-file=- --pathspec-file-nul` → `diff --cached --name-only -z --no-renames` → `commit -q --no-verify --only --pathspec-from-file -m <제목> -m <트레일러>` |
| `[human] edits (<n> files)` | 마지막 `human_edit` 쓰기 뒤 유휴 시간이 지났을 때와 앱 종료 때 | 작업 트리 전체 | 스냅샷과 같다 |
| `[rollback] <action> (batch <id>)` | 롤백(7.4) | 되돌린 경로만(같은 거름) | `[agent]`와 같다 |

- `[agent]` 커밋의 본문은 트레일러 다섯 줄이다: `Lsb-Batch: <batch id>`, `Lsb-Origin: <WriteOrigin>`, `Lsb-Origin-Detail: <origin_detail>`, `Lsb-Snapshot: <[agent-snapshot] 커밋의 sha 또는 none>`, `Lsb-Excluded: <n>`. 목록과 롤백은 제목이 아니라 `Lsb-Batch`로 배치를 찾는다. 분석 배치에서는 `Lsb-Origin-Detail`의 `plugin:<id>`가 노트 밖에 남기는 출처 기록의 하나다(D-18).
- 배치 커밋은 그 배치의 경로 잠금을 모두 잡고 한다. 경로마다 디스크의 해시가 배치가 마지막으로 쓴 해시와 같은지 보고, 다르면(쓰기와 커밋 사이에 사람이 저장했다) 그 경로를 커밋에서 뺀다. 뺀 수는 `Lsb-Excluded`와 감사 로그에 남고, 그 파일은 다음 `[human]`이나 `[agent-snapshot]` 커밋에 들어간다. 그래서 `[agent]` 커밋에는 사람의 편집이 섞이지 않고 롤백이 사람의 편집을 되돌리지 않는다.
- 작업 트리 전체를 담는 커밋(`[agent-snapshot]`, `[human]`)은 배치 뮤텍스 안에서만 만든다. 열려 있는 배치의 쓰다 만 결과가 `[human]` 커밋에 들어가지 않는다. Obsidian에서 한 편집은 `VaultWriter`를 거치지 않으므로 다음 `[agent-snapshot]`이나 `[human]` 커밋에 함께 들어간다. 제외된 첨부(PNG)는 어떤 커밋에도 없다.
- **Git에서 제외된 경로 거르기**: 배치 커밋과 롤백 커밋에 넘길 경로 목록에서, 7.2의 제외 블록에 든 폴더 아래의 경로(`git.track_generated_attachments`가 `false`일 때 클래스 `generated_attachment`의 경로)를 `git`을 부르기 전에 앱 코드에서 뺀다. 제외된 경로가 하나라도 섞이면 `add`와 `commit --only`가 모두 실패하기 때문이다. 판정은 제외 블록에 펼쳐 쓴 것과 같은 폴더 목록으로 하고 `git check-ignore`는 쓰지 않는다(`GIT_LITERAL_PATHSPECS=1`에서 동작하지 않는다). 이렇게 뺀 경로는 `Lsb-Excluded`에 세지 않는다. 사용자의 `.gitignore`가 무시하는 경로도 같은 이유로 뺀다. 커밋마다 작업 트리 전체에 `status --porcelain=v1 -z --ignored=matching --untracked-files=all`을 한 번 돌려 무시되는 경로를 찾고 `add --force`는 쓰지 않는다. 두 가지로 뺀 수는 감사 레코드 `batch_committed`의 `details.git_excluded`에 남는다(5장). `add` 뒤 `diff --cached`로 실제로 바뀐 것이 없으면 커밋하지 않는다. 남는 경로가 없으면 커밋을 만들지 않고 배치를 정상 종료하며 감사 레코드 `batch_committed`의 `commit`은 `null`이다. 그런 배치는 스냅샷 목록에 없고 롤백할 수 없다. 테스트는 `test_batch_commit_leaves_out_git_excluded_attachments`(노트와 플롯을 쓴 배치의 `[agent]` 커밋에 노트만 있다)와 `test_batch_with_only_excluded_paths_makes_no_commit`이다.
- `[human]` 커밋의 유휴 시간은 10분이고 생성자 인자 `human_idle_seconds: float = 600`으로 받는다. (검토 필요)
- 유휴 타이머와 종료 훅은 `commit_human_edits()`(7.4)를 부른다. 테스트는 타이머를 기다리지 않고 이 메서드를 직접 부른다(`test_human_edit_allowed_and_human_commit_created`: 사람의 저장이 허용되고 `[human]` 커밋이 생긴다).
- 유휴 타이머의 커밋은 배치 뮤텍스를 기한 없이 기다린다. 앱 종료 때의 커밋은 한도가 있다. 종료 훅(`AppContext.close()`)은 유휴 타이머를 끄고, 볼트가 `initialized`일 때만 `VaultWriter.commit_human_edits(wait_s=FINAL_HUMAN_COMMIT_WAIT_S)`(3초, `app_context.py`)를 부른다. 3초 안에 뮤텍스를 잡지 못하면(감독자가 유예 시간 뒤 버린 작업이 아직 배치를 쥐고 있다, `03` 1.3) 경고 한 줄을 로그에 남기고 커밋하지 않는다. 편집은 작업 트리에 그대로 남는다. Git 오류로 실패해도 로그에만 남긴다. 이 한도는 종료 전체가 compose의 30초 종료 유예 안에 끝나게 하기 위한 것이다(`07` 4.2).
- 다음 기동은 커밋하지 않은 변경이 있는 작업 트리를 그대로 받아들이고(8.3), 볼트가 `initialized`이면 기동할 때 `[human]` 유휴 타이머를 한 번 건다(`AppContext.arm_human_commit_timer()`). 그래서 남은 편집은 유휴 시간 뒤의 `[human]` 커밋이나, 그보다 먼저 오는 사람이 아닌 배치의 `[agent-snapshot]`에 들어간다.

### 7.4 목록, 차이, 롤백

```python
def status(self) -> GitStatusInfo: ...                              # 읽기 전용. (state, branch, head, dirty_files, remotes, upstream, ahead)
def list_snapshots(self, limit: int = 50, *, kind: str | None = None) -> list[SnapshotInfo]: ...
def changed_files(self, sha: str) -> list[FileChange]: ...          # FileChange(path, status: "A" | "M" | "D")
def patch(self, sha: str, path: str) -> str: ...                    # unified diff, 문맥 3줄
def rollback_preview(self, batch_id: str) -> RollbackResult: ...    # 쓰지 않고 아래 표의 분류만 돌려준다
def rollback(self, batch_id: str, *, rollback_batch_id: str | None = None,
             restorable: Collection[str] | None = None) -> RollbackResult: ...   # RollbackResult(batch_id, commit, reverted: list[str], skipped, conflicts)
def commit_human_edits(self) -> SnapshotInfo | None: ...            # [human] 커밋(7.3). 작업 트리가 깨끗하면 None
```

- `RollbackResult.skipped`와 `conflicts`의 항목은 `{path, reason}`이다. `reason`은 아래 표의 값이고 `skipped`는 `already_gone`, `already_reverted`, `conflicts`는 `modified_after_batch`, `missing`, `unsupported_change`다. 미리보기에서는 `commit`이 `None`이다.
- `GitStatusInfo`는 `05` 3.13이 그대로 싣는다. `state`는 8.3의 `git` 값, `branch`는 `symbolic-ref --short -q HEAD`, `head`는 `rev-parse -q --verify HEAD`, `dirty_files`는 `status --porcelain=v1 -z`의 항목 수다. `remotes`는 `git remote`가 주는 이름만이고 URL은 읽지 않는다(토큰이 들어 있을 수 있다). `upstream`은 `rev-parse --abbrev-ref --symbolic-full-name @{upstream}`, `ahead`는 `rev-list --count @{upstream}..HEAD`이고 upstream이 없으면 둘 다 `None`이다. 로컬 참조만 보고 `fetch`는 하지 않는다.
- `SnapshotInfo`의 필드는 `sha`, `committed_at`, `subject`, `kind`(`agent-snapshot` \| `agent` \| `human` \| `rollback` \| `other`), `batch_id`, `origin_detail`, `files_changed`, `reverts`(`[rollback]` 커밋이 되돌린 batch id), `rolled_back`(이 `[agent]` 커밋을 되돌린 `[rollback]` 커밋이 뒤에 있는지)다. 네 접두어가 아닌 커밋(편입한 저장소의 사용자 커밋)은 `other`이고 롤백 대상이 아니다.
- 목록은 `git log -n <limit> --format=%H%x1f%cI%x1f%s%x1f%(trailers:key=Lsb-Batch,valueonly)%x1f%(trailers:key=Lsb-Origin-Detail,valueonly)%x1f%(trailers:key=Lsb-Reverts,valueonly)%x1e`, 차이는 `git diff-tree --root -r --no-renames --no-commit-id --name-status -z <sha>`와 `git show --format= --patch --no-color --no-ext-diff --no-textconv -U3 --root <sha> -- <path>`로 얻는다. 첫 커밋에는 부모가 없어서 `--root`가 필요하다. 목록은 `log HEAD`를 200개씩 넘겨 읽어 `kind`로 거르고, `files_changed`는 고른 커밋 전부를 `diff-tree --stdin --root -r --no-renames --raw -z` 한 번으로 센다.

롤백은 `[agent]` 커밋 `C` 하나를 되돌린다. `P`는 `C`의 부모다.

1. 확인: `git log HEAD`를 최신부터 읽어 `Lsb-Batch`가 `batch_id`인 `[agent]` 커밋을 찾는다(HEAD의 조상인 것만 나온다). 그보다 뒤에 그것을 되돌린 `[rollback]` 커밋이 있으면 `RollbackNotApplicableError(batch_id, "already_rolled_back")`, 못 찾으면 `"batch_not_found"`다.
2. `VaultWriter.rollback()`이 `human_triggered`, `system:rollback`, action `rollback <batch_id>`로 배치를 열고 `WriteBatch.restore_batch()`를 부른다. 배치 뮤텍스를 잡으므로 다른 배치는 기다린다.
3. `restore_batch`는 미리보기의 분류(되돌릴 경로, `skipped`, `conflicts`)를 범위로 삼아 그 모든 경로에 `restore` 정책 판정을 먼저 하고(정지 상태면 여기서 `writes_suspended`), 범위 전체의 경로 잠금을 잡은 뒤 `GitSnapshotManager.rollback(batch_id, rollback_batch_id=<롤백 배치 id>, restorable=<허가된 경로>)`를 부른다.
4. 작업 트리에 변경이 있으면 `[agent-snapshot] rollback <batch_id>`로 먼저 보존한다(배치의 표준 동작).
5. `diff-tree --root -r --no-renames --no-commit-id --raw --no-abbrev -z C`로 `C`의 경로, 상태, 앞뒤 blob id를 얻고, 현재 파일의 blob id는 `hash-object --no-filters`와 같은 방식으로 Python에서 구해 비교한다. 정규 파일이 아니거나 상위 폴더에 심링크가 있는 경로는 "다름"으로 본다.
6. 아래 표대로 처리한다. 되돌릴 경로 가운데 `restorable`에 없는 것은 건드리지 않고 `conflict: modified_after_batch`로 돌린다.
7. 되돌린 경로에 롤백 보류를 건다.
8. 되돌린 경로만 담아(7.3의 거름을 거친다) `[rollback] <C의 action> (batch <batch_id>)`를 커밋한다. 트레일러는 `Lsb-Batch`(롤백 배치의 id), `Lsb-Reverts: <batch_id>`, `Lsb-Conflicts: <n>`이다. 되돌린 경로가 없으면 커밋하지 않는다. 커밋이 실패하면 `BatchCommitFailedError`다.
9. `restore_batch`가 되돌린 경로마다 `restore` 감사 레코드와 `rollback` 요약 레코드를 남기고(5장), `VaultWriter.rollback()`이 `Indexer.request_reconcile()`로 색인을 다음 틱에 대조하게 한다.

| `C`에서의 상태 | 현재 파일 | 처리 | 결과 |
|---|---|---|---|
| A(배치가 만듦) | `C`의 내용과 같음 | `.trash/`로 옮긴다 | `reverted` |
| A | 없음 | 아무것도 하지 않는다 | `skipped: already_gone` |
| A | 다름 | 건드리지 않는다 | `conflict: modified_after_batch` |
| M(배치가 고침) | `C`의 내용과 같음 | `git cat-file blob P:<path>`의 바이트로 쓴다 | `reverted` |
| M | `P`의 내용과 같음 | 아무것도 하지 않는다 | `skipped: already_reverted` |
| M | 없음 | 건드리지 않는다 | `conflict: missing` |
| M | 그 밖 | 건드리지 않는다 | `conflict: modified_after_batch` |
| D | 무엇이든 | 건드리지 않는다(`[agent]` 커밋에는 생기지 않는 상태다) | `conflict: unsupported_change` |

- 충돌 경로를 강제로 되돌리는 옵션은 v1에 없다. `[rollback]` 커밋은 롤백 대상이 아니다. Git에서 제외된 첨부는 롤백되지 않고 남는다. 히스토리는 그대로이므로 호스트의 git으로 어느 시점이든 꺼낼 수 있다.
- **롤백 보류**: `.labsb/rollback_holds.json`에 `{path, batch_id, created_at}` 목록으로 둔다. `git_manager.py`의 `RollbackHoldStore`가 임시 파일과 교체로 쓴다. 경로는 NFC로 적고 비교와 중복 제거는 NFC+casefold로 한다. `created_at`은 초 단위 ISO-8601이다. 보류가 걸린 경로에 대한 `agent` 쓰기는 `rollback_hold`로 거부하므로 워커가 되돌린 작업을 곧바로 되풀이하지 않는다. 그 경로의 바이트를 실제로 바꾸는 `human_triggered` 쓰기가 성공하면 보류가 풀린다(6.3의 9단계). 경로마다 그런 쓰기는 다음과 같다. 분석 노트는 사람이 누른 분석 실행, PPT 가져오기 노트는 사람의 재스캔이나 가져오기 알림 확인이다. 지식 노트(`ppt_knowledge`)와 연결 후보(`ppt_review`)는 사람이 시작한 Track B 실행만 푼다. 승인 화면의 추천 실행과, 사람이 시작한 가져오기가 내용이 바뀐 덱에 이어 넣는 Track B가 그것이다(`03-workers.md` 4.2, 5.4). 지식 노트 동기화(`knowledge_sync`)는 누가 요청했든 `agent`로 쓰므로 보류를 풀지 않고 보류된 지식 노트를 건너뛴다. 그래서 재스캔만으로는 지식 노트의 보류가 풀리지 않는다. 승인 화면의 결정과 연결 해제는 `human_edit`이라 보류가 걸린 후보에도 쓰지만 보류를 풀지 않는다. 워커는 비용이 드는 작업 전에 `VaultWriter.is_held(path)`를 본다.

### 7.5 실패 처리

| 상황 | 동작 |
|---|---|
| 스냅샷 커밋 실패 | `SnapshotFailedError`. 배치는 아무것도 쓰지 않는다. 감사 `snapshot_failed`와 알림 |
| 배치 종료 커밋 실패 | 쓴 파일은 디스크에 남는다. 감사 `batch_commit_failed`와 알림. 그 경로는 다음 스냅샷에 들어가고 그 배치는 롤백 대상이 되지 않는다 |
| `.git/index.lock`이 있음 | 2초 간격으로 5번 기다린다. 잠금 파일의 mtime이 60초보다 오래됐고 앱이 띄운 git 프로세스가 없으면 지우고 감사 `stale_lock_removed`를 남긴다. 그래도 안 되면 `git: locked`다 |
| detached HEAD(`symbolic-ref -q HEAD` 실패) | `git: detached_head` |
| `.git` 아래에 `MERGE_HEAD`, `rebase-merge/`, `rebase-apply/`, `CHERRY_PICK_HEAD`, `REVERT_HEAD`, `BISECT_LOG`가 있음 | `git: operation_in_progress` |
| 명령을 실행하게 하는 저장소 설정이 있음(7.1) | `git: unsafe_config`. 사용자가 그 설정을 지우면 다음 판정에서 풀린다 |
| `.git`이 없음, 파일임, 볼트가 최상위가 아님, 설정을 읽지 못함 | `git: unsupported_layout` |

- 상태 판정 순서는 저장소 형태(`unsupported_layout`) → 설정(`unsafe_config`) → 진행 중 작업 → detached HEAD → `index.lock`이다. `status()`는 `index.lock`을 기다리지 않는다. `unsupported_layout`과 `unsafe_config`에서 `status()`는 상태 말고는 빈 값(`branch`, `head`, `upstream`, `ahead`는 `None`, `dirty_files`는 0, `remotes`는 빈 목록)을 돌려준다.

- `git` 상태가 `ok`가 아니면 사람이 아닌 배치는 `writes_suspended`로 거부하고 알림을 올린다. 사람의 저장은 계속되고 `[human]` 커밋만 미뤄진다. 이 절의 알림 셋(`writes_suspended`, `snapshot_failed`, `batch_commit_failed`)도 `03` 8.1의 `NotificationService.notify()`로 올리고(4장), 원인이 사라진 것을 확인하면 `VaultWriter.resolve()`가 `NotificationService.resolve(type, None)`으로 그 종류의 열린 알림을 모두 닫는다. 닫는 때는 알림마다 다르다. Git 상태가 `ok`여도 커밋이 실패할 수 있으므로 두 커밋 알림은 상태가 아니라 다음 성공으로 닫는다.
  - `writes_suspended`: 사람이 아닌 배치가 정지 사유 없이 들어올 때(6.2), 그리고 정지로 끝난 작업이 있은 뒤 감독자의 틱이 볼트·Git·감사·정책 상태가 모두 정상인 것을 볼 때(`resolve_suspension_if_recovered()`, 배치 뮤텍스를 잡지 않는다, `03` 1.2). `human_edit` 배치는 Git, 감사, 정책을 보지 않으므로 이 알림을 닫지 않는다.
  - `snapshot_failed`: 사람이 아닌 배치의 스냅샷 단계(6.2)가 성공했을 때(작업 트리가 깨끗해 커밋할 것이 없던 경우 포함)와 롤백이 성공했을 때(롤백은 자기 스냅샷을 만든다, 7.4).
  - `batch_commit_failed`: 배치 종료나 롤백이 실제로 커밋을 만들었을 때. Git에서 제외된 첨부만 쓴 배치처럼 커밋 없이 끝난 배치는 닫지 않는다.
- 볼트 안에 앱이 읽을 수 없는 파일(권한이 없는 파일 등)이 있으면 작업 트리 전체를 담는 커밋의 `git add -A`가 실패한다. 그동안 사람이 아닌 배치는 스냅샷 단계에서 `SnapshotFailedError`로 끝나 아무것도 쓰지 않고 `snapshot_failed` 알림이 열린 채 남는다. `[human]` 커밋도 같은 이유로 실패하고 로그에만 남는다. 앱은 그런 파일을 건너뛰거나 고치지 않는다. 사람이 호스트에서 파일을 고치면 다음 배치의 스냅샷이 성공하고 알림이 닫힌다. 이것은 의도한, 눈에 보이는 실패다.
- `index.lock`의 대기 횟수(2초 × 5회)와 오래된 잠금의 기준(60초)은 기본값이다. (검토 필요)

## 8. 상태 위치와 첫 기동

### 8.1 볼트의 `.labsb/`

`vault.yaml`, `audit_log.jsonl`과 회전된 `audit_log.<YYYYMMDD-HHMMSS>.jsonl`, `pending/`(4장), `rollback_holds.json`(7.4)이 있다. 쓰는 모듈은 파일마다 정해져 있다(D-03, 6.3): `vault.yaml`과 `pending/`(`PendingStore`)은 `backend/core/vault_state.py`가 임시 파일과 `os.replace()`로 교체해 쓰고, `audit_log*.jsonl`은 `audit_log.py`가 추가 모드로(5장), `rollback_holds.json`은 `git_manager.py`의 `RollbackHoldStore`가 교체로 쓴다. `vault_state.py`가 `.labsb/` 밖에 쓰는 것은 8.3의 시드 복사뿐이다. `vault.yaml`은 `yaml.safe_dump`로 다시 쓰므로 손으로 단 주석은 `active_profile`이 바뀔 때 사라진다.

```yaml
format_version: 1            # 정수. 이 문서의 형식은 1
vault_id: "3f6c1d0a-9b7e-4c55-8a21-5e0f6d2b7c14"   # uuid4. 한 번 만들고 바꾸지 않는다
created_at: "2026-12-06T10:12:00+09:00"
bootstrap: seeded            # seeded | empty | adopted
active_profile: computational-sim # ProfileRegistry.set_active()가 VaultState.set_active_profile()로만 바꾼다
git:
  track_generated_attachments: false
```

- `format_version`이 앱이 아는 값보다 크면 볼트를 읽기 전용(`read_only`, 이유 `format_version_newer`)으로 열고 모든 쓰기를 `writes_suspended`로 거부한다. 작으면 번호순 변환을 실행한다(v1에는 변환이 없고, 1보다 작은 값은 아래의 형식 오류다). `active_profile`이 없거나 무효일 때의 동작은 `01` 1.2가 정한다. `ACTIVE_PROFILE`은 이 파일을 처음 만들 때의 값으로만 쓴다(D-06).
- 형식 검사: `format_version`은 1 이상의 정수(불리언 아님), `vault_id`와 `created_at`은 비지 않은 문자열(따옴표 없는 시각은 ISO 문자열로 읽는다), `bootstrap`은 세 값 중 하나, `active_profile`은 문자열이나 `null`, `git`은 매핑이고 `track_generated_attachments`는 불리언이다. 모르는 키는 무시한다. 어기거나 YAML이 깨졌으면 볼트는 `unavailable`(이유 `vault_yaml_invalid`), 읽지 못하면 `vault_yaml_unreadable`이다(8.3).

### 8.2 상태 볼륨 `/data/state`

| 경로 | 내용 | 지우면 |
|---|---|---|
| `index.sqlite`(+`-wal`, `-shm`) | 색인(9장) | 다시 만든다 |
| `app.sqlite` | 알림, 대화 기록, 분석 실행 기록(`analysis_runs`, D-18). 표는 `03`, `04`가 소유한다 | 알림과 대화가 사라진다. 분석 기록은 재분석으로 다시 생긴다 |
| `plugin_trust.json` | 플러그인 신뢰 확인 기록. 위치는 이 문서가, 내용의 형식은 `01` 11장이 소유한다 | 다시 확인받는다 |
| `home/` | 자식 프로세스의 `HOME`. 그 아래 `.cache`가 `XDG_CACHE_HOME`, `.matplotlib`이 `MPLCONFIGDIR`이다(`03` 1.4) | 다시 만든다 |
| `libreoffice/`, `cache/`, `tmp/` | LibreOffice 프로파일, PPT 작업 사본, 일괄 가져오기의 임시 폴더와 편입 판정의 임시 제외 파일(7.2. `tmp/`는 기동 시 비운다). 내용은 `03`이 소유한다 | 다시 만든다 |
| `instance.lock` | `flock`으로 잡는 단일 인스턴스 잠금. 못 잡으면 두 번째 프로세스는 오류로 끝난다 | 다시 만든다 |

- `index.sqlite`의 `idx_meta`에 `schema_version`(코드 상수), `vault_id`, `profile_fingerprint`(활성 프로파일 id와 유효한 모든 프로파일의 필드 타입 선언의 SHA-256), `mtime_format`(`iso8601_offset`, 9.1의 `mtime` 표기)을 둔다. 기동할 때와 프로파일이 바뀔 때 하나라도 다르면 파일을 지우고 전체를 다시 만든다. 선언 타입이 `idx_props`의 값에 들어가기 때문이다.
- `app.sqlite`는 `PRAGMA user_version`으로 번호순 변환을 한다. 변환 하나는 한 트랜잭션이고, 1번 변환이 `app_meta(key, value)`와 `notifications`, `assistant_conversations`, `assistant_turns`, `analysis_runs`를 만든다. `user_version`이 앱이 아는 변환 수보다 크면 `AppDatabaseError("app_db_newer")`로 기동을 멈춘다. `vault_id`는 `app_meta`에 둔다. 저장된 `vault_id`가 현재 볼트와 다르면 파일을 `app.sqlite.<옛 vault_id 앞 8자>.bak`(이미 있으면 `.<n>.bak`)으로 `-wal`, `-shm`과 함께 옮기고 새로 만든다. SQLite 파일은 볼트(바인드 마운트)에 두지 않는다. 수용 테스트 `test_state_volume_wipe_causes_no_vault_writes`: `/data/state`를 비우고 다시 기동하면 볼트 쓰기가 0건이다.

### 8.3 첫 기동

| `VAULT_PATH`의 상태 | 판정 | 동작 |
|---|---|---|
| `unavailable` | 없음, 디렉터리 아님, 쓸 수 없음, `vault.yaml`이 형식에 맞지 않거나 읽히지 않음(8.1), 시드할 폴더가 없음 | 쓰지 않는다. 워커를 띄우지 않고 원인을 보여 준다 |
| `initialized` | `.labsb/vault.yaml`이 있고 읽힌다 | 정상 기동. `.git`이 없으면 7.2의 초기화를, 디렉터리면 제외 블록 다시 쓰기를 한다. 작업 트리에 커밋하지 않은 변경이 있어도 받아들이고 `[human]` 유휴 타이머를 건다(7.3) |
| `read_only` | `vault.yaml`의 `format_version`이 앱보다 새것 | 읽기만 한다(8.1) |
| 빈 폴더 | 항목이 없다(`.DS_Store`는 무시) | `SEED_SAMPLE_VAULT`가 참(기본)이면 `vault_state.py`가 시드 폴더 `sample_vault/`(이미지에서는 `/app/sample_vault/`)를 NFC 이름으로 복사하고 `bootstrap: seeded`, 아니면 `bootstrap: empty`다. 이어서 `vault.yaml` 작성(`active_profile`은 `ACTIVE_PROFILE`, `01` 1.2) → 7.2의 저장소 초기화 → 전체 색인 |
| `adoption_required` | 비어 있지 않고 `vault.yaml`이 없다 | 아무것도 쓰지 않는다. 미리보기를 보여 주고 사용자가 프로파일을 골라 확인하면 `vault.yaml`(`bootstrap: adopted`) 작성 → 7.2 → 전체 색인. `.git`이 디렉터리인데 작업 트리가 깨끗하지 않으면(7.2의 판정) 거절한다 |

- 편입 함수는 `vault_state.py`의 `VaultState.adoption_preview() -> AdoptionPreview`와 `VaultState.adopt(profile_id: str) -> VaultStatus`이고 `05` 3.1이 부른다. 상태가 `adoption_required`가 아니면 둘 다 `VaultAdoptionError("vault_not_adoptable")`다. 기존 Git 저장소의 작업 트리가 깨끗하지 않으면(7.2) `adopt()`는 아무것도 쓰지 않고 `VaultAdoptionError("adoption_dirty_worktree", paths=…)`를 낸다(HTTP 409, `details.paths`). 사용자가 호스트에서 커밋하거나 되돌린 뒤 다시 시도한다. 저장소에 명령을 실행하게 하는 설정이 있으면(7.1) 미리보기와 편입 모두 `status`를 부르기 전에 `VaultAdoptionError("adoption_unsafe_git_config", keys=…)`를 낸다(HTTP 409, `details.keys`). 프로파일이 설치돼 있는지는 호출하는 API가 먼저 본다(`05` 3.1).
- 편입 미리보기 `AdoptionPreview`의 필드: `md_count`, `canvas_count`(점으로 시작하는 경로 제외), `git_layout`(`absent` \| `directory` \| `file`), `git_branch`, `dirty_count`, `dirty_paths`(앞 200개), `adoptable`, `has_obsidian`, `initial_commit_files`, `initial_commit_bytes`, `largest_files`(`{path, bytes}` 5개), `nfd_names`, `symlinks`, `frontmatter_errors`. 변경 수와 목록은 7.2의 편입 판정과 같은 `status` 호출에서 얻으므로 앱이 제외할 파일은 들어가지 않는다. `git_branch`와 `dirty_count`는 `.git`이 디렉터리일 때만, `initial_commit_*`와 `largest_files`는 `.git`이 없을 때만 값이 있다(첫 커밋에서 7.2의 제외 대상은 뺀다).
- 시드 복사는 정규 파일만 `O_EXCL`로 새로 만든다. 심링크와 `.DS_Store`는 건너뛰고 `.gitkeep` 같은 점 파일은 복사한다. 이미 있는 파일은 바꾸지 않는다.
- 시드 폴더는 `backend/app_context.py`의 `SAMPLE_VAULT_DIR`(저장소 루트의 `sample_vault/`) 하나이고 `VaultState`가 `sample_vault_path`로 받는다. 폴더가 없으면 `seed_source_missing`이다. 시드를 고르는 설정은 없다. 예전 `.env`에 남은 `SEED_SAMPLE_SET`은 읽지 않으므로 오류도 내지 않는다(`07` 2장). `ACTIVE_PROFILE`이 무엇이든 시드는 같고, 그 값은 `vault.yaml`의 `active_profile`로만 쓰인다. 그 id가 설치되지 않은 프로파일이면 볼트는 `initialized`로 뜨고 '활성 프로파일 없음' 상태다(`01` 1.2, 12장). 시드의 내용은 `07` 6.3이 소유한다(D-27, D-34).
- 예전 버전이 만든 볼트는 `vault.yaml`이 있으므로 시드하지 않고 그대로 연다. `active_profile`이 지운 내장 프로파일(`evidence-lab`, `device-lineage-eln`, 개요 D-34)이면 그 값을 지우거나 바꾸지 않고 위와 같이 '활성 프로파일 없음'으로 뜬다. 예전 시드의 노트는 볼트에 남는다. 지운 두 프로파일만 쓰던 타입(시료, 측정, 소자 등)의 노트는 설치된 어느 프로파일도 그 `type`을 선언하지 않으므로 선언이 없는 노트로 색인된다(2.2). 그 노트의 원본 경로가 가리키던 그래핀 샘플의 원본 파일과 덱은 저장소에서 지워졌으므로, 예전 `.env`의 `RAW_DATA_PATH=./sample_raw_data`, `PPT_WATCH_PATH=./sample_ppt_watch`는 이제 MD 샘플의 폴더를 가리킨다.
- 편입은 폴더를 만들지 않는다. 역할 폴더는 그 안에 첫 파일을 쓸 때 생긴다. 시드 폴더 `sample_vault/` 안에서는 저장소를 만들지 않는다(D-27). 시드의 기계 소유 노트(문헌 가져오기 노트 `@chernyaeva2023apoe.import`와 시드 후보)는 4장의 스탬프(`generated_by`, `body_sha256`)를 가진 채 복사되므로 다시 클립해도 `stamp_missing`으로 막히지 않는다(`07` 6.3).
- 상태 요약 `VaultStatus`: `vault`(`initialized` \| `adoption_required` \| `unavailable` \| `read_only`), `git`(`ok` \| `locked` \| `detached_head` \| `operation_in_progress` \| `unsupported_layout` \| `unsafe_config`), `index`(`building` \| `ready`), `audit`(`ok` \| `degraded`), `policy`(`ok` \| `error`), `watch_mode`, `reason`. `reason`은 `unavailable`이면 `missing`, `not_directory`, `not_writable`, `vault_yaml_invalid`, `vault_yaml_unreadable`, `seed_source_missing` 중 하나, `read_only`면 `format_version_newer`이고 그 밖에는 `null`이다. 볼트가 `unavailable`이면 `git`은 `unsupported_layout`이다. `05`가 상태 응답에 싣는다.

## 9. 색인기

### 9.1 스키마

`backend/core/vault_indexer.py`. 볼트 파일에서 전부 다시 만들 수 있다(D-02). SQLite 3.37 이상(STRICT)이면 되고 contentless-delete와 `trigram remove_diacritics`는 쓰지 않는다. 연결 설정은 `journal_mode=WAL`, `synchronous=NORMAL`, `foreign_keys=ON`이다.

```sql
CREATE TABLE idx_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL) STRICT;
CREATE TABLE idx_files (                        -- 제외되지 않은 모든 파일(노트, 캔버스, 첨부)
  id INTEGER PRIMARY KEY,                       -- idx_fts의 rowid
  path TEXT NOT NULL UNIQUE, path_raw TEXT NOT NULL,     -- 볼트 기준 NFC 경로, 디스크 표기
  path_key TEXT NOT NULL, name_key TEXT NOT NULL,        -- NFC + casefold. path_key는 md의 ".md"를 뗀다
  folder TEXT NOT NULL, name TEXT NOT NULL, ext TEXT NOT NULL,   -- name: md는 ".md"를 뗀 basename, 그 밖은 확장자 포함
  size INTEGER NOT NULL, mtime_ns INTEGER NOT NULL, mtime TEXT NOT NULL,   -- mtime: 로컬 시각 'YYYY-MM-DDTHH:MM:SS+09:00'(초 단위, 오프셋 포함)
  sha256 TEXT,                                  -- md와 canvas의 파일 바이트 해시. 첨부는 NULL
  type TEXT, title TEXT,                        -- frontmatter의 type. title: frontmatter title → 본문 첫 H1 → name
  fm_state TEXT CHECK (fm_state IN ('ok', 'none', 'error')), fm_error TEXT, generated_by TEXT
) STRICT;
CREATE TABLE idx_props (
  file_id INTEGER NOT NULL REFERENCES idx_files(id) ON DELETE CASCADE,
  key TEXT NOT NULL, idx INTEGER,               -- idx: 스칼라는 NULL, 목록 항목은 0부터
  type TEXT NOT NULL CHECK (type IN ('text', 'number', 'date', 'datetime', 'bool', 'enum', 'link', 'path')),
  text TEXT, num REAL, raw TEXT NOT NULL, issue TEXT
) STRICT;
CREATE UNIQUE INDEX idx_props_pk ON idx_props(file_id, key, COALESCE(idx, -1));
CREATE TABLE idx_links (
  src_id INTEGER NOT NULL REFERENCES idx_files(id) ON DELETE CASCADE,
  ord INTEGER NOT NULL, line INTEGER,           -- 노트 안의 등장 순서, 본문 첫 줄을 1로 센 줄 번호(property는 NULL)
  dst_name TEXT NOT NULL, dst_key TEXT NOT NULL,   -- 대상 이름(NFC, 끝의 ".md" 제거)과 그 casefold
  subpath TEXT, display TEXT, field TEXT,       -- "#" 뒤, "|" 뒤, frontmatter 키(본문 링크는 NULL)
  kind TEXT NOT NULL CHECK (kind IN ('property', 'body', 'embed')),
  dst_file_id INTEGER REFERENCES idx_files(id) ON DELETE SET NULL, ambiguous INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY (src_id, ord)
) STRICT, WITHOUT ROWID;
CREATE VIRTUAL TABLE idx_fts USING fts5(name, title, props, body, tokenize = 'trigram');   -- md만, 전부 NFC
CREATE VIEW notes AS SELECT id AS note_id, path, name, type, title, mtime FROM idx_files WHERE ext = 'md';
CREATE VIEW props AS SELECT file_id AS note_id, key, type, text, num, idx FROM idx_props;
CREATE VIEW links AS SELECT src_id, dst_name, dst_file_id AS dst_id, field, kind FROM idx_links;
```

보조 인덱스는 `idx_files(name_key)`, `idx_files(path_key)`, `idx_files(type)`, `idx_props(key, text)`, `idx_props(key, num)`, `idx_links(dst_key)`, `idx_links(dst_file_id)`, `idx_links(field, dst_file_id)`다. DDL은 `backend/core/index_schema.py`의 상수(`INDEX_DDL`)이고, 같은 열의 세 뷰를 행 없이 만드는 `VIEW_SCHEMA`는 색인이 없을 때 프로파일의 SQL 프리셋을 미리 준비하는 데 쓴다(`01` 1.2). title의 "본문 첫 H1"은 코드 블록 밖에서 글자가 있는 첫 `# ` 제목이다. 본문의 태그(`#태그`)는 추출 함수만 있고 색인에 저장하지 않는다.

### 9.2 세 뷰의 의미

질의 프리셋과 MCP가 쓰는 계약은 `notes`, `props`, `links` 세 뷰뿐이다. `idx_` 표는 내부용이고 예고 없이 바뀔 수 있다.

| 뷰 | 행과 열 |
|---|---|
| `notes(note_id, path, name, type, title, mtime)` | `.md` 파일마다 한 행이다. frontmatter가 없거나 오류인 노트도 들어가고 `type`은 `NULL`이다 |
| `props(note_id, key, type, text, num, idx)` | 스칼라마다 한 행(`idx`는 `NULL`), 목록은 항목마다 한 행(`idx`는 0부터, `type`은 `link` 또는 `text`)이다. 빈 목록과 `unsupported` 속성은 행이 없다 |
| `links(src_id, dst_name, dst_id, field, kind)` | 링크마다 한 행이다. `dst_id`는 대상 파일의 id이고 대상이 노트면 `notes.note_id`와 같다. 첨부나 캔버스로 풀린 링크는 `notes`에 없는 id를 갖는다. 끊겼거나 모호한 링크는 `NULL`이다 |

| `props.type` | `text` | `num` |
|---|---|---|
| `text`, `enum`, `path` | NFC 문자열 | `NULL` |
| `number` | 파일에 적힌 표기(`0.50`) | 실수 값 |
| `bool` | `true` 또는 `false` | 1 또는 0 |
| `date`, `datetime` | `YYYY-MM-DD`, `YYYY-MM-DDTHH:MM:SS` | `NULL`. 범위 비교는 문자열로 한다 |
| `link` | 대상 이름(대괄호, `\|별칭`, `#구간` 제외) | `NULL` |
| 빈 값(`01` 3.1, `⟦?⟧` 포함) | `NULL` | `NULL` |

- `type`은 선언 타입이고 선언이 없으면 추론 타입이다. 빈 값도 행은 남는다. `⟦?⟧`의 원문과 `issue='uncertain'`은 `idx_props.raw`, `idx_props.issue`에 남고 화면 표시와 점검이 `Indexer.raw_properties(path)`와 `raw_properties_of(paths)`(`PropertyRaw(key, idx, raw, issue)`의 목록)로 읽는다. 스칼라의 `raw`는 따옴표를 포함한 원문, 목록 항목의 `raw`는 항목 값이다. 목록에 `⟦?⟧` 항목이 있으면 그 항목 행에 `issue='uncertain'`이 붙는다. 그 밖의 행은 속성의 `issue`(`type_mismatch`, `multiline` 등)를 그대로 갖는다.
- `number`의 `text`는 따옴표를 벗긴 원문이다. 선언이 없는 키의 309자리를 넘는 정수는 2.2대로 `text`다.
- `sql` 프리셋용 연결은 `Indexer.open_preset_connection()`이 만든다. `mode=ro`로 열고 `PRAGMA query_only=ON`을 주고, `SQLITE_LIMIT_LENGTH`를 1,000,000바이트로 낮추고, `set_authorizer`로 세 뷰를 거친 `SELECT`, 함수 호출, 재귀 CTE만 허용한다. 내부 표는 뷰가 읽는 표와 열에 한해서만 뷰를 거쳐 읽힌다. `idx_` 표 직접 조회, `sqlite_master`, `ATTACH`, `PRAGMA`, 테이블 값 함수, 쓰기 문이 거부되는 것을 확인했다. 시간과 행 수의 한도는 `01` 6장의 값(2초, 5000행)을 쓰고 시간은 연결을 연 때부터 `set_progress_handler`(1000단계마다)로 `clock.now_local()`과 비교한다. `run_preset_sql()`은 실행 전에 `check_preset_sql()`로 4000자 이하, `;` 없음, `SELECT`나 `WITH`로 시작함을 본다(`bad_preset`). 시간 초과는 `QueryTimeoutError`, 잘못된 파라미터는 `param_invalid`다.

### 9.3 링크 추출과 해석

- 본문은 펜스 코드 블록과 인라인 코드를 지운 뒤 `[[…]]`(`kind='body'`)와 `![[…]]`(`kind='embed'`)를 뽑는다. frontmatter 값 안의 위키링크는 `kind='property'`이고 `field`가 그 키다. 대상이 빈 같은 노트 링크(`[[#제목]]`)는 저장하지 않는다. Markdown 링크 `[글](노트.md)`는 색인하지 않는다.
- 위키링크는 basename으로 찾고(`01` 4장) 절차는 여기서 정한다. 대상에 `/`가 있으면 `path_key`가 `dst_key`와 같은 노트, 없으면 `name_key`가 같은 노트를 찾고, 노트가 없으면 파일 이름이 같은 `.md` 아닌 파일을 찾는다. 하나면 `dst_file_id`에 넣는다. 둘 이상이면 `ambiguous=1`로 적고 `dst_file_id`는 `NULL`이다.
- `dst_file_id`는 색인할 때 채운다. 트랜잭션마다 추가되거나 사라진 `name_key`, `path_key`에 대해 `dst_key`가 같은 링크만 다시 해석한다. 노트가 나중에 생기면 그때 링크가 풀린다. 풀리지 않은 링크도 행으로 남긴다. 끊긴 링크는 `dst_file_id IS NULL AND ambiguous = 0`이고 점검 워커는 `Indexer.unresolved_links()`로 두 종류를 구분해 받는다.

### 9.4 전문 검색

```python
def search(self, query: str, *, mode: Literal["all", "any"] = "all", limit: int = 20, offset: int = 0,
           types: Sequence[str] = (), folder: str | None = None) -> SearchResult: ...
# SearchResult(hits: list[SearchHit], total: int),  SearchHit(path, name, title, type, snippet, score, generated_by)
```

- 질의는 NFC로 바꾸고 제어 문자를 공백으로 바꾼 뒤 공백으로 나눈다. 용어가 하나도 없으면 빈 결과다. 큰따옴표로 묶은 부분은 공백을 포함한 한 용어다. 용어는 12개까지, 용어 하나는 64자까지 쓴다. 3자 이상인 용어는 `"`를 `""`로 바꾼 인용 구로 만들어 `idx_fts MATCH`에 넣고, `mode`가 `all`이면 `AND`, `any`면 `OR`로 잇는다. 1–2자 용어는 trigram으로 찾을 수 없으므로 `idx_fts`의 네 열에 `LIKE '%용어%' ESCAPE '\'`를 건다(전체 스캔, 노트 5천 개에서 약 7 ms). 한국어의 두 글자 명사(`시료`, `박막`) 때문에 필요하다.
- 순위는 긴 용어가 있으면 `bm25(idx_fts, 10.0, 5.0, 2.0, 1.0)`, 짧은 용어뿐이면 `mtime_ns` 내림차순이다. `snippet`은 긴 용어가 있으면 `snippet(idx_fts, 3, char(57344), char(57345), '…', 12)`, 없으면 첫 일치 주변 80자다. trigram 토크나이저에서는 글자 하나가 토큰 하나라서 토큰 12개는 열두어 글자다(`오늘은 apoE2–FH 복합체의 골격…`). 본문에 일치가 없는 노트(이름·제목·속성만 일치)는 본문 앞부분이 강조 없이 나온다. FTS 조각이 빈 문자열일 때만(본문이 빔) 80자 방식으로 본문, 속성, 제목, 이름 순으로 찾는다. 강조 구간은 U+E000과 U+E001로 감싸고 HTML로 바꾸는 것은 화면 쪽이다.
- 동점은 `mtime_ns` 내림차순, 그다음 경로 순이다. `total`은 같은 조건의 `COUNT(*)`이다. `SearchHit.score`는 `-bm25`(클수록 관련이 높다)이고 짧은 용어뿐이면 0이다. `offset`의 상한은 API가 건다(`05`).

### 9.5 갱신, 감시, 제외

- **증분 갱신**: 파일의 `(size, mtime_ns)`가 행과 같으면 건너뛴다. 다르면 바이트를 읽어 SHA-256을 구하고, 해시가 같으면 stat만 고친다. 해시가 다르면 그 파일의 `idx_props`, `idx_links`, `idx_fts` 행을 한 트랜잭션에서 바꾼다. 첨부는 stat만 본다. 한 번에 200개 넘게 바뀌면 `ANALYZE`를 실행한다(없으면 조인 계획이 100배 느려진다).
- 쓰기는 200개씩 한 트랜잭션이고 파일마다 `SAVEPOINT`를 둔다. 한 파일의 내용을 색인하다 예외가 나면(SQLite 오류 제외) 그 파일만 되돌려 이전 행(또는 없음)을 두고 로그에 남기며, 같은 묶음의 다른 파일은 그대로 반영한다.
- **기준은 대조다**(D-12): 기동할 때 전체 대조를 한 번 하고 끝나기 전의 상태는 `index: building`이다. 기동 때의 전체 색인은 연달아 세 번까지 시도하고, 그래도 실패하면 감시는 시작하고 감시 틱이 다음 대조 시각마다 다시 시도한다. 그 뒤 60초마다 전체 대조를 한다(트리를 돌며 stat 비교, 새 파일 색인, 사라진 파일 삭제). 대조가 실패해도 다음 시도는 한 주기 뒤다. 감시 이벤트가 오지 않는 환경(WSL 2의 Windows 경로, 네트워크 공유)도 이것으로 수렴한다. 롤백 뒤와 "재스캔" 버튼은 `Indexer.request_reconcile()`을 불러 다음 틱(0.25초 간격)에 대조하게 한다. 프로파일 지문(8.2)이 바뀌면 `on_profiles_changed()`가 파일을 지우고 다시 만든다.
- **이벤트는 힌트다**: 이벤트의 종류(created, deleted, moved)는 믿지 않고 `src_path`와 `dest_path`를 모두 "다시 볼 경로"로 넣는다. 힌트를 받은 경로는 `(size, mtime_ns)`가 0.5초 동안 변하지 않은 뒤에 처리하고, 없어졌는지는 `lstat`으로 확인한다. `EventsLostEvent`나 감시기 오류는 전체 대조를 예약한다. `WATCH_MODE=auto`는 네이티브 감시기(inotify, FSEvents)를 쓰고 시작에 실패하면 `poll`로 내려간다. `poll`은 `PollingObserver(timeout=2)`다. (검토 필요)
- **제외**(색인, 감시, 점검 공통): `.`으로 시작하는 성분(`.git/`, `.obsidian/`, `.trash/`, `.labsb/`, 앱의 임시 파일), 3.4의 합집합과 같은 `{templates}` 폴더(유효한 모든 프로파일과 `folders`를 읽을 수 있는 무효 사용자 프로파일의 값, `ProfileRegistry.role_paths()`), 심링크, `~$*`, `*.tmp`, `*.sb-*`, `*.crdownload`, `*.part`, `*~`.
- **앱 자신의 쓰기**: `VaultWriter`가 경로 잠금 안에서 `apply_own_write(rel, data, origin, batch_id, *, disk_rel=None)`를 불러 행을 바로 고친다(`data=None`은 휴지통으로 옮긴 것). 그래서 쓰기 응답 직후의 조회가 새 내용을 보고, 뒤늦게 오는 이벤트는 stat과 해시가 같아 아무 일도 하지 않는다. `.md`와 `.canvas`는 디스크의 바이트가 `data`와 같은지 다시 보고, 다르면(그 사이 외부 저장이 먼저 들어왔다) 디스크 내용을 색인하고 그 변경을 앱 밖의 것(`origin`, `batch_id`가 `None`)으로 알린다. 이벤트를 무시 목록으로 거르지 않고 상태를 비교하므로 뒤섞이거나 중복된 이벤트에도 안전하다. 쓰기 연결은 하나이고 잠금으로 직렬화하며, 읽기는 요청마다 읽기 전용 연결을 연다.
- **변경 알림**: `Indexer.subscribe(callback)`이 `IndexChange(path, change, origin, batch_id, sha256=None)`를 준다. `change`는 `created`, `modified`, `removed`이고 `origin`이 `None`이면 앱 밖(Obsidian)에서 바뀐 것이다. 기동 때의 전체 색인이 알리는 변경도 `origin`이 `None`이다. `sha256`은 바뀐 뒤의 파일 해시(첨부와 삭제는 `None`)다. 볼트 변경에 반응하는 워커는 `origin`이 `None`이거나 `human_edit`인 변경에만 반응한다. 열려 있는 에디터에 알리는 WebSocket(`05`)도 이 구독을 쓴다.

### 9.6 읽기 헬퍼

세 뷰와 `search()` 말고 다른 문서가 부르는 `Indexer`의 조회다. 모두 읽기 전용 연결을 쓰고 색인이 `building`이면 `IndexNotReadyError`다.

```python
def tree(self, *, kinds: Collection[str] = ("md", "canvas"), limit: int = 20000) -> TreeResult: ...   # (folders, items, truncated)
# TreeItem(path, name, ext, type, title, mtime, size, generated_by, fm_state)   ext는 점 없는 소문자("md"), kinds는 md·canvas·attachment
def suggest_names(self, q: str, *, types: Sequence[str] = (), kind: Literal["note", "file", "any"] = "note",
                  limit: int = 20) -> list[NameHit]: ...            # NameHit(name, path, title, type, ext, unique)
def links_of(self, path: str, *, limit: int = 500) -> NoteLinks: ...   # (outlinks, backlinks, truncated)
def resolve_link(self, target: str) -> LinkTarget: ...              # LinkTarget(path | None, ambiguous, candidates)
def find_by_name(self, basename: str) -> list[str]: ...             # name_key가 같은 .md의 경로
```

- `tree`는 `idx_files`에서 파일 트리를 만든다. 파일이 없는 폴더와 제외 폴더(9.5)는 나오지 않는다. `suggest_names`는 `name_key`의 접두 일치, 부분 일치 순이고 같은 순위에서는 `mtime_ns`가 큰 것이 먼저다. `unique`는 그 `name_key`의 파일이 하나뿐인지다. `links_of`는 `idx_links`에서 나가는 링크와 들어오는 링크를 읽는다. 응답 형태와 한도는 `05` 3.2가 소유한다.
- `resolve_link`는 임의의 대상 문자열을 9.3의 절차로 푼다. 폼의 링크 값, PPT의 명시 링크(`03` 5.2), 첨부 이름 조회(`05` 3.3), 미리보기의 위키링크 이동(`05` 3.2의 `GET /api/notes/resolve`)이 쓴다. 9.3의 절차는 링크를 가진 노트의 위치를 쓰지 않으므로 인자는 대상 문자열 하나다. `find_by_name`은 새 노트의 이름 유일성 검사(6.3)와 미리보기의 충돌 표시가 쓴다.

## 10. 공용 헬퍼

### 10.1 시간

`backend/core/clock.py`. "지금"과 "오늘"은 이 모듈로만 구한다(D-29). ruff의 banned-api 규칙으로 `clock.py` 밖의 `datetime.datetime.now`, `datetime.datetime.today`, `datetime.date.today`를 금지한다. 표기는 frontmatter의 날짜가 `YYYY-MM-DD`, 감사 로그와 `vault.yaml`이 오프셋을 포함한 ISO-8601, 파일 이름의 시각이 `YYYYMMDD-HHMMSS`, 배치 id가 `YYYYMMDDTHHMMSS-<6 hex>`다.

```python
def now_local() -> datetime: ...    # TZ 환경 변수의 시간대(기본 Asia/Seoul), tz-aware
def today_local() -> date: ...
def set_clock(source: Callable[[], datetime] | None) -> None: ...   # 테스트 전용. None이면 실제 시계
```

`TZ`가 없거나 모르는 이름이면 `Asia/Seoul`이다. `source`가 돌려준 값에 시간대가 없으면 로컬 시각으로 읽는다. 테스트는 `backend/tests/conftest.py`의 autouse 픽스처 `frozen_clock`(2026-10-06 09:00 KST, `advance()`와 `set()`)이 `set_clock()`으로 시계를 고정한 상태에서 돈다.

### 10.2 필수 필드와 `⟦?⟧`

```python
UNCERTAIN: Final = "⟦?⟧"
def fill_required(text: str, required: Sequence[str], *, list_keys: Collection[str] = ()) -> tuple[str, tuple[str, ...]]: ...
```

- `backend/core/note_file.py`에 있다. 렌더링이 끝난 노트 텍스트를 받아, `required`의 키 가운데 빈 값(`01` 3.1)인 것을 패처(`types={}`)로 `key: "⟦?⟧"`(목록 키는 `- "⟦?⟧"` 한 항목)로 바꾸고 채운 키 이름을 함께 돌려준다. 이미 `⟦?⟧`인 키도 채운 키로 돌려주므로 같은 텍스트로 다시 불러도 결과가 같다. 값이 `unsupported`(중첩)인 키는 건드리지 않고 돌려주지도 않는다. 필드 타입과 상관없이 같은 표기를 쓴다. `link`와 `link_list`도 따옴표로 감싼 문자열 `"⟦?⟧"`이고 `[[ ]]`로 감싸지 않는다. 값을 추측해 넣는 코드는 두지 않는다(D-05).
- 적용 대상은 모든 생성이다. `VaultWriter`는 주체와 경로 클래스에 상관없이 `create`, `create_with_sequence`, `write_generated`(덮어쓰기 포함)에서, 내용의 `type`이 유효한 프로파일의 엔티티이면 이 함수를 부르고 결과를 `WriteResult.filled_keys`에 돌려준다. 사람이 `{literature}`나 `{projects}` 아래에 만드는 엔티티 노트(클래스 `lit_human`, `project_hub`)도 채운다. 필수 키는 렌더된 텍스트에서 읽은 값으로 `ProfileRegistry.required_keys(note_type, values)`(`01` 1.2)를 불러 얻는다. 엔티티의 `required_fields`와 조건이 참인 `required_when` 필드다(식은 `01` 3.3). 이미 채운 텍스트에는 아무 일도 하지 않으므로 호출자가 미리보기를 위해 먼저 불러도 된다.
- 사람의 Quick-Capture도 필수 필드가 비었다고 거부하지 않는다. `⟦?⟧`로 채워 저장하고 채운 키를 응답의 `filled_keys`로 알린다(D-05, `01` 3.2). 파일 이름 토큰에 쓰이는 필드가 빈 경우만 422 `name_token_missing`이다(`01` 4장). 단일 노트의 순서는 입력 검증 → knap 렌더 → `check_rendered()`(평면 YAML 확인, `03` 2.1) → `fill_required()` → `VaultWriter.create()`다(`03` 2.2).
- 기존 노트를 고치는 빠른 동작의 `patch` 폼에서는 `VaultWriter`가 이 함수를 부르지 않고 호출자가 채운다. 패치 값을 적용한 뒤의 값으로 `required_keys(type, values)`를 구해, 폼의 필드이면서 빈 필수 키를 `"⟦?⟧"`로 패치하고 `filled_keys`로 알린다(`03` 2.2).
- 코어가 만드는 타입(`01` 2.3의 예약 타입 다섯)은 `03`의 워커가 자기 필수 키로 직접 부른다. `⟦?⟧`가 든 링크 필드는 링크가 아니므로 색인에 링크 행이 생기지 않고 점검이 `missing_parent`로 보고한다.

### 10.3 순번 할당

`{seq}` 토큰이 있는 파일 이름(`01` 4장)의 번호는 `create_with_sequence(scope, render)`가 쓰기 잠금 안에서 정한다. `SequenceScope(pattern: str, start: int = 1)`의 `pattern`은 호출자가 `01` 4장의 규칙으로 엔티티의 `filename_template`과 `sequence.scope`에서 만든 정규식이다(`id_pattern`은 여기에 쓰지 않는다). `.md`를 뗀 NFC 노트 이름 전체에 맞춰 보고(`re.fullmatch`) 이름 있는 그룹 `seq` 하나를 갖는다. 번호를 따로 세는 범위는 이 패턴이 정하고 자릿수 채움은 `render(seq)`가 한다. `render(seq)`가 돌려준 경로의 노트 이름이 `pattern`에 맞지 않으면 쓰지 않고 `ValueError`를 낸다.

1. 순번 잠금을 잡는다. 색인이 `building`이면 `IndexNotReadyError`를 낸다.
2. 색인의 모든 노트 basename과 `.trash/`의 `.md` 파일 이름에서 패턴에 맞는 것의 `seq` 최댓값을 구한다. 이름이 볼트 전체에서 유일해야 하므로 폴더와 무관하게 볼트 전체에서 센다. 앱 자신의 쓰기는 색인에 바로 반영되므로(9.5) 방금 만든 노트도 들어 있다. `.trash/`를 보는 이유는 지운 노트의 번호를 다시 쓰지 않기 위해서다.
3. `seq = 최댓값 + 1`(없으면 `start`)로 `render(seq)`를 불러 `(path, text)`를 받는다.
4. 배타 생성한다. `NoteExistsError`나 `NameConflictError`(6.3)면 `seq`를 1 늘려 3으로 돌아가고, 다섯 번 실패하면 `SequenceExhaustedError`를 낸다.

쓰지 않고 다음 번호만 알려 주는 `VaultWriter.peek_sequence(scope) -> int`는 1–2단계와 같은 계산을 한다. 폼 미리보기의 예상 이름과 일괄 가져오기의 번호 예측(`03` 2.3)이 쓴다.

## 부록: 구현 반영 기록

승인된 설계와 구현이 다른 곳을 이 문서에 반영한 목록이다. 본문은 지금 동작만 적고, 무엇이 바뀌었는지는 여기에만 적는다.

| 절 | 바뀐 내용 | 이유 |
|---|---|---|
| 1.2 | 호스트 루트가 Windows 경로일 때 `display`의 구분자 | `paths.py`의 표시 경로 조립 |
| 2.1 | `decode_note`, `parse_note`/`ParsedNote`와 쓰는 곳, `SafeLoader` 대체 | `note_file.py`의 공개 읽기 함수 |
| 2.1 | `fm_error` 표: `---` 한 줄, 스칼라 아닌 키, NFC 중복 키, 깊이와 무관한 `<<` | 파서의 판정 |
| 2.2 | 숫자의 정규식과 309자리·`float` 범위 한도 | 큰 정수 처리 |
| 2.2 | 빈 값의 `value` 표기, 목록 항목은 문자열, `link_list` 추론 조건, `multiline` 읽기, 블록 목록의 따옴표 없는 위키링크 | 읽기 결과 |
| 2.3 | 키 추가의 줄바꿈, 없는 키 삭제, "같은 값"의 비교 방식과 없는 키의 `None` | 패처 동작 |
| 2.3 | 문자열은 항상 큰따옴표로 쓰므로 따옴표 없는 값(`decision: pending`)은 되돌려도 원래 바이트가 아님, `PLAIN_STYLE_KEYS` | 패처 쓰기 형식과 테스트 |
| 2.3 | `⟦?⟧`는 모든 타입에 허용 | 패처 검증 |
| 2.3 | `target_nested`, `comment_between_key_and_value`, `invalid_key`, `invalid_value`의 조건 추가 | 패처 거부 조건 |
| 2.3 | 코퍼스의 템플릿 렌더 값(예시 값, `{}`) | `note_corpus.py` |
| 3.3 | `content_checks`의 허용 키, 캔버스·노트 연산 구분은 코드 규칙 | `guardrails.py` |
| 3.4 | 클래스 순서 검사와 `lit_import` 예외, 그 밖의 로드 오류 | 정책 로더 |
| 3.4 | 로드 실패 때 `policy_error`, `human_edit`의 확장자 판정, `describe()`의 빈 객체 | 정책 로더의 대체 동작 |
| 3.5 | `generated_file_edited`, `frontmatter_invalid`, `size_limit`의 `details`, `human_edit`의 `llm:` 거부, 크기 한도의 `human_edit` 적용 | 판정기 |
| 3.5 | `writes_suspended`의 `details.reason` 값과 판정 시점, 거부 판정 순서, 잘못된 `origin_detail`의 `ValueError` | `vault_writer.py`, `guardrails.py` |
| 4 | 사람이 지운 사람 소유 키, `multiline` 값의 줄 복사, 중첩 값 | `_carry_human_keys` |
| 4 | 알림 창구 `Notifier`에 `resolve(type, path) -> int`가 더해지고 세 Git 알림을 닫는다고 적음, 알림 오류는 쓰기를 실패시키지 않음 | 알림을 닫는 코드가 없어 원인이 사라져도 열린 채 남았다(wave 3E G1, `vault_writer.Notifier`, `VaultWriter.resolve`) |
| 5 | 결과별 `details`(`git_excluded`, 롤백 요약, `restore` 레코드) | 감사 레코드 |
| 5 | 쓰는 모듈은 `audit_log.py`, 여는 방식, 끊긴 줄, `fsync` 대상 | `audit_log.py` |
| 5 | 대기열과 `retry()`, ASCII 이스케이프, 버리는 레코드 | 기록 실패 처리 |
| 5 | 회전 기준(10,000,000바이트, 쓸 레코드 포함)과 같은 초의 접미 | 회전 구현 |
| 6.1 | 생성자, `commit_human_edits`, `rollback_preview`, `rollback`, `set_policy`, `refresh_attachment_dirs`, `set_notifier`, `restore_batch`, `WriteResult.trashed_to` | `vault_writer.py`의 공개 API |
| 6.1 | 오류 클래스 목록 | `vault_writer.py` |
| 6.1 | `commit_human_edits(*, wait_s)`, `resolve_suspension_if_recovered()`, `set_notifier`의 `Notifier` 두 메서드 | 종료 커밋의 한도(wave 3D F5)와 알림 닫기(wave 3E G1) |
| 6.1 | 휴지통 이름의 숫자 접미, 전역 잠금, 없는 대상, `PPT_Imports` 첨부의 다른 바이트 | `move_to_trash`, `write_attachment` |
| 6.1 | `write_generated` 덮어쓰기의 필수 필드 채우기, `adopt_pending`의 동작 | 쓰기 구현 |
| 6.2 | 진입 검사의 순서, `retry()`, `writes_suspended` 알림, `human_edit`의 볼트 상태 검사 | `_suspension_reason` |
| 6.2 | 스냅샷 뒤 외부 변경의 경로 단위 `[agent-snapshot]`과 `write_conflict` | `_keep_foreign_change_out` |
| 6.2 | 종료 커밋 실패는 예외를 내지 않음, `[human]` 타이머는 바뀐 것이 있을 때만 | `_finish` |
| 6.2 | 진입 검사에 이상이 없으면 열린 `writes_suspended`를 닫음 | wave 3E G1, `VaultWriter.batch` |
| 6.3 | 잠금 키 `path:`·`dir:`·`name:`, 잠금 안의 재해석 | 동시 생성의 경합 |
| 6.3 | 배타 생성·이름 유일성을 `If-Match`보다 먼저, 없는 파일 덮어쓰기는 `write_conflict` | `_write`의 순서 |
| 6.3 | 5–6단계를 새 바이트 만들기(채우기 → 사람 키 → 스탬프) → 내용 판정 순으로 바꿈 | `_write`의 순서 |
| 6.3 | 롤백 보류 해제, 색인 실패 처리, 폴더 모드, hard link 실패 errno | 쓰기 구현 |
| 6.3 | D-03 테스트: 허용 모듈 넷, 정적 검사와 실행 검사, 감시 이벤트, 테스트 이름 | `test_vault_writes_only_through_writer.py` |
| 6.4 | `actual_mtime`의 형식, 경로 잠금의 키와 롤백 범위 | `WriteConflictError`, `restore_batch` |
| 7.1 | 환경 변수(`XDG_CACHE_HOME`, `MPLCONFIGDIR`, `NO_COLOR`, 커밋 시각, 기본 `TZ`)와 `run_tool()`의 몫 | `proc.py`, `git_manager.py` |
| 7.1 | 명령을 실행하게 하는 저장소 설정과 `unsafe_config` | 저장소 설정을 통한 명령 실행 차단 |
| 7.1 | `GitError` 코드 | `git_manager.py` |
| 7.2 | bootstrap 커밋의 플래그, `.git`이 없어진 초기화 볼트의 재초기화, 최상위가 아닌 저장소, 편입의 설정 검사 | `git_manager.py`, `vault_state.py` |
| 7.2 | `.git`이 파일인 폴더도 편입은 되고 Git 상태만 `unsupported_layout` | `VaultState.adopt` |
| 7.2 | 제외 블록의 glob 이스케이프와 내용이 같으면 쓰지 않음 | `write_exclude_block` |
| 7.2 | 프로파일 변경 때 `refresh_git_excludes` | `AppContext.apply_profile_change` |
| 7.2 | 임시 제외 파일의 이름 | `check_adoption` |
| 7.2 | 생성 첨부 폴더를 고르는 프로파일을 3.4의 합집합으로 고침 | `generated_attachment_folders(registry.role_paths("attachments"))`(`app_context.py`) |
| 7.3 | 경로 단위 `[agent-snapshot]` 행, `[agent]` 커밋의 명령 순서 | `snapshot_paths`, `_commit_paths` |
| 7.3 | 사용자 `.gitignore` 거르기, `git_excluded`, 바뀐 것이 없으면 커밋하지 않음 | `_commit_paths` |
| 7.3 | 종료 때의 `[human]` 커밋은 배치 뮤텍스를 3초(`FINAL_HUMAN_COMMIT_WAIT_S`)만 기다리고, 못 잡으면 경고만 남기고 편집을 작업 트리에 둠. 다음 기동이 유휴 타이머를 걸어 커밋 | 버린 작업이 뮤텍스를 쥐면 종료가 compose의 30초를 넘길 수 있었다(wave 3D F5, `AppContext.close`, `arm_human_commit_timer`) |
| 7.4 | `rollback`의 인자, 목록과 `files_changed`의 계산 | `git_manager.py` |
| 7.4 | 롤백 절차: 로그 탐색과 두 실패 이유, `restore_batch`의 범위 판정과 잠금, `diff-tree --raw`와 Python blob 계산, 심링크 부모, `restorable`, 보류를 커밋 전에, 색인은 대조 요청 | `rollback`, `restore_batch` |
| 7.4 | 롤백 보류의 저장 모듈과 키 비교 | `RollbackHoldStore` |
| 7.4 | 보류를 푸는 쓰기를 노트 종류마다 적음: 지식 노트와 후보는 사람이 시작한 Track B만, 동기화와 재스캔은 풀지 않음, 승인 화면의 결정·해제(`human_edit`)는 보류된 경로에 써도 보류를 둠 | 동기화는 항상 `agent`이고 Track B 기록은 작업의 origin으로 쓴다(wave 3D F1, wave 3E G2, `knowledge_linker._sync_deck`, `_record_track_b`) |
| 7.5 | `unsafe_config`, `unsupported_layout` 행, 판정 순서, `status()`의 빈 값 | `_current_state`, `status` |
| 7.5 | 세 Git 알림을 닫는 때를 알림마다 적음(Git 상태 `ok`가 아니라 진입 검사 통과, 감독자 틱, 스냅샷·커밋 성공) | 닫는 코드가 없었다. Git 상태 `ok`는 커밋이 되는지 보장하지 않으므로 다음 성공으로 닫게 만들었다(wave 3E G1) |
| 7.5 | 읽을 수 없는 볼트 파일은 고칠 때까지 스냅샷을 `snapshot_failed`로 실패시킨다 | 그 파일을 건너뛰지 않고 실패를 드러내기로 정했다(wave 3E 열린 문제 2) |
| 8.1 | `.labsb/` 파일마다 쓰는 모듈, `safe_dump`로 주석이 사라짐 | D-03 허용 모듈 |
| 8.1 | `read_only`의 이유, 1보다 작은 `format_version`, `vault.yaml` 형식 검사와 `unavailable` 이유 | `vault_state.py` |
| 8.2 | `idx_meta.mtime_format` | 색인 메타 |
| 8.2 | `app.sqlite`의 변환 트랜잭션, 1번 변환의 표, `app_meta`, `app_db_newer`, `.bak` 충돌과 사이드카 | `vault_state.py` |
| 8.3 | 상태 표의 `unavailable` 조건, `initialized`의 Git 준비, `read_only` 행 | `VaultState._evaluate` |
| 8.3 | `adoption_unsafe_git_config`, 프로파일 확인은 API, `AdoptionPreview` 필드 이름과 값이 있는 조건, 시드 복사 | `vault_state.py` |
| 8.3 | `VaultStatus`의 `unsafe_config`, `reason` | `VaultStatus` |
| 8.3 | `initialized` 볼트는 커밋하지 않은 변경이 있어도 기동하고 유휴 타이머를 건다 | 종료 커밋을 건너뛴 편집을 다음 기동이 커밋한다(wave 3D F5, `AppContext.arm_human_commit_timer`). 깨끗함 검사는 편입 때만 한다 |
| 9.1 | `mtime`의 오프셋 표기, `line`의 기준, DDL 상수와 `VIEW_SCHEMA`, H1 규칙, 태그 미저장 | `index_schema.py`, `vault_indexer.py` |
| 9.2 | `raw_properties`와 `PropertyRaw`, 항목 행의 `issue`, 숫자의 `text` | `vault_indexer.py` |
| 9.2 | 프리셋 연결의 `SQLITE_LIMIT_LENGTH`, 재귀 CTE, 테이블 값 함수 거부, 시간 기준, `check_preset_sql`, 오류 코드 | `open_preset_connection`, `run_preset_sql` |
| 9.4 | 제어 문자 분리, 빈 질의, trigram 조각의 길이와 대체 순서, 동점 순서, `score`, `offset` 상한 | `search` |
| 9.5 | 파일마다 `SAVEPOINT` | `_apply_one` |
| 9.5 | 기동 색인 세 번 재시도와 틱의 재시도, 실패한 대조의 대기, 틱 간격, 프로파일 지문 변경 | `app_context.py`, `Indexer` |
| 9.5 | `apply_own_write`의 `disk_rel`과 디스크 재확인 | `apply_own_write` |
| 9.5 | `IndexChange.sha256`, 기동 색인의 `origin` | `IndexChange` |
| 9.5 | 제외하는 템플릿 폴더를 3.4의 합집합(무효 사용자 프로파일의 읽을 수 있는 값 포함)으로 고침 | `Indexer._exclusions()`가 `ProfileRegistry.role_paths()`를 쓴다(개요 D-12와 맞춤) |
| 9.6 | `TreeItem`의 필드와 점 없는 `ext` | `tree` |
| 10.2 | 위치, `types={}`, 반복 호출의 결과, `unsupported` 키, `write_generated`의 덮어쓰기 | `fill_required`, `VaultWriter` |
| 10.3 | 패턴은 `.md`를 뗀 노트 이름에 맞춤 | `next_sequence`, `create_with_sequence` |
| 1.2(호스트 루트 문자열의 예), 8.3(시드 복사) | 상대 경로 예를 새 기본값 `./sample_raw_data_md`로 바꿨다. 빈 볼트에 복사할 시드 폴더를 `SEED_SAMPLE_SET`이 고른다고 고쳤다(`md`면 `sample_vault_md/`, `tbg`면 `sample_vault/`). 고르는 곳(`sample_vault_dir()`, `SAMPLE_VAULT_DIRS`)과 `VaultState`가 세트를 모른다는 점, 세트가 `vault.yaml`에 남지 않는다는 점을 더했다 | 기본 샘플을 실제 단백질 MD 데이터로 바꾸고 기존 시드는 회귀 테스트용으로 남겼다(개요 D-33). `backend/app_context.py`, `backend/settings.py` |
| 8.3(시드 세트와 프로파일) | 세트마다 그 노트가 쓰인 프로파일 목록(`SAMPLE_SET_PROFILES`: `md`는 `computational-sim`, `tbg`는 세 내장 프로파일)을 두고, 빈 볼트를 시드하려는데 `ACTIVE_PROFILE`이 다른 세트에만 적힌 프로파일(`seed_foreign_profiles`)이면 시드하지 않고 `unavailable`(이유 `seed_profile_mismatch`)로 둔다. `VaultStatus.reason` 목록에 더함 | `SEED_SAMPLE_SET`의 기본값(`md`)이 `ACTIVE_PROFILE`과 따로 정해져, 예전 `.env`(`evidence-lab`, 세트 없음)로 새 빈 볼트를 띄우면 `md` 노트가 `evidence-lab` 볼트에 시드됐다(`app_context.sample_vault_profiles`, `VaultState.seed_profile_mismatch`) |
| 1.2(호스트 루트 문자열의 예), 2.2(예), 3.1(`origin_detail`의 예), 8.1(`vault.yaml` 예), 8.3, 9.4(조각의 예) | 시드 폴더를 `SAMPLE_VAULT_DIR`(`sample_vault/`) 하나로 고치고 `SEED_SAMPLE_SET`, `sample_vault_dir()`, `SAMPLE_VAULT_DIRS`, `SAMPLE_SET_PROFILES`, `seed_foreign_profiles`, `seed_profile_mismatch`(판정 표의 조건과 `VaultStatus.reason` 값 포함)를 지웠다. 예전 `.env`의 `SEED_SAMPLE_SET`은 무시된다는 점, 지운 프로파일을 `active_profile`로 적은 예전 볼트가 '활성 프로파일 없음' 상태로 열리고 예전 시드 노트는 선언 없는 노트로 남는다는 항목을 더했다. 예의 경로, 노트, 플러그인, 활성 프로파일을 `computational-sim`과 번들 샘플의 것으로 바꿨다 | 소유자의 요청으로 번들 샘플과 내장 프로파일을 하나씩만 둔다(개요 D-34). `backend/app_context.py`의 `SAMPLE_VAULT_DIR`, `backend/core/vault_state.py`, `backend/settings.py`. 예전 볼트의 동작은 `backend/tests/test_app_context.py::test_old_vault_with_removed_profile_opens_without_active_profile`가 고정한다 |
