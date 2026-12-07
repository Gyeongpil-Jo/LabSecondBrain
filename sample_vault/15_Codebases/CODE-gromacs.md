---
type: codebase
repo_url: "https://gitlab.com/gromacs/gromacs"
version: "2021"
language: "C++"
---
# CODE-gromacs

## 개요

생체 분자 분자동역학 코드다. apoE2–FH 복합체의 두 런([[SYS-001]] CHARMM36m, [[SYS-002]] Amber ff14SB)이 GROMACS 2021로 돌았다. 실행 조건은 [[SPR-npt298-v1]]에 정리했다.

## 빌드와 설치 메모

- 런 데이터는 공개 레코드(Zenodo 7533587)의 `.mdp`, 에너지 파일(`.edr`), 단백질 궤적(`.xtc`, `.tpr`)에서 왔다. 이 볼트에 옮긴 파일만으로는 2021 안의 패치 번호, 단정밀도/배정밀도 빌드, GPU 사용 여부를 확인할 수 없다.
- 에너지 파일과 궤적에서 CSV로 옮긴 과정은 원자료 폴더의 `SOURCE.md`에 있다.
