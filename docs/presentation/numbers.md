# 발표에 쓰는 숫자

발표 덱에 들어가는 숫자를 모두 이 파일에 모았다. 각 숫자에는 잰 값, 단위, 잰 방법(명령이나 테스트), 잰 때가 붙어 있다. 번호 N-01~N-11은 명세 `07-packaging-testing.md` 10.6의 번호이고, N-12는 `outline.md`의 자리표시 `{{review_fixed}}`를 위해 새로 붙였다. 덱의 출처 줄은 이 번호를 가리킨다. 여기 없는 숫자, 그리고 "(최종 실행에서 기입)"으로 남은 숫자는 덱에 쓰지 않는다.

## 측정 조건

- **앱 저장소**: 브랜치 `step-5-docker`, 커밋 `a07730b`. 이 파일을 넣은 문서 커밋은 코드를 바꾸지 않는다.
- **기계**: Apple M2(arm64), macOS 27.2.1, Docker Desktop(엔진 29.9.3), Compose 5.7.0.
- **날짜**: 2026-12-07(KST). 시각은 표의 "잰 때" 열에 적었다.
- **조건**: API 키는 비웠다(`ANTHROPIC_API_KEY=`). 컨테이너는 종단 테스트와 같은 방식으로 띄웠다. 프로젝트 `lsb-e2e`, `e2e/compose.env`, 포트 18080, 볼트는 `data/e2e/vault`이고 첫 기동마다 빈 볼트에서 시드를 복사한다.
- **반복**: 시간은 매번 조금씩 달라서, 같은 측정을 두 번(09:35~09:40, 09:41~09:45) 세 회씩 모두 여섯 번 했다. 표의 시간 값은 여섯 번의 중앙값이고, 각 회의 값은 부록에 있다. 개수 값(노트 수, 슬라이드 수 등)은 여섯 번 모두 같았다.
- **다시 재기**: 스크립트 `e2e/measure_numbers.py`(아래 M3)로 다시 잰다. 결과 JSON은 `--out`으로 준 경로에 쓴다. 이번 결과 파일은 작업용 임시 폴더에 두었으므로, 남겨야 하는 값은 모두 이 파일의 부록에 옮겼다.

## 숫자 표

"덱에 쓸 값"은 슬라이드에 그대로 옮길 수 있게 반올림한 값이다. "잰 방법"의 M1~M6은 다음 절의 명령이다.

| 번호 | 자리표시 | 숫자 | 덱에 쓸 값 | 잰 값(단위) | 잰 방법 | 잰 때 | 슬라이드 |
|---|---|---|---|---|---|---|---|
| — | `{{발표자}}` | 발표자 이름 | 사용자가 정한다 | 재는 값이 아니다 | — | — | 1 |
| — | `{{날짜}}` | 발표 날짜 | 사용자가 정한다 | 재는 값이 아니다 | — | — | 1 |
| N-01 | `{{backend_tests}}` | 백엔드 테스트의 통과 수/전체 수 | (최종 실행에서 기입) | (최종 실행에서 기입) | M6: `.venv/bin/pytest backend/tests -rs`의 마지막 줄 | — | 20 |
| N-02 | `{{frontend_tests}}` | 프런트엔드 테스트의 통과 수 | (최종 실행에서 기입) | (최종 실행에서 기입) | M6: `npm --prefix frontend test`의 요약 줄 | — | 20 |
| N-03 | `{{e2e_tests}}` | API 종단 테스트의 통과 수 | 65건 모두 통과 | 65 passed / 65(건), 86.3 s | M1 | 2026-12-07 09:31~09:32 | 20 |
| N-03 | `{{ui_tests}}` | 화면 스모크 테스트의 통과 수 | 14건 중 12건 통과, 2건은 알려진 결함 | 12 passed, 2 xfailed / 14(건), 108.3 s | M2 | 2026-12-07 09:33~09:35 | 20 |
| N-04 | `{{vectors_passed}}` | 적합성 사례의 통과 수 | OFM 77건, 캔버스 56건 모두 통과 | pytest 쪽 133/133(건): OFM 77/77, 캔버스 유효 22/22(검증과 왕복), 무효 34/34. 공식 샘플의 바이트 동일 왕복 1/1. vitest 쪽(OFM 59건과 캔버스 사례)은 (최종 실행에서 기입) | M4 | 2026-12-07 09:47 | 7, 20 |
| N-05 | `{{image_size}}` | 배포 이미지 크기 | arm64 1.9 GB(압축 482 MB). amd64는 (최종 실행에서 기입) | arm64: 1,896,719,786 B = 1.90 GB(`.Size`). `docker image ls`의 압축 크기 482 MB. amd64: (최종 실행에서 기입, CI 빌드) | M5 | 2026-12-07 09:41 | 6 |
| N-06 | `{{startup_time}}` | 시작부터 준비(healthy)까지 | 약 3초 | `docker compose up -d --wait` 2.8 s(중앙값, 6회 2.7~6.1 s). 빈 볼트에 시드를 복사하는 첫 기동 기준이다. 이미 있는 볼트로 다시 띄워도 2.8 s(6회 2.8~4.8 s) | M3 | 2026-12-07 09:35~09:45 | 6 |
| N-07 | `{{sample_note_count}}` | 안정 대기 뒤 샘플 볼트의 노트 수 | 노트 40개 | `.md` 40개(시드 37개, 워커가 만든 3개)와 `.canvas` 1개 | M3 | 2026-12-07 09:35~09:45 | 8 |
| N-07 | `{{reindex_time}}` | 색인을 처음부터 다시 만드는 데 걸린 시간 | 약 2초 | 2.2 s(중앙값, 6회 1.9~4.7 s). 상태 볼륨을 지우고 `up`을 시작한 때부터 `GET /api/status`가 `index: ready`를 처음 답할 때까지. 컨테이너 기동 시간이 포함돼 있다 | M3 | 2026-12-07 09:35~09:45 | 8 |
| N-08 | `{{deck_slides}}` | 샘플 덱의 슬라이드 수 | 6장 | 6장(숨김 슬라이드 1장 포함). 가져오기 노트의 `slide_count`, PNG `slide-01.png`~`slide-06.png` | M3, M1(③) | 2026-12-07 09:35~09:45 | 14 |
| N-08 | `{{tracka_links}}` | 승인 전 Track A 연결 수 | 2건 | 2건: `Raman 2D band`(`explicit_link`), `@seo2025moire`(`direct_quote`). 지식 노트의 `link_count`와 본문의 `## Slide` 절 | M3, M1(③) | 2026-12-07 09:35~09:45 | 15 |
| N-08 | `{{pending_candidates}}` | 대기 후보 수 | 1건 | 1건(시드 후보 `Magic angle`). `GET /api/approvals?decision=pending`의 항목 수와 `counts.pending` | M3, M1(③) | 2026-12-07 09:35~09:45 | 15 |
| N-08 | `{{settle_time}}` | 첫 기동부터 안정 대기가 끝날 때까지 | 약 1분 6초 | `up` 시작부터 66.4 s(중앙값, 6회 65.9~70.2 s). 종단 테스트 픽스처처럼 `up --wait`가 끝난 뒤부터 재면 63.2 s(6회 63.0~67.2 s). 대부분은 시드 Raman 2건이 둘째 틱(기동 뒤 약 60초)에 분석되기를 기다리는 시간이다 | M3 | 2026-12-07 09:35~09:45 | 14 |
| N-09 | `{{analysis_time}}` | 측정 분석 1건의 소요 시간 | 약 1.5초 | `last_run.duration_ms` 1,522 ms(중앙값, 새 Raman 노트 6회 1,398~2,369 ms). `POST /api/measurements/run`에서 작업이 끝날 때까지는 2.0 s(6회 2.0~3.6 s). 시드 노트의 자동 분석은 1,408~3,128 ms | M3 | 2026-12-07 09:35~09:45 | 13 |
| N-09 | `{{analysis_fields}}` | 분석 1건이 채운 필드 수 | 3개 | 3개(`peak_position`, `peak_width`, `intensity_ratio`). `GET /api/measurements/result`의 `fields` 가운데 값이 있는 것. 그 밖에 `status`, `quality`가 바뀐다 | M3, M1(④) | 2026-12-07 09:35~09:45 | 13 |
| N-10 | `{{rollback_files}}` | 롤백 한 번이 되돌린 파일 수 | 1개 | 1개. `POST /api/git/rollback` 응답의 `reverted` 길이이고, 미리보기의 `reverted`도 1개다 | M3, M1(⑥) | 2026-12-07 09:35~09:45 | 17 |
| N-10 | `{{rollback_time}}` | 롤백 요청에 걸린 시간 | 약 0.1초 | 0.13 s(중앙값, 6회 0.11~0.80 s). 요청을 보내고 응답을 받을 때까지 | M3 | 2026-12-07 09:35~09:45 | 17 |
| N-11 | `{{first_screen_time}}` | 새로 받은 폴더에서 첫 화면까지 | (최종 실행에서 기입) | 임시 값 6.8 s(1회): 빌드 캐시가 있는 상태에서 `git clone`부터 개요 화면의 제목이 뜰 때까지. README의 3분 시작은 Step 6에서 쓰므로, 최종 값은 그 절차를 그대로 따라 해서 잰다. 빌드 캐시가 없을 때는 이미지 빌드만 약 76 s 걸렸다(2026-12-06, docker-build.md 1장) | M3(`--first-screen`), 최종 값은 README 절차 | 2026-12-07 09:45 | 21 |
| N-12 | `{{review_fixed}}` | 코드 검토에서 확인된 문제 수와 고친 수 | Step 2 검토 20건 중 20건 고침(확인 필요). Step 3 검토 20건 중 (최종 실행에서 기입) | Step 2: 확인된 문제 20건(높음 4, 중간 5, 낮음 11). 고친 수 20건(확인 필요). Step 3: 확인된 문제 20건(높음 1, 중간 11, 낮음 8). 고친 수 (최종 실행에서 기입) | 아래 "검토 수치" | 2026-12-07 | 20(발표자 노트) |

## 측정 방법

모든 명령은 저장소 루트에서 실행한다. `.venv`는 저장소 루트의 uv 환경이다. Playwright의 Chromium이 다른 곳에 있으면 `PLAYWRIGHT_BROWSERS_PATH`로 그 위치를 알려 준다. 기본 위치는 `<저장소>/.cache/ms-playwright`다.

- **M1, API 종단 테스트**: 결과 줄은 `65 passed, 14 deselected in 86.31s`, 종료 코드 0이었다.

  ```bash
  ANTHROPIC_API_KEY= .venv/bin/pytest e2e -m e2e -p no:cacheprovider -q -rs
  ```

- **M2, 화면 스모크 테스트**: 결과 줄은 `12 passed, 65 deselected, 2 xfailed in 108.25s`, 종료 코드 0이었다. xfail 2건은 엄격한(strict) xfail로 적어 둔 앱 결함이다. 하나는 빠른 생성 창이 이름 토큰이 빈 채로 미리보기를 요청해 422가 나는 것이고, 다른 하나는 롤백이 성공한 뒤 창이 자기 미리보기를 다시 불러와 409가 나는 것이다(`.research/spec-review/wave-5.md` T5.3). 결함이 고쳐지면 xfail이 통과(XPASS)로 바뀌어 실패하므로 그때 이 숫자를 다시 잰다.

  ```bash
  ANTHROPIC_API_KEY= .venv/bin/pytest e2e -m ui -p no:cacheprovider -q -rsx
  ```

- **M3, 측정 스크립트 `e2e/measure_numbers.py`**: 종단 테스트의 compose 프로젝트(`lsb-e2e`)와 `data/e2e/`를 쓰므로 `pytest e2e`와 동시에 돌리지 않는다. 한 회는 다음 순서로 돈다. 끝나면 `down -v`로 컨테이너와 상태 볼륨을 지운다.
  1. 빈 볼트로 `docker compose up -d --wait`를 시작하고, 끝날 때까지 0.1초마다 `/api/status`를 묻는다(N-06, 첫 색인 시각).
  2. 07 5.4의 안정 대기를 한다(N-08 `settle_time`).
  3. 호스트 볼트의 `.md`, `.canvas`와 가져오기 노트, 지식 노트, 대기 후보를 센다(N-07, N-08).
  4. 새 Raman 측정 노트를 `POST /api/templates/render`로 만들고 `POST /api/measurements/run`으로 분석한다(N-09).
  5. 그 배치를 미리보기한 뒤 `POST /api/git/rollback`한다(N-10).
  6. `down -v`로 상태 볼륨을 지우고 다시 `up -d --wait`하며 `index: ready`까지 잰다(N-07 `reindex_time`).

  `--first-screen <빈 폴더>`를 주면 커밋된 `HEAD`를 그 폴더에 `git clone`한다. 그다음 `env.example`을 `data/compose.env`로 옮겨 적고(포트 18081, 프로젝트 `lsb-smoke`) `up -d --build --wait`를 한 뒤, 헤드리스 Chromium(ko-KR, 1600×900)으로 개요 화면의 제목 "개요"가 보일 때까지 잰다(N-11 임시 값). 이 과정은 `.env`를 만들지 않는다. 테스트는 `e2e/test_measure_numbers.py`에 있다(순수 함수만 다루고 컨테이너가 필요 없다).

  ```bash
  ANTHROPIC_API_KEY= .venv/bin/python -m e2e.measure_numbers --runs 3 \
    --out /tmp/lsb-numbers.json --first-screen /tmp/lsb-first-screen
  ```

- **M4, 적합성 벡터(pytest 쪽)**: 226 passed, 종료 코드 0이었다. 벡터 사례마다 테스트가 하나씩 매개변수화돼 있으므로, `-rA`의 `PASSED` 줄을 테스트 함수별로 세었다. OFM은 `wikilink` 25, `embed_size` 6, `pdf_params` 3, `callout` 28, `tag` 9, `block_id` 6으로 모두 77이다. 캔버스는 `test_valid_case_has_no_violations` 22, `test_valid_case_round_trips_through_dumps_and_loads` 22, `test_invalid_case_has_schema_violation` 34, `test_dumps_official_sample_byte_identical` 1이다. vitest 쪽은 M6에서 함께 센다.

  ```bash
  .venv/bin/pytest backend/tests/test_ofm_vectors.py backend/tests/test_jsoncanvas.py \
    -p no:cacheprovider -q -rA
  ```

- **M5, 이미지 크기**: 07 10.6의 명령이다. 이 엔진(containerd 이미지 저장소)에서 `.Size`는 `docker image ls`의 디스크 크기(1.9 GB)와 같다. 압축 크기(482 MB)는 `docker image ls`의 CONTENT SIZE 열이다. 풀린 층의 합 약 1.41 GB는 2026-12-06의 첫 빌드에서 잰 값이다(07 4.1).

  ```bash
  docker image inspect -f '{{.Size}} {{.Architecture}}' lab-second-brain-web:local
  docker image ls lab-second-brain-web
  ```

- **M6, 최종 실행에서 잴 것**: 백엔드와 프런트엔드 테스트 수는 이 작업 트리에서 재지 않았다(Node 패키지가 없고 전체 백엔드 테스트는 최종 통합 트리에서 돈다). 최종 실행에서 다음 명령의 마지막 줄을 옮긴다. 참고로 T5.1이 같은 브랜치의 dev 이미지 안에서 돌린 전체 백엔드 테스트는 `4375 passed, 1 skipped`(2026-12-07)였고, 프런트엔드는 wave 4C1에서 92개 파일 622건이 통과했다. 이 두 값은 최종 값이 아니다.

  ```bash
  .venv/bin/pytest backend/tests -rs
  npm --prefix frontend test
  ```

## 검토 수치 (N-12)

- **Step 2 검토**(`.research/spec-review/review-step2.md`)
  - 확인된 문제는 20건이다(높음 4, 중간 5, 낮음 11).
  - wave 3B의 수정 카드 R1~R3이 20건을 모두 맡았다(`wave-3B.md` 2장).
  - 검토가 이름을 댄 테스트 38개가 이 작업 트리의 `backend/tests`에 모두 있다(검토 본문에 나오는 `test_api_system`은 파일 이름이라 셈에서 뺐다).
  - 고친 수 20은 최종 실행의 전체 테스트가 통과하면 확정한다.
- **Step 3 검토**(`review-step3.md`)
  - 확인된 문제는 20건이다(높음 1, 중간 11, 낮음 8).
  - 수정(wave 3D의 F1~F7, wave 3E)은 다른 브랜치에서 마무리 중이다. 검토가 이름을 댄 테스트 60개 가운데 이 트리에 있는 것은 3개뿐이다.
  - 고친 수는 그 브랜치가 합쳐진 뒤 최종 실행에서 적는다.
- `outline.md` 20번 슬라이드의 발표자 노트는 "확인된 문제 20건 중"이라고 적고 있다. 검토가 두 번이었으므로 덱에는 "두 번의 검토에서 확인된 40건 중 n건"처럼 적는 것이 맞다.

## 부록: 회별 측정값

시간은 초, 분석은 밀리초다. "기동"은 빈 볼트에서 `up -d --wait`가 걸린 시간, "첫 색인"과 "재색인"은 `up` 시작부터 `index: ready`까지, "안정(뒤)"는 `up`이 끝난 뒤부터, "안정(전체)"는 `up` 시작부터 안정 대기가 끝날 때까지다. 노트 수, 슬라이드 수, Track A 연결 수, 대기 후보 수, 채운 필드 수, 되돌린 파일 수는 여섯 회 모두 40, 6, 2, 1, 3, 1이었다.

| 회 | 시작 | 기동 | 첫 색인 | 안정(뒤) | 안정(전체) | 재기동 | 재색인 | 시드 분석 2건 | 새 분석 | 작업 전체 | 롤백 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1-1 | 09:35:08 | 2.86 | 2.32 | 63.1 | 66.0 | 2.78 | 2.14 | 1582, 1408 | 1425 | 2.05 | 0.121 |
| 1-2 | 09:36:21 | 2.81 | 2.29 | 63.0 | 65.9 | 2.77 | 2.13 | 1541, 1414 | 1481 | 2.04 | 0.127 |
| 1-3 | 09:37:33 | 2.80 | 2.17 | 63.0 | 65.9 | 2.81 | 1.94 | 1505, 1431 | 1398 | 2.04 | 0.125 |
| 2-1 | 09:41:28 | 2.74 | 2.53 | 63.9 | 66.8 | 2.78 | 2.25 | 1701, 1572 | 1562 | 2.03 | 0.111 |
| 2-2 | 09:42:40 | 2.82 | 2.62 | 67.2 | 70.2 | 4.82 | 4.71 | 3128, 2552 | 2369 | 3.63 | 0.804 |
| 2-3 | 09:44:02 | 6.13 | 5.61 | 63.2 | 69.4 | 2.80 | 2.36 | 1810, 1678 | 1620 | 2.05 | 0.132 |

- 첫째 묶음(1-1~1-3)은 마지막의 첫 화면 측정에서 브라우저 언어를 정하지 않아 멈췄다. 영어 화면의 제목을 기다렸기 때문이다. 세 회의 값은 모두 끝난 뒤에 저장돼 있어 그대로 쓴다.
- 둘째 묶음(2-1~2-3)과 첫 화면 측정은 스크립트를 고친 뒤 한 번에 돌았다(종료 코드 0).
- 2-2와 2-3의 느린 값(4~6 s)은 그 회에만 나타났다. 다른 작업이 기계를 쓰고 있었던 것으로 보이고, 원인은 확인하지 않았다.
- 첫 화면(N-11 임시 값, 09:45):
  - `git clone`과 환경 파일 준비: 0.16 s
  - 캐시를 쓰는 `up -d --build --wait`: 5.55 s
  - 개요 제목이 보일 때까지: 6.8 s
