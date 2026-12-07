---
type: concept
aliases:
  - "요동으로 구한 열용량"
  - "Cp from enthalpy fluctuations"
---
# Heat capacity from fluctuations

## 정의

NPT 앙상블에서 엔탈피 $H = U + PV$의 요동은 정압 열용량과 이어진다. 몰 단위 에너지(kJ/mol)로 쓰면 볼츠만 상수 대신 기체 상수 $R$이 들어간다.

$$
C_p = \frac{\langle H^2 \rangle - \langle H \rangle^2}{k_B T^2} \quad\Longrightarrow\quad C_p\,[\mathrm{kJ\,mol^{-1}\,K^{-1}}] = \frac{\mathrm{Var}(H)}{R\,T^2}
$$

- 계 전체의 열용량이라 크기에 비례한다. 물 분자 하나당 값으로 나누면 다른 성분의 몫도 함께 들어간다.
- 앙상블을 올바르게 샘플링하는 열욕과 압력욕이 필요하다(예: Nosé–Hoover와 Parrinello–Rahman).
- 고전 MD에는 진동의 양자 효과가 없어 실험값과 바로 비교하기 어렵고, 분산은 수렴이 느려 긴 런이 필요하다.

## 관련 근거

- [[SIM-261112-01]], [[SIM-261112-02]]: `heat_capacity`가 생산 구간의 엔탈피 분산으로 구한 값이다.
- [[SAN-261115-01]]: 물 한 분자당 값으로 나눠 실험값과 비교할 때의 주의점.
