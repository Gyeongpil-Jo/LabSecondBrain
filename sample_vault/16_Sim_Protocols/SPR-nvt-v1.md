---
type: sim_protocol
version: "1"
method: "NVT MD, Nosé–Hoover 열욕(τ = 0.1 ps), SHAKE 결합 구속"
changes:
  - "첫 버전: 에너지 최소화, 50 ps 속도 재조정, NVT 생산 1 ns"
---
# SPR-nvt-v1

## 절차

1. 켤레 기울기법으로 에너지를 최소화한다.
2. 50 ps 동안 속도를 재조정해 300 K에 맞춘다.
3. Nosé–Hoover 열욕으로 NVT 생산 런을 1 ns 돌리고 1 ps마다 에너지와 온도를 기록한다.

## 변경 이력

- v1: 처음 정한 절차. 평형 구간 판정은 분석 플러그인의 기본값을 따른다.
