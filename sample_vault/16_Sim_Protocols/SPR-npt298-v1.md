---
type: sim_protocol
version: "1"
method: "NPT MD 298 K, 1 bar: Nosé–Hoover 열욕(τ_T = 1 ps, 단백질/용매 두 그룹), Parrinello–Rahman 등방 압력욕(τ_p = 5 ps), 시간 간격 2 fs, 수소 결합 LINCS 구속, PME"
changes:
  - "첫 버전: 에너지 최소화, 평형화, NPT 생산 런"
---
# SPR-npt298-v1

## 절차

1. 용매화한 복합체의 에너지를 최소화한다.
2. 평형화 런으로 온도와 밀도를 맞춘다.
3. 구속 없이 NPT 생산 런을 돌린다. 설정은 생산 런의 `.mdp`([[INP-261110-01]], [[INP-261110-02]])를 따른다.
   - 298 K: Nosé–Hoover, `tc_grps = Protein Solvent`, `tau_t = 1.0 1.0`
   - 1 bar: Parrinello–Rahman 등방, `tau_p = 5.0`, `compressibility = 4.5e-5` 1/bar
   - `dt = 0.002` ps, `constraints = h-bonds`(LINCS), 장거리 정전기 PME
   - 에너지와 단백질 좌표를 100 ps마다 저장(`nstenergy = nstxtcout = 50000`)
4. 생산 런의 시작에서 속도를 새로 만든다(`gen_vel = yes`). `gen_temp`가 없으므로 GROMACS 기본값 300 K가 쓰였을 것이다. 0 ps 프레임의 온도(303.9 K, 304.0 K)가 298 K보다 높은 것과 맞는다.

## 변경 이력

- v1: 처음 정한 절차. 이 볼트에 옮긴 설정 파일은 생산 런의 `.mdp`뿐이라 1–2단계의 실제 설정(스텝 수, 위치 구속 사용 여부)은 확인할 수 없다. 역장별 차단 거리는 계 노트([[SYS-001]], [[SYS-002]])에 적는다.
