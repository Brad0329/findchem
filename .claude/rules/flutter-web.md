---
paths:
  - "web/**"
  - "pubspec.yaml"
  - "assets/data/**"
  - ".github/workflows/deploy-web.yml"
---

# Flutter 웹 함정 (상세: `docs/playbooks/팩_웹_PWA.md`)

- 웹 지원 플러그인을 추가하면 첫 `flutter build web` 전에 `flutter clean` — 증분 빌드가 옛 `web_plugin_registrant.dart`를
  재사용해 그 플러그인만 빠진 채 빌드되고, 누르는 즉시 MissingPluginException이 난다(Android는 멀쩡해서 더 늦게 발견된다).
  확인은 등록 파일의 `registerWith` 목록.
- 웹 빌드 asset은 ASCII 파일명 — 한글 파일명은 경로 길이로 Windows 빌드가 실패한다.
- 다시 확인하기 전에 서비스워커를 해제한다 — 옛 빌드가 캐시로 뜬다.
