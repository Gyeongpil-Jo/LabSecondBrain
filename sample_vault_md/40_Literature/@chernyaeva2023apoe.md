---
type: literature
citekey: "chernyaeva2023apoe"
topics:
  - "[[RMSD]]"
projects:
  - "[[apoE2–FH 복합체 안정성]]"
---
# @chernyaeva2023apoe

## 한 줄 요약

제목이 말하는 주장: apoE4는 보체 인자 H(FH)에 덜 붙고, 그것이 아밀로이드 베타 올리고머화와 신경 염증을 키운다. 서지 정보는 [[@chernyaeva2023apoe.import]]. 가져온 BibTeX의 저자 목록은 제1저자만 적었다(전체 목록은 DOI로 확인할 것).

## 핵심 주장과 근거

- 이 볼트의 두 런과 관련된 부분만 적는다. 논문의 Fig EV2 설명에 따르면 apoE2–FH 도킹 모델에서 시작한 시뮬레이션 가운데 많은 초기 구조가 안정하지 않아 이량체가 빨리 떨어졌고, cluster 5가 평균적으로 가장 안정했으며, 그 안에서 structure 4의 전체 RMSD가 가장 작았다.
- 논문의 안정성 지표는 apoE2 골격에 맞춘 뒤의 FH 골격 [[RMSD]]다. 원자료 CSV의 `rmsd_fh_fit_apoe_nm` 열이 같은 정의다.

## 내 연구와의 연결

- [[SYS-001]], [[SYS-002]]는 그 cluster 5 structure 4에서 시작한다. 두 역장의 비교는 [[SAN-261115-01]].
- 논문 본문의 다른 결과(세포·생화학 실험)는 이 노트에서 다루지 않았다.

## 데이터 출처와 라이선스

- 데이터: Matti Javanainen, Tommi Kajander, Zenodo 레코드 7533587, <https://doi.org/10.5281/zenodo.7533587>
- 논문: Chernyaeva L. et al., "Reduced binding of apoE4 to complement factor H promotes amyloid-beta oligomerization and neuroinflammation", *EMBO Reports* 24(7): e56467 (2023), <https://doi.org/10.15252/embr.202256467>
- 라이선스: Creative Commons Attribution 4.0 International (CC BY 4.0), <https://creativecommons.org/licenses/by/4.0/>
- 바꾼 점: 원본 `.edr`과 궤적에서 열을 뽑아 반올림한 가공본이다. 골격 RMSD, apoE2에 맞춘 FH RMSD, 회전 반경은 궤적에서 계산했고, `.mdp` 두 파일은 원본 그대로다. 변환 과정은 원자료 폴더의 `SOURCE.md`에 있다. 원저자는 이 샘플과 그 쓰임을 보증하지 않는다.
