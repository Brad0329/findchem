---
paths:
  - "lib/parser/**"
  - "test/parser/**"
  - "scripts/oracle_*.py"
---

# PDF 파서

- 파서를 갈아야 할 때 후보를 다시 조사하지 않는다 — 검토하고 버린 후보와 사유(Dart 6종·서버측 4종·상용 API)는
  `docs/playbooks/팩_PDF_표_파싱.md`. 우리 파서의 실측·함정은 `work_log/Phase_003.md`.
- 파서는 일반 트랙이다(CLAUDE.md '작업 트랙' ①). 고시 별표용 Dart 파서의 두 번째 구현을 만들지 않는다.
