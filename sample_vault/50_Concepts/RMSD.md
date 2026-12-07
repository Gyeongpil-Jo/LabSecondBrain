---
type: concept
aliases:
  - "평균 제곱근 편차"
  - "root-mean-square deviation"
---
# RMSD

## 정의

구조가 기준 구조(보통 0 ps 프레임)에서 얼마나 벗어났는지를 길이 하나로 나타낸다. 먼저 맞춤 원자 묶음으로 회전과 평행 이동을 없앤 뒤(Kabsch 맞춤), 잴 원자 묶음의 질량 가중 평균 제곱 변위의 제곱근을 구한다.

$$
\mathrm{RMSD}(t) = \sqrt{\frac{\sum_i m_i \left| \mathbf{r}_i(t) - \mathbf{r}_i^{\mathrm{ref}} \right|^2}{\sum_i m_i}}
$$

- 맞춤 묶음과 잴 묶음이 같으면(복합체 골격 RMSD) 전체 구조의 변형을 본다.
- 한 사슬로 맞추고 다른 사슬을 재면(apoE2로 맞춘 FH RMSD) 두 사슬의 상대 위치와 방향이 바뀐 정도를 본다.
- 평탄해진 RMSD는 "기준에서 일정한 거리에 머문다"는 뜻일 뿐, 구조 앙상블이 수렴했다는 증거는 아니다.

## 관련 근거

- [[SIM-261112-01]], [[SIM-261112-02]]: 분석 플러그인의 `rmsd_mean`이 복합체 골격 RMSD 평균이다.
- [[@chernyaeva2023apoe]]: 도킹 모델의 안정성을 FH RMSD로 비교했다.
