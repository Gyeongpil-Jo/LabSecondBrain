# Lab Second Brain Web

연구 노트를 브라우저에서 쓰고 찾고 잇는 로컬 웹 앱이다. 노트는 Obsidian과 호환되는 볼트(Markdown, 평면 YAML, `.canvas`)에 그대로 저장되고, 앱은 내 컴퓨터의 `http://localhost:8080` 한 곳에서만 열린다.
측정과 시뮬레이션 원본 데이터 분석, 발표자료(PPT)의 근거 연결 검토, 노트 사이의 계보(예: 계 → 입력 → 런 → 분석) 보기, 교차 질의 표, 근거를 인용하는 Q&A를 한 화면 묶음에서 한다. 연구 분야마다 다른 노트 유형, 폴더, 템플릿, 분석 코드는 교체할 수 있는 프로파일 팩으로 나뉘어 있다.
자동으로 쓰는 모든 변경은 볼트의 Git 커밋으로 남고, 배치 하나씩 미리 보고 되돌릴 수 있다.

![개요 화면: 샘플 볼트로 처음 띄운 뒤의 점검 요약 카드(분석 대기, 품질 확인, 승인 대기, 계보 경고 등), 볼트 점검 실행과 PPT 폴더 재스캔 버튼, 자동 작업이 남긴 Git 스냅샷 목록과 행마다의 롤백 버튼, 주간 점검 보고서와 열린 알림](docs/presentation/shots/01-overview.png)

문서: 설계 개요 [`docs/superpowers/specs/2026-12-06-lab-second-brain-web-design.md`](docs/superpowers/specs/2026-12-06-lab-second-brain-web-design.md)와 같은 이름의 폴더(01~07), 요구 사항 원문 [`docs/requirements/develop.md`](docs/requirements/develop.md), 스키마 기준 [`docs/requirements/schema.md`](docs/requirements/schema.md).

## 목차

1. [3분 시작](#3분-시작)
2. [내 데이터 연결](#내-데이터-연결)
3. [동료 온보딩: 내 프로파일로 5분 안에 시작](#동료-온보딩-내-프로파일로-5분-안에-시작)
4. [화면 안내](#화면-안내)
5. [Claude와 MCP](#claude와-mcp)
6. [Obsidian과 함께 쓰기](#obsidian과-함께-쓰기)
7. [obsidian-headless (선택, 호스트 쪽 도구)](#obsidian-headless-선택-호스트-쪽-도구)
8. [아키텍처](#아키텍처)
9. [업데이트](#업데이트)
10. [백업과 복구](#백업과-복구)
11. [개발](#개발)
12. [문제 해결](#문제-해결)
13. [라이선스](#라이선스)

## 3분 시작

필요한 것은 Docker(Compose v2 포함)와 git뿐이다. Python, Node, LibreOffice는 이미지 안에 들어 있다. 건강 검사가 기동 중 1초마다 묻는 옵션(`--start-interval`)은 Docker Engine 25 이상에서 동작하고, 그보다 오래된 엔진에서는 준비 판정이 30초 간격이 된다.

```bash
git clone <저장소 주소> LabSecondBrain
cd LabSecondBrain
cp env.example .env
mkdir -p data/vault data/user_profiles
docker compose up -d --build
```

브라우저에서 `http://localhost:8080`을 연다.

- `.env`는 Git이 무시하는 파일이다. 기본값 그대로 두면 `./data/vault`가 볼트가 되고, 빈 폴더이므로 첫 기동 때 샘플 볼트(`sample_vault/`)가 복사되며 처음 활성 프로파일은 "계산 시뮬레이션"(`computational-sim`)이다. 원본 데이터와 PPT 감시 폴더는 저장소의 `sample_raw_data/`, `sample_ppt_watch/`를 읽기 전용으로 쓴다.
- Linux에서 `id -u`, `id -g`가 1000이 아니면 `docker compose up` 전에 `.env`의 `PUID`, `PGID`를 그 값으로 고친다. 컨테이너가 볼트에 만드는 파일의 소유자가 이 값이다.
- 첫 기동 뒤 몇 초 안에 샘플 덱 `sample_ppt_watch/apoE-FH/LabMeeting-261118.pptx`의 가져오기, 지식 연결, 주간 점검 보고서가 자동으로 만들어지고, 1분쯤 뒤 `status: raw`인 런 `SIM-261112-02`가 자동으로 분석된다. 런이 1분쯤 늦는 것은 분석기가 방금 바뀐 노트(10초 이내)를 다음 틱(60초 주기)으로 미루기 때문이다.
- 멈출 때는 `docker compose down`이다. 볼트와 상태 볼륨은 그대로 남는다.

### 샘플: apoE2–FH 단백질 복합체의 MD

샘플은 하나이고 실제로 공개된 단백질 분자동역학 데이터다. apoE2와 보체 인자 H(FH) CCP5–7의 도킹 모델(HADDOCK cluster 5 structure 4)을 GROMACS 2021로 NPT 298 K, 1 bar에서 250 ns 돌린 런 두 개이고, 두 런은 같은 시작 구조에서 역장만 다르다(CHARMM36m, Amber ff14SB). 원자료는 Zenodo 레코드 7533587(CC BY 4.0)이고 출처와 가공 내용은 [샘플 데이터의 라이선스](#샘플-데이터의-라이선스)에 있다.

| 노트 | 내용 |
|---|---|
| `CODE-gromacs`, `SPR-npt298-v1` | 코드베이스(GROMACS 2021)와 NPT 298 K 프로토콜 |
| `SYS-001`, `SYS-002` | 계. 같은 복합체, TIP3P 물, Cl⁻ 3개, 170,210 원자이고 역장이 CHARMM36m과 Amber ff14SB다 |
| `INP-261110-01`, `INP-261110-02` | 두 계의 입력(`.mdp`의 실행 조건) |
| `SIM-261112-01` | CHARMM36m 런. 시드에 이미 분석된 값(`processed`)이 들어 있다 |
| `SIM-261112-02` | Amber ff14SB 런. `status: raw`로 들어 있고 첫 기동 뒤 앱이 분석한다 |
| `SAN-261115-01` | 두 역장의 비교. 측정값 표와 작성자의 해석을 나눠 적었다 |
| `apoE2–FH 복합체 안정성` | 프로젝트 허브. Mermaid 계보 그림과 Cp 식이 있다 |
| `@chernyaeva2023apoe.import`, `@chernyaeva2023apoe` | 논문의 BibTeX 가져오기 노트와, 데이터의 출처·라이선스·가공 사실을 적은 문헌 노트 |
| `RMSD`, `Radius of gyration`, `Heat capacity from fluctuations`, `Isothermal compressibility` | 개념 노트 |
| `90_Dashboards/Simulation lineage.canvas` | 코드베이스에서 분석까지 아홉 노트의 계보 캔버스 |
| `00_Inbox/PPT_연결검토/LabMeeting-261118/…` | 대기 중인 연결 후보 1건(덱의 Slide 05 → `Isothermal compressibility`) |

첫 기동 뒤 앱이 혼자 하는 일은 다음과 같다.

- 덱 `LabMeeting-261118.pptx`(6장, 숨김 1장, 한글 본문과 발표자 노트 1장)를 가져와 슬라이드에 적힌 계 ID에 따라 `30_Analysis/PPT_Imports/apoE-FH/SYS-001/LabMeeting-261118.import.md`에 둔다. 그래서 `SYS-001` 노트의 "관련 슬라이드"에 이 덱이 나온다.
- 지식 노트 `30_Analysis/PPT_Knowledge/LabMeeting-261118.knowledge.md`에 자동 연결 2건(슬라이드의 `[[RMSD]]`, 논문 제목과 같은 `@chernyaeva2023apoe`)을 적는다.
- `SIM-261112-02`를 분석 플러그인 `trajectory_summary`로 분석해 관측량(퍼텐셜 에너지)의 평균·표준편차·드리프트·블록 표준오차와 평형 시점, 평균 온도·압력·밀도, 보존 에너지 드리프트, 평균 골격 RMSD와 회전 반경, 엔탈피 요동에서 계산한 정압 열용량(`heat_capacity`, Cp = Var(H)/(R T²))과 부피 요동에서 계산한 등온 압축률(`compressibility`, κ_T = Var(V)/(k_B T ⟨V⟩))을 채우고, 시간에 따른 관측량과 블록 평균을 그린 퀵룩 플롯을 `_attachments/Analysis_Plots/`에 쓴다.
- 주간 점검 보고서를 쓴다. 개요 화면에서 "분석 대기"가 0, "승인 대기"가 1이면 첫 작업이 끝난 것이다.

Apple Silicon(arm64, CPU 8개), Docker Desktop 29.9.3, Compose v5.7.0에서 잰 값은 다음과 같다. 첫 빌드는 기반 이미지와 Debian 패키지(LibreOffice와 한글 글꼴 포함 184 MB), npm과 PyPI 패키지까지 모두 약 300 MB를 내려받으므로 네트워크가 느리면 표의 76초보다 오래 걸린다. amd64에서는 아직 재지 않았다. 아래 표의 마지막 세 줄은 예전 버전의 그래핀 샘플로 잰 값이고(`docs/presentation/numbers.md`의 N-11), 지금 샘플로는 아직 다시 재지 않았다. 빌드와 기동 시간은 샘플과 무관하고, 첫 틱의 내용은 위 목록처럼 다르다.

| 항목 | 값 |
|---|---|
| 빈 캐시에서 첫 `docker compose build`(2026-12-06) | 약 76초. 가장 긴 단계는 apt 설치 46초와 Python 패키지 설치 42초이고 둘은 함께 돈다 |
| 배포 이미지 `lab-second-brain-web:local` | `docker image ls` 기준 디스크 1.9 GB, 내용 482 MB. 풀린 층의 합 1.415 GB |
| 캐시가 있을 때 `docker compose build`(2026-12-07) | 12초 |
| 빈 볼트에서 `docker compose up -d --wait`가 healthy를 돌려줄 때까지(예전 샘플) | 2.8초 |
| 첫 틱(PPT 가져오기, 지식 동기화, 점검)이 끝날 때까지(예전 샘플) | `up` 뒤 약 6초 |
| 시드의 `raw` 노트 분석 커밋(예전 샘플의 `raw` 노트 2건. 지금 샘플은 `SIM-261112-02` 1건) | `up` 뒤 64초, 65초 |

### 샘플 볼트에서 해 볼 일 다섯 가지

메뉴 글자는 화면 언어가 한국어일 때의 것이다. 화면 언어는 브라우저 언어를 따르고, 셸의 "English" 버튼이나 명령 팔레트(macOS는 ⌘K, 그 밖은 Ctrl+K)의 "언어 바꾸기(한국어 / English)"로 바꾼다.

1. **노트 편집.** "작업 공간"의 "파일" 탭에서 `70_Projects/apoE2–FH 복합체 안정성.md`를 연다. 미리보기에 코드베이스에서 분석까지의 Mermaid 그림과 Cp 식이 그려진다. 본문의 `[[SIM-261112-01]]`을 누르면 그 런 노트로 가고, 오른쪽 "노트의 링크" 패널의 백링크에 프로젝트 노트와 비교 분석 `SAN-261115-01`이 보인다. 한 줄을 고치고 "저장"(⌘S 또는 Ctrl+S)을 누른다. 사람의 저장은 마지막 저장 뒤 10분이 지나거나 앱이 멈출 때 `[human] edits (<n> files)` 커밋으로 묶인다.
2. **두 역장의 런 비교.** "표" 화면의 "타입별 표"에서 "노트 타입"을 "시뮬레이션 런"으로 고른다. `SIM-261112-01`(CHARMM36m)과 `SIM-261112-02`(ff14SB) 두 행의 "평균 밀도", "평균 골격 RMSD", "평균 회전 반경", "정압 열용량", "등온 압축률" 열을 나란히 본다(열이 보이지 않으면 "열"에서 켠다). 행의 이름을 누르면 오른쪽 결과 서랍에 값과 단위, 품질, 마지막 실행, 그리고 `SIM-261112-02`의 퀵룩 플롯이 나온다. `SIM-261112-01`은 시드에 값만 들어 있어 플롯이 없다. 그 서랍의 "다시 분석"을 누르고 확인 창에서 "이미 결과가 있습니다." 조건에 표시한 뒤 "다시 분석"을 누르면 같은 값과 함께 플롯이 생긴다. 앱이 채운 `SIM-261112-02`의 값은 `SAN-261115-01`의 비교 표에서 ff14SB 열(Cp 6,027 kJ/mol/K, κ_T 6.63 × 10⁻⁵ 1/bar 등)과 같다.
3. **Quick-Capture로 새 런을 만들어 분석.** 작업 공간 머리줄의 "새 노트(Quick Capture)"나 명령 팔레트의 "새 노트(빠른 생성)"를 열고 "새 노트"에서 "시뮬레이션 런"을 고른다. 이름에 쓰이는 "실행일"이 오늘로 미리 채워져 있어서 미리보기에 이름(`SIM-<오늘 YYMMDD>-<순번>`)과 경로(`25_Sim_Runs/`)가 바로 보인다. "입력" `INP-261110-02`, "종류" `md`, "데이터 경로" `apoe-fh/practice.csv`(ff14SB 런의 앞 60 ns를 떼어 둔 연습용 CSV), "요약할 관측량" `potential_kJmol`을 넣고 "만들기"를 누른다. 데이터 경로는 원본 루트 기준 상대 경로이고, 폼 아래에 호스트 쪽 전체 경로가 함께 보인다. 관측량을 비워 두면 플러그인이 프로파일의 후보 열(`energy`, `potential_kJmol`) 가운데 CSV 헤더에 있는 첫 열을 요약하므로 이 CSV에서도 `potential_kJmol`이 쓰인다. 후보가 하나도 없는 CSV는 후보 이름을 적은 입력 오류로 실패한다. 1분쯤 뒤 자동으로 분석되며, 바로 돌리려면 2의 표에서 그 행의 "분석 실행"을 누른다. 끝나면 `status`가 `processed`, 품질이 `ok`가 되고 출력 필드가 채워진다. 이름에 쓰이지 않는 필수 값은 비워도 저장이 막히지 않고 그 자리에 `⟦?⟧`가 들어가며 화면이 어떤 키를 채웠는지 알려 준다. 플롯은 `_attachments/Analysis_Plots/`에 저장되고 노트 본문은 바뀌지 않는다.
4. **PPT 근거 후보 승인.** "승인" 화면의 "대기" 탭에 샘플 후보 하나(대상 노트 `Isothermal compressibility`, `LabMeeting-261118`의 Slide 05)가 있다. 왼쪽에 슬라이드 그림과 텍스트, 강조된 근거 문장("In the NPT runs the fluctuations of the box volume …")이, 오른쪽에 대상 노트와 "모델 출력"(이유, 신뢰도)이 보인다. "승인"을 누르면 지식 노트 `30_Analysis/PPT_Knowledge/LabMeeting-261118.knowledge.md`가 다시 생성되어 자동 연결 2건(`RMSD`, `@chernyaeva2023apoe`)에 이 연결이 더해진다. 가져오기 노트 `30_Analysis/PPT_Imports/apoE-FH/SYS-001/LabMeeting-261118.import.md`에는 숨김 슬라이드를 포함한 6장의 그림이 들어 있다.
5. **계보 보기.** "계보" 화면의 "계보도"에서 계 `SYS-001`을 고르고 "이 계보만 보기"를 누르면 코드베이스, 프로토콜, 입력, 런, 분석으로 이어진 CHARMM36m 쪽 계보가 보인다. "보기"를 "캔버스"로 바꾸면 `90_Dashboards/Simulation lineage.canvas`(노드 9개, 엣지 10개)를 열어 노드를 옮기고 저장할 수 있다. 노드 하나를 옮겨 저장하면 파일에서 그 노드의 줄 하나만 바뀐다(`git -C data/vault diff`로 볼 수 있다). "표" 화면의 프리셋 "계 계보"는 계 하나를 골라 그 자손 노드를 목록으로 보여 준다.

더 해 볼 것:

- **자동 분석 되돌리기.** 개요 화면의 "Git 스냅샷"에서 `[agent] analyze SIM-261112-02 …` 행을 펼쳐 분석이 바꾼 줄을 보고, "롤백…"을 눌러 "배치 롤백" 창의 미리보기를 확인한 뒤 "롤백"을 누른다. 그 런의 출력 필드가 비고 `status`가 `raw`로 돌아가며 `[rollback]` 커밋이 생긴다. 플롯 PNG는 Git에 들어가지 않으므로 남는다. 되돌린 노트는 보류가 걸려 자동 분석이 다시 쓰지 않고, 표의 "분석 실행"을 누르면 확인을 받은 뒤 다시 분석한다.
- **Claude Code에서 런에 대해 묻기.** [MCP 서버](#mcp-서버)의 첫 명령(`claude mcp add --transport http lab-second-brain http://localhost:8080/mcp`)으로 연결한 뒤 Claude Code에 "lab-second-brain에서 SIM-261112-02를 읽고 SIM-261112-01과 밀도, 열용량, 압축률을 비교해 줘. 두 런의 계보도 알려 줘"처럼 묻는다. Claude Code는 읽기 전용 도구(`read_note`, `query_table`, `get_lineage`)로 볼트를 읽고 답하며 볼트를 고치지 않는다. 이 방법은 앱의 `ANTHROPIC_API_KEY`가 필요 없다(Claude Code 자체의 로그인은 필요하다). 앱 안의 "어시스턴트"로 같은 질문을 하려면 [키 설정](#키-설정-선택)이 필요하다.

### 예전 버전의 볼트를 쓰던 경우

예전 버전에는 그래핀 샘플(트위스트 이중층 그래핀 시료, Raman 측정, 조셉슨 소자 계보)과 그 내장 프로파일 `evidence-lab`, `device-lineage-eln`이 있었다. 이 버전부터 그 샘플의 노트, 원본 데이터, 덱과 두 프로파일은 저장소에 없고, 샘플은 위의 MD 샘플 하나, 내장 프로파일은 `computational-sim` 하나다. `git pull` 뒤에도 내 `.env`와 볼트 폴더(`data/vault`)는 그대로다.

그런 볼트를 이 버전으로 열면 앱은 다음처럼 동작한다.

- **볼트를 지우거나 고치지 않는다.** 이미 만든 볼트이므로 샘플을 다시 복사하지 않고, 노트와 Git 기록을 그대로 연다.
- **'활성 프로파일 없음' 상태로 뜬다.** 볼트에 적힌 활성 프로파일(`evidence-lab` 등)이 더 이상 없기 때문이다. 그 값은 지우지 않고 그대로 두며 알림도 올리지 않는다. 노트 열기, 검색, 편집, 보호 규칙, Git 스냅샷과 롤백은 그대로 쓸 수 있다. 위쪽 띠에 "활성 프로파일이 없습니다. 빠른 생성, 프리셋, 계보, 분석을 껐습니다."와 "프로파일 고르기"(설정의 "프로파일" 탭으로 간다)가 보이고, Quick Capture, 프리셋 표, 계보, 분석 버튼은 꺼진다. 활성 프로파일이 필요한 작업(PPT 가져오기, 주간 점검 보고서, 자동 분석)은 프로파일을 고를 때까지 볼트에 결과를 쓰지 않는다.
- **예전 `.env`의 `SEED_SAMPLE_SET`은 무시된다.** 지워도 되고 남아 있어도 오류가 아니다.
- **`.env`가 `./sample_raw_data_md`, `./sample_ppt_watch_md`를 가리키면 컨테이너가 뜨지 않는다.** 바로 앞 버전의 `env.example`에 있던 값인데, 그 폴더는 이제 `sample_raw_data/`, `sample_ppt_watch/`로 이름이 바뀌었다. compose는 없는 폴더를 만들지 않으므로 `docker compose up`이 마운트 원본 경로가 없다는 오류로 멈춘다. `.env`의 두 줄에서 `_md`를 지운다.
- **"설정"의 "프로파일" 탭에서 `computational-sim`(또는 그 복제본)을 활성화하면** 그때 볼트의 활성 프로파일 값만 바뀌고 노트는 그대로다. 예전 시료, 측정, 소자 노트는 그 타입을 선언한 프로파일이 없으므로 열기, 검색, 편집은 되지만 표의 타입 목록, 계보, 점검, 분석에서는 빠진다. 예전 샘플 노트가 가리키던 원본 파일(`raman/` 등)도 저장소에서 지워졌다. 그리고 예전 `.env`의 `RAW_DATA_PATH=./sample_raw_data`, `PPT_WATCH_PATH=./sample_ppt_watch`는 이제 MD 샘플의 폴더이므로, 활성화한 뒤에는 MD 샘플의 덱이 그 볼트로 가져와진다.

**권장하는 방법은 새 빈 볼트 폴더로 시작하는 것이다.**

```bash
mkdir -p data/vault-new
```

`.env`에서 `VAULT_PATH=./data/vault-new`로 바꾸고, `ACTIVE_PROFILE=computational-sim`, `RAW_DATA_PATH=./sample_raw_data`, `PPT_WATCH_PATH=./sample_ppt_watch`인지 확인한 뒤(`SEED_SAMPLE_SET` 줄은 지운다) `docker compose up -d`를 한다. 새 폴더에 MD 샘플이 복사된다.

- 예전 볼트 폴더(`data/vault`)는 그대로 남는다. 노트와 Git 기록이 그 폴더에 있으므로 `VAULT_PATH`를 되돌리면 언제든 다시 열 수 있다(위의 '활성 프로파일 없음' 상태로). 볼트를 바꾸면 상태 볼륨이 이를 알아보고 색인을 다시 만들며, 앱 기록(알림, 어시스턴트 대화, 분석 실행 기록, 플러그인 신뢰 확인)은 상태 볼륨 안의 `app.sqlite.<볼트 id 앞 8자>.bak`으로 옮겨 두고 새로 시작한다.
- 예전 볼트 폴더를 지울지는 사용자가 정한다. 앱은 지우지 않는다. 지우면 그 볼트의 노트와 스냅샷·롤백 기록이 모두 사라지고 **되돌릴 수 없다**. 샘플 노트 말고 직접 쓴 노트가 있는지 먼저 확인한다.
- 직접 쓴 노트가 많은 볼트라면 지우지 않고 그대로 열어 `computational-sim`을 활성화하거나, 그 복제본에 예전 타입을 다시 선언해 쓸 수도 있다([동료 온보딩](#동료-온보딩-내-프로파일로-5분-안에-시작)).

## 내 데이터 연결

`.env`의 경로 값은 **호스트 경로**다. 상대 경로는 저장소 폴더 기준이고 `~`도 쓸 수 있다. 실제 데이터는 절대 경로로 적는다. 설정 화면의 "환경" 탭은 `.env`에 적은 문자열을 그대로 보여 주므로, 상대 경로로 적으면 화면에도 상대 경로가 나온다.

| 변수 | 컨테이너 안 | 내용 |
|---|---|---|
| `VAULT_PATH` | `/data/vault` | 볼트 폴더. 필수이고 미리 만들어 두어야 한다. 빈 폴더면 샘플 볼트를 복사한다(`SEED_SAMPLE_VAULT=false`이면 빈 볼트로 시작) |
| `RAW_DATA_PATH` | `/data/raw`(읽기 전용) | 측정 원본 데이터의 루트 |
| `PPT_WATCH_PATH` | `/data/ppt_watch`(읽기 전용) | 발표자료 감시 폴더 |
| `USER_PROFILES_PATH` | `/data/user_profiles` | 내가 복제하고 고친 프로파일 |

```dotenv
VAULT_PATH=/path/to/MyVault
RAW_DATA_PATH=/path/to/raw-data
PPT_WATCH_PATH=/path/to/lab-meeting-slides
USER_PROFILES_PATH=./data/user_profiles
```

- **경로는 미리 있어야 한다.** compose는 없는 폴더를 만들지 않고 오류로 멈춘다. 잘못 적은 경로에 빈 볼트가 생겨 샘플이 복사되는 일을 막기 위해서다.
- **원본과 PPT 폴더는 읽기 전용이다.** 앱은 두 폴더에 쓰지 못한다. PPT는 감시 폴더를 직접 고치지 않고 컨테이너 안의 임시 사본으로 처리한다.
- **PPT는 프로젝트별 하위 폴더에 둔다.** `<PPT_WATCH_PATH>/<프로젝트>/<파일>.pptx`처럼 둔다. 첫 하위 폴더 이름이 프로젝트가 되고, 가져오기 노트는 `{ppt_imports}/<프로젝트>/<대상 ID>/<덱 이름>.import.md`에 생긴다. 감시 폴더 바로 아래의 덱이나 대상 ID를 하나로 정할 수 없는 덱은 `_Unassigned` 폴더로 가고 frontmatter에 `⟦?⟧`가 들어간다. 대상 ID는 활성 프로파일이 정한 패턴 중 볼트에 실제로 있는 노트 이름(예: 계 `SYS-001`)이다. `.pptx`만 가져온다.
- **원본 경로 필드(`raw_path`, `data_path` 등)는 원본 루트 기준 상대 경로로 적는다.** 예: `computational-sim`의 런은 `data_path: "apoe-fh/c36_clust5_4.csv"`. 구분자는 `/`다. 앱은 `/data/raw`에 붙여 읽고 루트 밖으로 나가는 경로는 거부한다. 절대 경로가 적힌 기존 노트는 보여 주기만 하고 분석하지 않는다.
- **`PUID`, `PGID`**: 컨테이너는 이 uid:gid로 실행된다. 호스트의 `id -u`, `id -g` 값을 적는다. 볼트 폴더를 이 사용자가 쓸 수 없으면 앱은 뜨지만 볼트를 쓸 수 없다고 알린다.
- `.env`를 고친 뒤에는 `docker compose up -d`로 컨테이너를 다시 만든다.
- 내 볼트에 샘플 노트를 넣고 싶지 않으면 `SEED_SAMPLE_VAULT=false`로 둔다. 시드는 빈 볼트 폴더로 처음 띄울 때만 일어난다.

### 환경 변수 전체

`env.example`의 값이 compose의 기본값과 같다. 로컬 실행(`uvicorn`, [개발](#개발))은 `.env`를 읽지 않고 변수가 없으면 마지막 열의 값을 쓴다. 상대 경로는 저장소 폴더 기준이다. 빈 값은 변수가 없는 것과 같다(`ALLOWED_HOSTS`만 예외로, 비어 있으면 기동 오류다).

| 변수 | `env.example` 값 | 로컬 실행 기본값 | 내용 |
|---|---|---|---|
| `VAULT_PATH` | `./data/vault` | `./data/vault` | 볼트 폴더. compose에서는 필수 |
| `RAW_DATA_PATH` | `./sample_raw_data` | `./sample_raw_data` | 원본 데이터 루트(읽기 전용) |
| `PPT_WATCH_PATH` | `./sample_ppt_watch` | `./sample_ppt_watch` | PPT 감시 폴더(읽기 전용) |
| `USER_PROFILES_PATH` | `./data/user_profiles` | `./data/user_profiles` | 사용자 프로파일 |
| `STATE_PATH` | 적지 않는다 | `./data/state` | 색인과 앱 기록. 컨테이너에서는 볼륨 `lsb_state`(`/data/state`) |
| `ANTHROPIC_API_KEY` | 빈 값 | 없음 | 비우면 Claude 기능이 꺼진다([Claude와 MCP](#claude와-mcp)) |
| `CLAUDE_MODEL` | `claude-sonnet-5-5` | `claude-sonnet-5-5` | Claude 모델 |
| `ACTIVE_PROFILE` | `computational-sim` | `computational-sim` | 처음 활성 프로파일. 볼트를 처음 만들 때만 쓴다 |
| `SEED_SAMPLE_VAULT` | `true` | `true` | `true`이면 빈 볼트에 샘플 볼트(`sample_vault/`)를 복사한다. 값은 `true` \| `false` |
| `PUID`, `PGID` | `1000`, `1000` | 쓰지 않는다 | 컨테이너 실행 사용자(compose의 `user`) |
| `TZ` | `Asia/Seoul` | `Asia/Seoul` | 시간대 |
| `APP_PORT` | `8080` | 형식만 검사한다 | 호스트에 게시하는 포트(`127.0.0.1`에만). 로컬 실행의 포트는 `uvicorn --port`가 정한다 |
| `WATCH_MODE` | `auto` | `auto` | 파일 감시 방식. `auto` \| `poll` |
| `ALLOWED_HOSTS` | `localhost,127.0.0.1,[::1]` | `localhost,127.0.0.1,[::1]` | 접속을 받는 호스트 이름(포트 없이) |

`RAW_DATA_PATH`, `PPT_WATCH_PATH`, `ACTIVE_PROFILE`의 기본값 셋은 샘플을 가리키는 한 묶음이다. 샘플을 고르는 변수는 없고, 예전 버전의 `SEED_SAMPLE_SET`은 읽지 않는다([예전 버전의 볼트를 쓰던 경우](#예전-버전의-볼트를-쓰던-경우)). compose는 이 밖에 `LSB_CONTAINER_NAME`(컨테이너 이름, 기본 `lab-second-brain`)을 읽는다. `env.example`에는 없고 종단 테스트만 바꾼다.

### 이미 쓰던 Obsidian 볼트 편입

비어 있지 않고 `.labsb/vault.yaml`이 없는 폴더를 `VAULT_PATH`로 주면 앱은 아무것도 쓰지 않고 편입 화면("이 폴더를 볼트로 쓰기")을 띄운다.

1. 볼트 폴더를 먼저 백업한다.
2. 이미 Git 저장소인 볼트는 호스트에서 커밋하거나 되돌려 작업 트리를 깨끗하게 한다. 커밋하지 않은 변경이 있으면 편입이 거절된다(409 `adoption_dirty_worktree`, 화면에 경로 목록). 저장소 자체 설정에 Git이 다른 명령을 실행하게 하는 키(`filter.*`, `diff.*.textconv`, `core.pager` 등)가 있어도 거절된다(409 `adoption_unsafe_git_config`). 화면이 키 목록과 지우는 명령(`git config --unset <키>`)을 보여 준다.
3. `.env`의 `VAULT_PATH`를 그 폴더의 절대 경로로 바꾸고 `docker compose up -d`를 한다.
4. 브라우저에서 미리보기(노트와 캔버스 수, Git 구성, 첫 커밋에 들어갈 파일 수 등)를 확인하고 프로파일을 고른 뒤 "볼트로 쓰기"를 누른다.

편입은 `.labsb/vault.yaml`을 쓰고 노트를 옮기거나 고치지 않는다. `.git`이 없던 폴더는 저장소를 만들고 지금의 파일을 `[agent-snapshot] bootstrap` 커밋으로 남긴다. 이미 저장소였던 폴더는 `.git/info/exclude`에 앱의 제외 구역만 더하고 현재 브랜치에 이어서 커밋하며, 설정, 브랜치, 원격, `.gitignore`는 건드리지 않는다.

## 동료 온보딩: 내 프로파일로 5분 안에 시작

> **주의: 프로파일의 `plugins/*.py`는 앱과 같은 컨테이너에서, 앱과 같은 권한으로 실행되는 Python 코드다.** 볼트, 원본 데이터, 상태 볼륨을 앱이 읽고 쓸 수 있는 만큼 플러그인도 할 수 있다. 신뢰하는 사람의 프로파일만 설치한다. 앱은 플러그인이 든 사용자 프로파일을 처음 활성화할 때 파일마다 경로, 크기, SHA-256을 보여 주고 확인을 받으며, 파일이 더해지거나 바뀌면 다시 확인받는다. 이 확인은 격리가 아니다.

1. **복제와 `.env`**: [3분 시작](#3분-시작)대로 저장소를 받고 `.env`를 만든다. 내 볼트를 쓰려면 [내 데이터 연결](#내-데이터-연결)대로 경로를 바꾼다.
2. **내장 프로파일 복제**: "설정"의 "프로파일" 탭에서 내장 프로파일 "계산 시뮬레이션"(`computational-sim`)의 "복제"를 누르고 "새 id"(소문자, 숫자, 하이픈)와 이름을 넣는다. 내장 프로파일은 읽기 전용이다.
3. **고치기**: 복제본은 `data/user_profiles/<id>/`(`USER_PROFILES_PATH` 아래)에 있다. `profile.yaml`에서 엔티티, 폴더, 필드를 고친다. 호스트 편집기로 고쳤으면 "프로파일 다시 읽기"를 누르고, 화면에서 고치려면 프로파일의 "파일"을 열어 `profile.yaml`이나 `templates/*.knap.md`를 편집하고 "검증", "저장"을 누른다. 플러그인 `.py`는 화면에서 만들거나 고칠 수 없고 호스트에서 직접 넣는다.
4. **검증 결과를 보고 활성화**: 프로파일 카드에 "유효" 또는 "오류 있음"과 오류 목록이 나온다. 유효하면 "활성화"를 누른다. 복제본에 플러그인이 있으면(내장 프로파일을 복제하면 그 플러그인도 바이트 그대로 복사된다) 파일 목록을 확인하는 창이 뜨고 "신뢰하고 활성화"를 눌러야 바뀐다. 활성화는 색인만 다시 만들고 볼트의 노트는 옮기거나 고치지 않는다.
5. **첫 노트**: 명령 팔레트의 "새 노트(빠른 생성)"로 내 엔티티의 노트를 만든다.

프로파일 형식은 [`01-profiles.md`](docs/superpowers/specs/2026-12-06-lab-second-brain-web-design/01-profiles.md)에 있다. 문헌, 개념, 프로젝트 같은 공통 엔티티는 내장 프로파일이 선언하고 복제본이 그대로 물려받으므로, 복제본에서 지우지 않는 한 어느 프로파일이 활성이어도 Quick-Capture로 만들 수 있다.

## 화면 안내

왼쪽 주 메뉴의 일곱 화면과 명령 팔레트다. 위쪽의 띠는 볼트가 읽기 전용이거나 자동 쓰기가 멈췄거나 색인을 만드는 중일 때 그 이유를 보여 준다.

- **개요** (`/`): 볼트 점검 요약 카드(분석 대기, 품질 확인, 승인 대기, 계보 경고와 끊긴 링크, 원본 경로 문제, 고아 노트, 프로파일 점검), "볼트 점검 실행"과 "PPT 폴더 재스캔" 버튼, "Git 스냅샷" 목록이 있다. 스냅샷을 펼치면 바뀐 파일과 차이가 나오고, 에이전트 배치 행의 "롤백…"은 되돌릴 파일, 건너뛸 파일, 사람이 고쳐서 되돌리지 않을 파일을 미리 보여 준 뒤 실행한다. 최근 점검 보고서와 열린 알림도 여기 있다.
- **작업 공간** (`/workspace`): 왼쪽은 "파일" 트리와 "검색"(본문 전문 검색, 속성 값 검색), 가운데는 노트 편집기(편집, 편집과 미리보기, 미리보기)와 Properties 편집, 오른쪽은 백링크, 아웃링크, 관련 슬라이드, 계보 요약이다. 미리보기는 위키링크, 임베드, 콜아웃, 수식, Mermaid를 그린다. 노트를 지우는 대신 "휴지통으로 옮기기"로 볼트의 `.trash/`에 옮긴다. 다른 곳에서 같은 노트가 저장됐으면 차이를 보여 주고 고르게 한다.
- **승인** (`/approvals`): PPT 슬라이드와 노트 사이의 연결 후보를 "대기", "승인됨", "거절됨", "전체" 탭으로 본다. 슬라이드 그림, 슬라이드 텍스트, 근거 문장과 대상 노트를 나란히 놓고 "승인"이나 "거절"을 누른다. Claude 키가 있으면 "추천 실행"으로 덱 하나에 대한 새 후보를 받는다.
- **표** (`/tables`): "타입별 표"는 노트 타입 하나의 속성을 열, 필터, 정렬, 그룹으로 본다. 분석 대상 노트에는 "분석 실행" 버튼과 결과 서랍(값, 플롯, 마지막 실행)이 있다. 나머지 탭은 활성 프로파일의 교차 질의 프리셋이고 일부는 막대그래프로도 나온다.
- **계보** (`/lineage`): "계보도"는 활성 프로파일의 링크 필드에서 계산한 계보를 타입, 상태, 시작 노트, 방향, 깊이로 걸러 보여 주고 "새 .canvas로 저장"으로 지금의 배치를 새 캔버스 파일로 쓴다. "캔버스"는 볼트의 `.canvas` 파일을 열어 카드와 엣지를 편집하고 저장한다. 앱이 모르는 키는 그대로 보존된다.
- **어시스턴트** (`/assistant`): 볼트의 노트와 슬라이드를 근거로 답하는 Q&A다. 답변에는 인용한 노트, 슬라이드, 원본 경로의 배지가 붙고 누르면 근거가 열린다. 대화 기록은 상태 볼륨에 저장된다. Claude 키가 있어야 질문할 수 있다.
- **설정** (`/settings`): "프로파일"(활성화, 복제, 파일 편집과 검증, 플러그인 확인), "가드레일"(쓰기 정책과 감사 로그), "Git"(볼트 저장소 상태와 push 명령 안내), "Claude·MCP"(모델과 상태, MCP 연결 명령), "환경"(시간대, 감시 방식, 허용 호스트, 네 호스트 폴더, 도구 상태, 테마와 언어) 탭이다. 키와 모델을 바꾸는 입력란은 없다.
- **명령 팔레트** (macOS ⌘K, 그 밖 Ctrl+K): 화면 이동, 노트 이름 검색과 열기, 열린 노트나 캔버스 저장, 새 노트(빠른 생성), 웹 페이지 클립, 일괄 가져오기(CSV, JSON, BibTeX), 볼트 점검 실행, PPT 폴더 재스캔, 테마와 언어 바꾸기를 한곳에서 한다. 지금 쓸 수 없는 명령은 흐리게 이유와 함께 보인다.

![작업 공간: 왼쪽 파일 트리, 가운데 프로젝트 노트의 편집기와 미리보기(수식과 Mermaid 그림), 오른쪽 백링크, 아웃링크, 관련 슬라이드, 계보 패널](docs/presentation/shots/11-workspace-mermaid.png)

## Claude와 MCP

### 키 설정 (선택)

`.env`에 `ANTHROPIC_API_KEY=<키>`를 넣고 `docker compose up -d`로 컨테이너를 다시 만든다. 모델은 `CLAUDE_MODEL`(기본 `claude-sonnet-5-5`)이다. 화면에는 키를 넣는 곳이 없고, 설정 화면의 "Claude·MCP" 탭은 모델, 켜짐/꺼짐, 마지막 오류 코드만 보여 준다.

키가 있어야 하는 기능은 둘이다.

| 기능 | 키가 없을 때 |
|---|---|
| 연결 후보 추천(Track B): 승인 화면의 "추천 실행"과, 새 덱을 가져온 뒤 지식 연결 워커가 하는 자동 추천 | "추천 실행"이 꺼지고 API는 409 `claude_disabled`로 답한다. 자동 추천은 Claude를 부르지 않고 지식 노트에 `disabled`를 적는다 |
| 어시스턴트의 근거 Q&A | 질문 입력란이 꺼진다. 저장된 대화는 계속 읽고 지울 수 있다 |

그 밖의 기능은 모두 키 없이 동작한다: 노트 편집과 검색, Quick-Capture, 웹 클리퍼, 일괄 가져오기, PPT 가져오기와 자동 연결(명시 링크, DOI·제목 일치), 이미 있는 후보의 승인과 거절, 측정 분석, 표와 프리셋, 계보와 캔버스, 볼트 점검, Git 스냅샷과 롤백, MCP 서버. 종단 테스트 전체가 키 없이 돈다.

키는 컨테이너의 실행 환경으로만 들어간다. 이미지와 Git에는 들어가지 않고, 로그에서는 `sk-ant-***`로 가려지며, 앱이 띄우는 자식 프로세스(knap, 클립 브리지, LibreOffice, git, 분석 플러그인)에는 넘어가지 않는다. Claude에게는 쓰기 도구를 주지 않는다.

### MCP 서버

앱은 Claude Code 같은 MCP 클라이언트에 읽기 전용 도구 다섯 개를 연다. 볼트를 고치거나 후보를 승인하는 도구는 없고, 키와 무관하게 동작한다.

| 도구 | 하는 일 |
|---|---|
| `search_notes` | 볼트 전문 검색. 경로, 이름, 타입, 제목, 스니펫 |
| `read_note` | 노트 하나의 속성, 본문(나눠 읽기), 아웃링크와 백링크 |
| `query_table` | 타입별 표 조회(필터, 열, 정렬, 쪽) |
| `get_lineage` | 노트 하나의 조상과 자손 계보(활성 프로파일 기준) |
| `list_pending_candidates` | 승인 대기 중인 연결 후보 목록 |

연결 명령 세 가지다. 설정 화면의 "Claude·MCP" 탭이 지금 주소를 넣은 같은 명령을 복사 버튼과 함께 보여 준다.

```console
# 1. Claude Code, HTTP (앱이 실행 중이어야 한다. APP_PORT를 바꿨으면 그 포트)
claude mcp add --transport http lab-second-brain http://localhost:8080/mcp
# 2. Claude Code, docker를 거친 stdio
claude mcp add lab-second-brain-stdio -- docker exec -i lab-second-brain python -m backend.mcp_server.server
```

```json
{"mcpServers": {"lab-second-brain": {
  "command": "/usr/local/bin/docker",
  "args": ["exec", "-i", "lab-second-brain", "python", "-m", "backend.mcp_server.server"]}}}
```

- 세 번째는 Claude Desktop의 `claude_desktop_config.json`에 넣는다(macOS `~/Library/Application Support/Claude/`, Windows `%APPDATA%\Claude\`, Linux `~/.config/Claude/`). `command`에는 `which docker`(Windows는 `where docker`)가 출력한 절대 경로를 적고, 고친 뒤 Desktop을 완전히 종료했다가 다시 연다.
- Claude Desktop은 `http://localhost:8080/mcp`에 접속하지 못하므로 stdio 방식만 쓴다.
- `docker exec`에는 `-i`가 필요하고 `-t`는 붙이지 않는다. 컨테이너가 실행 중이어야 한다.
- 명령의 컨테이너 이름 `lab-second-brain`은 compose의 기본 이름이다. `LSB_CONTAINER_NAME`으로 이름을 바꾸면 명령도 직접 고쳐야 한다.
- stdio 서버는 실행 중인 앱의 `/mcp`를 대신 부르는 프록시이고 볼트를 직접 열지 않는다. 앱이 꺼져 있으면 도구 호출이 기동 명령(`docker compose up -d`)을 안내하는 오류로 끝난다.
- Claude Code의 `.mcp.json`에 직접 적을 때는 `{"type": "http", "url": "http://localhost:8080/mcp"}`처럼 `type`을 꼭 넣는다.
- 노트 본문, 슬라이드 텍스트, 클립한 웹 페이지는 신뢰할 수 없는 데이터로 넘긴다. 도구는 읽기만 하지만, 포트에 닿는 이 컴퓨터의 프로세스는 볼트를 읽을 수 있다.

## Obsidian과 함께 쓰기

볼트는 보통의 Obsidian 볼트다. 같은 폴더(기본 `data/vault`)를 Obsidian 데스크톱 앱으로 열어도 된다.

- Obsidian에서 고친 내용은 앱의 색인이 파일 감시와 60초 주기 대조로 찾아내고, 다음 `[agent-snapshot]`이나 `[human]` 커밋에 들어간다.
- 앱의 상태는 점으로 시작하는 폴더(`.labsb/`, `.git/`, `.trash/`)에 있고 앱은 `.obsidian/`을 읽지 않는다.
- 앱은 Quick-Capture 템플릿을 프로파일 폴더(`profiles/<id>/templates/*.knap.md`)에서 읽는다. 볼트의 템플릿 폴더(내장 프로파일은 `99_Templates`)는 Obsidian에서 쓰는 사람을 위한 자리다.
- 볼트에 커밋하는 것은 앱 하나다. 호스트의 git으로는 `log`, `diff`, `push`만 한다([백업과 복구](#백업과-복구)).

이 저장소에서 Claude Code로 일할 때는 Obsidian의 형식 스킬 묶음(obsidian-skills)을 설치한다. 첫 명령은 마켓플레이스를 등록만 하므로 두 줄 모두 필요하다.

```bash
claude plugin marketplace add obsidianmd/obsidian-skills
claude plugin install obsidian@obsidian-skills --scope project
```

## obsidian-headless (선택, 호스트 쪽 도구)

Obsidian Sync 구독이 있으면 공식 CLI `obsidian-headless`(명령 `ob`)로 볼트를 다른 기기와 동기화할 수 있다. 앱은 이 도구를 부르지 않고 이미지에도 넣지 않는다. npm 패키지의 라이선스 표기가 `UNLICENSED`이고, 공개 베타이며, Sync 구독이 필요하고, 설치 때 네이티브 모듈을 받거나 빌드하기 때문이다. 쓰려면 호스트에서 직접 설치한다.

```bash
npm install -g obsidian-headless
ob login
ob sync-list-remote
ob sync-setup --vault "<이름>" --path "$VAULT_PATH" --device-name lab-second-brain
ob sync --path "$VAULT_PATH" --continuous
```

`$VAULT_PATH`에는 `.env`의 볼트 경로(절대 경로)를 넣는다.

- 먼저 볼트를 백업한다.
- 같은 기기에서 Obsidian 데스크톱 앱의 Sync와 함께 돌리지 않는다.
- 점으로 시작하는 폴더는 동기화되지 않는다. `.git`(스냅샷과 롤백 기록)과 `.labsb`(감사 로그, 롤백 보류, 볼트 설정)는 기기마다 따로 남는다.
- `.canvas`를 포함해 Markdown이 아닌 파일은 나중 수정이 이긴다. 두 기기에서 같은 캔버스를 고치면 한쪽이 사라진다.
- 동기화하는 기기끼리 볼트 Git을 push·pull하지 않는다. 한 기기의 롤백은 Sync를 타고 다른 기기로 퍼진다.

## 아키텍처

```mermaid
flowchart LR
  subgraph Browser["브라우저 (React SPA)"]
    UI["일곱 화면 + 명령 팔레트"]
  end
  MC["MCP 클라이언트<br/>(Claude Code, Claude Desktop)"]
  subgraph App["컨테이너 하나: FastAPI 프로세스 (호스트 127.0.0.1:8080)"]
    SEC["보안 미들웨어<br/>Host · Origin · X-LSB-Request"]
    API["/api · /ws · /mcp"]
    W["워커 4종 + 웹 클리퍼"]
    VW["VaultWriter<br/>가드레일 · 감사 로그"]
    GM["Git 스냅샷 · 롤백"]
    IDX["Indexer (SQLite)"]
    PR["ProfileRegistry"]
    CL["ClaudeService"]
  end
  subgraph Tools["자식 프로세스"]
    K["knap CLI"]
    B["clip-bridge<br/>(defuddle + linkedom)"]
    S["soffice · pdftoppm"]
    G["git"]
    P["분석 플러그인"]
  end
  V[("볼트 /data/vault<br/>.md · .canvas · .labsb/")]
  ST[("상태 볼륨 /data/state<br/>index.sqlite · app.sqlite")]
  RAW[("원본 /data/raw · PPT /data/ppt_watch<br/>읽기 전용")]
  UP[("사용자 프로파일<br/>/data/user_profiles")]
  ANT["Anthropic API<br/>(키가 있을 때만)"]
  UI --> SEC
  MC --> SEC
  SEC --> API
  API --> VW
  W --> VW
  VW --> V
  VW --> GM
  GM --> G
  G --> V
  IDX --> V
  IDX --> ST
  API --> IDX
  W --> K
  W --> B
  W --> S
  W --> P
  W --> RAW
  P --> RAW
  PR --> UP
  PR --> API
  PR --> W
  API --> CL
  W --> CL
  CL --> ANT
```

| 구성요소 | 위치 | 역할 |
|---|---|---|
| 화면 | `frontend/` (React 19, Vite, TypeScript) | 일곱 화면과 명령 팔레트. 빌드 결과를 백엔드가 같은 주소에서 내준다 |
| API | `backend/api/` | `/api`의 HTTP 경로, `/ws` 이벤트, 보안 미들웨어(`security.py`) |
| `VaultWriter` | `backend/core/vault_writer.py` | 볼트에 쓰는 유일한 통로. 경로 검증, 정책 판정, Git 스냅샷, 원자적 쓰기, 감사 기록을 한 순서로 한다 |
| Git 관리 | `backend/core/git_manager.py` | 배치 전 `[agent-snapshot]`, 배치 뒤 `[agent]`, 사람 편집의 `[human]`, 배치 단위 `[rollback]` 커밋 |
| 색인 | `backend/core/vault_indexer.py` | 볼트를 읽어 SQLite 색인(노트, 속성, 링크, 전문)을 만든다. 지워도 다시 만든다 |
| 프로파일 | `backend/core/profile_registry.py`, `profiles/` | 내장 프로파일(`computational-sim`)과 사용자 프로파일을 읽어 검증하고 폴더 역할, 엔티티, 계보, 프리셋, 플러그인을 코어에 준다 |
| 워커 | `backend/workers/` | 측정 분석, PPT 수집, 지식 연결, 볼트 점검을 60초 틱과 작업 스레드 하나로 돌린다. 웹 클리퍼와 일괄 가져오기는 요청 안에서 돈다 |
| Claude | `backend/core/claude_client.py`, `assistant.py` | 연결 후보 추천과 근거 Q&A. 키가 없으면 꺼진 상태로 답한다 |
| MCP | `backend/mcp_server/` | 읽기 전용 도구 다섯 개. 앱 안의 `/mcp`와 stdio 프록시가 같은 서버 정의를 쓴다 |
| Node 도구 | `backend/node_tools/` | lockfile로 고정한 `knap` 0.6.0, `defuddle` 0.19.13, `linkedom` 0.18.15와 `clip-bridge.mjs` |

### Obsidian 공개 도구 네 가지를 쓰는 곳

| 도구 | 쓰는 곳 |
|---|---|
| JSON Canvas | `.canvas` 형식. 백엔드는 `backend/core/jsoncanvas.py`가 JSON Canvas 1.0 스키마(`backend/core/schemas/jsoncanvas-1.0.schema.json`)로 검증하고 모르는 키까지 보존해 다시 쓴다(`backend/api/canvas.py`). 화면은 계보 화면의 "캔버스" 보기가 `@xyflow/react`로 편집하고(`frontend/src/lib/canvasFlow.ts`), "새 .canvas로 저장"이 계보도를 새 캔버스로 쓴다 |
| knap | 노트 템플릿 엔진. 백엔드는 `backend/core/knap_runner.py`가 CLI를 자식 프로세스로 불러 Quick-Capture, 일괄 가져오기, PPT 가져오기 노트, 주간 점검 보고서의 내용을 만들고 템플릿을 검증한다. knap은 볼트에 직접 쓰지 않고 결과를 `VaultWriter`가 쓴다. 화면은 템플릿 편집기의 강조에 `knap/codemirror`를 쓴다(`frontend/src/components/editor/knapOverlay.ts`) |
| pele | 미리보기의 Mermaid 그림. `frontend/src/components/markdown/PeleMermaid.tsx`가 따로 불러오는 청크에서 그린다 |
| defuddle | 웹 클리퍼. Python(`backend/core/safe_fetch.py`)이 페이지를 가져오고, `backend/node_tools/clip-bridge.mjs`가 `defuddle/node`와 `linkedom`으로 표준 입력의 HTML을 Markdown으로 바꾼다. 브리지는 네트워크에 접속하지 않고 파일을 쓰지 않는다 |

### 보안 경계

- **루프백 게시**: compose는 포트를 `127.0.0.1:${APP_PORT}:8080`으로만 게시한다. 로그인이 없으므로 이것이 경계다. 같은 컴퓨터의 다른 프로세스는 포트에 닿을 수 있다.
- **요청 검사**: 모든 요청의 Host를 `ALLOWED_HOSTS`로 검사하고, 상태를 바꾸는 `/api` 요청에는 허용된 Origin과 `X-LSB-Request: 1` 헤더를 요구한다. CORS 헤더는 내지 않고 응답에 CSP 헤더를 붙인다. `/mcp`와 WebSocket 핸드셰이크는 그 헤더를 붙일 수 없어 Host와 Origin만 검사한다.
- **읽기 전용 마운트**: 원본 데이터(`/data/raw`)와 PPT 감시 폴더(`/data/ppt_watch`)는 읽기 전용으로 붙는다.
- **쓰기 경로 하나와 주체 정책**: 볼트에 쓰는 코드는 `VaultWriter`를 거친다(테스트가 `backend/` 전체를 검사한다). 쓰기 주체(`human_edit`, `human_triggered`, `agent`)는 요청이 아니라 서버 코드가 정하고, 사람이 아닌 쓰기는 `config/rules.yaml`과 프로파일의 폴더 역할로 만든 허용 목록에 있는 것만 통과한다. 어떤 경로도 파일을 지우지 않고(사람의 삭제는 `.trash/`로 옮기기), 에이전트는 사람이 고친 생성 파일과 사람의 해석 영역(문헌 해석 노트, 프로젝트 노트)을 덮어쓰지 않으며, 측정 노트의 frontmatter는 플러그인 출력 필드와 상태·품질 필드만 줄 단위로 바꾼다. 허용과 거부가 모두 감사 로그(`.labsb/audit_log.jsonl`)에 남는다.
- **Git 스냅샷과 롤백**: 에이전트 배치는 쓰기 전에 작업 트리를 `[agent-snapshot]`으로 보존하고, 끝나면 그 배치가 쓴 파일만 `[agent] <작업> (batch <id>)`로 커밋한다. 롤백은 배치 하나를 되돌리는 새 `[rollback]` 커밋이고, 배치 뒤에 사람이 고친 파일은 건드리지 않는다. `reset`, 히스토리 재작성, push는 하지 않는다.
- **실행 사용자와 비밀 값**: 컨테이너는 root가 아닌 `PUID:PGID`로 실행된다. 이미지에 `.env`가 들어가지 않게 `.dockerignore`가 막고, API 키는 실행 환경으로만 들어간다.
- **플러그인**: 프로파일의 분석 플러그인은 앱과 같은 권한으로 실행된다. 신뢰 확인은 실행 전 해시 대조이지 격리가 아니다([동료 온보딩](#동료-온보딩-내-프로파일로-5분-안에-시작)).

## 업데이트

```bash
git pull
docker compose up -d --build
```

- `.env`, `data/vault`, `data/user_profiles`는 Git이 무시하는 경로라 그대로 남는다. `env.example`에 새 변수가 생겨도 내 `.env`는 바뀌지 않고, 적지 않은 변수는 기본값을 쓴다. 예전 버전(그래핀 샘플, `evidence-lab`)으로 만든 볼트는 [예전 버전의 볼트를 쓰던 경우](#예전-버전의-볼트를-쓰던-경우)를 본다.
- 상태 볼륨(`lab-second-brain_lsb_state`)은 기동할 때 필요한 변환을 하고, 색인 형식이나 프로파일 선언이 바뀌었으면 색인을 다시 만든다. 지워도 다시 만들어진다.
- 볼트의 `.labsb/vault.yaml`의 `format_version`이 앱이 아는 값보다 높으면 볼트를 읽기 전용으로 연다.
- 사용자 프로파일의 `schema_version`이 앱과 맞지 않으면 설정 화면 "프로파일" 탭의 검증 결과에 오류로 나오고 그 프로파일은 쓸 수 없다. 앱은 계속 뜬다.

## 백업과 복구

- **볼트가 원본이다.** 노트, 후보의 결정, PPT 처리 이력은 모두 볼트 파일에 있다. 백업은 볼트 폴더 전체(`.git`, `.labsb` 포함)를 복사하는 것이다.
- **볼트 Git**: 볼트 폴더 자체가 Git 저장소다. 자동 작업은 배치마다 `[agent-snapshot]`과 `[agent]` 커밋을, 사람의 편집은 10분 유휴 뒤나 앱 종료 때 `[human]` 커밋을 남긴다. 자동 작업 하나를 되돌리려면 개요 화면의 "Git 스냅샷"에서 그 배치의 "롤백…"을 누른다. 되돌린 노트는 롤백 보류가 걸려 자동 작업이 곧바로 다시 쓰지 않고, 사람이 분석이나 재스캔을 다시 실행하면 풀린다.
- **호스트 git은 읽기와 push에만 쓴다.** `git -C data/vault log`, `git -C data/vault diff`, 원격 백업용 `git -C data/vault push`만 한다. 볼트에 커밋하는 것은 앱 하나다. 호스트의 macOS git과 컨테이너의 git이 번갈아 커밋하면 한글 파일 이름이 다른 표기(NFD/NFC)로 두 번 들어갈 수 있다. 앱은 원격을 만들거나 push하지 않으므로 원격 설정은 직접 한다. 설정 화면의 "Git" 탭이 push 명령을 보여 준다.
- **상태 볼륨은 지워도 된다.** `docker compose down -v`나 `docker volume rm lab-second-brain_lsb_state`로 지우면 다음 기동 때 볼트에서 색인을 다시 만들고 볼트에는 쓰지 않는다. 대신 알림, 어시스턴트 대화 기록, 분석 실행 기록, 플러그인 신뢰 확인 기록이 사라진다.
- **슬라이드 그림과 분석 플롯은 볼트 Git에 들어가지 않는다.** 각 프로파일의 첨부 폴더 아래 `PPT_Imports/`와 `Analysis_Plots/`(내장 프로파일은 `_attachments/…`)는 원본에서 다시 만들 수 있어 Git에서 뺀다. 롤백해도 이 파일들은 남는다. 볼트마다 `.labsb/vault.yaml`의 `git.track_generated_attachments: true`로 Git에 넣을 수 있다.

## 개발

설치하는 것은 모두 저장소 안에 둔다(`.venv/`, `backend/node_tools/node_modules/`, `frontend/node_modules/`, `.cache/ms-playwright/`). 미리 있어야 하는 것은 `uv`, Node 24, git, Docker다. LibreOffice와 poppler는 로컬에 설치하지 않는다. 로컬 실행에서는 슬라이드 렌더링(`ppt_render`)이 꺼진 채 텍스트만 가져오는 것이 정상이다.

```bash
# 1) Python 환경
uv venv --python 3.11
uv pip sync backend/requirements.txt backend/requirements-dev.txt
# 2) Node 도구와 프런트엔드 (설치 스크립트를 실행하지 않는다)
npm ci --ignore-scripts --prefix backend/node_tools
npm ci --ignore-scripts --prefix frontend
# 3) 실행. 터미널 두 개를 쓰고 브라우저는 http://localhost:5173 을 연다
mkdir -p data/vault data/user_profiles data/state
LSB_DEV=1 .venv/bin/uvicorn backend.main:app --host 127.0.0.1 --port 8080 \
  --reload --reload-dir backend --reload-dir profiles --reload-dir config
npm --prefix frontend run dev
# 4) 검사
.venv/bin/ruff check . && .venv/bin/black --check .
.venv/bin/pytest backend/tests -rs
npm --prefix frontend run typecheck && npm --prefix frontend run lint && (cd frontend && npx prettier --check .)
npm --prefix frontend test && npm --prefix frontend run build
# 5) requirements*.in 을 고쳤을 때만
uv pip compile backend/requirements.in --python-version 3.11 -o backend/requirements.txt
uv pip compile backend/requirements-dev.in -c backend/requirements.txt \
  --python-version 3.11 -o backend/requirements-dev.txt
```

- 로컬 실행은 `.env` 없이 [환경 변수 전체](#환경-변수-전체)의 로컬 기본값(`./data/vault`, `./sample_raw_data`, `./sample_ppt_watch`, `./data/user_profiles`, `./data/state`, 프로파일 `computational-sim`)으로 뜬다. 키나 다른 경로를 쓰려면 `uvicorn`에 `--env-file .env`를 붙인다.
- Vite 개발 서버는 5173번 포트를 쓰고 `/api`, `/ws`, `/mcp`를 `VITE_API_PROXY_TARGET`(기본 `http://127.0.0.1:8080`)으로 넘긴다. `LSB_DEV=1`이면 `/api/docs`가 켜진다.
- 로컬에 Python과 Node 없이 개발하려면 `docker compose -f docker-compose.yml -f docker-compose.dev.yml up --build`를 쓰고 `http://localhost:5173`을 연다.
- 같은 볼트 폴더에 로컬 실행과 컨테이너를 동시에 띄우지 않는다.
- MCP stdio 서버를 로컬에서 띄우려면 `.venv/bin/python -m backend.mcp_server.server [--app-url http://127.0.0.1:8080]`이다.

### 테스트 계층

| 계층 | 실행 | 다루는 것 |
|---|---|---|
| 1a 백엔드 | `.venv/bin/pytest backend/tests -rs` | 노트 모델과 패처, 정책, `VaultWriter`, Git 스냅샷과 롤백, 색인, 프로파일 검증, 워커, API, MCP. 진짜 `git`, `knap`, 클립 브리지를 쓰고 Claude는 모의 전송이다. 네트워크는 막혀 있다 |
| 1b 프런트엔드 | `npm --prefix frontend test` | OFM 렌더링, 위키링크, 캔버스 매핑, 표, 편집기, API 클라이언트(vitest, jsdom) |
| 2 API 종단 | `.venv/bin/pytest e2e -m e2e -rs` | 빌드한 이미지를 compose로 띄워 여섯 시나리오와 패키징 검사를 키 없이 돈다 |
| 3 화면 스모크 | `.venv/bin/pytest e2e -m ui -rs` | 같은 컨테이너에 헤드리스 Chromium으로 접속해 화면을 확인하고 캡처한다. 브라우저 콘솔 오류와 CSP 위반이 0건이어야 한다 |
| 4 사람 | [`docs/manual-checklist.md`](docs/manual-checklist.md) | 자동 테스트가 보지 못하는 것(그림의 모양, 읽기 쉬움, 화면의 움직임)을 사람이 샘플 볼트로 처음 띄운 상태에서 순서대로 확인한다. 샘플의 첫 화면을 본 뒤 같은 볼트에서 ①~⑥을 본다. 선택 항목만 API 키가 필요하다 |

- 테스트는 기본값에 기대지 않고 샘플(`ACTIVE_PROFILE=computational-sim`, `sample_raw_data/`, `sample_ppt_watch/`)을 명시적으로 고정한다. 백엔드는 `backend/tests/conftest.py`의 `app_environ()`, 종단 테스트는 `e2e/compose.env`가 고정한다. 두 번째 프로파일이 필요한 테스트는 `computational-sim`의 복제본을 만들어 쓴다(백엔드는 `clone_builtin_profile()`). 샘플의 계약은 `backend/tests/test_sample_data.py`, 시드한 앱의 첫 틱은 `test_seed_first_tick.py`가 검사한다.
- `requires_soffice` 마커가 붙은 테스트는 LibreOffice가 없으면 건너뛴다. `live` 테스트는 `LSB_LIVE_CLAUDE=1`과 키가 있을 때만 실제 Claude API를 부른다.
- 백엔드에 `/api` 경로를 더하거나 이름을 바꾸면 `PYTHONPATH=. .venv/bin/python -m backend.tests.test_api_route_list`로 `backend/tests/data/api/routes.json`을 다시 만들어 함께 커밋한다.

### 종단 테스트 실행

종단 테스트는 Docker와 위 1)의 `.venv`가 있어야 한다. 테스트는 compose 프로젝트 `lsb-e2e`를 `e2e/compose.env`로 띄우고(포트 18080, 컨테이너 `lsb-e2e`, 볼트 `data/e2e/vault`, 키 없음) 끝나면 `down -v`로 내린다. 사용자의 `.env`, 볼트, 상태 볼륨은 읽지도 쓰지도 않는다. 시작할 때 `data/e2e/`를 비운다.

```bash
.venv/bin/pytest e2e -m e2e -rs
# 화면 스모크: 브라우저를 저장소 안에 한 번 받은 뒤 실행한다
PLAYWRIGHT_BROWSERS_PATH=.cache/ms-playwright .venv/bin/playwright install chromium
.venv/bin/pytest e2e -m ui -rs
```

- `LSB_E2E_KEEP=1`이면 끝난 뒤에도 컨테이너를 남긴다. 화면 캡처는 `data/e2e/shots/`에 쓴다.
- 이미지 안에서 LibreOffice 렌더링 테스트를 돌리려면 `dev` 이미지를 만든 뒤 샘플 폴더를 읽기 전용으로 붙인다. 이미지에는 시드 폴더 `sample_vault/`만 들어 있고 원본·PPT 폴더(`sample_raw_data/`, `sample_ppt_watch/`)와 `env.example`은 들어 있지 않다. 아래 명령은 `Dockerfile`의 `dev` 단계 주석, CI와 같다. 테스트 모듈이 `sample_ppt_watch` 패키지를 import하고 첫 틱 테스트가 그 덱을 렌더링하기 때문에 두 폴더를 붙인다.

```bash
docker compose -f docker-compose.yml -f docker-compose.dev.yml build app
docker run --rm --network none \
  -v "$PWD/sample_raw_data:/app/sample_raw_data:ro" \
  -v "$PWD/sample_ppt_watch:/app/sample_ppt_watch:ro" \
  -v "$PWD/env.example:/app/env.example:ro" \
  lab-second-brain-web:dev pytest backend/tests -m requires_soffice -p no:cacheprovider -rs
```

### 샘플 데이터 다시 만들기

샘플 파일은 손으로 고치지 않고 스크립트로 다시 만든다. 모두 저장소 루트에서 실행한다. 테스트가 커밋된 파일을 다시 계산해 바이트로 비교한다(`backend/tests/test_sample_data.py`).

```bash
# 덱과 시드 후보. 덱은 슬라이드 내용을 바꿀 때만 다시 만든다
.venv/bin/python -m sample_ppt_watch.make_sample_deck
# 커밋된 덱은 그대로 두고 시드 후보만 다시 쓴다
.venv/bin/python -m sample_ppt_watch.make_sample_deck --candidate-only
# 앱 코드가 만드는 시드 세 파일(문헌 가져오기 노트, SIM-261112-01의 출력 필드, 계보 캔버스)
.venv/bin/python -m sample_ppt_watch.make_seed_notes
# sample_raw_data/apoe-fh/ 의 파일. Zenodo에서 원본 약 115 MB를 받는다(네트워크 필요)
uv run --script sample_raw_data/convert_zenodo_7533587.py --downloads /path/outside/repo/md-data
```

- `.pptx`는 다시 만들 때마다 ZIP 안의 저장 시각 때문에 바이트가 달라진다. 시드 후보는 늘 디스크의 덱에서 다시 계산하므로, 덱을 다시 만들었으면 바뀐 후보 파일도 함께 커밋한다.
- 변환기는 의존성(MDAnalysis, panedr 등)을 스크립트 머리에 고정해 `uv`가 따로 만든 환경에서 돌고, 앱의 `.venv`를 쓰지 않는다. 받은 파일은 저장소 밖 폴더에 두고, 그 폴더에 이미 받은 파일이 있으면 내려받지 않고 MD5만 확인한다. 원본 GROMACS 파일(`.edr`, `.xtc`, `.tpr`)은 크기 때문에 저장소에 넣지 않는다. 파일 목록과 체크섬은 [`sample_raw_data/SOURCE.md`](sample_raw_data/SOURCE.md)에 있다.

## 문제 해결

| 증상 | 확인할 것 |
|---|---|
| `docker compose up`이 `required variable VAULT_PATH is missing a value: Set VAULT_PATH in .env (see env.example)`로 멈춘다 | `.env`가 없거나 `VAULT_PATH`가 비어 있다. `cp env.example .env`를 하고 저장소 폴더에서 다시 실행한다 |
| 마운트 원본 경로가 없다는 오류로 멈춘다(Docker Desktop에서는 `bind source path does not exist: /host_mnt/…`) | `.env`의 네 경로가 실제로 있는지 본다. 3분 시작의 `mkdir -p data/vault data/user_profiles`를 빠뜨리지 않았는지 본다. `RAW_DATA_PATH`, `PPT_WATCH_PATH`가 `_md`로 끝나면 예전 이름이므로 `_md`를 지운다 |
| 포트가 이미 쓰이고 있다 | `.env`의 `APP_PORT`를 다른 값으로 바꾸고 `docker compose up -d`를 한 뒤 `http://localhost:<APP_PORT>`를 연다. MCP HTTP 명령의 포트도 바꾼다 |
| "볼트를 쓸 수 없습니다"가 뜨거나 파일 권한 오류가 난다 | 컨테이너 사용자가 볼트 폴더를 쓸 수 있어야 한다. `.env`의 `PUID`, `PGID`를 `id -u`, `id -g`의 값으로 맞추고 `docker compose up -d`를 한다 |
| 앱 밖(Obsidian, 파일 관리자)에서 바꾼 내용이 늦게 보인다 | `.env`에 `WATCH_MODE=poll`을 넣고 `docker compose up -d`를 한다. 어느 방식이든 60초 주기 대조가 결국 찾아낸다 |
| 슬라이드 그림이 없다 | 설정 화면 "환경" 탭의 "도구"에서 "슬라이드 렌더링"이 "사용 가능"인지 본다. 로그에도 기동 때 한 줄이 남는다: `docker compose logs app \| grep capabilities`. 도구가 생긴 뒤 개요 화면의 "PPT 폴더 재스캔"으로 다시 만든다. 로컬 실행에서는 꺼져 있는 것이 정상이다 |
| 샘플 노트의 원본 파일을 찾지 못한다(개요의 "원본 경로 문제" 카드), 볼트에 없는 샘플의 덱이 가져와진다 | 샘플 볼트라면 `.env`의 `RAW_DATA_PATH`, `PPT_WATCH_PATH`가 `./sample_raw_data`, `./sample_ppt_watch`인지 본다. 예전 버전의 그래핀 샘플로 만든 볼트라면 그 원본과 덱은 저장소에서 지워졌다([예전 버전의 볼트를 쓰던 경우](#예전-버전의-볼트를-쓰던-경우)) |
| 다른 호스트 이름으로 접속하면 421이 난다 | `ALLOWED_HOSTS`에 있는 이름(기본 `localhost`, `127.0.0.1`, `[::1]`)으로만 접속할 수 있다. 컨테이너 건강 검사가 쓰므로 `127.0.0.1`은 남긴다 |
| 편입 화면에서 "Git 작업 트리에 커밋하지 않은 변경이 있습니다"가 뜬다 | 호스트에서 그 저장소를 커밋하거나 되돌린 뒤 다시 시도한다([이미 쓰던 Obsidian 볼트 편입](#이미-쓰던-obsidian-볼트-편입)) |

**`docker compose config`의 출력에는 `.env`의 API 키가 그대로 나온다.** 문제를 물을 때 이 출력을 그대로 붙여 넣거나 공유하지 않는다.

## 라이선스

이 저장소의 코드는 [MIT 라이선스](LICENSE)다. 아래의 샘플 데이터에는 MIT가 적용되지 않는다.

### 샘플 데이터의 라이선스

샘플의 원자료는 다른 사람이 공개한 데이터이고 **CC BY 4.0**으로 배포된다. 저장소의 `sample_raw_data/apoe-fh/` 파일이 이 데이터의 가공본이고, `sample_vault/`의 노트와 `sample_ppt_watch/`의 덱에 적힌 수치도 이 데이터에서 계산했다.

- **데이터**: Matti Javanainen, Tommi Kajander. Zenodo 레코드 7533587, DOI [10.5281/zenodo.7533587](https://doi.org/10.5281/zenodo.7533587)
- **논문**: Chernyaeva L. et al., "Reduced binding of apoE4 to complement factor H promotes amyloid-beta oligomerization and neuroinflammation", *EMBO Reports* 24(7): e56467 (2023), DOI [10.15252/embr.202256467](https://doi.org/10.15252/embr.202256467)
- **라이선스**: Creative Commons Attribution 4.0 International (CC BY 4.0), <https://creativecommons.org/licenses/by/4.0/>
- **바꾼 것**: 원본 `.edr`과 궤적(`.xtc` + `.tpr`)에서 열을 뽑아 반올림한 가공본이다. 런 `c36_clust5_4`, `ff14sb_clust5_4`의 에너지 파일에서 고른 열을 CSV로 바꾸고, 궤적에서 골격 RMSD와 회전 반경을 계산해 더했으며, `c36_clust5_4`의 0번 프레임을 단백질만 담은 PDB로 썼다. 연습용 `practice.csv`는 ff14SB CSV의 앞 600 프레임이다. `.mdp` 두 파일은 원본 그대로의 복사본이다. 변환기는 `sample_raw_data/convert_zenodo_7533587.py`다.
- **보증 없음**: 원저자는 이 샘플이나 그 쓰임을 보증(endorse)하지 않는다.

원본 GROMACS 파일은 저장소에 없다. 변환기로 다시 만들 수 있고, 이때 Zenodo에서 약 115 MB를 받는다([샘플 데이터 다시 만들기](#샘플-데이터-다시-만들기)). 이 데이터를 다시 배포할 때는 [`sample_raw_data/SOURCE.md`](sample_raw_data/SOURCE.md)의 영문 Attribution 블록을 그대로 함께 둔다.

### 함께 배포하는 도구

이미지와 화면 번들에 함께 들어가는 직접 의존성과 그 라이선스는 다음과 같다. 값은 설치된 패키지의 메타데이터(npm `package.json`의 `license`, Python 패키지의 `License-Expression` 또는 라이선스 분류자)에서 읽었다. 간접 의존성은 적지 않았다.

**Node 도구** (`backend/node_tools/package.json`, 이미지에 들어간다)

| 패키지 | 버전 | 라이선스 |
|---|---|---|
| `defuddle` | 0.19.13 | MIT |
| `knap` | 0.6.0 | MIT |
| `linkedom` | 0.18.15 | ISC |

**화면** (`frontend/package.json`의 `dependencies`, 빌드 결과에 묶인다)

| 패키지 | 버전 | 라이선스 |
|---|---|---|
| `@codemirror/autocomplete`, `commands`, `lang-markdown`, `lang-yaml`, `language`, `lint`, `search`, `state`, `view` | 6.x (`package.json`에 고정) | MIT |
| `@dagrejs/dagre` | 3.1.4 | MIT |
| `@lezer/highlight` | 1.2.5 | MIT |
| `@tanstack/react-query` | 5.108.5 | MIT |
| `@tanstack/react-table` | 9.3.1 | MIT |
| `@xyflow/react` | 12.12.1 | MIT |
| `cmdk` | 1.1.1 | MIT |
| `katex` | 0.19.1 | MIT |
| `knap` | 0.6.0 | MIT |
| `lucide-react` | 1.88.0 | ISC |
| `pele` | 1.13.0 | MIT |
| `react`, `react-dom` | 19.3.1 | MIT |
| `react-markdown` | 10.1.0 | MIT |
| `react-router` | 8.5.3 | MIT |
| `rehype-raw` | 7.0.0 | MIT |
| `rehype-sanitize` | 6.0.0 | MIT |
| `remark-frontmatter` | 5.0.0 | MIT |
| `remark-gfm` | 4.0.1 | MIT |
| `remark-math` | 6.0.0 | MIT |
| `unist-util-visit-parents` | 6.1.0 | MIT |

화면의 개발 도구(`devDependencies`)는 빌드 결과에 들어가지 않는다. `typescript` 6.0.3이 Apache-2.0이고 나머지(Vite, Vitest, ESLint, Prettier, Tailwind CSS, Testing Library 등)는 MIT다.

**Python** (`backend/requirements.in`, 이미지의 `/opt/venv`에 들어간다)

| 패키지 | 버전 | 라이선스 |
|---|---|---|
| `fastapi` | 0.165.2 | MIT |
| `uvicorn` | 0.55.0 | BSD-3-Clause |
| `pydantic` | 2.14.4 | MIT |
| `pydantic-settings` | 2.16.4 | MIT |
| `watchdog` | 7.1.1 | Apache-2.0 |
| `pyyaml` | 6.0.4 | MIT |
| `python-pptx` | 1.0.2 | MIT |
| `numpy` | 2.4.6 | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| `scipy` | 1.17.1 | BSD (분류자 `License :: OSI Approved :: BSD License`) |
| `matplotlib` | 3.11.2 | matplotlib 라이선스 (분류자 `License :: OSI Approved :: Python Software Foundation License`) |
| `anthropic` | 2.17.0 | Apache-2.0 |
| `mcp` | 2.3.0 | MIT |
| `httpx2` | 2.18.0 | BSD-3-Clause |
| `python-multipart` | 0.0.34 | Apache-2.0 |
| `jsonschema` | 4.26.0 | MIT |
| `tzdata` | 2026.6 | Apache-2.0 |

개발과 테스트에만 쓰는 `backend/requirements-dev.in`의 패키지는 `pytest` 9.2.0(MIT), `ruff` 0.17.6(MIT), `black` 26.12.0(MIT), `playwright` 1.65.3(Apache-2.0), `pytest-playwright` 0.10.0(Apache-2.0)이고 `dev` 이미지에만 들어간다.

이미지에는 Debian 패키지(`git`, `tini`, `tzdata`, `libreoffice-impress-nogui`, `poppler-utils`, `fontconfig`, `fonts-noto-cjk`, `fonts-liberation`, `fonts-crosextra-carlito`, `fonts-crosextra-caladea`)와 Node 24 실행 파일도 들어간다. 이들의 라이선스는 각 배포처의 표기를 따르며 이 표에는 적지 않았다. obsidian-headless는 이미지에 넣지 않는다.

## 발표 리허설

발표용 볼트를 켜지 않고 그 복사본으로 시연 순서를 한 번 돌려 본다. 발표용 볼트에서 직접 리허설하면 그때 만든 AI 연결 후보 때문에 무대에서 "추천 실행"을 눌러도 새 후보가 0건이 될 수 있다.

전제: 발표용 볼트 `data/vault-talk`를 키 없이 한 번 띄워 준비해 두었다. 이렇게 하면 PPT 가져오기와 시드 런 분석은 끝나 있고, 덱 내용이 같아서 다시 띄워도 Track B가 저절로 돌지 않는다.

```bash
mkdir -p data/vault-talk
ANTHROPIC_API_KEY= VAULT_PATH=./data/vault-talk LSB_CONTAINER_NAME=lsb-talk \
  docker compose -p lsb-talk up -d --build --wait
# 개요에 "분석 대기 0, 승인 대기 1"이 보이면
docker compose -p lsb-talk down        # -v 없이
```

**0. 발표용 컨테이너가 꺼져 있는지 확인**

```bash
docker compose -p lsb-talk ps          # 비어 있어야 한다. 켜져 있으면 docker compose -p lsb-talk down (-v 없이)
```

**1. 복사본 만들기**

```bash
cp -a data/vault-talk data/vault-rehearsal
```

**2. 띄우기 (키를 켠 채, 무대와 같은 방식)**

```bash
time VAULT_PATH=./data/vault-rehearsal LSB_CONTAINER_NAME=lsb-rehearsal \
  docker compose -p lsb-rehearsal up -d --build --wait
```

복사본은 PPT를 이미 가져온 볼트라서, 새 상태 볼륨으로 띄워도 덱을 "같은 내용"으로 보고 Track B를 다시 돌리지 않는다. http://localhost:8080 의 승인 화면에서 대기가 1건(샘플 후보)이고 "추천 실행"이 켜져 있는지 본다.

**3. 무대 순서대로 따라 하기**

| 단계 | 할 일 | 확인할 것 |
|---|---|---|
| ① | 작업 공간 → 프로젝트 노트 "apoE2–FH 복합체 안정성" | 오른쪽 패널 |
| ③ | ⌘K → 새 시뮬레이션 런: 입력 `INP-261110-02`, 종류 `md`(반드시 고른다), 데이터 경로 `apoe-fh/practice.csv`, 관측량 `potential_kJmol` → 만들기 | 이름 `SIM-<오늘>-01` |
| ④ | 표 → 시뮬레이션 런 → 새 런의 "분석 실행" | 결과 서랍의 값 13개와 그래프 |
| ⑤ | 같은 표에서 "열" 버튼으로 비교 열 고르기 | 세 런 비교 |
| ⑧ | 승인 → "추천 실행" → LabMeeting-261118 → 실행(누른 시각을 적는다), 이어서 PPT 가져오기 노트 열기 | — |
| ⑨ | 승인 화면으로 돌아가기 | 새 AI 후보가 나오기까지의 시간과 건수, 이유가 "샘플 데이터:"로 시작하지 않는지 |
| ⑨ | AI 후보의 근거 문장 확인 → 승인 → 대상 개념 노트의 관련 PPT 슬라이드 패널 | 승인한 연결이 패널에 보이는지 |
| ⑩ | 개요 → ③ 런의 `[agent] analyze SIM-…` → 롤백… → 롤백 | 표에서 그 런의 값이 비는지 |
| (선택) | 어시스턴트에 질문 하나 | 답변과 인용 |

AI 호출은 "추천 실행" 1번과 어시스턴트 질문 1번이다(합쳐서 몇 센트 이하). AI 후보가 0건이면 무대에서는 샘플 후보를 승인하는 장면으로 진행한다. 승인을 되돌릴 때는 롤백이 아니라 승인 화면의 "연결 해제"를 쓴다.

**4. 끝내고 원상태로 돌리기**

```bash
docker compose -p lsb-rehearsal down -v   # 리허설 컨테이너와 리허설 전용 볼륨 lsb-rehearsal_lsb_state만 지운다
mv data/vault-rehearsal ~/.Trash/         # 복사본 볼트는 휴지통으로 (되살릴 수 있다)
```

발표용 볼륨 `lsb-talk_lsb_state`와 기본 볼륨 `lab-second-brain_lsb_state`는 건드리지 않는다.

**5. 발표용 볼트가 그대로인지 확인**

```bash
git -C data/vault-talk status --short     # 출력이 없어야 한다
git -C data/vault-talk log --oneline -3   # 마지막 커밋이 준비 때의 것(analyze SIM-261112-02 등)
```

무대에서는 키를 켠 채 발표용 볼트를 띄운다. 리허설에서 이미지를 빌드했으므로 빌드는 캐시로 끝난다.

```bash
VAULT_PATH=./data/vault-talk LSB_CONTAINER_NAME=lsb-talk docker compose -p lsb-talk up -d --build --wait
```
