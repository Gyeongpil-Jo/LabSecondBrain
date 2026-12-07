---
type: project
status: "active"
key_literature:
  - "[[@chernyaeva2023apoe]]"
key_measurements:
  - "[[SIM-261112-01]]"
  - "[[SIM-261112-02]]"
key_analyses:
  - "[[SAN-261115-01]]"
key_concepts:
  - "[[RMSD]]"
  - "[[Radius of gyration]]"
  - "[[Heat capacity from fluctuations]]"
  - "[[Isothermal compressibility]]"
ideas: []
---
# apoE2–FH 복합체 안정성

## 1. Research question & Selling point

apoE2와 보체 인자 H(FH) CCP5–7의 도킹 모델이 분자동역학에서 얼마나 안정한지, 그리고 그 판단이 역장(CHARMM36m 대 Amber ff14SB)에 얼마나 좌우되는지 본다. 출발점은 [[@chernyaeva2023apoe]]가 가장 안정하다고 보고한 cluster 5 structure 4다. 안정성은 [[RMSD]]와 [[Radius of gyration]]으로, 계의 열역학적 성질은 [[Heat capacity from fluctuations]]와 [[Isothermal compressibility]]로 본다.

NPT 런의 엔탈피 요동은 정압 열용량을 준다.

$$
C_p = \frac{\mathrm{Var}(H)}{k_B T^2}
$$

## 2. Key data

- [[SIM-261112-01]]: CHARMM36m, 250 ns. 품질 ok, 골격 RMSD 평균 0.579 nm, 회전 반경 평균 2.723 nm
- [[SIM-261112-02]]: Amber ff14SB, 250 ns. 앱의 첫 자동 분석을 기다린다.
- [[SAN-261115-01]]: 두 역장의 비교

```mermaid
flowchart LR
  C["CODE-gromacs<br/>GROMACS 2021"] --> S1["SYS-001<br/>CHARMM36m"]
  C --> S2["SYS-002<br/>Amber ff14SB"]
  P["SPR-npt298-v1"] --> S1
  P --> S2
  S1 --> I1["INP-261110-01"] --> R1["SIM-261112-01"]
  S2 --> I2["INP-261110-02"] --> R2["SIM-261112-02"]
  R1 --> A["SAN-261115-01"]
  R2 --> A
```

## 3. Experimental methods

- 계: apoE2(성숙 번호 23–162) + FH CCP5–7, TIP3P 물 55,000 분자, Cl⁻ 3개, 170,210 원자([[SYS-001]], [[SYS-002]])
- 조건: GROMACS 2021, NPT 298 K, 1 bar, 2 fs, 250 ns, 100 ps마다 기록([[SPR-npt298-v1]])
- 데이터: Zenodo 7533587(CC BY 4.0)을 CSV로 바꾼 가공본. 출처와 라이선스는 [[@chernyaeva2023apoe]]에 적었다.

## 4. Interpretation & Open issues

- 두 런 모두 250 ns 동안 복합체가 떨어지지 않았다.
- CHARMM36m 런에서 apoE2에 맞춘 FH RMSD가 끝까지 커져 수렴했다고 말할 수 없다.
- 두 런은 역장 말고도 차단 거리와 분산 보정이 달라, 차이를 역장 하나의 효과로 읽을 수 없다.

## 5. Key literature

- [[@chernyaeva2023apoe]]: 도킹 모델의 MD 안정성 비교, apoE 동형과 FH 결합

## 6. Next experiments

- [ ] CHARMM36m 런을 250 ns 뒤까지 이어서 FH RMSD가 멈추는지 보기
- [ ] 같은 차단 거리와 분산 보정으로 ff14SB 비교 런 만들기
- [ ] 시작 속도만 바꾼 복제 런 두 개로 구간 평균의 오차 재기
