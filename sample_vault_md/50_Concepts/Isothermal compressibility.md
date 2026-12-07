---
type: concept
aliases:
  - "등온 압축률"
  - "κ_T"
---
# Isothermal compressibility

## 정의

온도를 고정했을 때 압력을 올리면 부피가 얼마나 줄어드는지의 비율이다. NPT 앙상블에서는 상자 부피의 요동으로 구한다.

$$
\kappa_T = -\frac{1}{V}\left(\frac{\partial V}{\partial P}\right)_T = \frac{\langle V^2 \rangle - \langle V \rangle^2}{k_B T \langle V \rangle}
$$

- 25 °C 물의 실험값은 약 $4.5 \times 10^{-5}\ \mathrm{bar^{-1}}$이다.
- GROMACS `.mdp`의 `compressibility = 4.5e-5`는 압력욕의 결합 세기를 정하는 입력일 뿐, 측정값이 아니다.
- 부피 요동을 줄이는 압력욕(예: Berendsen)으로는 이 식이 맞지 않는다. Parrinello–Rahman은 NPT 앙상블의 요동을 낸다.

## 관련 근거

- [[SIM-261112-01]], [[SIM-261112-02]]: `compressibility`가 생산 구간의 부피 분산으로 구한 값이다.
