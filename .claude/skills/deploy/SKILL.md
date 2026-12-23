---
name: deploy
description: FindChem 앱(APK)을 빌드해 폰에 설치하거나, 웹을 배포하거나, 친구용 APK를 GitHub Releases에 올리는 절차. 사용자가 배포·설치·릴리스를 요청했거나, 사용자 실테스트가 필요한 변경을 커밋한 뒤 사용한다.
---

# 배포 절차 (CLAUDE.md '배포 체크리스트'의 실물)

1. **검증 — 트랙별로 다르다.** 저위험은 커밋 때 '검증 강도' 표대로 한 것 위에 더 얹지 않는다. 일반 트랙은 표의 일반 트랙 줄 전부
   (전체 테스트·구버전 데이터 마이그레이션 실측·되돌리기 경로·사용자 실테스트).
2. **APK 빌드**: `flutter build apk --split-per-abi` → `build/app/outputs/flutter-apk/app-arm64-v8a-release.apk`.
   릴리스 서명 키는 `android/key.properties` — 없으면 빌드가 거부된다(`docs/playbooks/팩_Flutter_Android.md`).
   친구 배포는 pubspec 버전을 올리고 GitHub Releases에 올린다(F-006, 같은 플레이북 '친구 배포').
3. **APK 설치**: USB 연결 후 `C:/Users/user/AppData/Local/Android/Sdk/platform-tools/adb.exe install -r <위 APK>`.
   설치 전 APK의 LastWriteTime이 방금 빌드인지 본다 — 낡은 APK도 성공으로 설치된다. `adb uninstall`은 하지 않는다(저장 목록이 지워진다).
4. **웹**: 손으로 빌드·업로드하지 않는다. master에 push하면 GitHub Actions(`.github/workflows/deploy-web.yml`)가 빌드해
   https://brad0329.github.io/findchem/ 에 올린다.
5. **실제 동작 확인은 사용자가 한다** — 실기기에서 앱 실행(런처 이름·아이콘, 검색 결과), 웹은 배포 주소. 설치·배포까지만 하고
   무엇을 보면 되는지 한 줄로 알린다.
6. commit, 원격이 있으면 push.
