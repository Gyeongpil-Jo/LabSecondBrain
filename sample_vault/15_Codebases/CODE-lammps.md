---
type: codebase
repo_url: "https://git.example.org/sim/lammps-mirror"
version: "4f9c2e1"
language: "C++"
---
# CODE-lammps

## 개요

연구실 클러스터에 빌드해 둔 고전 분자동역학 코드다. 물 상자 시험 계산([[SYS-001]])에 쓴다.

## 빌드와 설치 메모

- 커밋 4f9c2e1을 MOLECULE, KSPACE, RIGID 패키지와 함께 빌드했다.
- MPI 16 프로세스 기준으로 1 ns가 약 3시간 걸린다.
