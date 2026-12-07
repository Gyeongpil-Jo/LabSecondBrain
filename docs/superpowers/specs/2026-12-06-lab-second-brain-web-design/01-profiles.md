# 01. 연구 프로파일 팩

이 문서는 `profile.yaml` 스키마, 폴더 역할, 엔티티·필드 정의, 계보 선언, 교차 질의 프리셋, 분석 플러그인 계약, 내장 프로파일 3종의 전체 정의, 프로파일 복제 규칙을 소유한다.
가드레일 정책 표·값 타입·색인 뷰·순번 할당(`02-vault-core.md`), 생성 노트 형식과 워커 동작(`03-workers.md`), HTTP 경로(`05-api.md`), 화면(`06-frontend.md`)은 이름으로만 가리키고 다시 정의하지 않는다.

## 1. 팩 구조와 탐색

### 1.1 디렉터리와 위치

프로파일 팩은 디렉터리 하나이고, 디렉터리 이름이 프로파일 `id`다.

```text
<id>/
├── profile.yaml      # 선언 전부(2장)
├── templates/        # <이름>.knap.md, 엔티티마다 하나
└── plugins/          # <모듈>.py 분석 플러그인(7장). 없어도 된다
```

- 내장 프로파일은 `/app/profiles/<id>/`(저장소의 `profiles/<id>/`)에 있고 읽기 전용이다. 사용자 프로파일은 `/data/user_profiles/<id>/`(`USER_PROFILES_PATH`)에 있고 웹 API는 그중 `profile.yaml`과 `templates/*.knap.md`만 쓴다(11장).
- 탐색 대상은 두 루트 바로 아래의 디렉터리 중 `profile.yaml`이 있는 것이다. 이름이 `.`이나 `_`로 시작하는 디렉터리와 심볼릭 링크는 건너뛴다.
- 팩 안의 파일은 심볼릭 링크를 따라 읽거나 쓰지 않는다. 검증, 목록, 읽기, 저장은 모두 `profile_rules.pack_file(root, rel)`을 거치고, 이 함수는 팩 루트와 파일 사이의 어느 성분이든 링크이면(실제 경로가 실제 팩 루트 + `rel`이 아니면) 그 파일을 없는 것으로 본다. 그래서 `templates -> ../../vault/…` 같은 링크 폴더를 통해서는 템플릿을 읽지도 저장하지도 못하고 목록에도 나오지 않는다.
- `plugins/`는 실제 폴더여야 하고 그 아래에 심볼릭 링크나 일반 파일이 아닌 것이 있으면 팩이 1단계 검증에 실패한다(`schema_error`). 사용자 프로파일은 더 엄격해서 `plugins/` 아래에 `.py` 모듈만 둘 수 있다. `__pycache__`, `.pyc`, 그 밖의 파일이 있으면 같은 오류다(신뢰 목록이 `.py`만 해시하기 때문이다, 11장). 내장 프로파일은 `__pycache__`를 건너뛰고 `.py`가 아닌 일반 파일도 허용한다.
- 템플릿의 원본은 프로파일 디렉터리다. 볼트의 `{templates}` 폴더는 Obsidian에서 쓰는 사람을 위한 자리이고, 앱은 그 폴더의 파일을 템플릿으로 쓰지 않는다.
- `id`는 `^[a-z][a-z0-9-]{1,39}$`이고 디렉터리 이름과 같아야 한다. `schema_version`은 정수이고 현재 `1`이다.

### 1.2 로드와 검증

깨진 프로파일은 기동을 멈추지 않는다. 프로파일마다 `ProfileLoadReport`를 만들어 설정 화면과 알림에 보인다. 오류가 없는 프로파일만 "설치된 프로파일"이다. 오류가 있는 프로파일은 선택할 수 없고 타입 해석에 들어가지 않는다. 다만 검증에 실패한 사용자 프로파일도 `folders` 블록을 읽을 수 있으면(YAML이 파싱되고 `folders`가 매핑이면) 그 가운데 2.2의 규칙에 맞는 역할 폴더 값은 보호 규칙의 합집합(12장)에 넣는다(D-06). 그 프로파일의 엔티티 폴더와 `agent_patch_keys`는 넣지 않는다.

- **1단계(정적)**: 기동과 `reload()` 때 모든 프로파일에 적용한다. 256 KiB 이하의 UTF-8 파일을 `yaml.load(text, Loader=UniqueKeySafeLoader)`로 읽는다. `UniqueKeySafeLoader`는 `yaml.SafeLoader`의 하위 클래스이고 `construct_mapping`에서 같은 키가 두 번 나오면 깊이와 상관없이 `ConstructorError`를 낸다(`yaml.safe_load`는 중복 키를 오류로 내지 않고 뒤의 값을 쓴다). 그 뒤 모르는 키를 금지한 Pydantic 모델로 검증하고 교차 참조를 확인한다. `plugins/` 폴더의 내용(1.1)도 이 단계에서 본다. 테스트: `test_profile_yaml_duplicate_key_is_yaml_error`.
- **2단계(실행)**: 사용자 프로파일을 저장할 때와 활성화할 때, 그리고 내장 프로파일은 CI에서 적용한다. 템플릿마다 `knap validate`와 시험 렌더(3.1)를 하고, `sql` 프리셋과 `audit_checks`를 빈 뷰 스키마(`backend/core/index_schema.py`의 `VIEW_SCHEMA`, `02` 9.2의 세 뷰)에 `EXPLAIN`으로 prepare한다. prepare는 세 뷰의 읽기와 함수 호출만 허용하는 authorizer 아래에서 한다. knap을 쓸 수 없으면 2단계는 `bad_template`으로 실패한다. 초안 템플릿은 `<STATE_PATH>/tmp` 아래 임시 폴더에 써서 렌더한다.
- **내장 프로파일끼리의 규칙**: CI의 `test_builtin_profiles_share_only_common_entities`가 확인한다. 둘 이상의 내장 프로파일이 선언한 타입은 엔티티 정의 전체와 템플릿 파일의 바이트가 같아야 한다(8.4의 공통 엔티티). 그 밖의 타입과 엔티티 폴더는 내장 프로파일 사이에서 겹치면 안 된다. 사용자 프로파일에는 이 규칙을 적용하지 않는다(복제본은 원본과 같은 타입을 선언한다).

| 오류 코드 | 단계 | 조건 |
|---|---|---|
| `yaml_error` | 1 | 파싱 실패, 중복 키, 크기 초과, 최상위가 매핑이 아님 |
| `schema_error` | 1 | 모르는 키, 타입 불일치, 필수 키 누락, `schema_version`이 `1`이 아님. 다른 코드가 없는 2.3~2.5의 의미 규칙 위반도 여기에 든다: 형식이 틀린 타입 이름·필드 키·빠른 동작 id·템플릿 파일 이름·플러그인 id·플러그인 모듈 이름, 반복된 필드 키·빠른 동작 id·플러그인 id, `values`가 없는 `enum`, 타입에 맞지 않는 `values`·`unit`·`link_to`·`options_filter`·`default_query`·`inverse_of`, `link_to`가 없는 링크 필드, `number`가 아닌 `plugin` 필드, `owner: system`이 아닌 `id_field`, `status_enum`과 `status` 필드의 불일치, `patch`가 아닌 동작의 `target_filter`, 폼에 없고 기본값도 없는 `create`의 필수 필드, `analysis` 필드의 타입·owner·품질 값, 두 플러그인이 맡은 같은 selector 값, `analysis` 없는 `analysis_plugins`, `link`가 아닌 `via`, `literature` 블록의 제약, `plugins/` 아래의 허용되지 않는 파일(1.1) |
| `bad_id` | 1 | `id`가 형식에 맞지 않음, 디렉터리 이름과 다름, 사용자 프로파일의 id가 내장 id와 같음 |
| `bad_folders` | 1 | 공통 역할 11개 중 빠진 것이 있음, 폴더 값이 2.2의 규칙을 어김, 엔티티 `folder`가 2.3의 규칙을 어김 |
| `reserved_name` | 1 | 예약된 타입, 필드 키, 변수 이름을 씀(2.3, 3.1) |
| `unknown_reference` | 1 | 선언되지 않은 타입, 필드, 역할, 파라미터, 템플릿 파일, 플러그인 파일을 가리킴. 필터 식과 `sql`의 선언되지 않은 `$변수`·`:파라미터`, 파라미터를 쓴 `audit_checks` SQL, `status_enum` 밖의 `status_colors` 키, 상태 필드의 값이 아닌 `pending_value`·`done_value`, selector 값이 아닌 `when` 값, `class Plugin`을 정의하지 않은 플러그인 파일도 여기다 |
| `bad_pattern` | 1 | `id_pattern` 컴파일 실패 또는 200자 초과, `id_example` 불일치, `filename_template` 토큰 오류 |
| `bad_filter` | 1 | 필터 식(3.3) 문법 오류 또는 필드 타입에 맞지 않는 연산 |
| `bad_lineage` | 1 | 5장의 선언 규칙 위반 |
| `bad_preset` | 1, 2 | 프리셋 `spec` 오류, 형식이 틀리거나 반복된 프리셋·`audit_checks`의 `id`, 프리셋이나 `audit_checks`의 SQL 문장 규칙 위반과 prepare 실패 |
| `bad_template` | 2 | `knap validate` 실패, 시험 렌더 결과가 3.1과 다름, knap을 쓸 수 없음 |

보고서의 `message`에는 서버의 절대 경로를 넣지 않는다. knap 같은 도구의 메시지에 팩 루트나 초안 임시 폴더의 경로가 있으면 팩 기준 상대 경로로 바꿔 싣는다.

활성 프로파일은 `.labsb/vault.yaml`(`02-vault-core.md` 8.1)의 `active_profile`이고 `ACTIVE_PROFILE`은 그 파일을 처음 만들 때의 값으로만 쓴다(D-06). 그 값이 설치된 프로파일이 아니면 활성 프로파일이 없는 상태다. 레지스트리는 `vault.yaml`이 가리키는 id를 그대로 들고 있고 그 프로파일이 설치되어 있는 동안만 활성으로 본다. 그래서 깨진 프로파일을 고치고 `reload()`하면 다시 전환하지 않아도 활성으로 돌아온다. 앱은 설정 화면까지 뜨고, 프로파일을 고를 때까지 Quick-Capture, 프리셋, 계보 뷰, 활성 프로파일을 쓰는 워커는 쉰다. 색인, 검색, 편집, 보호 규칙은 그대로 동작한다.

```python
class ProfileRegistry:                                            # backend/core/profile_registry.py, profile_loader.py가 다시 내보낸다
    def __init__(self, builtin_root: Path, user_root: Path, state_dir: Path, *,
                 active_profile: str | None = None,              # vault.yaml의 active_profile
                 knap: TemplateRunner | None = None,             # 2단계의 knap validate·render
                 persist_active: Callable[[str], None] | None = None) -> None: ...   # set_active가 부르는 저장 콜백
    def reports(self) -> list[ProfileLoadReport]: ...             # {id, source, dir, valid, errors[{code, path, message}]}. dir는 아래 참고
    def installed(self) -> list[ProfileSnapshot]: ...             # 불변 스냅샷. 모델은 2장의 표와 같은 모양이다
    def active(self) -> ProfileSnapshot: ...                      # 없으면 NoActiveProfileError
    def active_id(self) -> str | None: ...                        # 활성 프로파일의 id. 없으면 None
    def get(self, profile_id: str) -> ProfileSnapshot: ...        # 설치되지 않았으면 ProfileNotFoundError
    def set_active(self, profile_id: str) -> ProfileSnapshot: ... # 아래 참고. vault.yaml은 persist_active(vault_state.py)가 쓴다
    def reload(self) -> list[ProfileLoadReport]: ...
    def entity_for_type(self, note_type: str) -> tuple[str, EntityDef] | None: ...   # (profile_id, 정의)
    def field_type(self, note_type: str, key: str) -> tuple[str, bool] | None: ...   # (3.1의 값 타입, 목록 여부)
    def required_keys(self, note_type: str, values: Mapping[str, JsonValue]) -> tuple[str, ...]: ...   # required_fields + 조건이 참인 required_when
    def agent_patch_keys(self, note_type: str) -> frozenset[str]: ...
    def role_paths(self, role: str) -> list[str]: ...             # 설치된 프로파일과, 검증에 실패했어도 folders를 읽을 수 있는 사용자 프로파일의 합집합
    def entity_folders(self) -> list[str]: ...                    # 설치된 프로파일만. 첫 {필드키} 앞까지. 02의 {entity:*}
    def literature(self) -> tuple[str, LiteratureDef] | None: ...
    def id_patterns(self) -> list[tuple[str, re.Pattern[str]]]: ...   # 활성 프로파일의 (타입, 컴파일한 id_pattern). 활성이 없으면 []
    def lineage_edges(self) -> list[LineageEdge]: ...             # 활성 프로파일의 parent_link_fields: (child, field, parent, cardinality, required). 활성이 없으면 []
    # 사용자 프로파일 관리(11장)
    def clone(self, source_id: str, new_id: str, name: LocalizedText | None = None) -> ProfileLoadReport: ...
    def list_files(self, profile_id: str) -> list[ProfileFile]: ...   # (path, size, sha256, editable)
    def read_file(self, profile_id: str, path: str) -> tuple[str, str]: ...   # (text, sha256)
    def save_file(self, profile_id: str, path: str, text: str, *, if_match: str | None) -> ProfileLoadReport: ...
    def validate(self, profile_id: str, files: Mapping[str, str] | None = None) -> ProfileLoadReport: ...   # files는 저장하지 않은 초안
    def trust_status(self, profile_id: str) -> PluginTrust: ...   # not_required | confirmed | required 와 파일 목록
    def confirm_trust(self, profile_id: str, files: Sequence[PluginFile]) -> PluginTrust: ...   # 디스크와 다르면 PluginFilesChangedError, plugins/가 1.1을 어기면 ProfileInvalidError
```

- `ProfileLoadReport.dir`는 Python 안에서는 서버의 팩 폴더 경로(절대 경로)이고 앱 내부에서만 쓴다. JSON으로 낼 때(`model_dump(mode="json")`, API 응답과 `profile_invalid`의 `details.report`)는 폴더 이름, 곧 프로파일 루트 기준 상대 경로만 나간다. 호스트 경로는 서버 밖으로 나가지 않는다.
- `set_active()`는 검증에 실패한 프로파일이면 `ProfileInvalidError`(422 `profile_invalid`)를 낸다. 사용자 프로파일은 1·2단계 검증을 다시 돌려 실패하면 같은 오류를 내고, 신뢰 상태가 `required`이면 `PluginTrustRequiredError`(409 `plugin_trust_required`, 파일 목록 포함)를 낸다. 내장 프로파일은 2단계를 다시 돌리지 않는다(CI가 확인한다). 통과하면 `persist_active(profile_id)`로 `vault.yaml`에 쓰고 활성 id를 바꾼다.
- 같은 id가 두 곳에 있으면(내장 id와 같은 이름의 사용자 폴더) 두 보고서가 모두 `reports()`에 나오고 사용자 쪽은 `bad_id`다. id로 찾는 모든 함수(`get`, `validate`, `list_files`, `read_file`, `save_file`, `trust_status`, `clone`의 원본)는 내장 프로파일을 돌려주므로 그 사용자 폴더는 화면에서 고칠 수 없다. 호스트에서 폴더 이름을 바꾼다.
- 검증에 실패한 프로파일(내장과 사용자 모두)마다 `profile_invalid` 알림(`warning`, `03-workers.md` 8.2)이 하나 열려 있다. `path`는 없고 `params`는 `{profile_id, source, codes}`다. `source`는 `builtin` 또는 `user`, `codes`는 보고서의 오류 코드를 중복 없이 정렬한 목록이다. 보고서 본문과 메시지는 싣지 않고 설정 화면이 `reports()`로 보여 준다. `fingerprint`는 `params`를 키 순서로 직렬화한 JSON이다. `AppContext.report_profile_problems()`가 기동 때(서비스 설치 뒤, 색인 시작 전), 볼트 편입 뒤, 그리고 모든 `apply_profile_change()`(`reload`, 전환, 복제, 파일 저장. 11장, 12장) 안에서 `reports()`와 열린 알림을 맞춘다. 프로파일이 유효해지거나 없어지거나 오류 코드 집합이 바뀌면 열린 알림을 `resolve_param("profile_invalid", "profile_id", <id>)`로 닫고, 여전히 무효이면 새 `params`로 다시 올린다. 같은 `params`의 알림이 이미 열려 있으면 다시 올리지 않으므로 건수가 늘지 않는다. 사람이 닫은(dismiss) 알림은 오류 코드 집합이 바뀔 때까지 다시 나오지 않는다. 알림 서비스가 없거나 `vault.yaml`이 아직 없으면(볼트가 `unavailable`이거나 편입 전) 아무것도 하지 않는다. 알림을 맞추다 난 오류는 로그에만 남고 프로파일 변경을 막지 않는다.
- `entity_for_type`, `field_type`, `required_keys`, `agent_patch_keys`, `literature`는 활성 프로파일, 내장 프로파일(`evidence-lab`, `device-lineage-eln`, `computational-sim` 순), 사용자 프로파일(id 오름차순) 순서로 찾아 처음 나온 정의를 쓴다.
- `agent_patch_keys`는 그 타입이 `analysis.entity`이면 모든 `analysis_plugins[].output_fields`와 `state_field`, `quality_field`이고, 아니면 빈 집합이다(D-05, D-18). 분석 출처는 노트의 키가 아니므로 여기에 없다. 워커는 배치를 시작할 때 받은 스냅샷으로 그 배치를 끝낸다.
- `required_keys`는 `VaultWriter`와 폼이 `fill_required`(`02` 10.2)에 넘길 필수 키를 구할 때, 그리고 `patch` 빠른 동작의 호출자가 패치를 적용한 뒤의 값에서 빈 필수 키를 찾을 때(3.2의 3) 부른다. `values`는 선언 타입으로 읽은 그 노트의 값이고 `required_when`은 3.3의 평가기로 판정한다. 선언이 없는 타입이면 빈 튜플이다.
- `id_patterns`는 질문 속 ID 참조 인식(`04-claude-mcp.md` 3.1)이, `lineage_edges`는 계보 계산(`LineageService`, `05-api.md` 3.9)이 쓴다. 다른 프로파일 타입의 노트 하나에 대한 계보 요약은 `entity_for_type()`이 준 정의의 `parent_link_fields`를 읽는다.
- `ProfileSnapshot`은 불변 Pydantic 모델이고 `model_dump(mode="json")`의 결과가 2장의 표와 같은 키의 JSON이다(집계의 키도 `as` 그대로다). `LocalizedText`는 `profile.yaml`에 적힌 모양 그대로, 곧 문자열 또는 `{ko, en}`으로 나간다. `05-api.md` 3.12가 이것을 응답에 그대로 싣고, 관리 함수도 그 절의 경로가 부른다(규칙은 11장).

## 2. `profile.yaml` 레퍼런스

`LocalizedText`는 문자열 또는 `{ko: str, en: str}`이다. 문자열이면 두 언어에 같은 값을 쓴다.

### 2.1 최상위 키

| 키 | 타입 | 필수 | 의미 |
|---|---|---|---|
| `schema_version` | int | 예 | 현재 `1` |
| `id` | string | 예 | 1.1의 규칙 |
| `name` | LocalizedText | 예 | 프로파일 전환기에 보이는 이름 |
| `description` | LocalizedText | 아니오 | 한두 문장 설명 |
| `cloned_from` | string | 아니오 | 복제 원본의 id. 복제할 때 서버가 적는다 |
| `folders` | map | 예 | 역할 → 볼트 기준 폴더(2.2) |
| `entities` | map | 예 | 타입 이름 → 엔티티 정의(2.3). 하나 이상 |
| `lineage_chain` | list[타입] | 예 | 계보도의 열 순서(5장). 계보가 없으면 `[]` |
| `quick_actions` | list | 아니오 | 노트를 만들거나 고치는 폼(2.5) |
| `query_presets` | list | 아니오 | 교차 질의 프리셋(6장) |
| `analysis` | map | 아니오 | 분석 대상 선언(2.5) |
| `analysis_plugins` | list | 아니오 | selector 값 → 플러그인(2.5, 7장). `analysis`가 있어야 한다 |
| `ppt_target_entities` | list | 아니오 | PPT의 대상 ID로 인정할 엔티티(2.5). 기본 `[]` |
| `literature` | map | 아니오 | 문헌 노트 쌍과 citekey 규칙(2.5, 8.3) |
| `audit_checks` | list | 아니오 | 프로파일 고유의 점검 SQL(5장) |

### 2.2 `folders`

모든 프로파일은 아래 11개 역할을 선언한다. 내장 3종은 값도 같다. `develop.md` 4.2의 `samples`, `measurements` 키는 두지 않고 엔티티의 `folder`로 옮겼다(D-06).

| 역할 | 내장 3종의 값 | 쓰임 |
|---|---|---|
| `inbox` | `00_Inbox` | 분류 전 노트, 웹 클립 |
| `ppt_review` | `00_Inbox/PPT_연결검토` | PPT 연결 후보 |
| `analysis` | `30_Analysis` | 분석 노트 |
| `ppt_imports` | `30_Analysis/PPT_Imports` | PPT 가져오기 노트 |
| `ppt_knowledge` | `30_Analysis/PPT_Knowledge` | PPT 지식 노트 |
| `literature` | `40_Literature` | `@citekey.import.md`, `@citekey.md` |
| `concepts` | `50_Concepts` | 개념·어휘 노트 |
| `projects` | `70_Projects` | 프로젝트 허브 |
| `dashboards` | `90_Dashboards` | 주간 점검 보고서, `.canvas` |
| `templates` | `99_Templates` | 색인·감시·점검 제외(D-12) |
| `attachments` | `_attachments` | 슬라이드 이미지, 분석 플롯 |

프로파일은 역할을 더 선언할 수 있다. 이름은 `^[a-z][a-z0-9_]*$`이다. `evidence-lab`은 `instruments`와 `ideas`를 더 둔다. 값은 `/`로 나눈 상대 경로이고 NFC로 쓴다. `..`, 빈 세그먼트, `.`으로 시작하는 세그먼트, 앞뒤의 `/`는 쓸 수 없다. 두 역할이 같은 경로를 가질 수 없다.

### 2.3 `entities.<type>`

타입 이름은 `^[a-z][a-z0-9_]*$`이고 노트 frontmatter의 `type` 값이다. `ppt_import`, `ppt_link_candidate`, `ppt_knowledge`, `weekly_audit`, `web_clip`은 코어가 만드는 노트의 타입으로 예약되어 있어 프로파일이 선언할 수 없다. 형식은 `03-workers.md`가 소유하고, 다섯 타입의 템플릿은 프로파일이 아니라 `backend/core_templates/<타입>.knap.md`에 있다(`03-workers.md` 2.1).

| 키 | 타입 | 필수 | 의미 |
|---|---|---|---|
| `label` | LocalizedText | 예 | 화면에 보이는 이름 |
| `folder` | string | 예 | 새 노트를 만드는 폴더. 첫 세그먼트에 `{역할}`, 둘째 세그먼트부터 text·enum 필드의 `{필드키}`를 쓸 수 있다. 예: `"{literature}"`, `20_Measurements/{technique}`. `{ppt_review}`, `{ppt_imports}`, `{ppt_knowledge}`, `{templates}`, `{attachments}` 아래는 쓸 수 없다 |
| `id_pattern`, `id_example` | 정규식, string | 아니오 | basename 전체에 맞춰 보는 패턴(`re.fullmatch`)과 이름 입력란에 보이는 예시. 패턴은 표준 `re`로 컴파일하고 200자 이하여야 하며 255자 이하의 basename에만 적용한다(표준 `re`에는 시간 제한이 없어 길이 제한으로 대신한다). 예시는 패턴에 맞아야 한다 |
| `filename_template`, `sequence` | string, `{scope: [필드키]}` | 아니오 | 파일 이름 생성 규칙(4장). 없으면 사람이 이름을 입력한다. `{seq}` 토큰이 있으면 `sequence`가 필수이고 `scope`는 일련번호를 따로 세는 범위다(`[]`이면 엔티티 전체에서 하나로 센다) |
| `id_field` | 필드키 | 아니오 | basename과 같은 값을 갖는 frontmatter 키. 그 필드는 `owner: system`이다 |
| `template` | 파일 이름 | 예 | `templates/` 안의 `.knap.md`. 이름은 `^[a-z][a-z0-9_]*\.knap\.md$`이다 |
| `quick_capture` | bool | 아니오 | Quick-Capture 목록에 넣을지. 기본 `true` |
| `fields` | list | 예 | 필드 정의(2.4). 선언 순서가 폼의 순서다 |
| `required_fields` | list[필드키] | 아니오 | 비어 있으면 안 되는 필드 |
| `status_enum`, `status_colors` | list[string], map(값 → `"1"`~`"6"`) | 아니오 | `status` 필드의 허용 값과, 계보 배지와 `.canvas` 저장에 쓰는 JSON Canvas 프리셋 색. `status_enum`을 쓰려면 `fields`에 `key: status, type: enum`이 있어야 하고 그 필드에는 `values`를 쓰지 않는다. `status_colors`의 키는 `status_enum`의 값이어야 한다 |
| `parent_link_fields` | list[`{field, parent, cardinality, required}`] | 아니오 | 계보 엣지 선언(5장) |

### 2.4 `fields[]`

| 키 | 타입 | 적용 | 의미 |
|---|---|---|---|
| `key` | `^[A-Za-z_][A-Za-z0-9_]*$` | 필수 | frontmatter 키이자 knap 변수 이름. 예약어는 3.1 |
| `type` | `text`, `number`, `date`, `datetime`, `bool`, `enum`, `link`, `link_list`, `list`, `path` 중 하나 | 필수 | 3.1 |
| `label` | LocalizedText | 선택 | 기본값은 `key` |
| `values` | list[string 또는 `{value, label, file_label}`] | `enum`에 필수(`status_enum`을 쓰는 `status` 제외) | 허용 값. `file_label`은 파일 이름에 쓰는 표기 |
| `link_to`, `options_filter` | list[타입] 또는 `any`, 필터 식 | `link`, `link_list`(`link_to`는 필수) | 가리킬 수 있는 노트 타입과, 선택지로 내놓을 노트의 조건(3.3) |
| `default`, `default_query` | 스칼라·`$today`·`$now`, `{entity, where}` | 선택(`default_query`는 `link`만) | 폼의 초깃값이자 입력이 없을 때의 값과, 다른 입력에서 기본 링크를 구하는 질의(3.3) |
| `unit` | string | `number` | 표시용 단위. 값은 항상 이 단위의 숫자다 |
| `owner`, `in_form` | `human`, `plugin`, `system` 중 하나, bool | 선택(기본 `human`, `true`) | `human`은 사람이 쓰고 에이전트는 바꾸지 않는다. `plugin`은 분석기가 플러그인 결과로만 쓰고 `number`여야 한다. `system`은 백엔드 코드가 쓴다(`id_field`, 분석 상태, 품질, 가져온 서지 정보). `plugin`과 `system`은 폼에 내놓지 않는다. `in_form: false`는 `human` 필드를 폼에 내놓지 않고 기본값으로 만든다 |
| `required_when` | 필터 식 | 선택 | 같은 노트의 조건이 참이면 필수 |
| `inverse_of` | `"<타입>.<필드>"` | `link_list` | 표시용 역참조(5장) |

### 2.5 그 밖의 블록

| 블록 | 키 | 의미 |
|---|---|---|
| `quick_actions[]` | `id`, `title` | `^[a-z][a-z0-9_]*$`인 식별자와 LocalizedText 이름. 커맨드 팔레트와 버튼에 보인다 |
| | `action`, `entity` | `create`는 새 노트를 만들고 `patch`는 기존 노트의 필드를 고친다. 둘 다 `human_edit`이다(D-04) |
| | `fields`, `target_filter` | 폼에 내놓을 필드키 목록. `create`에서 빠진 `owner: human` 필수 필드(`required_fields`)는 `default`나 `default_query`가 있어야 한다. `patch`는 이 키만 줄 단위로 바꾸고, `target_filter`(필터 식, 선택)는 `patch`에서 고를 노트의 조건이다 |
| `analysis` | `entity`, `selector_field` | 분석 대상 엔티티(프로파일마다 하나)와 플러그인을 고르는 그 엔티티의 enum 필드 |
| | `state_field`, `pending_value`, `done_value` | 분석 상태를 담는 `owner: system` enum 필드와 대기·완료 값 |
| | `quality_field`, `data_path_field` | 값이 `ok`, `check`인 `owner: system` enum 필드(분석 전에는 빈 값)와 원본 경로를 담은 `path` 필드(D-13) |
| `analysis_plugins[]` | `id`, `when` | `^[a-z][a-z0-9_]*$`인 식별자(`origin_detail`의 `plugin:<id>`, 프로파일 안에서 유일. 형식이 틀리면 `analysis_plugins[i].id`의 `schema_error`)와 이 플러그인이 맡는 selector 값의 목록. 항목끼리 값이 겹칠 수 없다 |
| | `module`, `output_fields` | `^[a-z_][a-z0-9_]*$`인 모듈 이름(`plugins/<module>.py`로만 해석한다)과 기록할 수 있는 필드키 목록(모두 `number`, `owner: plugin`) |
| | `params`, `timeout_s` | 임계값과 설정의 map(스칼라 또는 스칼라 목록)과 시간 제한(초, 기본 60, 최대 600). 지수 표기는 `5.0e-6`처럼 소수점과 부호를 쓴다(PyYAML은 `5e-6`을 문자열로 읽는다) |
| `ppt_target_entities[]` | `entity`, `via` | 이 타입의 노트 이름이 PPT 파일 이름이나 본문에 나오면 대상 후보다(D-16, 찾는 방법은 `03-workers.md`). `via`가 있으면 그 `link` 필드가 가리키는 노트를 대상으로 삼는다 |
| `literature` | `import_entity`, `note_entity` | `@citekey.import.md`와 `@citekey.md`의 엔티티. 둘 다 `folder`가 `{literature}`이고 `filename_template`이 `@{citekey}.import`, `@{citekey}`여야 한다. `import_entity`는 `quick_capture: false`이고 `owner: human` 필드는 `status`만 둘 수 있다(다시 만들어도 유지되는 사람 소유 키다. `02-vault-core.md` 3.3 `human_owned_keys`의 `lit_import: [status]`와 4장). 엔티티에 "기계가 만든다"는 표시 키는 따로 없고 이 `import_entity` 지정이 그 표시다 |
| | `citekey.pattern`, `citekey.generate` | citekey 검증 정규식과 생성 규칙(8.3) |
| `audit_checks[]` | `id`, `title`, `severity`, `sql` | 식별자, LocalizedText, `warning` 또는 `info`(점검의 분류. 주간 보고서와 요약은 이 값을 보이거나 이 값으로 세지 않는다, 5장), 점검 SQL(5장) |

### 2.6 주석 예시

`device-lineage-eln`에서 엔티티 셋만 남긴 축약본이다. 이대로 1단계 검증을 통과한다.

```yaml
schema_version: 1
id: device-lineage-eln
name: {ko: 소자 계보 ELN, en: Device lineage ELN}
folders:                                  # 공통 역할 11개는 모두 필수
  {inbox: 00_Inbox, ppt_review: 00_Inbox/PPT_연결검토, analysis: 30_Analysis, ppt_imports: 30_Analysis/PPT_Imports,
   ppt_knowledge: 30_Analysis/PPT_Knowledge, literature: 40_Literature, concepts: 50_Concepts, projects: 70_Projects,
   dashboards: 90_Dashboards, templates: 99_Templates, attachments: _attachments}
entities:
  device:
    label: {ko: 소자, en: Device}
    folder: 14_Devices
    id_pattern: "^[A-Z]{1,3}-[A-Z]{2}-[0-9]{3}$"
    id_example: G-JJ-003                  # filename_template이 없으므로 이름은 사람이 입력한다
    template: device.knap.md
    required_fields: [status]
    status_enum: [fabricated, bonded, measured, dead]
    status_colors: {fabricated: "5", bonded: "3", measured: "4", dead: "1"}
    fields:
      - {key: L, type: number, unit: nm}
      - {key: status, type: enum, default: fabricated}
      - {key: death_cause, type: text, required_when: "status == dead"}
  cooldown:
    label: {ko: 쿨다운, en: Cooldown}
    folder: 21_Cooldowns
    id_pattern: "^CD-[0-9]{6}-[0-9]{2,}$"
    filename_template: "CD-{date_start:YYMMDD}-{seq:02d}"
    sequence: {scope: [date_start]}       # 시작일마다 01부터
    template: cooldown.knap.md
    required_fields: [fridge, devices, date_start]
    fields:
      - {key: fridge, type: text}
      - {key: devices, type: link_list, link_to: [device], options_filter: "status != dead"}
      - {key: date_start, type: date, default: "$today"}
      - {key: date_end, type: date}
    parent_link_fields:                   # 선언하는 쪽이 자식이다: device → cooldown
      - {field: devices, parent: device, cardinality: many, required: true}
  run:
    label: {ko: 런, en: Run}
    folder: 22_Runs
    id_pattern: "^[0-9]{4}-[0-9]{2}-[0-9]{2} R[0-9]{2,} .+$"
    filename_template: "{date:YYYY-MM-DD} R{seq:02d} {device} {kind:label}"
    sequence: {scope: [date]}
    template: run.knap.md
    required_fields: [device, kind, date]
    status_enum: [raw, processed]
    fields:
      - {key: device, type: link, link_to: [device], options_filter: "status != dead"}
      - {key: cooldown, type: link, link_to: [cooldown],
         default_query: {entity: cooldown, where: "date_end is empty and devices contains $device"}}
      - {key: kind, type: enum, values: [{value: IV-gate, file_label: gate sweep}, Fraunhofer, Shapiro, PCARS]}
      - {key: date, type: date, default: "$today"}
      - {key: data_path, type: path}
      - {key: IcRn, type: number, unit: uV, owner: plugin}
      - {key: status, type: enum, owner: system, default: raw}
      - {key: quality, type: enum, values: [ok, check], owner: system}
    parent_link_fields:
      - {field: device, parent: device, cardinality: one, required: true}
      - {field: cooldown, parent: cooldown, cardinality: one, required: false}
lineage_chain: [device, cooldown, run]    # 열 순서. 엣지는 parent_link_fields에서 나온다
quick_actions:
  - {id: new_run, title: {ko: 새 런, en: New run}, action: create, entity: run, fields: [device, kind, date]}
  - {id: set_device_status, title: 소자 상태 변경, action: patch, entity: device, fields: [status, death_cause]}
query_presets:
  - {id: death_causes, title: {ko: 고장 원인 분포, en: Death causes}, kind: table,
     spec: {entity: device, where: "status == dead", group_by: death_cause,
            aggregates: [{fn: count, as: devices}], sort: [{by: devices, dir: desc}]},
     view: {type: bar, x: death_cause, y: devices}}
analysis: {entity: run, selector_field: kind, state_field: status, pending_value: raw, done_value: processed,
           quality_field: quality, data_path_field: data_path}
analysis_plugins:                         # module은 plugins/iv_transport.py
  - {id: iv_transport, when: [IV-gate], module: iv_transport, output_fields: [IcRn],
     params: {v_threshold_V: 5.0e-6, min_points: 50}, timeout_s: 60}
ppt_target_entities: [{entity: device}]
audit_checks:                             # 활성 소자의 누락 기록: 쿨다운에 넣었지만 그 쿨다운의 런이 없는 소자
  - id: cooldown_device_without_run
    title: {ko: 쿨다운에 넣었지만 런이 없는 소자, en: Cooldown device without a run}
    severity: warning
    sql: |
      SELECT c.name AS note, dv.name AS detail FROM notes c
      JOIN links m ON m.src_id = c.note_id AND m.kind = 'property' AND m.field = 'devices'
      JOIN notes dv ON dv.note_id = m.dst_id AND dv.type = 'device'
      LEFT JOIN props st ON st.note_id = dv.note_id AND st.key = 'status'
      WHERE c.type = 'cooldown' AND COALESCE(st.text, '') <> 'dead' AND NOT EXISTS (
        SELECT 1 FROM links rc JOIN links rd ON rd.src_id = rc.src_id AND rd.kind = 'property' AND rd.field = 'device'
        WHERE rd.dst_id = dv.note_id AND rc.kind = 'property' AND rc.field = 'cooldown' AND rc.dst_id = c.note_id)
```

## 3. 속성 타입, 폼, 필터 식

### 3.1 타입과 템플릿 변수

값의 타입은 YAML 파서의 추측이 아니라 선언이 정한다(D-08). 프로파일의 필드 타입은 아래 표대로 `02-vault-core.md` 2.2의 값 타입에 대응하고 `field_type()`이 그것을 돌려준다. 읽기 규칙(따옴표, 선언이 없는 키의 추론, `type_mismatch`)은 그 문서가 소유한다. 백엔드는 엔티티의 모든 `human`·`system` 필드를 항상 템플릿 변수로 넘기고, 템플릿은 넷째 열의 표기만 쓴다. knap 0.6.0으로 확인한 조합이다.

| `type` | 값 타입(`02` 2.2) | 넘기는 값(비었을 때) | 템플릿 표기 | 폼 위젯 |
|---|---|---|---|---|
| `text` | `text` | 문자열(`""`) | `key: {{ key \| yaml }}` | 한 줄 입력 |
| `enum` | `enum` | 허용 값 중 하나(`""`) | 위와 같음 | 드롭다운 |
| `path` | `path` | 원본 루트 기준 상대 경로(`""`), D-13 | 위와 같음 | 경로 입력 |
| `date` | `date` | `YYYY-MM-DD` 문자열(`""`) | 위와 같음 | 날짜 선택 |
| `datetime` | `datetime` | `YYYY-MM-DDTHH:MM:SS` 문자열(`""`), `now_local()` 기준 | 위와 같음 | 날짜·시각 선택 |
| `number` | `number` | JSON 숫자(`null`) | 위와 같음 | 숫자 입력 + 단위 |
| `bool` | `bool` | 불리언(`null`) | 위와 같음 | 예, 아니오, 미정 |
| `link` | `link` | 대괄호 없는 노트 이름(`""`) | `key: {{ key \| wikilink \| yaml }}` | 노트 자동완성 |
| `link_list` | `link`의 목록 | 이름의 배열(`[]`) | `{{ key \| wikilink \| yaml_property:"key" }}` | 다중 선택 |
| `list` | `text`의 목록 | 문자열의 배열(`[]`) | `{{ key \| yaml_property:"key" }}` | 항목 입력 |

- `owner: plugin` 필드는 변수로 넘기지 않고 템플릿에 `key:`만 적는다.
- **빈 값**: 키 없음, `null`, `""`, `[]`, `⟦?⟧`는 모두 빈 값이다. 필수 검사, 필터 식, 점검이 똑같이 다룬다. `sql` 프리셋은 `02` 9.2의 뷰가 주는 값을 그대로 본다(빈 값과 `⟦?⟧`는 `text`, `num`이 `NULL`인 행으로 보인다).
- **예약 변수**: `note_name`(확정된 basename), `seq`(정수. `{seq}`가 없는 엔티티는 `null`), `today`(`YYYY-MM-DD`), `now`(`YYYY-MM-DDTHH:MM:SS`). `literature.import_entity`의 템플릿에는 `clip_markdown`, `clip_description`, `clip_published`, `clip_arxiv_id`, `clip_pdf_url`도 넘긴다. 웹 클리퍼가 채우는 문자열이고(`03-workers.md` 7.5) 일괄 가져오기에서는 `""`다.
- **필드 키로 쓸 수 없는 이름**: 예약 변수, `type`, `generated_by`, `body_sha256`, `source_path`, `source_sha256`, `content_hash`, `loop`, Obsidian 기본 속성 `publish`, `permalink`, `description`, `image`, `cover`, 그리고 knap 예약어 `if`, `elseif`, `else`, `endif`, `for`, `in`, `endfor`, `set`, `and`, `or`, `not`, `contains`, `true`, `false`, `null`. `literature.import_entity`에서는 `clip_*` 다섯 변수 이름도 쓸 수 없다. `tags`, `aliases`, `cssclasses`를 선언하려면 `list`여야 한다.
- **템플릿 형식**: 첫 줄은 `---`이고 frontmatter에 `type: <타입>`을 리터럴로 적는다. frontmatter 안에서는 `{% if %}`, `{% for %}`, 주석, `{{- -}}`를 쓰지 않는다. 줄이 합쳐지거나 들여쓰기가 깨진다.
- **`⟦?⟧`**: 필수 필드가 비면 `fill_required`(`02` 10.2)가 렌더한 뒤의 텍스트에 `⟦?⟧`를 넣는다(D-05, D-08). 필드 타입을 가리지 않고, 사람의 Quick-Capture를 포함한 모든 생성에 경로 클래스와 무관하게 적용한다(`{literature}`와 `{projects}` 아래에 사람이 만드는 노트도 같다). 필수 키는 `required_keys()`(1.2)가 돌려주는 것이다. `link`, `link_list`도 `[[ ]]`로 감싸지 않은 따옴표 문자열 `"⟦?⟧"`로 적는다. 렌더 전에 변수에 넣지 않는 것은 `wikilink` 필터가 `[[⟦?⟧]]`로 바꾸기 때문이다.
- **시험 렌더**(2단계 검증): 모든 필드에 타입별 표본 값을(`import_entity`의 템플릿에는 `clip_*` 다섯 변수에도) 넣어 렌더하고, 결과 frontmatter가 평면 YAML인지, `type`이 엔티티 타입과 같은지, 선언한 필드 키가 모두 있는지, 선언하지 않은 키가 `type`, `tags`, `aliases`, `cssclasses` 말고 없는지 확인한다. 앞의 세 검사는 실제 생성 때 쓰는 `check_rendered`(`03-workers.md` 2.1)로 하므로, 시험 렌더를 통과한 템플릿은 생성 때의 검사도 통과한다. 선언한 키가 모두 있는지는 `parse_note`(`02` 2.1)로 읽어 확인한다.

### 3.2 Quick-Capture 폼 생성

폼은 템플릿이 아니라 엔티티 선언에서 만든다(knap은 템플릿이 쓰는 변수를 알려 주지 않는다).

1. `quick_capture: true`인 활성 프로파일의 엔티티마다 폼 하나가 생긴다. `quick_actions`는 그 위에 따로 나열한다.
2. 입력란은 `owner: human`이고 `in_form: true`인 필드를 선언 순서대로 놓는다. `filename_template`이 없는 엔티티는 맨 위에 "노트 이름" 입력란을 둔다.
3. 필수 표시는 `required_fields`와 `required_when`에서 나온다. 필수 필드를 비운 채 저장해도 거부하지 않는다. 백엔드가 `⟦?⟧`를 넣고 채운 키 이름을 응답의 `filled_keys`에 담으며, 화면은 저장 전에 그 사실을 알린다. `patch` 동작은 `fill_required`를 거치지 않으므로 호출자(`03-workers.md` 2.2)가 채운다. 패치 값을 적용한 뒤의 값으로 `required_keys(type, values)`(1.2)를 구하고, 그 가운데 그 동작의 `fields`에 있으면서 빈 키를 `"⟦?⟧"`로 적어 `filled_keys`에 담는다. 폼에 없는 필수 키는 건드리지 않는다. 파일 이름 토큰에 쓰이는 필드만은 비울 수 없다(4장).
4. `link`, `link_list`의 선택지는 `link_to` 타입의 노트 중 `options_filter`를 만족하는 것이다. 폼에서는 없는 노트를 가리킬 수 없다(422 `unknown_link_target`). 저장할 때 서버는 그 이름의 노트가 있고 `link_to` 타입인지만 확인하고 `options_filter`는 다시 적용하지 않는다. `options_filter`는 선택지를 줄이는 데만 쓴다.
5. 서버는 입력 검증(타입 변환, 기본값과 `default_query` 적용), 이름 확정(4장), `knap render`, `check_rendered`(평면 YAML 확인, `03-workers.md` 2.1), `fill_required`(`02` 10.2), 배타 생성(`VaultWriter.create`)을 이 순서로 한다. 필수 표기는 렌더한 뒤의 텍스트에 한다(3.1). 일련번호가 있는 이름은 `create_with_sequence`(`02` 10.3) 안에서 확정하고 렌더한다. 폼에는 저장 전에 예상 이름을 보여 준다.

### 3.3 필터 식과 `default_query`

`options_filter`, `required_when`, `target_filter`, `default_query.where`, `table` 프리셋의 `where`가 같은 문법을 쓴다. 300자 이하이고 `or`, 괄호, 함수는 없다.

```text
expr   = clause , { " and " , clause } ;
clause = field , " " , cmp , " " , value
       | field , " in [" , value , { ", " , value } , "]"
       | field , " contains " , value
       | field , " is empty" | field , " is not empty" ;
cmp    = "==" | "!=" | "<" | "<=" | ">" | ">=" ;
field  = 필드 키 | "name" ;                 (* name은 노트 basename *)
value  = 숫자 | "true" | "false" | 큰따옴표 문자열 | 공백 없는 단어 | "$" , 이름 ;
```

- `==`, `!=`, `in`은 모든 스칼라 타입에 쓰고 선언 타입으로 비교한다. 문자열은 대소문자를 구분하고, `link`는 같은 노트로 해석되는지를 본다(평가기는 `[[ ]]`, `|별칭`, `#헤딩`, `.md`, 앞의 폴더 부분을 떼고 대소문자를 무시한 basename으로 비교한다). `<`, `<=`, `>`, `>=`는 `number`, `date`, `datetime`에만 쓴다. `contains`는 `list`의 항목, `link_list`의 링크 대상, `text`의 부분 문자열을 본다.
- 문법의 공백은 너그럽게 읽는다. 토큰 사이에는 공백이 몇 개든 되고 `[`, `]`, `,` 둘레에는 공백이 없어도 된다. 연산자는 따로 떨어진 낱말이어야 한다(`status==dead`는 오류). 따옴표 문자열 안의 이스케이프는 `\"`와 `\\`뿐이다. 식은 NFC로 맞춘 뒤 읽는다. `and`와 `or`는 필드 키나 따옴표 없는 값으로 쓸 수 없다. 필드 키 자리에는 2.4의 키 말고도 유니코드 식별자(`str.isidentifier`)를 받으므로 선언하지 않은 한국어 frontmatter 키도 거를 수 있다.
- 빈 값(3.1)은 `is empty`와 `!=`에서만 참이다. `status != dead`는 상태가 빈 소자도 포함한다. 리터럴 `""`와 `⟦?⟧`는 쓸 수 없고 `is empty`, `is not empty`를 쓴다.
- `$이름`은 프리셋에서는 파라미터, 폼에서는 같은 폼의 다른 필드 값이다. 비었거나 없는 `$이름`은 `==`, `in`, `contains`, 순서 비교에서 거짓이고 `!=`에서 참이다. `$today`는 어디서나 오늘 날짜(`clock.today_local()`)이고 `date`, `datetime`, `text`, `enum`, `path` 필드에만 쓴다.
- `default_query: {entity, where}`는 `entity` 타입의 노트 중 `where`를 만족하는 것이 정확히 하나일 때만 그 노트를 기본값으로 넣는다. 없거나 둘 이상이면 비워 두고, 둘 이상이면 그 노트들을 선택지 맨 위에 올린다. `where`가 참조하는 `$필드`가 바뀔 때마다 다시 계산하되 사람이 직접 고른 값은 덮어쓰지 않는다. 폼에 나오지 않는 필드는 서버가 저장할 때 계산한다. "이 소자가 들어 있는 활성 쿨다운"은 `date_end is empty and devices contains $device`다.
- 식의 파싱과 평가는 `backend/core/filter_expr.py` 한 곳에 둔다: `parse_filter(text, fields=None) -> FilterExpr`와 `FilterExpr.matches(values, variables=None, *, note_name=None) -> bool`. `fields`(필드 키 → 3.1의 `type`)를 주면 타입도 검사하고, 없으면 문법만 보고 값의 실제 타입으로 비교한다(`link_to: any`인 `options_filter`가 그렇다). `name`은 `note_name`을 읽는다. 링크 값은 `[[ ]]`이 있든 없든 받는다. 오류는 `FilterError(code, position, message)`이고 `code`는 문법 오류 `too_long`, `empty_expression`, `unterminated_string`, `bad_escape`, `unsupported_syntax`(괄호, `or`), `expected_field`, `expected_operator`, `expected_value`, `expected_list`, `unclosed_list`, `unexpected_token`, `bad_variable`, `empty_value_literal`과 타입 오류 `unknown_field`, `operator_not_allowed`, `value_type_mismatch`다. 1단계 검증은 `unknown_field`를 `unknown_reference`로, 나머지를 `bad_filter`로 보고한다(1.2). 1단계 검증, 폼의 선택지와 `default_query`, `required_keys()`, 표 조회의 `TableService`(`05-api.md` 3.8), 계보의 `LineageService`(`05-api.md` 3.9), 점검 워커가 모두 이 평가기를 쓰고 같은 문법을 따로 구현하지 않는다.

## 4. 동일성과 파일 이름

노트의 ID는 `.md`를 뗀 파일 이름(basename)이다. 새 노트의 basename은 볼트 전체의 `.md` 파일 가운데 유일해야 하고, 비교는 NFC로 맞춘 뒤 대소문자를 무시한다(색인의 `name_key`). 겹치면 409 `name_conflict`다. 이미 있는 중복은 고치지 않는다.

| `filename_template` 토큰 | 값 |
|---|---|
| `{필드키}` | 필드 값. `text`, `enum`, `link`, `date` 필드만 쓸 수 있다. `link`는 대상 노트 이름, `enum`은 값, `date`는 `YYYY-MM-DD` |
| `{필드키:label}` | `enum` 값의 `file_label`. 없으면 값 |
| `{필드키:YYYY-MM-DD}`, `{필드키:YYMMDD}`, `{필드키:YYYYMMDD}` | `date` 필드를 그 형식으로 |
| `{seq:0Nd}`(N은 1~6) | 0을 채운 N자리 일련번호. 넘치면 자릿수가 늘어난다 |

- **`id_pattern`**은 새 이름의 검증과 PPT 대상 인식에 쓴다. 이미 있는 노트가 패턴과 다르면 점검이 `name_pattern_mismatch`로만 알린다. `id_field`가 있는 엔티티는 그 키에 basename을 적는다.
- **빈 토큰**: 토큰이 가리키는 필드가 비었거나 `⟦?⟧`이면 이름을 만들지 않는다. 폼은 422 `name_token_missing`으로 거부하고 일괄 가져오기는 그 행을 거부한다. `folder`의 `{필드키}` 토큰도 같다.
- **일련번호**는 `create_with_sequence`(`02` 10.3)가 할당한다. 넘기는 `SequenceScope.pattern`은 `filename_template`과 `sequence.scope`에서 만들고 `id_pattern`은 쓰지 않는다. 토큰 밖의 글자는 `re.escape`한 리터럴로, `{seq:0Nd}`는 `(?P<seq>[0-9]+)`로, `sequence.scope`에 든 필드의 토큰은 지금 값의 리터럴로, 나머지 토큰은 `.+`로 바꾼다. 자릿수 N은 호출자의 `render(seq)`가 이름을 만들 때 채운다(`02` 10.3). 번호는 폴더와 무관하게 볼트 전체의 basename에서 이 패턴으로 센다. 일괄 가져오기는 입력 행 순서대로 번호를 받는다.
- **정리와 검사**: 외부 문자열(CSV 값, 웹 페이지 제목)에서 온 토큰 값은 `safe_filename()`(`02` 1.1)을 거친다. 완성된 이름이 `02` 1.1의 새 이름 규칙을 어기면 422 `invalid_name`, `id_pattern`에 맞지 않으면 422 `name_pattern_mismatch`다.
- **링크 해석**: 위키링크는 Obsidian과 같이 basename으로 찾는다. `|별칭`과 `#헤딩`을 떼고 대소문자를 무시한다. 절차와 같은 이름이 여럿일 때의 선택은 `02` 9.3이 소유한다. 계보, 필터 식, 폼의 선택지는 노트로 해석된 링크(`links.dst_id`가 있는 것)만 쓴다.

## 5. 계보

- **엣지**는 `parent_link_fields` 한 곳에서만 나온다(D-07). 선언하는 엔티티가 자식이고 `parent`가 부모다. `field`는 자식의 링크 필드이고 그 `link_to`에 `parent`가 있어야 한다. `cardinality`가 `one`이면 `link`, `many`면 `link_list` 필드여야 한다.
- **`lineage_chain`**은 계보도와 `.canvas` 저장에서 왼쪽부터 놓는 열의 순서이고 엣지를 만들지 않는다. 엣지에 나오는 모든 타입이 목록에 한 번씩 있어야 하고, 모든 엣지에서 부모의 열이 자식의 열보다 앞이어야 한다. 둘째 규칙 때문에 계보에는 순환이 생기지 않는다.
- **역참조 필드**: `inverse_of: "stack.protocol"`처럼 선언한 `link_list` 필드는 자식 쪽 링크를 부모 노트에 다시 적은 표시용 값이다. 엣지를 만들지 않고 기준은 항상 자식 쪽 필드다. 앱은 이 필드를 자동으로 고치지 않으며 어긋나면 점검이 알린다.
- **PPT 근거**: `ppt_target_entities`에 든 타입의 노트는 그 노트를 대상으로 적은 `ppt_import` 노트를 자손으로 갖는다. 이 엣지는 코어가 더하고 프로파일에는 적지 않는다. `data`는 노드가 아니고 `analysis.data_path_field`의 값으로만 다룬다.

점검 워커는 활성 프로파일이 선언한 타입의 노트에 아래 무결성 규칙을 적용한다.

| 코드 | 수준 | 조건 |
|---|---|---|
| `missing_parent` | warning | `required: true`인 부모 링크 필드가 빈 값(`⟦?⟧` 포함). 이렇게 보고한 필드는 `required_field_missing`으로 다시 보고하지 않는다 |
| `broken_parent` | warning | 부모 링크 필드의 대상 노트가 없음 |
| `wrong_parent_type` | warning | 부모 링크가 가리키는 노트의 `type`이 `parent`와 다름 |
| `bad_cardinality` | warning | `one` 필드에 목록이 있음 |
| `inverse_mismatch` | info | `inverse_of` 필드와 실제 자식 링크의 집합이 다름 |
| `required_field_missing` | warning | `required_fields`, `required_when`에 해당하는 필드가 빈 값(같은 필드의 `missing_parent`가 있으면 빼고) |
| `enum_violation` | warning | `enum`, `status` 값이 허용 목록에 없음(빈 값은 제외) |
| `name_pattern_mismatch` | info | basename이 `id_pattern`에 맞지 않음 |
| `no_plugin` | info | 분석 대기 상태인데 selector 값을 맡는 플러그인이 없음 |
| `audit_checks[].id` | 선언한 `severity` | 프로파일의 SQL이 돌려준 행. SQL은 6장의 `sql` 규칙을 따르되 `:파라미터`를 쓰지 않고, `note`(노트 이름) 열과 선택적인 `detail` 열을 돌려준다 |

표의 `수준`과 `audit_checks[].severity`는 규칙의 분류다. 주간 점검 보고서와 요약(`AuditSummary`)은 항목에 수준을 표시하지 않고, 프로파일 점검 구역을 수준으로 나누거나 세지 않는다. `profile_issues`는 수준과 상관없이 모든 프로파일 점검 행의 수다. 예외는 계보 누락 구역 하나다. 이 구역은 `warning` 항목을 `info` 항목보다 먼저 나열하고, 요약의 `lineage_warnings`는 그 가운데 `warning`인 항목만 센다. `no_plugin`은 분석 대기 구역의 줄에 붙는 표시다(`03-workers.md` 6.2, 6.3).

볼트 전체의 끊긴 링크와 고아 노트, 값 타입 불일치(`02` 2.2의 `issue`), 원본 경로 오류(`02` 1.2의 코드), 분석 대기(`state_field`가 `pending_value`)와 품질 확인(`quality_field`가 `check`)의 집계, 보고서 형식과 실행 주기는 `03-workers.md`가 소유한다.

## 6. 교차 질의 프리셋

프리셋의 키는 `id`(`^[a-z][a-z0-9_]*$`, 프로파일 안에서 유일), `title`(LocalizedText), `description`(선택), `kind`(`table`, `sql`, `lineage`, `backlinks` 중 하나, D-21), `params`(선택), `spec`, `view`(선택)다. 프리셋은 Tables 화면의 탭으로, 파라미터는 결과 위의 입력란으로 보인다. 응답 형식은 `05-api.md`가 소유한다.

- `params[]`의 키는 `name`, `label`, `type`(`number`, `integer`, `text`, `enum`, `date`, `note`), `default`, `required`, `values`(`enum`), `note_types`(`note`), `min`, `max`다. `note` 파라미터는 노트 이름(또는 `.md`로 끝나는 볼트 경로)을 받아 노트로 해석하고, 해석되지 않거나 그 노트의 타입이 `note_types` 밖이면 422다.
- `view`는 `{type: table}`(기본) 또는 `{type: bar, x: <열>, y: <열>}`이고 `table`, `sql`에만 쓴다. 막대그래프는 같은 결과를 보는 방식 하나이고 프리셋의 종류를 늘리지 않는다(D-21).

| `kind` | `spec` 키 | 타입 | 의미 |
|---|---|---|---|
| `table` | `entity` | 타입 | 필수. 노트를 가져올 엔티티 |
| | `where` | 필터 식 | 선택. `$파라미터`를 쓸 수 있다 |
| | `columns` | list[필드키 또는 `name`] | `group_by`가 없을 때 보일 열. 없으면 모든 필드 |
| | `group_by` | 필드키 | 선택. 목록 필드는 항목마다 묶고 빈 값은 한 묶음으로 둔다 |
| | `aggregates` | list[`{fn, field, as}`] | `group_by`가 있으면 필수. `fn`은 `count`, `sum`, `avg`, `min`, `max`이고 `count`에는 `field`가 없다 |
| | `sort`, `limit` | list[`{by, dir}`], int | `by`는 필드키, `name`, 집계의 `as`. `dir`은 `asc` 또는 `desc`. `limit`은 기본 500, 최대 5000 |
| `sql` | `sql` | string | 필수. 아래 규칙을 따르는 문장 |
| | `note_columns` | list[열 이름] | 선택. 노트 이름으로 그려 누르면 열리는 열 |
| `lineage` | `root_param` | 파라미터 이름 | 필수. `type: note`인 파라미터 |
| | `direction`, `include_types`, `max_depth` | `ancestors`·`descendants`·`both` 중 하나, list[타입], int | 방향(기본 `descendants`), 따라갈 타입의 제한(선택), 깊이(기본 10) |
| `backlinks` | `target_param` | 파라미터 이름 | 필수. `type: note`인 파라미터 |
| | `source_types`, `link_kinds` | list[타입], list | 링크를 건 노트의 타입 제한(선택)과 링크 종류(`property`, `body`, `embed` 중에서 고르고 기본은 셋 다) |
| | `columns` | list[필드키] | 링크를 건 노트에서 함께 보일 필드 |

- **결과 표시**: `table`과 `sql`은 표이고 `view`가 `bar`면 막대그래프로도 본다. `lineage`는 작은 계보도와 노드 목록으로 보이고 "Lineage에서 열기"로 넘어간다. `backlinks`는 표이고 앞의 세 열은 링크를 건 노트, 그 타입, 링크의 종류와 필드로 고정이다.
- **`sql` 문장**: 하나이고 `SELECT` 또는 `WITH`로 시작한다. `;`은 쓸 수 없고 4000자 이하다. 읽을 수 있는 것은 `notes`, `props`, `links` 뷰뿐이다(`02` 9.2). 값은 `:이름` 파라미터로만 넣고, `note` 파라미터는 `note_id`로 묶인다.
- **`sql` 실행**: `Indexer.open_preset_connection()`(`02` 9.2)의 읽기 전용 연결에서 실행한다. 세 뷰의 조회와 내장 함수만 허용되고 2초를 넘으면 중단된다. 결과는 5000행에서 자른다. 문자열·blob 값 하나는 1,000,000바이트를 넘을 수 없다(연결의 `SQLITE_LIMIT_LENGTH`). 이 문서의 SQL은 `02` 9.2대로 불리언의 `props.text`가 `true`, `false`이고 날짜의 `props.text`가 `YYYY-MM-DD`라고 전제한다.

## 7. 분석 플러그인

```python
# backend/plugin_api.py — 플러그인이 import하는 유일한 앱 모듈. 다른 backend 모듈을 import하지 않는다
PLUGIN_API_VERSION = 1
QUALITY_VALUES = ("ok", "check")
PLOT_NAME_PATTERN = re.compile(r"^[a-z0-9_]{1,40}$")
MAX_PLOTS = 4
MAX_PLOT_BYTES = 5 * 1024 * 1024          # 5 MiB
# JsonValue = None | bool | int | float | str | list[JsonValue] | dict[str, JsonValue]

@dataclass(frozen=True)
class AnalysisContext:
    note_name: str                        # 노트 basename
    note_type: str                        # analysis.entity
    selector: str                         # technique, kind 값
    data_path: Path                       # 원본 루트 아래의 실제 경로(파일 또는 폴더). 읽기 전용
    properties: Mapping[str, JsonValue]   # 실행 시점 frontmatter의 사본(선언 타입으로 변환)
    params: Mapping[str, JsonValue]       # analysis_plugins[].params
    output_dir: Path                      # 빈 임시 폴더. 플롯은 여기에만 쓴다

@dataclass(frozen=True)
class AnalysisResult:
    fields: Mapping[str, float]           # 키는 output_fields의 부분집합
    plots: Mapping[str, str] = field(default_factory=dict)  # 플롯 이름(PLOT_NAME_PATTERN) → output_dir 기준 상대 파일 이름(PNG). MAX_PLOTS개 이하, 각 MAX_PLOT_BYTES 이하
    quality: Literal["ok", "check"] = "check"
    quality_reasons: Sequence[str] = ()   # check면 한 개 이상
    not_computed: Sequence[str] = ()      # 입력에 열이 없어 계산하지 않은 output_fields 이름. fields에 함께 있을 수 없다(7.1)
    def shape_errors(self) -> tuple[str, ...]: ...   # 프로파일과 파일 없이 알 수 있는 계약 위반. 예외를 내지 않는다(7.1)

class PluginInputError(Exception): ...    # 데이터를 읽을 수 없거나 형식이 다르다

class BaseAnalysisPlugin(ABC):
    api_version: ClassVar[int] = PLUGIN_API_VERSION
    @abstractmethod
    def run(self, ctx: AnalysisContext) -> AnalysisResult: ...
```

### 7.1 로딩, 결정론, 결과 처리

- 모듈 파일은 `BaseAnalysisPlugin`의 하위 클래스 `Plugin` 하나를 내보낸다. 기법 하나에 스크립트 하나다. `module`은 그 프로파일의 `plugins/<module>.py`로만 해석한다. 1단계 검증은 파일이 있는지와 최상위에 `class Plugin`이 있는지를 `ast`로만 본다(import하지 않는다). 없으면 `unknown_reference`다. `Plugin`이 `BaseAnalysisPlugin`의 하위 클래스인지는 실행 때 자식이 확인한다.
- 플러그인 코드는 실행마다 띄우는 자식 프로세스에서만 실행하고 앱 프로세스는 import하지 않는다. 자식은 `python -B -m backend.plugin_runner <job_dir>`이다. `plugins/<module>.py`를 한 번 읽어 그 SHA-256이 실행 직전에 분석기가 `trust_status()`(11장)로 구한 값과 같을 때만 그 바이트를 실행하고, `Plugin().run(ctx)`의 결과를 `<job_dir>/result.json`에 쓴다. 종료 코드는 0(결과를 씀), 2(쓸 수 없는 요청), 3(`PluginInputError`), 4(확인 뒤 플러그인 파일이 바뀜), 1(그 밖)이다. 자식 프로세스의 환경, 시간·메모리 한도, 결과 전달 방식, 종료 코드와 시간 초과를 오류 코드로 바꾸는 일, 플롯을 `{attachments}/Analysis_Plots/<노트 이름>.<플롯 이름>.png`로 옮기는 일은 `03-workers.md` 3장이 소유한다.
- 쓸 수 있는 것은 표준 라이브러리, `numpy`, `scipy`, `matplotlib`(`Agg`), `backend.plugin_api`, 같은 `plugins/` 안의 모듈이다. `plugins/` 안의 모듈은 `.py` 원본에서만 불러온다. 그 폴더의 `.pyc`, `__pycache__`, 확장 모듈은 보이지 않고 바이트 코드도 쓰지 않는다.
- 같은 입력 바이트와 같은 `params`에는 같은 `fields`를 돌려준다. 난수를 쓰려면 고정 시드를 쓴다. 시계와 네트워크를 쓰지 않고, `data_path` 밖을 읽지 않으며 `output_dir` 밖에 쓰지 않는다.
- 계산할 수 없는 값은 추정하지 않는다. 그 필드를 결과에서 빼고 이유를 `quality_reasons`에 적는다. 다만 입력에 그 출력이 읽는 열이 아예 없어 계산하지 않은 출력은 `quality_reasons` 대신 `not_computed`에 이름을 적는다(10장의 `trajectory_summary`). `not_computed`가 없는 결과(이 필드가 생기기 전의 플러그인)는 빈 목록과 같다. 물리적 해석을 문장으로 만들지 않고, `quality_reasons`에는 판정 조건만 적는다(예: `snr 3.1 < min_snr 5.0`).
- `AnalysisResult.shape_errors()`는 프로파일과 파일 시스템 없이 알 수 있는 위반을 문자열 목록으로 돌려준다: `quality`가 `QUALITY_VALUES` 밖, `check`인데 이유가 없음, 빈 문자열(공백뿐인 것 포함)이거나 문자열이 아닌 이유, 숫자가 아닌 `fields` 값(불리언 포함), `MAX_PLOTS` 초과, `PLOT_NAME_PATTERN`에 맞지 않는 플롯 이름, 이름 목록이 아닌 `not_computed`(문자열 하나) 또는 빈 문자열이거나 문자열이 아닌 그 항목, `fields`에도 있는 `not_computed` 이름. `output_fields` 밖의 키(`fields`와 `not_computed` 모두)와 플롯 파일의 위치·크기는 실행기가 확인한다. NaN과 무한대는 여기서 위반이 아니고 아래 표대로 분석기가 그 필드를 비운다.

분석기는 `output_fields`, 상태 필드, 품질 필드만 줄 단위로 바꾼다(D-05, D-18).

| 경우 | 처리 |
|---|---|
| 정상 | 유한한 숫자인 출력 필드를 기록한다. 상태는 `done_value`, 품질은 플러그인의 값이다 |
| 결과에 없는 출력 필드가 있거나 값이 NaN·무한대이거나 `float`로 바꿀 수 없을 만큼 큰 정수 | 그 필드는 빈 값으로 두고(다시 분석한 경우 이전 값을 지운다) 품질을 `check`로 낮추며 이유를 더한다 |
| 결과의 `not_computed`에 이름이 있는 출력 필드(플러그인이 입력에 그 출력의 열이 없어 계산하지 않았다고 알린 것, 10장의 `trajectory_summary`) | 그 필드는 빈 값으로 두고(다시 분석한 경우 이전 값을 지운다) 품질과 이유는 플러그인의 값 그대로다 |
| `shape_errors()`가 비어 있지 않음(`check`인데 이유가 없음, `fields`와 `not_computed`에 같은 이름 등), `fields`나 `not_computed`에 `output_fields` 밖의 이름이 있음, 플롯 파일이 `output_dir` 바로 아래의 일반 파일(심볼릭 링크가 아닌 것)이 아니거나 PNG가 아니거나 `MAX_PLOT_BYTES`를 넘음 | 결과 전체를 버린다. 노트는 바꾸지 않고 알림을 올린다 |
| `PluginInputError`, 그 밖의 예외, 시간 초과, 비정상 종료 | 노트는 바꾸지 않고 알림을 올린다. 상태는 대기 그대로다 |

### 7.2 내장 플러그인

세 플러그인 모두 입력은 UTF-8 CSV(BOM 허용, 쉼표 구분, 첫 행이 헤더)이고 열은 헤더 이름으로 찾는다. 숫자가 아닌 행은 버리고, 버린 행의 비율이 `params`의 `max_bad_row_fraction`(기본 0.01)을 넘으면 `check`다. 플롯은 이름이 `quicklook`인 PNG 하나다(예: `plots = {"quicklook": "quicklook.png"}`). 아래 기본값은 모두 제안이다 (검토 필요).

| 플러그인 | `params`와 기본값 | `quality: check` 조건 |
|---|---|---|
| `raman_spectrum` | `primary_window_cm1: [2600, 2800]`, `reference_window_cm1: [1500, 1650]`, `min_points: 50`, `min_window_points: 10`, `min_snr: 5.0`, `min_r2: 0.90`, `width_range_cm1: [5, 150]`, `max_bad_row_fraction: 0.01` | 유효 행이 `min_points` 미만. 창 안의 점이 `min_window_points` 미만. 피팅이 수렴하지 않음. 피크 높이를 잔차 표준편차로 나눈 값이 `min_snr` 미만. 피팅 R²가 `min_r2` 미만. 반치폭이 `width_range_cm1` 밖. 중심이 창 끝에서 한 점 이내. 기준 피크 높이가 0 이하 (검토 필요) |
| `iv_transport` | `v_threshold_V: 5.0e-6`, `normal_fit_fraction: 0.2`, `min_points: 50`, `min_fit_points: 5`, `min_r2: 0.98`, `max_ic_fraction: 0.8`, `max_bad_row_fraction: 0.01` | 유효 행이 `min_points` 미만. 전압이 임계값을 넘는 점이 없음. 첫 점부터 임계값을 넘음. `Ic`가 최대 전류의 `max_ic_fraction`을 넘음. 정상 구간의 점이 `min_fit_points` 미만. 직선 피팅 R²가 `min_r2` 미만. `Rn`이 0 이하 (검토 필요) |
| `trajectory_summary` | `time_column: time`, `observable: [energy, potential_kJmol]`(열 이름 하나나 후보 열 목록, 10장), `min_frames: 100`, `equil_tol: 0.25`, `max_discard: 0.5`, `n_blocks: 5`, `max_drift_sigma: 1.0`, `max_rel_sem: 0.02`, `max_bad_row_fraction: 0.01`, 열 이름 여덟 개(`temperature_column: temperature_K`, `pressure_column: pressure_bar`, `density_column: density_kgm3`, `volume_column: volume_nm3`, `enthalpy_column: enthalpy_kJmol`, `conserved_column: conserved_kJmol`, `rmsd_column: rmsd_backbone_nm`, `rg_column: rg_nm`, 10장) | 유효 프레임이 `min_frames` 미만. 평형 시점을 찾지 못함. 드리프트의 절댓값이 `max_drift_sigma` × 표준편차를 넘음. 블록 표준오차가 `max_rel_sem` × 평균의 절댓값을 넘음. CSV에 있는 열역학·구조 열(10장)에서 평형 구간 안의 숫자가 아닌 행 비율이 `max_bad_row_fraction`을 넘음(이유 `<열>: <비율> bad rows`, `03` 3.4) (검토 필요) |

## 8. `evidence-lab`

8~10장의 필드 표는 `키: 타입, 필수 여부, owner, 설명` 순서로 적는다. `필수`가 없으면 선택이고 `owner`가 없으면 `human`이다. 문헌 가져오기, 문헌 해석, 개념, 프로젝트 허브는 내장 3종이 같은 선언으로 갖는 공통 엔티티이고 8.4에 한 번만 적는다.

### 8.1 폴더, 엔티티, 템플릿

역할은 공통 11개에 `instruments: 60_Instruments`, `ideas: 80_Ideas`를 더한다. `10_Samples`와 `20_Measurements`는 엔티티 폴더다. 템플릿 파일은 `<타입>.knap.md`다. `measurement`는 `id_field: meas_id`다. 엔티티는 아래 다섯에 공통 엔티티 넷(8.4)을 바꾸지 않고 더한 아홉이다.

| 타입 | `folder` | 파일 이름 규칙 | `id_pattern` | 예 | 템플릿 본문 구역 |
|---|---|---|---|---|---|
| `sample` | `10_Samples` | `S-{date:YYMMDD}-{seq:02d}`, 범위 `[date]` | `^S-[0-9]{6}-[0-9]{2,}$` | `S-261006-03` | `## 제작 조건`, `## 메모`. 접두어 `S-`와 구역 이름은 (검토 필요) |
| `measurement` | `20_Measurements/{technique}` | `{technique}-{date:YYMMDD}-{seq:02d}`, 범위 `[technique, date]` | `^[A-Za-z0-9]+-[0-9]{6}-[0-9]{2,}$` | `Raman-261006-01` | `## 측정 조건`, `## 메모`. 구역 이름은 (검토 필요) |
| `analysis` | `{analysis}` | `AN-{date:YYMMDD}-{seq:02d}`, 범위 `[date]` | `^AN-[0-9]{6}-[0-9]{2,}$` | `AN-261012-01` | `## 근거(슬라이드·측정)`, `## 해석`, `## 열린 질문`. 접두어 `AN-`과 구역 이름은 (검토 필요) |
| `instrument` | `{instruments}` | 사람이 입력 | 없음 | `Raman-inVia` | `## 사양`, `## 이슈 기록`. 구역 이름은 (검토 필요) |
| `idea` | `{ideas}` | `IDEA-{date:YYMMDD}-{seq:02d}`, 범위 `[date]` | `^IDEA-[0-9]{6}-[0-9]{2,}$` | `IDEA-261006-01` | `## 아이디어`, `## 근거`, `## 다음 행동`. 접두어 `IDEA-`와 구역 이름은 (검토 필요) |

- 템플릿 11종은 엔티티 아홉(시료, 측정, 분석, 장비, 아이디어와 공통인 문헌 가져오기, 문헌 해석, 개념, 프로젝트 허브)에 PPT 가져오기(`ppt_import`, `{ppt_imports}`)와 PPT 연결 후보(`ppt_link_candidate`, `{ppt_review}`)를 더한 것이다. 뒤의 둘은 모든 프로파일에서 같은 코어 형식이라 프로파일의 엔티티로 선언하지 않으며 형식은 `03-workers.md`가 소유한다.
- 분석 노트, 문헌 해석 노트, 프로젝트 허브는 사람만 쓴다. 워커는 이 타입의 노트를 만들지도 고치지도 않고, `literature`와 `project`는 일괄 가져오기로도 만들 수 없다(`02` 3.2). 가져오기 노트의 슬라이드 구역은 사람이 분석 노트에서 링크나 임베드로 가져온다.

### 8.2 필드

| 엔티티 | 필드 | `schema.md`에 없는 키 |
|---|---|---|
| `sample` | `date`: date, 필수, 기본 `$today`<br>`material`: text<br>`substrate`: text<br>`measurements`: link_list → `measurement`, `inverse_of: measurement.sample`<br>`projects`: link_list → `project` | `date`, `material`, `substrate` (검토 필요) |
| `measurement` | `meas_id`: text, 필수, system, basename과 같다<br>`technique`: enum(`Raman`, `PL`, `AFM`, `XRD`, `Transport`), 필수<br>`sample`: link → `sample`, 필수, 부모 링크<br>`date`: date, 필수, 기본 `$today`<br>`raw_path`: path, 필수<br>`status`: enum(`raw`, `processed`), 필수, system, 기본 `raw`<br>`quality`: enum(`ok`, `check`), system<br>`peak_position`: number, plugin, 단위 `cm^-1`<br>`peak_width`: number, plugin, 단위 `cm^-1`<br>`intensity_ratio`: number, plugin | `technique`의 값 목록 (검토 필요) |
| `analysis` | `date`: date, 필수, 기본 `$today`<br>`measurements`: link_list → `measurement`, 부모 링크<br>`related_papers`: link_list → `literature`<br>`projects`: link_list → `project` | `date` (검토 필요) |
| `instrument` | `model`: text<br>`location`: text<br>`status`: enum(`ok`, `issue`, `retired`), 필수, 기본 `ok`<br>`issue`: text, `required_when: "status == issue"` | 전부 (검토 필요) |
| `idea` | `date`: date, 필수, 기본 `$today`<br>`source_note`: link → `any`<br>`topics`: link_list → `concept`<br>`promoted_project`: link → `project` | `date` (검토 필요) |

`schema.md`의 링크 필드 여덟 개(`sample`, `topics`, `measurements`, `ideas`, `source_note`, `related_papers`, `projects`, `promoted_project`)와 허브의 `key_*`를 어느 엔티티가 갖는지는 위 표와 8.4의 표가 정한다 (검토 필요).

### 8.3 계보, 문헌, 프리셋, 점검, `raman_spectrum`

- 엣지는 `sample → measurement`(`measurement.sample`, one, 필수)와 `measurement → analysis`(`analysis.measurements`, many, 선택)다. `lineage_chain: [sample, measurement, analysis]`.
- `ppt_target_entities: [{entity: sample}, {entity: measurement, via: sample}]`. 측정 ID가 나오면 그 시료를 대상으로 삼는다.
- `analysis` 블록은 `entity: measurement`, `selector_field: technique`, `state_field: status`(`raw` → `processed`), `quality_field: quality`, `data_path_field: raw_path`다. `analysis_plugins`는 `raman_spectrum`(`when: [Raman]`, `output_fields: [peak_position, peak_width, intensity_ratio]`) 하나다. 그 `params`는 7.2 표의 여덟 값이고 `max_bad_row_fraction: 0.01`도 그중 하나다.
- `literature` 블록은 `import_entity: literature_import`, `note_entity: literature`, `citekey: {pattern: "^[a-z][a-z0-9_-]{2,63}$", generate: "{author}{year}{word}"}`다. 내장 3종이 같은 블록을 갖는다(8.4). citekey는 다음 순서로 정한다.
  1. 가져온 자료(BibTeX, CSL-JSON)에 키가 있으면 소문자로 바꾸고 `[a-z0-9_-]` 밖의 문자를 지운 뒤 `pattern`에 맞으면 쓴다.
  2. 아니면 `generate`로 만든다. `{author}`는 첫 저자의 성, `{year}`는 출판 연도 네 자리다. 각 부분은 NFKD로 풀어 결합 문자를 지우고 소문자 `[a-z0-9]`만 남긴다. 남는 것이 없으면 저자는 `anon`, 연도는 `nd`다. `{word}`는 제목을 공백으로 나눈 낱말을 앞에서부터 같은 방식으로 정리해, 비지 않고 `a`, `an`, `the`, `on`, `of`, `in`, `for`, `and`, `to`가 아닌 첫 낱말이다. 정리하면 비는 낱말(문장 부호, 한글 등)은 건너뛰고, 그런 낱말이 없으면 단어는 생략한다.
  3. 같은 키의 노트가 DOI(없으면 URL)가 다른 자료이면 끝에 `a`부터 `z`까지 차례로 붙인다.

| 프리셋 `id` | `kind` | `spec` | 결과 |
|---|---|---|---|
| `pending_analysis` | table | `entity: measurement`, `where: "status == raw"`, `columns: [name, technique, sample, date, raw_path]`, `sort: [{by: date, dir: desc}]` | 표 (검토 필요) |
| `quality_check` | table | `entity: measurement`, `where: "quality == check"`, 열과 정렬은 위와 같음 | 표 (검토 필요) |
| `measurements_by_technique` | table | `entity: measurement`, `group_by: technique`, `aggregates: [{fn: count, as: measurements}]` | 막대그래프 (검토 필요) |
| `literature_by_status` | table | `entity: literature_import`, `group_by: status`, `aggregates: [{fn: count, as: papers}]` | 막대그래프 (검토 필요) |
| `sample_lineage` | lineage | 파라미터 `sample`(note, `note_types: [sample]`), `root_param: sample`, `direction: descendants` | 계보도 (검토 필요) |
| `concept_backlinks` | backlinks | 파라미터 `concept`(note, `note_types: [concept]`), `target_param: concept`, `source_types: [measurement, analysis, literature, idea]` | 표 (검토 필요) |

`audit_checks`는 주간 점검에 장비 이슈를 올리는 `instrument_issue`(warning) 하나다.

```sql
SELECT n.name AS note, COALESCE(i.text, '') AS detail FROM notes n
JOIN props s ON s.note_id = n.note_id AND s.key = 'status' AND s.text = 'issue'
LEFT JOIN props i ON i.note_id = n.note_id AND i.key = 'issue' WHERE n.type = 'instrument'
```

- `raman_spectrum`의 입력은 열 `raman_shift_cm1`, `intensity`가 있는 CSV다. 다른 열은 무시한다.
- 계산: 창마다 양 끝 10% 점의 중앙값을 잇는 직선을 기준선으로 빼고 로렌츠 함수 하나를 피팅한다 (검토 필요).
- 출력: `peak_position`은 `primary_window_cm1` 피크의 중심, `peak_width`는 그 피크의 반치폭, `intensity_ratio`는 그 피크의 높이를 `reference_window_cm1` 피크의 높이로 나눈 값이다. 기본 창에서는 2D 대 G의 비다. 피팅하지 못한 값은 기록하지 않는다. 품질 조건은 7.2에 있다 (검토 필요).

### 8.4 공통 엔티티

공유 역할 `{literature}`, `{concepts}`, `{projects}`에 사는 네 엔티티는 내장 3종이 똑같이 선언한다(D-06). 필드, `folder`, 파일 이름 규칙, `quick_capture`, `id_example`, 템플릿 파일, 그리고 8.3의 `literature` 블록이 세 프로파일에서 같다(1.2의 규칙). 이름 예시(`id_example`)는 기본 샘플 세트(`md`, 개요 D-33)의 노트 이름이다. 그래서 어느 내장 프로파일이 활성이어도 문헌 해석, 개념, 프로젝트 허브가 Quick-Capture에 나온다. 표의 열은 8.1, 8.2와 같다.

| 타입 | `folder` | 파일 이름 규칙 | `id_pattern` | 예 | 템플릿 본문 구역 |
|---|---|---|---|---|---|
| `literature_import` | `{literature}` | `@{citekey}.import` | `^@[a-z][a-z0-9_-]{2,63}\.import$` | `@chernyaeva2023apoe.import` | `## 서지 정보`, `## 본문`(추출한 Markdown). 구역 이름은 (검토 필요) |
| `literature` | `{literature}` | `@{citekey}` | `^@[a-z][a-z0-9_-]{2,63}$` | `@chernyaeva2023apoe` | `## 한 줄 요약`, `## 핵심 주장과 근거`, `## 내 연구와의 연결`. 구역 이름은 (검토 필요) |
| `concept` | `{concepts}` | 사람이 입력 | 없음 | `Isothermal compressibility` | `## 정의`, `## 관련 근거`. 구역 이름은 (검토 필요) |
| `project` | `{projects}` | 사람이 입력 | 없음 | `apoE2–FH 복합체 안정성` | `## 1. Research question & Selling point`, `## 2. Key data`, `## 3. Experimental methods`, `## 4. Interpretation & Open issues`, `## 5. Key literature`, `## 6. Next experiments` |

| 엔티티 | 필드 | `schema.md`에 없는 키 |
|---|---|---|
| `literature_import` | `citekey`: text, 필수, system<br>`title`: text, 필수, system, 지식 연결의 제목 일치에 쓴다<br>`authors`: list, system<br>`year`: number, system<br>`venue`: text, system<br>`doi`: text, system, 지식 연결의 DOI 일치에 쓴다<br>`url`: text, system<br>`status`: enum(`imported`, `annotated`, `distilled`, `applied`), 필수, human, `in_form: false`, 생성 시 `imported`이고 승격은 사람만 한다 | `title`, `authors`, `year`, `venue`, `doi`, `url` (검토 필요) |
| `literature` | `citekey`: text, 필수<br>`topics`: link_list → `concept`<br>`projects`: link_list → `project` | `citekey` (검토 필요) |
| `concept` | `aliases`: list, Obsidian 기본 속성 | `aliases` (검토 필요) |
| `project` | `status`: enum(`active`, `paused`, `done`), 기본 `active`<br>`key_literature`: link_list → `literature`<br>`key_measurements`: link_list → `any`<br>`key_analyses`: link_list → `any`<br>`key_concepts`: link_list → `concept`<br>`ideas`: link_list → `any` | `status` (검토 필요) |

- `literature_import`는 `quick_capture: false`이고 웹 클리퍼와 BibTeX·CSL-JSON 일괄 가져오기가 만든다. 템플릿은 `## 서지 정보`에 `clip_description`, `clip_published`, `clip_arxiv_id`, `clip_pdf_url`을, `## 본문`에 `clip_markdown`을 넣는다(3.1의 예약 변수). `status`는 사람 소유 키라서(`02` 3.3 `human_owned_keys`의 `lit_import: [status]`와 4장) 가져오기 노트를 다시 만들어도 유지된다.
- 허브의 `key_measurements`, `key_analyses`, `ideas`는 `link_to: any`다. 세 프로파일의 선언이 같아야 하는데 측정·분석·아이디어에 해당하는 타입이 프로파일마다 다르기 때문이다(`measurement`, `run`, `sim_run` 등) (검토 필요). `key_*`는 사람만 고른다.
- 공통 엔티티에는 `parent_link_fields`가 없다. 계보, 분석 대상, 프리셋은 프로파일마다 따로 정한다.

## 9. `device-lineage-eln`

### 9.1 엔티티

역할은 공통 11개만 쓴다. 엔티티는 아래 여섯에 공통 엔티티 넷(8.4)을 바꾸지 않고 더한 것이다. 템플릿은 아래 여섯의 `<타입>.knap.md`와 공통 엔티티의 네 개다. `run`의 본문 구역은 `## 관측`, `## 메모`이고 예시의 "관측: [[Fraunhofer pattern]] …" 문장이 `## 관측`에 들어간다.

| 타입 | `folder` | 파일 이름 규칙 | `id_pattern` | 예 |
|---|---|---|---|---|
| `protocol` | `11_Protocols` | 사람이 입력 | `^PRT-[A-Za-z0-9]+-v[0-9]+$` | `PRT-stack-v2` (폴더 이름과 ID 규칙은 검토 필요) |
| `flake` | `12_Flakes` | `{material}-F{seq:02d}`, 범위 `[material]` | `^[A-Za-z0-9]+-F[0-9]{2,}$` | `hBN-F12`, `Gr-F07` (폴더 이름은 검토 필요) |
| `stack` | `13_Stacks` | 사람이 입력 | `^STK-[A-Z0-9]+$` | `STK-A`, `STK-B` (폴더 이름은 검토 필요) |
| `device` | `14_Devices` | 사람이 입력 | `^[A-Z]{1,3}-[A-Z]{2}-[0-9]{3}$` | `G-JJ-003`, `G-SQ-001` (폴더 이름은 검토 필요) |
| `cooldown` | `21_Cooldowns` | `CD-{date_start:YYMMDD}-{seq:02d}`, 범위 `[date_start]` | `^CD-[0-9]{6}-[0-9]{2,}$` | `CD-261024-01` (폴더 이름과 ID 규칙은 검토 필요) |
| `run` | `22_Runs` | `{date:YYYY-MM-DD} R{seq:02d} {device} {kind:label}`, 범위 `[date]` | `^[0-9]{4}-[0-9]{2}-[0-9]{2} R[0-9]{2,} .+$` | `2026-10-26 R01 G-JJ-001 gate sweep` (폴더 이름과 번호 범위는 검토 필요) |

### 9.2 필드

| 엔티티 | 필드 | `schema.md`가 정하지 않은 것 |
|---|---|---|
| `protocol` | `version`: text, 필수, 따옴표 문자열로 쓴다(`"2"`, `"1.10"`)<br>`date`: date, 적용 시작일이고 프리셋 4의 정렬 기준이다<br>`changes`: list, 바뀐 점을 항목마다 한 줄로<br>`stacks`: link_list → `stack`, `inverse_of: stack.protocol` | `date`, 키 이름 `changes`와 그 타입 (검토 필요) |
| `flake` | `material`: enum(`hBN`, `Gr`, `graphite`, `NbSe2`, `WSe2`), 필수<br>`thickness_nm`: number, 단위 `nm`<br>`substrate`: text<br>`photo`: path, 원본 루트 기준 사진 경로 | `material`의 값 목록, 키 이름 `photo`와 그 기준 경로 (검토 필요) |
| `stack` | `flakes`: link_list → `flake`, 필수, 부모 링크<br>`protocol`: link → `protocol`, 부모 링크<br>`success`: bool, 미정이면 비운다. 수율은 `success: true`의 비율이다 | 키 이름 `success`와 수율의 정의 (검토 필요) |
| `device` | `stack`: link → `stack`, 부모 링크<br>`L`: number, 단위 `nm`<br>`W`: number, 단위 `nm`<br>`contact`: text<br>`status`: enum(`fabricated`, `bonded`, `measured`, `dead`), 필수, 기본 `fabricated`<br>`death_cause`: text, `required_when: "status == dead"` | `L`·`W`의 단위, 상태 값 `fabricated`, `death_cause`를 값 목록으로 고정할지 (검토 필요) |
| `cooldown` | `fridge`: text, 필수<br>`base_T`: number, 단위 `K`<br>`devices`: link_list → `device`, 필수, 부모 링크, `options_filter: "status != dead"`<br>`wiring`: list, 배선 맵이고 항목은 `"<라인>=<소자>/<패드>"`<br>`date_start`: date, 필수, 기본 `$today`<br>`date_end`: date, 비어 있으면 진행 중이다 | `base_T`의 단위, 키 이름 `wiring`과 항목 형식, `date_start`, `date_end` (검토 필요) |
| `run` | `device`: link → `device`, 필수, 부모 링크, `options_filter: "status != dead"`<br>`cooldown`: link → `cooldown`, 부모 링크, `default_query`는 2.6과 같다<br>`kind`: enum(`IV-gate`, `Fraunhofer`, `Shapiro`, `PCARS`), 필수<br>`date`: date, 필수, 기본 `$today`, 파일 이름의 `{DATE}`<br>`data_path`: path, 만들 때는 비워 둘 수 있고 점검이 빈 경로로 알린다<br>`Ic`: number, plugin, 단위 `uA`<br>`Rn`: number, plugin, 단위 `ohm`<br>`IcRn`: number, plugin, 단위 `uV`<br>`status`: enum(`raw`, `processed`), 필수, system, 기본 `raw`<br>`quality`: enum(`ok`, `check`), system | `date`, `Ic`·`Rn`·`IcRn`의 단위, `status`, `quality` (검토 필요) |

`status_colors`는 `device`에만 둔다: `fabricated: "5"`, `bonded: "3"`, `measured: "4"`, `dead: "1"`.

### 9.3 계보, 런 이름, 활성 쿨다운, 빠른 동작

- 엣지는 여섯이다(D-07): `flake → stack`(`stack.flakes`, many, 필수), `protocol → stack`(`stack.protocol`, one, 선택), `stack → device`(`device.stack`, one, 선택), `device → cooldown`(`cooldown.devices`, many, 필수), `device → run`(`run.device`, one, 필수), `cooldown → run`(`run.cooldown`, one, 선택). `lineage_chain: [protocol, flake, stack, device, cooldown, run]`.
- `device.stack`과 `run.cooldown`이 선택이라 단계적 도입이 된다. 처음에는 `device`와 `run`만 쓰고, 다음에 `cooldown`, 수율 분석이 필요해지면 `flake`, `stack`, `protocol`을 더해도 점검 경고가 생기지 않는다.
- 런 번호는 날짜마다 `R01`부터 센다(`sequence.scope: [date]`). `{kind:label}`은 `IV-gate`만 `gate sweep`이고 `Fraunhofer`, `Shapiro`, `PCARS`는 값 그대로다 (검토 필요).
- 활성 쿨다운은 `date_end`가 빈 `cooldown` 노트다. 새 런에는 선택한 소자가 `devices`에 들어 있는 활성 쿨다운이 정확히 하나일 때만 그것을 연결한다(3.3).
- `ppt_target_entities: [{entity: device}]`. `analysis` 블록은 2.6과 같고 `iv_transport`의 `output_fields`는 `[Ic, Rn, IcRn]`이다. 플러그인은 YAML의 `kind`로만 고르고 파일 이름은 보지 않는다. `IV-gate`만 `iv_transport`가 맡고 나머지 셋은 `no_plugin`으로 보고된다. 사람이 다른 이름으로 만든 기존 런 노트도 그대로 쓴다. `audit_checks`는 2.6의 `cooldown_device_without_run` 하나다.
- 빠른 동작 `new_run`: 폼은 (1) `device`(`type: device`이고 `status != dead`인 노트만 제안), (2) `kind`(네 값 중 하나), (3) `date`(기본 오늘)다. 이름을 `{date} R{번호} {소자} {종류}`로 만들고 `22_Runs`에 `run.knap.md`로 노트를 만든 뒤 연다. `cooldown`은 서버가 활성 쿨다운으로 채우고, 채웠는지를 응답에 담는다.
- 빠른 동작 `set_device_status`: 소자 하나를 골라 `status`를 바꾼다(예: `bonded` → `dead`). `dead`를 고르면 `death_cause`를 함께 묻고, 비워 두면 `death_cause: "⟦?⟧"`로 적어 `filled_keys`로 알린다(3.2의 3). 그 소자 노트의 `status`, `death_cause` 줄만 바뀐다.

### 9.4 프리셋 6종

| # | `id` | `kind` | 파라미터 | `spec`과 `view` |
|---|---|---|---|---|
| 1 | `top_icrn_short` | sql | `max_L`(number, 기본 500), `top_n`(integer, 기본 5) | 아래 SQL 1. `note_columns: [device]`, 표. 소자별 최대 `IcRn`으로 순위를 매긴다 |
| 2 | `death_causes` | table | 없음 | 2.6의 예시와 같다. 막대그래프 |
| 3 | `yield_by_hbn_thickness` | sql | `material`(text, 기본 `hBN`), `bin_nm`(integer, 기본 5, 최소 1) | 아래 SQL 3. `view: {type: bar, x: thickness_from_nm, y: yield_pct}`. `success`가 빈 스택은 세지 않고 한 스택은 두께 구간마다 한 번만 센다 |
| 4 | `yield_by_protocol` | sql | 없음 | 아래 SQL 4. `note_columns: [protocol]`, `view: {type: bar, x: version, y: yield_pct}`. 적용 시작일 순으로 놓아 버전 전후를 비교한다 |
| 5 | `flake_usage` | lineage | `flake`(note, `note_types: [flake]`) | `root_param: flake`, `direction: descendants`, `include_types: [flake, stack, device]` |
| 6 | `term_backlink_runs` | backlinks | `term`(note, 타입 제한 없음) | `target_param: term`, `source_types: [run]`, `columns: [device, kind, date]` |

```sql
-- 1. top_icrn_short
SELECT d.name AS device, pl.num AS L_nm, MAX(pi.num) AS IcRn_max_uV, COUNT(*) AS runs FROM notes d
JOIN props pl ON pl.note_id = d.note_id AND pl.key = 'L' AND pl.num IS NOT NULL
JOIN links lk ON lk.dst_id = d.note_id AND lk.kind = 'property' AND lk.field = 'device'
JOIN notes r ON r.note_id = lk.src_id AND r.type = 'run'
JOIN props pi ON pi.note_id = r.note_id AND pi.key = 'IcRn' AND pi.num IS NOT NULL
WHERE d.type = 'device' AND pl.num < :max_L
GROUP BY d.note_id, d.name, pl.num ORDER BY IcRn_max_uV DESC, d.name LIMIT :top_n
-- 3. yield_by_hbn_thickness
WITH sb AS (
  SELECT DISTINCT s.note_id AS stack_id, CAST(pt.num / :bin_nm AS INTEGER) * :bin_nm AS bin_from_nm,
         CASE WHEN ps.text = 'true' THEN 1 ELSE 0 END AS ok FROM notes s
  JOIN props ps ON ps.note_id = s.note_id AND ps.key = 'success' AND ps.text IN ('true', 'false')
  JOIN links lk ON lk.src_id = s.note_id AND lk.kind = 'property' AND lk.field = 'flakes'
  JOIN notes f ON f.note_id = lk.dst_id AND f.type = 'flake'
  JOIN props pm ON pm.note_id = f.note_id AND pm.key = 'material' AND pm.text = :material
  JOIN props pt ON pt.note_id = f.note_id AND pt.key = 'thickness_nm' AND pt.num IS NOT NULL
  WHERE s.type = 'stack')
SELECT bin_from_nm AS thickness_from_nm, COUNT(*) AS stacks, SUM(ok) AS succeeded,
       ROUND(100.0 * SUM(ok) / COUNT(*), 1) AS yield_pct FROM sb GROUP BY bin_from_nm ORDER BY bin_from_nm
-- 4. yield_by_protocol
SELECT p.name AS protocol, pv.text AS version, pd.text AS date, COUNT(*) AS stacks,
       SUM(CASE WHEN ps.text = 'true' THEN 1 ELSE 0 END) AS succeeded,
       ROUND(100.0 * SUM(CASE WHEN ps.text = 'true' THEN 1 ELSE 0 END) / COUNT(*), 1) AS yield_pct FROM notes s
JOIN props ps ON ps.note_id = s.note_id AND ps.key = 'success' AND ps.text IN ('true', 'false')
JOIN links lk ON lk.src_id = s.note_id AND lk.kind = 'property' AND lk.field = 'protocol'
JOIN notes p ON p.note_id = lk.dst_id AND p.type = 'protocol'
LEFT JOIN props pv ON pv.note_id = p.note_id AND pv.key = 'version'
LEFT JOIN props pd ON pd.note_id = p.note_id AND pd.key = 'date'
WHERE s.type = 'stack' GROUP BY p.note_id, p.name, pv.text, pd.text ORDER BY pd.text, p.name
```

### 9.5 `iv_transport`

- 입력: 열 `current_A`, `voltage_V`가 있는 CSV. `gate_V` 열이 있으면 그 값마다 곡선 하나로 나눠 계산하고 `Ic`가 가장 큰 곡선의 값을 기록한다 (검토 필요).
- 계산: `Ic`는 양의 전류 쪽에서 전압의 절댓값이 처음으로 `v_threshold_V`를 넘기 직전의 전류다. `Rn`은 전류의 절댓값이 최대의 `1 - normal_fit_fraction` 이상인 점들에 맞춘 직선의 기울기다. `IcRn`은 둘의 곱이다 (검토 필요).
- 출력: `Ic`(µA), `Rn`(Ω), `IcRn`(µV). 품질 조건은 7.2에 있다. 임계값을 넘는 점이 없으면 `Ic`와 `IcRn`은 기록하지 않는다.

## 10. `computational-sim` (검토 필요)

이 장은 전부 제안이다. 아래 여섯 타입과 그 폴더는 다른 두 프로파일과 겹치지 않게 골랐고, 공통 엔티티 넷(8.4)은 바꾸지 않고 함께 선언한다. 역할은 공통 11개만 쓴다. 템플릿은 아래 여섯의 `<타입>.knap.md`와 공통 엔티티의 네 개다. 이 프로파일은 기본 샘플 세트 `md`(실제 단백질 MD 데이터, 개요 D-33, `07` 6.3)의 처음 활성 프로파일이고, 이름 예시(`id_example`)는 그 세트의 노트 이름이다. 예시는 모두 `id_pattern`에 맞는다(1.2의 `bad_pattern`).

| 타입 | `folder` | 파일 이름 규칙과 예 | 필드 |
|---|---|---|---|
| `codebase` | `15_Codebases` | 사람이 입력, `^CODE-[A-Za-z0-9_-]+$`, `CODE-gromacs` | `repo_url`: text<br>`version`: text, 태그 또는 커밋<br>`language`: text (검토 필요) |
| `sim_protocol` | `16_Sim_Protocols` | 사람이 입력, `^SPR-[A-Za-z0-9]+-v[0-9]+$`, `SPR-npt298-v1` | `version`: text, 필수<br>`method`: text<br>`changes`: list (검토 필요) |
| `system` | `17_Systems` | `SYS-{seq:03d}`, 범위 `[]`, `^SYS-[0-9]{3,}$`, `SYS-001` | `codebase`: link → `codebase`, 부모 링크<br>`protocol`: link → `sim_protocol`, 부모 링크<br>`composition`: text<br>`n_atoms`: number<br>`force_field`: text, 역장(예: CHARMM36m)<br>`water_model`: text, 물 모델(예: TIP3P)<br>`ions`: text, 이온 구성(예: 3 Cl⁻, 추가 염 없음)<br>`box`: text, 상자의 모양과 크기<br>`structure_path`: path, 시작 구조 파일<br>`status`: enum(`prepared`, `in_use`, `retired`) (검토 필요) |
| `sim_input` | `18_Sim_Inputs` | `INP-{date:YYMMDD}-{seq:02d}`, 범위 `[date]`, `^INP-[0-9]{6}-[0-9]{2,}$`, `INP-261110-01` | `system`: link → `system`, 필수, 부모 링크<br>`date`: date, 필수<br>`ensemble`: text<br>`temperature_K`: number, 단위 `K`<br>`pressure_bar`: number, 단위 `bar`<br>`thermostat`: text, 온도 조절기와 시간 상수(예: Nose–Hoover, τ 1 ps)<br>`barostat`: text, 압력 조절기와 시간 상수(예: Parrinello–Rahman, τ 5 ps)<br>`timestep_fs`: number, 단위 `fs`<br>`n_steps`: number<br>`input_path`: path (검토 필요) |
| `sim_run` | `25_Sim_Runs` | `SIM-{date:YYMMDD}-{seq:02d}`, 범위 `[date]`, `^SIM-[0-9]{6}-[0-9]{2,}$`, `SIM-261112-01` | `input`: link → `sim_input`, 필수, 부모 링크<br>`date`: date, 필수<br>`kind`: enum(`md`, `mc`, `scf`), 필수<br>`host`: text<br>`job_id`: text<br>`walltime_h`: number, 단위 `h`<br>`data_path`: path<br>`observable`: text<br>`obs_mean`, `obs_std`, `obs_drift`, `obs_sem`, `equil_time`: number, plugin<br>`temperature_mean`: number, plugin, 단위 `K`<br>`pressure_mean`: number, plugin, 단위 `bar`<br>`density_mean`: number, plugin, 단위 `kg/m^3`<br>`energy_drift`: number, plugin, 단위 `kJ/mol/ns`<br>`rmsd_mean`: number, plugin, 단위 `nm`<br>`rg_mean`: number, plugin, 단위 `nm`<br>`heat_capacity`: number, plugin, 단위 `kJ/mol/K`<br>`compressibility`: number, plugin, 단위 `1/bar`<br>`status`: enum(`raw`, `processed`), 필수, system<br>`quality`: enum(`ok`, `check`), system (검토 필요) |
| `sim_analysis` | `35_Sim_Analysis` | `SAN-{date:YYMMDD}-{seq:02d}`, 범위 `[date]`, `^SAN-[0-9]{6}-[0-9]{2,}$`, `SAN-261115-01` | `runs`: link_list → `sim_run`, 필수, 부모 링크<br>`date`: date, 필수 (검토 필요) |

- 엣지: `codebase → system`(`system.codebase`, one, 선택), `sim_protocol → system`(`system.protocol`, one, 선택), `system → sim_input`(`sim_input.system`, one, 필수), `sim_input → sim_run`(`sim_run.input`, one, 필수), `sim_run → sim_analysis`(`sim_analysis.runs`, many, 필수). `lineage_chain: [codebase, sim_protocol, system, sim_input, sim_run, sim_analysis]` (검토 필요).
- `analysis`: `entity: sim_run`, `selector_field: kind`, `state_field: status`(`raw` → `processed`), `quality_field: quality`, `data_path_field: data_path`. `trajectory_summary`는 `when: [md, mc]`를 맡고 `output_fields`는 `[obs_mean, obs_std, obs_drift, obs_sem, equil_time, temperature_mean, pressure_mean, density_mean, energy_drift, rmsd_mean, rg_mean, heat_capacity, compressibility]`이다. `ppt_target_entities: [{entity: system}]` (검토 필요).
- 프리셋: `pending_runs`(table, `sim_run`에서 `status == raw`), `quality_overview`(table, `sim_run`을 `group_by: quality`로 세어 막대그래프), `walltime_by_host`(table, `group_by: host`, `{fn: avg, field: walltime_h, as: hours}`, 막대그래프), `system_lineage`(lineage, 파라미터 `system`, `direction: descendants`) (검토 필요).
- `trajectory_summary`의 입력: 시간 열(`time_column`)과 숫자 열이 하나 이상 있는 시계열 CSV. 요약할 열은 노트의 `observable` 값이다. 비어 있으면(`⟦?⟧` 포함) `params.observable`이 정한다. 이 값은 열 이름 하나이거나 후보 열 이름의 목록이고, 목록이면 CSV 헤더에 있는 첫 후보를 쓴다. 내장 프로파일은 `[energy, potential_kJmol]`이라 `tbg` 세트의 LAMMPS CSV(`energy`)와 `md` 세트의 GROMACS CSV(`potential_kJmol`)를 관측량 없이도 요약한다. 후보가 헤더에 하나도 없으면 후보 이름을 모두 적은 입력 오류(`PluginInputError`)다. 평형은 앞에서 0%, 10%, …, `max_discard`까지 버려 보며, 남은 구간의 앞 절반과 뒤 절반의 평균 차가 `equil_tol` × 표준편차 이하가 되는 첫 지점을 평형 시점으로 삼는다. 찾지 못하면 `equil_time`은 기록하지 않고 뒤쪽 절반으로 나머지를 계산하며 품질은 `check`다 (검토 필요).
- 출력: `obs_mean`, `obs_std`(표본 표준편차), `obs_drift`(직선 기울기 × 구간 길이), `obs_sem`(`n_blocks`개 블록 평균의 표준오차), `equil_time`. 플롯은 시계열에 평형 시점과 블록 평균을 겹쳐 그린 수렴 퀵룩이다 (검토 필요).
- 열역학·구조 출력 여덟 개는 `obs_*`와 같은 평형 구간(평형 시점부터 끝까지, 평형 시점을 찾지 못하면 뒤쪽 절반)에서 계산한다. 읽는 열은 `params`가 정하고 기본값은 `07` 6.3의 런 CSV 열이다: `temperature_column: temperature_K`, `pressure_column: pressure_bar`, `density_column: density_kgm3`, `volume_column: volume_nm3`, `enthalpy_column: enthalpy_kJmol`, `conserved_column: conserved_kJmol`, `rmsd_column: rmsd_backbone_nm`, `rg_column: rg_nm`. `energy_drift`는 시간 열을 ps로 보고 ns 단위로 바꾼다. 식과 단위는 `03` 3.4에 있다.

| 출력 | 읽는 열 | 값 |
|---|---|---|
| `temperature_mean` | `temperature_column` | 평균 온도(K) |
| `pressure_mean` | `pressure_column` | 평균 압력(bar) |
| `density_mean` | `density_column` | 평균 밀도(kg/m³) |
| `energy_drift` | `conserved_column` | 보존 에너지를 시간에 맞춘 직선의 기울기(kJ/mol/ns) |
| `rmsd_mean` | `rmsd_column` | 평균 골격 RMSD(nm) |
| `rg_mean` | `rg_column` | 평균 회전 반경(nm) |
| `heat_capacity` | `enthalpy_column`, `temperature_column` | NPT 엔탈피 요동으로 구한 정압 열용량 Cp(kJ/mol/K) |
| `compressibility` | `volume_column`, `temperature_column` | 부피 요동으로 구한 등온 압축률 κ_T(1/bar) |

- 이 여덟 출력은 읽는 열이 CSV에 없으면 계산하지 않는다. 그 필드는 노트에서 빈 값으로 남고, 열이 없다는 것만으로 품질을 `check`로 낮추지 않는다(`03` 3.3, 3.4). 그래서 이 열이 없는 `tbg` 세트의 LAMMPS CSV(`sample_raw_data/sim/`)는 지금처럼 `obs_*`만 채워 분석된다. 열은 있는데 값을 구하지 못하면 그 필드는 7.1의 표대로 빈 값이고 품질은 `check`다. 열이 있는 출력은 그 열의 숫자 행으로 계산하고, 평형 구간 안에서 숫자가 아닌 행의 비율이 `max_bad_row_fraction`을 넘는 열마다 이유 `<열>: <비율> bad rows`를 더하고 품질을 `check`로 한다(`03` 3.4). `obs_*`의 계산은 바뀌지 않는다. 시드의 MD 런 노트는 `observable: potential_kJmol`을 적고, 비워 두어도 같은 열이 요약된다.

## 11. 복제, 편집, 플러그인 신뢰 확인

| 동작 | 규칙 |
|---|---|
| 복제 | 원본 디렉터리의 모든 일반 파일을 바이트 그대로 사용자 루트 안의 점으로 시작하는 임시 폴더에 복사하고 `/data/user_profiles/<새 id>/`로 이름을 바꾼다. 심볼릭 링크와 `__pycache__`는 복사하지 않는다. `profile.yaml`에서는 최상위 `id` 블록과(이름을 넘겼을 때만) `name` 블록만 줄 단위로 바꾸고 `cloned_from`을 `id` 줄 다음에 넣거나 바꾼다. 새 id는 1.1의 형식이고(아니면 `bad_id`) 탐색된 모든 id와 다르며 사용자 루트에 그 이름의 항목이 없어야 한다(아니면 `profile_id_taken`) |
| `profile.yaml` 저장 | 사용자 프로파일만. 1·2단계 검증을 통과해야 저장한다. 실패하면 422와 보고서를 돌려주고 파일은 그대로 둔다 |
| 템플릿 저장 | 사용자 프로파일의 `templates/<이름>.knap.md`만(이름은 `^[a-z][a-z0-9_]*\.knap\.md$`). 새로 만들거나 고칠 수 있고 1·2단계 검증을 통과해야 한다(새 초안 템플릿도 `knap validate`를 거친다). 삭제는 v1에 없다 |
| 플러그인 | 웹 API는 `.py`를 만들지도 고치지도 지우지도 않고 내용을 내주지도 않는다(`file_not_editable`). 파일 목록에는 `plugins/` 아래 `.py`의 경로, 크기, SHA-256만 나온다. 사용자가 호스트에서 직접 넣는다 |
| 내장 프로파일 | 모든 쓰기를 거부한다. 고치려면 복제한다 |
| 프로파일 삭제 | v1에 없다. 호스트에서 폴더를 지운다 |

- 저장은 읽을 때 받은 해시를 조건으로 하고(D-09와 같은 방식), 임시 파일에 쓴 뒤 원자적으로 교체한다. 이미 있는 파일을 해시 없이 저장하면 `file_exists`, 해시가 다르면 `write_conflict`(현재 내용 포함)다. 경로는 `pack_file`(1.1)을 거치므로 링크된 폴더를 통해서는 쓰지 않는다. 프로파일 파일은 볼트 밖이라 VaultWriter와 Git을 거치지 않는다. 저장, 복제, `reload` 뒤에는 레지스트리를 다시 읽고 쓰기 정책과 첨부 폴더를 새 합집합으로 바꾸며, 프로파일 지문(활성 id와 필드 타입 선언)이 달라졌으면 색인을 다시 만든다(`02` 8.2). 이어서 `profile_invalid` 알림을 맞추고(1.2) 워커에 변경을 알린다(`03-workers.md` 1.3).
- **신뢰 확인**: `plugins/`에 `.py`가 있는 사용자 프로파일은 플러그인을 실행하기 전에 확인을 받는다(D-06). 화면에서 처음 활성화할 때 파일마다 경로, 크기, SHA-256을 보여 주고, 취소하면 전환하지 않는다. 확인 기록은 `/data/state/plugin_trust.json`(위치는 `02` 8.2)에 `{profile_id: {files: [{path, sha256}], confirmed_at}}`로 둔다. `confirm_trust()`가 쓰고 `trust_status()`가 디스크의 현재 파일과 견주어 읽는다(1.2).
- 신뢰 목록은 `plugins/` 아래의 모든 `.py`(하위 폴더 포함, `__pycache__`와 링크 제외, 경로순)다. `trust_status()`는 부를 때마다 다시 해시한다. 내장 프로파일은 항상 `not_required`이고 파일 목록만 싣는다. 사용자 프로파일은 `.py`가 없고 `plugins/`가 1.1을 지키면 `not_required`, 기록이 현재 목록의 `(path, sha256)` 집합과 정확히 같고 `plugins/`가 1.1을 지키면 `confirmed`, 그 밖에는 `required`다. `plugins/`에 `.py`가 아닌 파일이나 링크가 있는 사용자 프로파일은 검증에 실패하고(1.1) 신뢰를 확인할 수도 없다(`confirm_trust()`가 422 `profile_invalid`). Python이 해시하지 않은 코드를 불러올 길을 막기 위해서다.
- `confirm_trust()`는 화면에 보인 `(path, sha256)` 목록이 디스크와 정확히 같을 때만 기록한다. 다르면 `PluginFilesChangedError`(409 `plugin_files_changed`, 현재 목록 포함)를 내고 아무것도 쓰지 않는다. 분석기는 실행 직전에 `trust_status()`를 다시 부르고, 자식은 그때 확인한 해시의 바이트만 실행한다(7.1).
- `.py` 파일의 목록이나 해시가 기록과 달라지거나 기록 파일이 없어지면 확인은 무효다. 프로파일은 계속 쓸 수 있지만 분석기는 플러그인을 실행하지 않고 다시 확인하라는 알림을 올린다. `ACTIVE_PROFILE`로 처음 기동해 확인 화면을 거치지 않은 경우도 같다. 내장 프로파일은 이미지에 든 코드라 확인하지 않는다. 확인은 격리가 아니다. 플러그인은 앱과 같은 컨테이너에서 실행되므로 신뢰하는 사람의 프로파일만 설치하라고 README에 적는다.

## 12. 활성 프로파일 전환

전환은 `.labsb/vault.yaml`의 `active_profile` 값만 바꾼다. 볼트의 노트는 옮기지도 이름을 바꾸지도 다시 쓰지도 않는다(D-06).

| 바뀌는 것 | 바뀌지 않는 것 |
|---|---|
| Quick-Capture의 엔티티 목록과 `quick_actions` | 볼트의 모든 파일과 Git 이력 |
| Tables 화면의 프리셋 | 보호 규칙. 설치된 모든 프로파일의 합집합으로 적용한다(역할 폴더 값, 엔티티 폴더). 검증에 실패한 사용자 프로파일의 역할 폴더 값도 들어간다(1.2). `agent_patch_keys`는 합집합이 아니라 타입마다 1.2의 순서로 찾은 정의에서 구하므로, 다른 프로파일만 선언한 타입의 노트에도 적용된다 |
| 계보 뷰의 엣지와 열 | 검색, 에디터, Properties 편집, 역링크, 표 조회. 다른 프로파일의 노트도 열고 고칠 수 있다 |
| 자동 분석의 대상 엔티티와 플러그인 | 이미 만든 PPT 가져오기 노트, 후보, 지식 노트, 승인 대기 목록 |
| 점검 대상(5장은 활성 프로파일의 타입만 본다) | 문헌 클립. 활성 프로파일에 `literature` 블록이 없으면 `ProfileRegistry.literature()`가 돌려주는 것을 쓴다 |
| 새 PPT에 쓰는 `ppt_target_entities` | 다른 프로파일만 선언한 타입의 정의와 값 타입 |

- 전환하면 타입 해석의 우선순위가 바뀌므로 색인을 다시 만든다(`02` 8.2). 색인은 캐시이고 볼트 파일은 바뀌지 않는다. 같은 때에 쓰기 정책과 VaultWriter의 첨부 폴더를 새로 구하고 워커에 전환을 알린다(`03-workers.md` 1.3). 이미 활성인 id로 다시 전환하면 아무것도 다시 만들지 않는다. 활성 프로파일에 없는 타입의 노트는 색인, 검색, 편집, 역링크, 표 조회가 되고 계보 뷰, 점검, 자동 분석에서는 빠진다.
- 역할 폴더 값이 다른 사용자 프로파일로 바꾸면 워커는 새 경로에 쓰고 예전 경로의 파일은 그대로 남는다. 보호는 합집합이라 두 경로 모두에 적용된다. 전환은 폴더를 만들지 않고, 폴더는 처음 쓸 때 VaultWriter가 만든다.
- 새 파일을 둘 역할 폴더는 활성 프로파일의 값을 먼저 쓴다. 활성 프로파일이 없거나 그 역할을 선언하지 않았으면, 지식 연결기(`ppt_review`, `ppt_knowledge`, `03-workers.md` 5장)와 웹 클리퍼(`inbox`, `03-workers.md` 7장)는 그 역할을 선언한 설치된 프로파일의 값 가운데 `role_paths()`(1.2)의 첫 값, 곧 내장 프로파일(1.2의 순서)을 사용자 프로파일보다 먼저 본 첫 값을 쓴다. 그런 프로파일이 하나도 없을 때만 실패한다(지식 연결기는 `role_folder_missing`, 웹 클리퍼는 `param_invalid`). PPT 수집기와 볼트 점검기는 활성 프로파일의 값만 쓰고, 값이 없으면 작업이 `role_folder_missing`으로 실패한다. 공통 역할 11개(2.2)는 모든 프로파일이 선언하므로, 활성 프로파일이 있으면 언제나 그 값이다. 워커별 규칙은 `03-workers.md` 1.1에 있다.
- 여러 프로파일이 같은 타입을 선언하면(복제본이 그렇다) 활성 프로파일의 정의가 우선하고, 그다음은 1.2의 순서다. 내장 3종끼리는 공통 엔티티(8.4)만 같은 선언으로 함께 갖고, 그 밖의 타입과 엔티티 폴더는 겹치지 않는다.
- 공통 엔티티는 내장 3종이 모두 선언하므로 어느 내장 프로파일이 활성이어도 문헌 해석·개념·프로젝트 노트의 Quick-Capture가 나오고, 문헌 클립과 PPT 지식 연결도 그대로 동작한다. 공통 엔티티를 선언하지 않은 사용자 프로파일이 활성이면 그 Quick-Capture만 나오지 않고, 이미 있는 노트와 문헌 클립은 내장 선언으로 처리된다.

## 부록: 구현 반영 기록

승인된 설계와 구현이 다른 곳을 이 문서에 반영한 목록이다. 본문은 지금 동작만 적고, 무엇이 바뀌었는지는 여기에만 적는다.

| 절 | 바뀐 내용 | 이유 |
|---|---|---|
| 1.1 | 팩 파일은 `pack_file()`을 거쳐 읽고 쓰며 경로의 어느 성분이든 심볼릭 링크면 없는 파일로 본다 | 링크된 `templates/`를 통해 볼트에 쓰거나 읽는 길이 있었다(Step 2 검토 api-security-5, `profile_rules.py`) |
| 1.1 | `plugins/`는 실제 폴더여야 하고 링크나 일반 파일이 아닌 것을 두면 검증 실패. 사용자 프로파일은 `.py`만 허용 | 해시하지 않은 코드(`.pyc`, 링크 폴더)로 신뢰 확인을 건너뛸 수 있었다(api-security-1, `profile_files.plugin_tree_errors`) |
| 1.2 | 1단계가 `plugins/` 내용도 본다고 적음 | 위 규칙이 기동과 `reload()` 때 함께 적용된다(`profile_registry._load_one`) |
| 1.2 | 2단계의 빈 뷰 스키마(`index_schema.VIEW_SCHEMA`), `EXPLAIN`과 authorizer, knap이 없으면 `bad_template`, 초안의 임시 폴더를 적음 | 설계가 정하지 않은 것을 구현이 정했다(`profile_validation.py`) |
| 1.2 | 오류 코드 표의 `schema_error`, `bad_folders`, `unknown_reference`, `bad_preset`, `bad_template` 조건을 넓힘 | 표에 코드가 없던 2.3~2.5의 의미 규칙을 구현이 이 코드들로 나눴다(`profile_checks.py`, `profile_entity_checks.py`) |
| 1.2 | 보고서 메시지에서 서버 경로를 팩 기준 상대 경로로 바꾼다고 적음 | API 오류 세부에 호스트 경로를 싣지 않는다(Step 2 수정 R2, `ProfileRegistry._public_errors`) |
| 1.2 | 레지스트리가 `vault.yaml`의 id를 들고 있어 고친 프로파일이 `reload()`로 다시 활성이 된다고 적음 | 구현의 동작(`RegistryState.requested_active`) |
| 1.2 | `ProfileRegistry`의 모듈, 생성자, `active_id()`, `persist_active`, 빈 `id_patterns`·`lineage_edges`, `confirm_trust`의 `ProfileInvalidError`를 적음 | 설계에 생성자와 `vault.yaml` 저장 경로가 없었다(`profile_registry.py`) |
| 1.2 | `ProfileLoadReport.dir`: Python은 절대 경로, JSON은 폴더 이름 | 호스트 경로가 응답으로 나가지 않게 했다(R2, `profile_model.ProfileLoadReport`) |
| 1.2 | `set_active()`의 검증·신뢰 확인 순서와 오류를 적음 | 구현의 동작(`ProfileRegistry.set_active`) |
| 1.2 | 내장 id와 같은 사용자 폴더는 `bad_id` 보고서만 남고 id로는 내장 프로파일이 찾힌다고 적음 | 설계가 다루지 않은 경우를 구현이 이렇게 처리한다(`ProfileRegistry.reload`의 `by_id`) |
| 1.2 | `profile_invalid` 알림: 무효 프로파일마다 하나, `params` `{profile_id, source, codes}`, `fingerprint`, 맞추는 때(기동, 편입, 모든 프로파일 변경)와 닫는 조건, 닫은 알림의 유지 | 설계는 "알림에 보인다"만 적었고 올리는 코드가 없었다. Step 3 수정(wave 3E G1)이 `AppContext.report_profile_problems()`와 `sync_profile_problems()`로 만들었다 |
| 1.2 | 오류 코드 표 `schema_error`에 형식이 틀린 플러그인 id를 더함 | 아래 2.5의 id 형식 검사(`profile_checks._check_plugins`) |
| 1.2 | 스냅샷 JSON에서 `LocalizedText`는 적힌 모양 그대로, 집계 키는 `as` | 구현의 직렬화(`profile_model.FrozenModel`) |
| 2.3 | `template` 파일 이름 규칙, `status_colors` 키는 `status_enum`의 값 | 1단계 검증이 확인한다(`profile_entity_checks.py`) |
| 2.5 | `create` 동작의 기본값 규칙은 `owner: human`인 `required_fields`에만 적용 | 구현의 검사 범위(`CrossReferenceChecker._check_create_defaults`) |
| 2.5 | `analysis_plugins[].id`는 `^[a-z][a-z0-9_]*$`(`ITEM_ID_PATTERN`), 어기면 `schema_error` | 형식 검사가 없어 `Raman-Spectrum` 같은 id가 검증을 통과하고 분석기가 `origin_detail` 검사에서 매번 실패했다(Step 3 검토 worker-writes-5, wave 3D F3) |
| 2.5 | `audit_checks[].severity`는 분류이고 보고서와 요약이 보이거나 세지 않는다고 적음 | 설계 문서끼리(01 5장, 03 6.2·6.3) 쓰임이 맞지 않았다. 분류로만 두기로 정했다(wave 3E G4) |
| 3.1 | `seq`는 `{seq}`가 없는 엔티티에서 `null` | 구현이 넘기는 값(`note_creation.NoteCreator._variables`) |
| 3.1 | `import_entity`에서는 `clip_*` 이름도 필드 키로 쓸 수 없음 | 1단계 검증이 확인한다(`EntityChecker._check_field_name`) |
| 3.1 | 시험 렌더가 `check_rendered`와 `parse_note`로 검사한다고 적음 | 생성 때의 검사와 같게 하려고 바꿨다(wave 2A 통합 수정) |
| 3.2 | 저장 때는 링크 대상의 존재와 `link_to` 타입만 확인하고 `options_filter`는 다시 적용하지 않음 | 구현의 동작(`ValueConverter.link_name`) |
| 3.3 | 공백·NFC·유니코드 식별자 키·예약어 `and`/`or`, 빈 리터럴 금지, 빈 `$이름`의 판정, `$today`를 쓸 수 있는 타입, 링크 비교 방식 | 설계의 문법보다 구현이 넓거나 세밀하다(`filter_expr.py`) |
| 3.3 | 함수 시그니처를 선택 인자로 고치고 오류 코드 16개와 1단계 보고 코드 대응을 적음 | 설계가 필터 오류 코드를 정하지 않았다(wave 2A T2.4b, 통합 수정) |
| 4 | `{필드키}` 토큰은 `text`, `enum`, `link`, `date` 필드만 | 1단계 검증이 확인한다(`NameTemplateChecker`) |
| 5 | `missing_parent`를 낸 필드는 `required_field_missing`으로 다시 보고하지 않음 | 같은 원인이 두 번 나오지 않게 했다(wave 3B T3.10, `vault_auditor.LineageChecker`) |
| 5 | `audit_checks` SQL은 `:파라미터`를 쓰지 않음 | 1단계 검증이 확인한다(`_check_audit_checks`) |
| 5 | 표 뒤에 `수준`과 `severity`는 분류이고, 계보 누락 구역만 `warning`을 먼저 나열하고 `lineage_warnings`가 `warning`만 센다는 문단을 더함 | 위 2.5와 같은 결정. 계보 구역의 정렬은 구현의 동작(`vault_auditor.LineageIssue.sort_key`, `AuditSummary`) |
| 6 | `note` 파라미터는 볼트 경로도 받고 `note_types` 밖이면 422 | 구현의 동작(`TableService._resolve_note`) |
| 6 | 프리셋 SQL의 값 하나는 1,000,000바이트 이하 | 큰 값 하나로 메모리를 다 쓰는 것을 막았다(Step 2 검토 queries-index-6, `vault_indexer.py`) |
| 7.1 | 1단계가 `class Plugin`의 존재도 `ast`로 본다 | 구현의 검사 범위(`AnalysisChecker._check_module`) |
| 7.1 | 자식 `backend.plugin_runner`가 확인한 해시의 바이트만 실행하고 종료 코드 0·1·2·3·4를 쓴다 | 신뢰 확인 뒤 파일이 바뀌는 경우를 막았다(api-security-1, wave 3B T3.7, `plugin_runner.py`) |
| 7.1 | `plugins/` 안의 모듈은 `.py` 원본에서만 불러온다 | `.pyc`와 확장 모듈로 해시를 건너뛰는 길을 막았다(api-security-1, `plugin_runner.SourceOnlyLoader`) |
| 7.1 | `shape_errors()`의 이유 검사(공백뿐인 것, 문자열이 아닌 것)와 플롯 파일 조건(바로 아래 일반 파일, PNG) | 구현의 검사 범위(`plugin_api.py`, `measurement_analyzer.plot_problem`) |
| 7.1 | 결과 처리 표: `float`로 바꿀 수 없는 큰 정수도 NaN·무한대처럼 그 필드를 비우고 `check` | `10**400` 같은 값에서 작업이 `OverflowError`로 끝났다(worker-writes-5, wave 3D F3, `measurement_analyzer.finite_number`) |
| 8.3 | `{word}`는 정리하면 비는 낱말을 건너뛰고 불용어 판정은 정리한 뒤에 한다 | 문장 부호나 한글 낱말에서 빈 단어가 나오지 않게 했다(wave 3A T3.5, `batch_import._title_word`, `web_clipper._title_word`) |
| 11 | 복제의 임시 폴더, 링크와 `__pycache__` 제외, 블록 단위 줄 교체, `bad_id`·`profile_id_taken` | 구현의 동작(`profile_files.copy_pack`, `rewrite_clone_header`) |
| 11 | 플러그인은 내용도 내주지 않고 목록에는 경로·크기·해시만 | 구현의 동작(`ProfileRegistry.read_file`, `list_files`) |
| 11 | 템플릿 저장도 1·2단계 검증을 거친다 | 구현의 동작(`ProfileRegistry.save_file`) |
| 11 | 저장 충돌 코드, 링크 폴더로 쓰지 않음, 변경 뒤 정책·첨부 폴더 갱신과 지문 기준 색인 재구성 | 구현의 동작(`_check_if_match`, `AppContext.apply_profile_change`) |
| 11 | 신뢰 목록의 범위, 세 상태의 판정, `.py`가 아닌 파일이 있는 팩은 확인할 수 없음 | `.py`만 있는 플러그인 폴더만 신뢰할 수 있게 했다(R2, `ProfileRegistry.trust_status`) |
| 11 | `confirm_trust()`의 정확한 목록 비교와 409, 분석기의 실행 직전 재확인 | 구현의 동작(`ProfileRegistry.confirm_trust`, `measurement_analyzer`) |
| 11 | 프로파일 변경 뒤 `profile_invalid` 알림을 맞추고 워커에 알린다고 적음 | `apply_profile_change()`가 둘 다 한다(wave 3E G1, `AppContext.apply_profile_change`, `supervisor.install`) |
| 12 | `agent_patch_keys`는 합집합이 아니라 타입별 찾기 순서로 구한다 | 구현의 동작(`ProfileRegistry.agent_patch_keys`, `guardrails`) |
| 12 | 전환 때 정책·첨부 폴더·워커를 갱신하고 같은 id로의 전환은 아무것도 다시 만들지 않음 | 구현의 동작(`AppContext.apply_profile_change`, `api/profiles.set_active_profile`) |
| 12 | 새 파일의 역할 폴더: 활성 프로파일 먼저, 없으면 지식 연결기와 웹 클리퍼는 그 역할을 선언한 다른 프로파일의 첫 값 | 구현의 동작을 설계로 정했다(`knowledge_store.role_folder`, `web_clipper._inbox_folder`, wave 3E G2) |
| 12(역할 폴더) | 대체하는 워커는 설치된 프로파일에서 찾는다고 적고, PPT 수집기와 점검기의 실패 코드(`role_folder_missing`)를 더해 `03-workers.md` 1.1과 같은 표현으로 맞춤 | `knowledge_store.role_folder()`, `web_clipper._inbox_folder()`, `ppt_watcher._ImportRun._folder()`, `vault_auditor`의 `NO_FOLDER_CODE` |
| 8.4 | 공통 엔티티의 `id_example`을 기본 샘플 세트 `md`의 노트 이름(`@chernyaeva2023apoe.import`, `@chernyaeva2023apoe`, `Isothermal compressibility`, `apoE2–FH 복합체 안정성`)으로 바꾸고, `id_example`도 세 프로파일에서 같아야 한다고 적음 | 기본 샘플을 실제 단백질 MD 데이터로 바꿨다(개요 D-33). 세 `profile.yaml`의 공통 엔티티는 바이트가 같다(`test_builtin_profiles_share_only_common_entities`) |
| 10 | `computational-sim`의 이름 예시를 `md` 세트의 노트 이름(`CODE-gromacs`, `SPR-npt298-v1`, `INP-261110-01`, `SIM-261112-01`, `SAN-261115-01`)으로 바꾸고, `system`에 `force_field`, `water_model`, `ions`, `box`, `structure_path`를, `sim_input`에 `pressure_bar`, `thermostat`, `barostat`를, `sim_run`에 플러그인 출력 여덟 개(`temperature_mean`, `pressure_mean`, `density_mean`, `energy_drift`, `rmsd_mean`, `rg_mean`, `heat_capacity`, `compressibility`)를 더함. `trajectory_summary`의 `output_fields`, 열 이름 `params` 여덟 개, 평형 구간에서 계산한다는 점, 열이 없으면 빈 값이고 품질을 낮추지 않는다는 점을 적음 | NPT 단백질 MD 런(GROMACS `.edr`과 궤적)을 기록하고 요약하려면 역장·물 모델·압력 조절과 열역학·구조 요약값이 필요하다(개요 D-33, `07` 6.3). 열이 없는 `tbg` 세트의 LAMMPS CSV는 그대로 분석돼야 한다 |
| 7.1(결과 처리 표), 7.2(`trajectory_summary` 행) | 입력에 열이 없어 계산하지 않은 출력은 빈 값으로 두고 품질을 낮추지 않는다는 행과, `trajectory_summary`의 열 이름 `params`를 더함 | 위 10장과 같은 변경 |
| 7(`AnalysisResult`), 7.1 | 열이 없어 계산하지 않은 출력을 알리는 통로를 `AnalysisResult.not_computed`(이름 목록, 기본 빈 목록)로 정하고, `shape_errors()`가 이름 목록이 아닌 값·잘못된 항목·`fields`와 겹치는 이름을, 분석기가 `output_fields` 밖의 이름을 거부하며, 이 키가 없는 이전 결과는 빈 목록과 같다고 적음 | 분석기가 결과에 없는 출력마다 품질을 `check`로 낮춰 `tbg` 세트의 LAMMPS CSV(열역학 열 없음)가 `check`가 되던 것을 막는다. 열이 없다는 것과 값을 구하지 못했다는 것을 구분하려면 플러그인이 명시적으로 알려야 한다(`plugin_api.AnalysisResult`, `plugin_runner.result_payload`, `measurement_analyzer.parse_result`·`result_errors`·`build_patch`) |
| 7.2(`trajectory_summary` 행), 10 | `params.observable`은 열 이름 하나나 후보 목록이고, 노트의 `observable`이 비면 CSV 헤더에 있는 첫 후보를 쓴다. 내장 값은 `[energy, potential_kJmol]`, 후보가 없으면 후보를 모두 적은 입력 오류. 단일 문자열도 그대로 받는다 | 기본 세트가 `md`가 된 뒤 관측량을 비운 `sim_run`은 `md` CSV에 없는 `energy`를 찾다가 실패했다(`trajectory_summary.choose_observable`). `tbg` 결과는 바이트까지 같다 |
| 7.2(`trajectory_summary` 품질 조건), 10 | CSV에 있는 열역학·구조 열에서 평형 구간 안의 숫자가 아닌 행 비율이 `max_bad_row_fraction`을 넘으면 이유 `<열>: <비율> bad rows`와 품질 `check`. 값은 남은 행으로 계산하고, 열이 없는 출력은 전처럼 품질을 낮추지 않는다 | 그 열의 나쁜 행이 아무 표시 없이 버려졌다. `max_bad_row_fraction`이 관측량 열만 셌다(`trajectory_summary.bad_row_reasons`). 두 샘플 세트의 CSV에는 나쁜 행이 없어 결과가 같다 |
