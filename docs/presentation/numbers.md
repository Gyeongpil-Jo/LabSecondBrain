# 발표에 쓰는 숫자

발표 덱에 들어가는 숫자를 모두 이 파일에 모았다. 각 숫자에는 잰 값, 단위, 잰 방법(명령이나 테스트), 잰 때가 붙어 있다. 번호 N-01~N-11은 명세 `07-packaging-testing.md` 10.6의 번호이고, N-12는 `outline.md`의 자리표시 `{{review_fixed}}`를 위해 새로 붙였다. 덱의 출처 줄은 이 번호를 가리킨다. 여기 없는 숫자는 덱에 쓰지 않는다.

## 측정 조건

- **앱 저장소**: 브랜치 `step-5-docker`, 커밋 `be9f9cf`(main의 Step 3, Step 4와 마지막 수정 wave 7을 합친 커밋). 잴 때 작업 트리에는 종단 테스트 두 파일(`e2e/test_ui_smoke.py`, `e2e/test_api_05_lineage_canvas.py`)의 수정만 커밋 전이었다. 앱 코드와 이미지에 들어가는 파일은 `be9f9cf` 그대로다. 이 파일과 캡처를 넣은 문서 커밋은 코드를 바꾸지 않는다. 시간과 크기(N-05~N-11)는 `be9f9cf`에서 잰 값이다. 테스트 수(N-01~N-04)는 모든 브랜치를 합친 최종 커밋 `f7ddb2b`에서 다시 돌려 확인했다(2026-12-07 10:43~11:20: 백엔드 4,689건, 프런트엔드 677건, 종단 65건, 화면 스모크 14건, 이미지 안 4,691건). `be9f9cf`와 `f7ddb2b` 사이에 앱 코드 변경은 없다. 바뀐 것은 테스트 세 파일(백엔드 `test_frontend_index_html.py`, 종단 `e2e/test_ui_smoke.py`와 `e2e/test_api_05_lineage_canvas.py`), CI 설정, 문서다(`git diff --stat be9f9cf f7ddb2b`).
- **기계**: Apple M2(arm64), macOS 27.2.1, Docker Desktop(엔진 29.9.3), Compose 5.7.0.
- **날짜**: 2026-12-07(KST) 10:15~10:39. 시각은 표의 "잰 때" 열에 적었다.
- **조건**: API 키는 비웠다(`ANTHROPIC_API_KEY=`). 컨테이너는 종단 테스트와 같은 방식으로 띄웠다. 프로젝트 `lsb-e2e`, `e2e/compose.env`, 포트 18080, 볼트는 `data/e2e/vault`이고 첫 기동마다 빈 볼트에서 시드를 복사한다.
- **이미지**: 측정 전에 이 트리에서 두 이미지를 다시 빌드했다(아래 M5). apt, pip, npm 설치 층은 캐시에서 왔고, 코드 복사와 프런트엔드 빌드 층만 새로 만들었다.
- **반복**: 측정 스크립트는 세 회를 돌았다(10:34~10:38). 표의 시간 값은 세 회의 중앙값이고, 각 회의 값은 부록에 있다. 개수 값(노트 수, 슬라이드 수 등)은 세 회 모두 같았다.
- **샘플 세트**: 잴 때 기본 샘플은 그래핀 세트 `tbg`였다. N-11(첫 화면)은 그때의 `env.example`(`tbg`)을 그대로 써서 쟀으므로, 기본값이 단백질 MD 세트 `md`로 바뀐 지금(브랜치 `md-sample`) 같은 절차로 재면 시드 복사와 첫 틱의 내용이 달라 값이 다를 수 있다. 다시 재지 않았다. N-08처럼 `e2e/compose.env`로 잰 값은 그 파일이 `tbg`를 고정하므로 이 변경과 무관하다.
- **다시 재기**: 스크립트 `e2e/measure_numbers.py`(아래 M3)로 다시 잰다. 결과 JSON은 `--out`으로 준 경로에 쓴다. 이번 결과 파일은 작업용 임시 폴더에 두었으므로, 남겨야 하는 값은 모두 이 파일의 부록에 옮겼다.

## 숫자 표

"덱에 쓸 값"은 슬라이드에 그대로 옮길 수 있게 반올림한 값이다. "잰 방법"의 M1~M7은 다음 절의 명령이다.

| 번호 | 자리표시 | 숫자 | 덱에 쓸 값 | 잰 값(단위) | 잰 방법 | 잰 때 | 슬라이드 |
|---|---|---|---|---|---|---|---|
| — | `{{발표자}}` | 발표자 이름 | 사용자가 정한다 | 재는 값이 아니다 | — | — | 1 |
| — | `{{날짜}}` | 발표 날짜 | 사용자가 정한다 | 재는 값이 아니다 | — | — | 1 |
| N-01 | `{{backend_tests}}` | 백엔드 테스트의 통과 수/전체 수 | 4,691건 통과, 실패 0 | 이미지 안(최종 커밋 `f7ddb2b`, 마운트 셋): 4,691 passed, 5 skipped / 4,696(건), 417 s. 건너뛴 5건은 실호출 Claude 4건(키 필요)과 대소문자를 구분하는 임시 파일 시스템 1건이다. 호스트(같은 커밋): 4,689 passed, 8 skipped / 4,697(건), 881 s. 건너뛴 8건은 실호출 4, 파일 시스템 1, LibreOffice가 필요한 3건이고, 이 3건은 이미지 안에서 통과한다(3 passed, 0 skipped) | M6 | 2026-12-07 10:43~11:20(`f7ddb2b`) | 20 |
| N-02 | `{{frontend_tests}}` | 프런트엔드 테스트의 통과 수 | 677건 통과(파일 94개) | 요약 줄 `Test Files 94 passed (94)`, `Tests 677 passed \| 2 expected fail (679)`, 19.5 s. expected fail 2건은 테스트 도구가 경로 목록에 없는 요청을 잡아내는지 보는 `it.fails` 사례다(`src/test/api.test.ts`) | M7 | 2026-12-07 10:16 | 20 |
| N-03 | `{{e2e_tests}}` | API 종단 테스트의 통과 수 | 65건 모두 통과 | 65 passed / 65(건), 0 skipped, 0 xfail, 85.3 s | M1 | 2026-12-07 10:31~10:32 | 20 |
| N-03 | `{{ui_tests}}` | 화면 스모크 테스트의 통과 수 | 14건 모두 통과 | 14 passed / 14(건), 0 skipped, 0 xfail, 106.8 s | M2 | 2026-12-07 10:32~10:34 | 20 |
| N-04 | `{{vectors_passed}}` | 적합성 사례의 통과 수 | OFM 77건, 캔버스 56건 모두 통과 | pytest 쪽 133/133(건): OFM 77/77, 캔버스 유효 22/22(검증과 왕복), 무효 34/34. 공식 샘플의 바이트 동일 왕복 1/1. vitest 쪽은 같은 파일을 읽는 테스트 3건이 모두 통과했다: OFM 1건이 59사례(위키링크 25, 임베드 크기 6, 콜아웃 28), 캔버스 2건이 유효 22사례와 공식 샘플 1개, 무효 34사례 가운데 문서 모양인 31사례를 왕복한다 | M4 | 2026-12-07 10:39(pytest), 10:16(vitest) | 7, 20 |
| N-05 | `{{image_size}}` | 배포 이미지 크기 | 1.9 GB(arm64) | arm64: 1,897,063,757 B = 1.90 GB(`.Size`). `docker image ls`의 압축 크기(CONTENT SIZE) 482 MB. amd64는 이 기계에서 재지 않았다. amd64 이미지는 CI의 docker 작업이 빌드한다 | M5 | 2026-12-07 10:34 | 6 |
| N-06 | `{{startup_time}}` | 시작부터 준비(healthy)까지 | 약 3초 | `docker compose up -d --wait` 2.81 s(중앙값, 3회 2.81~2.83 s). 빈 볼트에 시드를 복사하는 첫 기동 기준이다. 상태 볼륨 없이 다시 띄워도 2.79 s(3회 2.78~2.82 s) | M3 | 2026-12-07 10:34~10:38 | 6 |
| N-07 | `{{sample_note_count}}` | 안정 대기 뒤 샘플 볼트의 노트 수 | 노트 40개 | `.md` 40개(시드 37개, 워커가 만든 3개)와 `.canvas` 1개 | M3 | 2026-12-07 10:34~10:38 | 8 |
| N-07 | `{{reindex_time}}` | 색인을 처음부터 다시 만드는 데 걸린 시간 | 약 2초 | 2.05 s(중앙값, 3회 2.05~2.08 s). 상태 볼륨을 지우고 `up`을 시작한 때부터 `GET /api/status`가 `index: ready`를 처음 답할 때까지. 컨테이너 기동 시간이 포함돼 있다 | M3 | 2026-12-07 10:34~10:38 | 8 |
| N-08 | `{{deck_slides}}` | 샘플 덱의 슬라이드 수 | 6장 | 6장(숨김 슬라이드 1장 포함). 가져오기 노트의 `slide_count`, PNG `slide-01.png`~`slide-06.png` | M3, M1(③) | 2026-12-07 10:34~10:38 | 14 |
| N-08 | `{{tracka_links}}` | 승인 전 Track A 연결 수 | 2건 | 2건: `Raman 2D band`(`explicit_link`), `@seo2025moire`(`direct_quote`). 지식 노트의 `link_count`와 본문의 `## Slide` 절 | M3, M1(③) | 2026-12-07 10:34~10:38 | 15 |
| N-08 | `{{pending_candidates}}` | 대기 후보 수 | 1건 | 1건(시드 후보 `Magic angle`). `GET /api/approvals?decision=pending`의 항목 수와 `counts.pending` | M3, M1(③) | 2026-12-07 10:34~10:38 | 15 |
| N-08 | `{{settle_time}}` | 첫 기동부터 안정 대기가 끝날 때까지 | 약 1분 5초 | `up` 시작부터 64.8 s(중앙값, 3회 64.8~64.9 s). 종단 테스트 픽스처처럼 `up --wait`가 끝난 뒤부터 재면 61.9 s(3회 61.9~62.0 s). 대부분은 시드 Raman 2건이 둘째 틱(기동 뒤 약 60초)에 분석되기를 기다리는 시간이다 | M3 | 2026-12-07 10:34~10:38 | 14 |
| N-09 | `{{analysis_time}}` | 측정 분석 1건의 소요 시간 | 약 0.8초 | `last_run.duration_ms` 785 ms(중앙값, 새 Raman 노트 3회 778~804 ms). `POST /api/measurements/run`에서 작업이 끝날 때까지는 1.02 s(3회 1.02~1.03 s). 시드 노트의 자동 분석은 773~993 ms | M3 | 2026-12-07 10:34~10:38 | 13 |
| N-09 | `{{analysis_fields}}` | 분석 1건이 채운 필드 수 | 3개 | 3개(`peak_position`, `peak_width`, `intensity_ratio`). `GET /api/measurements/result`의 `fields` 가운데 값이 있는 것. 그 밖에 `status`, `quality`가 바뀐다 | M3, M1(④) | 2026-12-07 10:34~10:38 | 13 |
| N-10 | `{{rollback_files}}` | 롤백 한 번이 되돌린 파일 수 | 1개 | 1개. `POST /api/git/rollback` 응답의 `reverted` 길이이고, 미리보기의 `reverted`도 1개다 | M3, M1(⑥) | 2026-12-07 10:34~10:38 | 17 |
| N-10 | `{{rollback_time}}` | 롤백 요청에 걸린 시간 | 약 0.1초 | 0.121 s(중앙값, 3회 0.112~0.122 s). 요청을 보내고 응답을 받을 때까지 | M3 | 2026-12-07 10:34~10:38 | 17 |
| N-11 | `{{first_screen_time}}` | 새로 받은 폴더에서 첫 화면까지 | 약 7초(빌드 캐시 있음). 캐시 없는 첫 빌드는 약 76초 | 7.3 s(1회): 빌드 캐시가 있는 상태에서 커밋 `be9f9cf`를 새 폴더에 `git clone`한 때부터 개요 화면의 제목 "개요"가 뜰 때까지. 그 안에 복제와 환경 파일 준비 0.23 s, `up -d --build --wait` 5.64 s. 빌드 캐시가 없을 때는 이미지 빌드만 76 s 걸렸다(2026-12-06, `docker-build.md` 1장, 기본 이미지 내려받기 포함). 캐시를 지우는 명령은 쓰지 않으므로 이번에 다시 재지 않았다(wave-5 T5.4) | M3(`--first-screen`) | 2026-12-07 10:38 | 21 |
| N-12 | `{{review_fixed}}` | 코드 검토에서 확인된 문제 수와 고친 수 | 두 번의 검토에서 확인된 40건 모두 고침 | Step 2: 확인된 문제 20건(높음 4, 중간 5, 낮음 11), 고친 수 20건. Step 3: 확인된 문제 20건(높음 1, 중간 11, 낮음 8), 고친 수 20건. 센 방법은 아래 "검토 수치" | 아래 "검토 수치" | 2026-12-07 | 20(발표자 노트) |

## 측정 방법

모든 명령은 저장소 루트에서 실행한다. `.venv`는 저장소 루트의 uv 환경이다. Playwright의 Chromium이 다른 곳에 있으면 `PLAYWRIGHT_BROWSERS_PATH`로 그 위치를 알려 준다. 기본 위치는 `<저장소>/.cache/ms-playwright`다.

- **M1, API 종단 테스트**: 결과 줄은 `65 passed, 18 deselected in 85.28s`, 종료 코드 0이었다. 건너뜀과 xfail은 없다.

  ```bash
  ANTHROPIC_API_KEY= .venv/bin/pytest e2e -m e2e -p no:cacheprovider -q -rs
  ```

- **M2, 화면 스모크 테스트**: 결과 줄은 `14 passed, 69 deselected, 1 warning in 106.84s`, 종료 코드 0이었다. 건너뜀과 xfail은 없다. 이전 측정에서 앱 결함으로 적어 둔 xfail 2건(빠른 생성 창의 422, 롤백 뒤 409)은 wave 7에서 앱이 고쳐져 표시를 지웠고, 두 테스트 모두 콘솔 오류 0건으로 통과한다. 경고 1건은 pytest-playwright의 `base_url` 픽스처에 대한 pytest의 폐기 예고(`PytestRemovedIn10Warning`)다.

  ```bash
  ANTHROPIC_API_KEY= .venv/bin/pytest e2e -m ui -p no:cacheprovider -q -rxs
  ```

- **M3, 측정 스크립트 `e2e/measure_numbers.py`**: 종단 테스트의 compose 프로젝트(`lsb-e2e`)와 `data/e2e/`를 쓰므로 `pytest e2e`와 동시에 돌리지 않는다. 한 회는 다음 순서로 돈다. 끝나면 `down -v`로 컨테이너와 상태 볼륨을 지운다.
  1. 빈 볼트로 `docker compose up -d --wait`를 시작하고, 끝날 때까지 0.1초마다 `/api/status`를 묻는다(N-06, 첫 색인 시각).
  2. 07 5.4의 안정 대기를 한다(N-08 `settle_time`).
  3. 호스트 볼트의 `.md`, `.canvas`와 가져오기 노트, 지식 노트, 대기 후보를 센다(N-07, N-08).
  4. 새 Raman 측정 노트를 `POST /api/templates/render`로 만들고 `POST /api/measurements/run`으로 분석한다(N-09).
  5. 그 배치를 미리보기한 뒤 `POST /api/git/rollback`한다(N-10).
  6. `down -v`로 상태 볼륨을 지우고 다시 `up -d --wait`하며 `index: ready`까지 잰다(N-07 `reindex_time`).

  `--first-screen <빈 폴더>`를 주면 커밋된 `HEAD`를 그 폴더에 `git clone`한다. 그다음 `env.example`을 `data/compose.env`로 옮겨 적고(포트 18081, 프로젝트 `lsb-smoke`) `up -d --build --wait`를 한 뒤, 헤드리스 Chromium(ko-KR, 1600×900)으로 개요 화면의 제목 "개요"가 보일 때까지 잰다(N-11). 이 과정은 `.env`를 만들지 않는다. 테스트는 `e2e/test_measure_numbers.py`에 있다(순수 함수만 다루고 컨테이너가 필요 없다). 이번 실행은 219 s, 종료 코드 0이었다.

  ```bash
  ANTHROPIC_API_KEY= .venv/bin/python -m e2e.measure_numbers --runs 3 \
    --out /tmp/lsb-numbers.json --first-screen /tmp/lsb-first-screen
  ```

- **M4, 적합성 벡터**: pytest 쪽은 226 passed, 종료 코드 0이었다. 벡터 사례마다 테스트가 하나씩 매개변수화돼 있으므로, `-rA`의 `PASSED` 줄을 테스트 함수별로 세었다. OFM은 `wikilink` 25, `embed_size` 6, `pdf_params` 3, `callout` 28, `tag` 9, `block_id` 6으로 모두 77이다. 캔버스는 `test_valid_case_has_no_violations` 22, `test_valid_case_round_trips_through_dumps_and_loads` 22, `test_invalid_case_has_schema_violation` 34, `test_dumps_official_sample_byte_identical` 1이다. vitest 쪽은 공유 파일을 `frontend/src/test/shared.ts`(`loadShared`, `loadSharedJson`)로 읽는 테스트를 셌다. `src/lib/ofm.test.ts`의 `test_shared_ofm_vectors_match_wikilinks_embed_sizes_and_callouts`와 `src/lib/canvasFlow.test.ts`의 `test_canvas_shared_vectors_roundtrip_deep_equal_and_reuse_objects`, `test_canvas_invalid_vectors_roundtrip_without_repair`이고, 사례 수는 각 테스트가 도는 벡터 수다(무효 사례 중 최상위가 객체가 아니거나 `nodes`/`edges`가 객체 배열이 아닌 3건은 왕복 대상에서 빠진다). 두 파일만 돌리면 `Tests 21 passed (21)`이다.

  ```bash
  .venv/bin/pytest backend/tests/test_ofm_vectors.py backend/tests/test_jsoncanvas.py \
    -p no:cacheprovider -q -rA
  npm --prefix frontend test -- src/lib/ofm.test.ts src/lib/canvasFlow.test.ts
  ```

- **M5, 이미지 빌드와 크기**: 빌드는 종단 테스트와 같은 compose 프로젝트와 환경 파일로 했다. 런타임 이미지 12 s, dev 이미지 12 s(모두 종료 코드 0). 런타임 쪽은 apt, pip, `npm ci` 층이 캐시에서 왔고 코드 복사와 `npm run build`(6.5 s)만 새로 돌았다. dev 쪽은 런타임 층이 모두 캐시였고 dev 단계(`requirements-dev.txt` 설치 5.7 s)만 새로 돌았다. 크기는 07 10.6의 명령이다. 이 엔진(containerd 이미지 저장소)에서 `.Size`는 `docker image ls`의 디스크 크기(1.9 GB)와 같다. 압축 크기(482 MB)는 `docker image ls`의 CONTENT SIZE 열이다. dev 이미지는 2.19 GB, 압축 555 MB다. 같은 커밋을 다시 빌드하면 이미지 id가 바뀌고 `.Size`가 몇 바이트 달라질 수 있다(빌드가 바이트 단위로 재현되지 않는다, wave-5 T5.4).

  ```bash
  ANTHROPIC_API_KEY= docker compose --env-file e2e/compose.env -p lsb-e2e build
  ANTHROPIC_API_KEY= docker compose --env-file e2e/compose.env -p lsb-e2e \
    -f docker-compose.yml -f docker-compose.dev.yml build app
  docker image inspect -f '{{.Size}} {{.Architecture}}' lab-second-brain-web:local
  docker image ls lab-second-brain-web
  ```

- **M6, 백엔드 테스트(이미지 안)**: dev 이미지 안에서 07 4.1의 세 읽기 전용 마운트와 `--network none`으로 돌렸다. 표의 값은 최종 커밋 `f7ddb2b`로 다시 만든 이미지에서 잰 것이다: `4691 passed, 5 skipped in 416.51s`(종료 코드 0). LibreOffice가 필요한 테스트만 돌리면 `3 passed, 4693 deselected in 11.24s`다.

  ```bash
  docker run --rm --network none \
    -v "$PWD/sample_raw_data:/app/sample_raw_data:ro" \
    -v "$PWD/sample_ppt_watch:/app/sample_ppt_watch:ro" \
    -v "$PWD/env.example:/app/env.example:ro" \
    lab-second-brain-web:dev pytest backend/tests -p no:cacheprovider -q -rs
  ```

  경과: 커밋 `be9f9cf`에서는 같은 명령이 `1 failed, 4690 passed, 5 skipped in 430.11s`였다. 실패한 것은 `test_frontend_index_html.py::test_index_html_has_no_inline_script[frontend/index.html]`이고 원인은 `FileNotFoundError: '/app/frontend/index.html'`이다. 이 테스트(wave 7에서 추가)가 Vite 원본 `frontend/index.html`을 늘 읽었는데, 런타임 이미지에는 빌드 결과 `frontend/dist`만 들어 있다. 앱 결함이 아니라 테스트가 실행 환경을 가정한 것이다. 그때는 원본 파일을 네 번째로 마운트해 `4691 passed, 5 skipped in 420.06s`를 얻었다. 그 뒤 커밋 `1452295`가 테스트를 "원본과 빌드 중 있는 쪽을 모두 검사하고, 둘 다 없을 때만 실패"로 고쳤으므로 지금은 마운트 셋으로 통과한다. 이미지 안에서는 원본 쪽 사례 하나가 빠지고 존재 확인 테스트 하나가 늘어 통과 수가 4,691로 같다.

  호스트 값(`4689 passed, 8 skipped in 880.95s`)은 같은 커밋 `f7ddb2b`에서 `.venv/bin/pytest backend/tests -rs -q -p no:cacheprovider`로 잰 것이다. wave 7 때의 4,688건에서 존재 확인 테스트 하나가 늘었다.

- **M7, 프런트엔드 테스트**: 프런트엔드 패키지가 설치된 `step-4-frontend` 작업 트리에서 돌렸다. 그 트리의 커밋 `08d8efb`와 `be9f9cf`는 `frontend/`와 `backend/`에 차이가 없다(`git diff --stat 08d8efb be9f9cf -- frontend backend`가 비어 있다). 종료 코드 0, 21 s.

  ```bash
  npm --prefix frontend test
  ```

## 검토 수치 (N-12)

센 방법: 검토 문서의 "confirmed findings" 절에 있는 발견을 하나씩 센다. 발견을 고친 수정 커밋이 이 트리의 `HEAD`(`be9f9cf`)의 조상이고(`git merge-base --is-ancestor`), 검토나 수정 기록이 그 발견에 이름을 댄 테스트가 하나 이상 `backend/tests`에 있으면 고친 것으로 센다. 이 테스트들은 이미지 안 전체 실행(M6)에서 모두 통과했다.

- **Step 2 검토**(`.research/spec-review/review-step2.md`)
  - 확인된 문제는 20건이다(높음 4, 중간 5, 낮음 11).
  - wave 3B의 수정 카드 R1~R3이 20건을 모두 맡았다(`wave-3B.md` 2장). 세 커밋 `dc72744`(R1), `47536a5`(R2), `93cfe6e`(R3)가 모두 이 트리에 있다.
  - 검토가 이름을 댄 테스트 이름 38개 가운데 37개가 `backend/tests`에 있다. 없는 하나 `test_api_system`은 파일 이름(`test_api_system.py`)이라 테스트 함수가 아니다. 발견 20건 모두 이름이 있는 테스트가 하나 이상 있다.
  - 고친 수: 20건.
- **Step 3 검토**(`review-step3.md`)
  - 확인된 문제는 20건이다(높음 1, 중간 11, 낮음 8).
  - wave 3D의 수정 카드 F1~F7이 20건을 맡았다(`wave-3D.md` 0장의 발견-테스트 표). 일곱 커밋 `baab9ab`(F1), `12cbff6`(F2), `b41911f`(F3), `c2a2b7a`(F4), `2bf1c42`(F5), `3757828`(F6), `c7844ad`(F7)가 모두 이 트리에 있다.
  - wave-3D 표가 발견마다 적은 테스트를 찾으면 20건 모두 하나 이상 있다. 표의 이름 가운데 없는 것은 `test_remote_reader_ignores_proxy_environment` 하나뿐이고, 같은 수정(network-processes-5)을 `test_remote_reader_ignores_http_proxy_env_for_app_url`과 `test_stdio_entry_point_ignores_proxy_environment`가 확인한다(둘 다 `test_mcp_server.py`에 있다).
  - 검토 문서 자체가 이름을 댄 테스트 58개 가운데 33개가 이 트리에 있다. 나머지는 검토자가 재현에 쓴 PoC 스크립트(`test_poc`, `test_v1_csv_blowup` 같은 이름)나 파일 이름이라 트리에 없는 것이 맞다.
  - 고친 수: 20건.
- `outline.md` 20번 슬라이드의 발표자 노트는 "확인된 문제 20건 중"이라고 적고 있다. 검토가 두 번이었으므로 덱에는 "두 번의 검토에서 확인된 40건 모두 고침"처럼 적는 것이 맞다.

## 부록: 회별 측정값

시간은 초, 분석은 밀리초다. "기동"은 빈 볼트에서 `up -d --wait`가 걸린 시간, "첫 색인"과 "재색인"은 `up` 시작부터 `index: ready`까지, "안정(뒤)"는 `up`이 끝난 뒤부터, "안정(전체)"는 `up` 시작부터 안정 대기가 끝날 때까지다. 노트 수, 슬라이드 수, Track A 연결 수, 대기 후보 수, 채운 필드 수, 되돌린 파일 수는 세 회 모두 40, 6, 2, 1, 3, 1이었다.

| 회 | 시작 | 기동 | 첫 색인 | 안정(뒤) | 안정(전체) | 재기동 | 재색인 | 시드 분석 2건 | 새 분석 | 작업 전체 | 롤백 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 10:34:47 | 2.81 | 2.60 | 62.0 | 64.9 | 2.78 | 2.05 | 993, 786 | 785 | 1.02 | 0.112 |
| 2 | 10:35:57 | 2.83 | 2.30 | 61.9 | 64.8 | 2.79 | 2.05 | 858, 773 | 778 | 1.03 | 0.122 |
| 3 | 10:37:07 | 2.81 | 2.37 | 61.9 | 64.8 | 2.82 | 2.08 | 923, 775 | 804 | 1.02 | 0.121 |

- 측정 시작 때의 이미지: `lab-second-brain-web:local`, arm64, `.Size` 1,897,063,757 B.
- 이전 측정(커밋 `a07730b`, 2026-12-07 09:35~09:45, 6회)과 비교하면 시간 값은 거의 같고, 분석 1건만 1,522 ms에서 785 ms로 줄었다. 그사이 Step 3 수정(wave 3D F3, 커밋 제목의 "speed up plugin start" 포함. 원인을 따로 확인하지는 않았다)이 합쳐졌다. 이번 세 회에는 이전의 느린 회(4~6 s) 같은 튀는 값이 없었다.
- 첫 화면(N-11, 10:38):
  - `git clone`과 환경 파일 준비: 0.23 s
  - 캐시를 쓰는 `up -d --build --wait`: 5.64 s
  - `up` 시작부터 개요 제목이 보일 때까지: 7.0 s
  - 복제 시작부터 개요 제목이 보일 때까지: 7.3 s
