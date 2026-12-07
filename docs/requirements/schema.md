A에 해당하는 발표자료(02장·03장)의 정확한 스키마 기준을 아래에 정리해 전달합니다.
`evidence-lab`과 `device-lineage-eln` 내장 프로파일은 아래 규칙을 그대로 따르고, `computational-sim` 프로파일은 같은 원칙에 맞춰 합리적으로 설계한 뒤 설계 문서에서 한 번에 검토받겠습니다.

### 1. `evidence-lab` (발표자료 02장: 근거 연결형)
- **폴더 구조 (11개 숫자 폴더 + 첨부):**
  - `00_Inbox` (하위: `00_Inbox/PPT_연결검토`)
  - `10_Samples`
  - `20_Measurements` (기법별 하위 분류)
  - `30_Analysis` (하위: `30_Analysis/PPT_Imports/<프로젝트>/<시료 번호>/<PPT 이름>.import.md`, `30_Analysis/PPT_Knowledge`)
  - `40_Literature` (`@citekey.import.md` 자동 생성 / `@citekey.md` 사람 해석 전용)
  - `50_Concepts`
  - `60_Instruments`
  - `70_Projects`
  - `80_Ideas`
  - `90_Dashboards`
  - `99_Templates` (템플릿 11종)
  - `_attachments/PPT_Imports/<내용 해시>/slide-NN.png`
- **이름 규칙:** `<종류>-<YYMMDD>-<번호>` (예: `meas_id: <기법>-261006-01`)
- **측정 노트 (`type: measurement`) YAML:**
  - `type`, `meas_id`, `technique`, `sample` (`"[[<시료 ID>]]"`), `date`, `raw_path`, `status` (`raw` | `processed`), `quality` (`""` | `ok` | `check`), `peak_position`, `peak_width`, `intensity_ratio`
- **주요 링크 필드:**
  - 노트 간 연결: `sample`, `topics`, `measurements`, `ideas`, `source_note`, `related_papers`, `projects`, `promoted_project`
  - 프로젝트 허브(`70_Projects`): `key_literature`, `key_measurements`, `key_analyses`, `key_concepts`
  - 프로젝트 허브 6개 본문 구역: `1. Research question & Selling point`, `2. Key data`, `3. Experimental methods`, `4. Interpretation & Open issues`, `5. Key literature`, `6. Next experiments`
- **PPT 연결 후보 (`00_Inbox/PPT_연결검토`):**
  - `decision` (`pending` | `approved` | `rejected`), 근거 슬라이드, 근거 문장, 연결 방식(명시 링크 / 직접 인용 / LLM 추론 후보), 원본 SHA256
- **문헌 처리 상태 (`40_Literature`):** `imported` → `annotated` → `distilled` → `applied` (사람만 승격)

### 2. `device-lineage-eln` (발표자료 03장: 계보 추적형)
- **계보 체인:** `protocol` → `flake` → `stack` → `device` → `cooldown` → `run` → `data` (`data_path`에 외부 경로 기록)
- **노트 6종 핵심 YAML 속성:**
  - `flake`: `material`, `thickness_nm`, `substrate`, 사진 경로 (예시 ID: `hBN-F12`, `Gr-F07`)
  - `stack`: `flakes` (링크), `protocol` (링크), 성공 여부 (예시 ID: `STK-A`, `STK-B`)
  - `device`: `stack` (링크), `L`, `W`, `contact`, `status` (`bonded` | `measured` | `dead` 등), `death_cause` (예시 ID: `G-JJ-003`, `G-SQ-001`)
  - `cooldown`: `fridge`, `base_T`, `devices` (링크 목록), 배선 맵
  - `run`: `device` (링크), `cooldown` (링크), `kind` (`IV-gate` | `Fraunhofer` | `Shapiro` | `PCARS`), `data_path`, 추출값(예: `IcRn`)
  - `protocol`: `version`, 바뀐 점, 적용된 `stacks`
- **런 노트 파일명 규칙:** `{DATE} R{번호} {소자} {종류}.md` (예: `2026-10-26 R01 G-JJ-001 gate sweep.md`, 폴더 예시 `50 Runs` 또는 프로파일 폴더 맵 기준)
- **대표 교차 질의 6종:**
  1. `L < 500 nm` 소자 중 `IcRn` 상위 5개
  2. 고장(`dead`) 소자의 원인(`death_cause`) 분포
  3. hBN `thickness_nm`별 스택 수율
  4. `protocol` `version` 적용 전후 수율 변화
  5. 특정 `flake` 조각의 사용 소자 계보도
  6. 특정 어휘 노트(예: `[[Fraunhofer pattern]]`) 백링크 런 목록