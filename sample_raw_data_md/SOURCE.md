# sample_raw_data_md 출처와 변환 기록

이 폴더는 새 사용자의 기본 샘플(`SEED_SAMPLE_SET=md`)이 가리키는 원자료다. 실제로 공개된
단백질 분자동역학(MD) 데이터를 변환한 것이며, 합성하거나 손으로 고친 값은 없다.
`apoe-fh/` 의 모든 파일은 `convert_zenodo_7533587.py` 가 만든다.

## 출처

- 데이터: Matti Javanainen, Tommi Kajander, Zenodo 레코드 7533587,
  DOI [10.5281/zenodo.7533587](https://doi.org/10.5281/zenodo.7533587)
- 논문: Chernyaeva L. et al., "Reduced binding of apoE4 to complement factor H promotes
  amyloid-beta oligomerization and neuroinflammation", *EMBO Reports* 24(7): e56467 (2023),
  DOI [10.15252/embr.202256467](https://doi.org/10.15252/embr.202256467)
- 라이선스: Creative Commons Attribution 4.0 International (CC BY 4.0),
  <https://creativecommons.org/licenses/by/4.0/>

재배포할 때는 아래 영문 표기를 그대로 함께 둔다.

```text
Attribution
-----------
Data: Javanainen, Matti; Kajander, Tommi. Zenodo, record 7533587.
      https://doi.org/10.5281/zenodo.7533587
      Licensed under CC BY 4.0 (https://creativecommons.org/licenses/by/4.0/).
Described in: Chernyaeva L. et al. "Reduced binding of apoE4 to complement factor H
      promotes amyloid-beta oligomerization and neuroinflammation."
      EMBO Reports 24(7): e56467 (2023). https://doi.org/10.15252/embr.202256467
Changes: the GROMACS energy files (.edr) and protein trajectories (.xtc + .tpr) of the
      runs c36_clust5_4 and ff14sb_clust5_4 were converted to CSV (selected columns,
      rounded), backbone RMSD and radius of gyration were derived from the trajectories,
      and frame 0 of c36_clust5_4 was written as a protein-only PDB. The .mdp files are
      unchanged copies. Converter: sample_raw_data_md/convert_zenodo_7533587.py.
      The original authors do not endorse this sample or its use.
```

## 시스템

- apoE2 N-말단 도메인 + complement factor H (FH) CCP5-7 복합체. HADDOCK 도킹 모델
  cluster 5 structure 4 (논문에서 가장 안정했던 모델).
- 모델에 들어 있는 잔기: apoE2 는 성숙 apoE 번호로 23-162 (140 잔기, Cys112 와
  Cys158 로 apoE2 확인), FH CCP5-7 은 186 잔기. 단백질 5,207 원자.
- TIP3P 물 55,000 분자, Cl⁻ 3 개(중화용, 염 추가 없음), 전체 170,210 원자, 한 변 약
  11.9 nm 의 정육면체 상자.
- GROMACS 2021, NPT 298 K (Nose-Hoover, tau_t 1 ps, Protein / Solvent 두 그룹),
  1 bar (Parrinello-Rahman 등방, tau_p 5 ps, compressibility 4.5e-5 1/bar), dt 2 fs,
  h-bonds LINCS, PME. 에너지와 좌표는 100 ps 마다 저장 (`nstenergy = nstxtcout = 50000`).
- 두 런: `c36_clust5_4` (CHARMM36m, 컷오프 1.2 nm, force-switch 1.0 nm) 와
  `ff14sb_clust5_4` (Amber ff14SB, 컷오프 0.9 nm, DispCorr EnerPres). `.mdp` 의
  `nsteps` 는 500 ns 에 해당하지만 공개된 파일은 0-250 ns (2,501 프레임) 이다.

## 사용한 원본 파일 (다운로드 후 md5 확인)

URL 은 `https://zenodo.org/api/records/7533587/files/<이름>/content` 이다. 원본 바이너리는
저장소에 넣지 않는다.

| 파일 | 크기 (B) | md5 |
|---|---:|---|
| c36.mdp | 1,062 | df6b33566969646c5273ffe60fbc40b1 |
| ff14sb.mdp | 1,041 | 9fa7e4512fcf6605004aa6298c5b1a4d |
| c36_clust5_4.edr | 1,621,424 | 6c5e1c7b03053ceb1344ca4ae1d79904 |
| ff14sb_clust5_4.edr | 1,651,456 | 041a42b2ee372e0967b597da79d0bdf7 |
| c36_clust5_4.tpr | 6,060,980 | 9142157ae54464ff81bbe02ec57809a4 |
| ff14sb_clust5_4.tpr | 5,877,108 | b3846f7ef14f055a10e13e91ee9d7964 |
| c36_clust5_4.xtc | 49,936,204 | 42f9468edee156a3ab095535b10a5aa2 |
| ff14sb_clust5_4.xtc | 49,942,912 | 72dbfcd1b97876fdc91803aa3d5a6cf2 |

`.mdp` 두 파일의 md5 는 받은 파일에서 잰 값이다(크기는 레코드와 같다). 레코드의 `.top`
(`c36.top` 에 문법 오류가 있음), `.ndx`, `.gro`, `.cpt` 는 쓰지 않았다.

## 바꾼 내용

### 런 CSV (`apoe-fh/c36_clust5_4.csv`, `apoe-fh/ff14sb_clust5_4.csv`)

UTF-8, 머리글 한 줄, 프레임마다 한 줄(2,501 줄), 줄 끝은 LF. 열 순서와 반올림은 다음과 같다.

| 열 | 원본 | 소수 자리 |
|---|---|---:|
| time (ps) | edr `Time` | 1 |
| potential_kJmol | edr `Potential` | 1 |
| kinetic_kJmol | edr `Kinetic En.` | 1 |
| total_kJmol | edr `Total Energy` | 1 |
| conserved_kJmol | edr `Conserved En.` | 1 |
| enthalpy_kJmol | edr `Enthalpy` | 1 |
| temperature_K | edr `Temperature` | 2 |
| pressure_bar | edr `Pressure` | 1 |
| density_kgm3 | edr `Density` | 2 |
| volume_nm3 | edr `Volume` | 3 |
| rmsd_backbone_nm | xtc + tpr 에서 계산 | 4 |
| rmsd_fh_fit_apoe_nm | xtc + tpr 에서 계산 | 4 |
| rg_nm | xtc + tpr 에서 계산 | 4 |

edr 의 나머지 항(결합·각·이면각 성분, 비리얼, 압력 텐서, 상자 속도 등)은 버렸다.
반올림 결과가 `-0.0` 이 되면 `0.0` 으로 쓴다.

계산한 구조 열:

- 사슬 구분: tpr 의 단백질 세그먼트 두 개 가운데 apoE 수용체 결합 부위 서열
  `LRKLRKRLL` (apoE 141-149) 을 가진 쪽을 apoE2, 나머지를 FH 로 정했다. 두 force field
  모두 tpr 의 `Protein_chain_A` 가 apoE2 (140 잔기), `Protein_chain_B` 가 FH (186 잔기)
  였다. xtc 는 `xtc_grps = Protein Ion` 이라 앞쪽 5,207 원자가 단백질이고, 이것이 tpr 의
  단백질 원자 순서와 같음을 확인했다.
- 주기 경계: 프레임마다 각 사슬을 위상 순서대로 이웃 원자 간 최소 이미지로 이어 붙여
  온전하게 만들고, FH 를 apoE2 질량중심에 가장 가까운 주기 이미지로 옮겼다. 두 사슬
  질량중심 거리의 최댓값은 c36 3.76 nm, ff14SB 3.08 nm 로 상자 반 변(약 5.9 nm)보다 충분히
  작다.
- `rmsd_backbone_nm`: 복합체 전체 골격(N, CA, C — GROMACS `Backbone` 그룹과 같은 원자)을
  프레임 0 에 질량 가중 맞춤(Kabsch)한 뒤의 질량 가중 RMSD.
- `rmsd_fh_fit_apoe_nm`: apoE2 골격만으로 프레임 0 에 질량 가중 맞춤한 뒤, FH 골격을 다시
  맞추지 않고 잰 질량 가중 RMSD (논문의 지표).
- `rg_nm`: 단백질 전체 원자(수소 포함)의 질량 가중 회전 반경.
- 단위: MDAnalysis 의 Å 를 nm 로 바꿨다. 에너지와 구조 시계열은 둘 다 100 ps 간격이며,
  시간이 0.001 ps 안에서 모두 같은지 확인한 뒤 합쳤다.

### `apoe-fh/practice.csv`

`ff14sb_clust5_4.csv` 의 앞 600 프레임(0-59,900 ps)과 같은 열이다. 사용자가 새 런 노트를
연습할 때 쓴다.

### `apoe-fh/c36_clust5_4_frame0_protein.pdb`

CHARMM36m 런 프레임 0 의 단백질 원자 5,207 개(수소 포함, 이온·물 제외)를 위의 주기 경계
처리 뒤 그대로 썼다(Å). 사슬 A = apoE2, 사슬 B = FH. 잔기 번호는 tpr 의 연속 번호
(apoE2 1-140, FH 141-326)이고, apoE2 의 성숙 단백질 번호는 여기에 22 를 더한 값이다.
CRYST1 은 프레임 0 상자, CONECT 레코드는 없다. 원자·잔기 이름은 CHARMM 명명 그대로다.

### `apoe-fh/c36.mdp`, `apoe-fh/ff14sb.mdp`

원본과 바이트 단위로 같은 복사본이다.

## 파생 파일 sha256

| 파일 | 크기 (B) | sha256 |
|---|---:|---|
| apoe-fh/c36.mdp | 1,062 | a7d1623074054c5631ba56490ada601c4a9b1c6b48b571456994d549e37f754c |
| apoe-fh/c36_clust5_4.csv | 277,657 | 364c9de912666f9bfaae5256395731b95ccd7983a4ac38cf6f1ceb3da2591dbe |
| apoe-fh/c36_clust5_4_frame0_protein.pdb | 421,929 | 67f864494de2373095d4a54005066a30f382ec1d11f6bd5bf4276cb10bd828c4 |
| apoe-fh/ff14sb.mdp | 1,041 | 6df507aab35c2f6897e94d979d751fbfcf713c038acd280a935cf460c568b06b |
| apoe-fh/ff14sb_clust5_4.csv | 275,146 | 6697a5ebc770e26afb1bca8471ca3fd5d90008f16d0257087e3010e3501b8cfa |
| apoe-fh/practice.csv | 66,048 | de28589fc8165a3379404fb12b90c77f2bc1368c4349cf11f77c633e544b9375 |

## 다시 만들기

저장소 루트에서 실행한다. 의존성은 스크립트 머리의 PEP 723 블록에 고정돼 있어 `uv` 가 따로
만든 환경에서 돈다(앱의 `.venv` 나 `backend/requirements*` 와 무관). `--downloads` 폴더에
원본이 없으면 Zenodo 에서 받고(약 115 MB), 있으면 md5 만 확인해 쓴다. 받은 파일은 저장소
밖의 폴더에 둔다.

```bash
uv run --script sample_raw_data_md/convert_zenodo_7533587.py --downloads /path/outside/repo/md-data
```

두 번 실행해 모든 파생 파일이 바이트 단위로 같음을 확인했다. 테스트(원본이 있으면 전체 변환을
임시 폴더에 다시 해 커밋된 파일과 바이트 비교까지 한다):

```bash
MD_SAMPLE_DOWNLOADS=/path/outside/repo/md-data \
  uv run --script sample_raw_data_md/test_convert_zenodo_7533587.py
```

도구 버전: Python 3.12.12, MDAnalysis 2.11.0, panedr 0.8.0 (pyedr 0.8.0), numpy 2.5.5,
pandas 3.1.2, pytest 9.0.2 (테스트만), uv 0.11.16. 의존성 해석은
`exclude-newer = 2026-12-07T00:00:00Z` 로 고정했다.

## 값 점검 (각 런 뒤쪽 절반, 125-250 ns, 1,251 프레임)

| 항목 | c36_clust5_4 (CHARMM36m) | ff14sb_clust5_4 (ff14SB) |
|---|---:|---:|
| 평균 온도 (K) | 298.00 | 297.98 |
| 평균 압력 ± 표준편차 (bar) | 1.5 ± 60.4 | 2.2 ± 56.3 |
| 평균 밀도 (kg/m³) | 1017.9 | 997.4 |
| 평균 부피 (nm³) | 1678.1 | 1712.6 |
| 보존 에너지 기울기 (kJ/mol/ns) | 2.49e4 | 2.61e4 |
| var(H) (kJ²/mol²) | 4.36e6 | 4.44e6 |
| var(V) (nm⁶) | 3.93 | 4.59 |
| Cp = var(H)/(R T²) (kJ/mol/K) | 5908 | 6008 |
| κ_T = var(V)/(k_B T ⟨V⟩) (1/bar) | 5.69e-5 | 6.52e-5 |
| 골격 RMSD 평균 (nm) | 0.597 | 0.515 |
| FH RMSD (apoE2 맞춤) 평균 (nm) | 1.383 | 1.021 |
| Rg 평균 (nm) | 2.656 | 2.582 |

- 보존 에너지 기울기는 원자당 약 1.5e-4 kJ/mol/ps 로, 단정밀도 GROMACS 의 Nose-Hoover +
  Parrinello-Rahman 런에서 흔한 크기다. 전체 에너지·엔탈피 자체의 기울기는 1 kJ/mol/ns 미만이다.
- Cp 를 물 55,000 분자로 나누면 물 한 분자당 약 107-109 J/mol/K 다(단백질 몫 포함).
- 전체 구간 범위: 골격 RMSD c36 0-1.37 nm, ff14SB 0-1.03 nm; FH RMSD c36 0-3.12 nm,
  ff14SB 0-2.57 nm; Rg c36 2.55-3.09 nm, ff14SB 2.51-2.94 nm.
