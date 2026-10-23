#!/usr/bin/env bash
# A-001 원격 MCP 서버를 Cloud Run 서울(asia-northeast3)에 배포한다 — 클라우드 세션에서 부른다.
#
#   bash scripts/gcp_auth.sh          # 세션마다 한 번(gcloud 로그인)
#   bash scripts/deploy_mcp.sh        # 컴파일 → 이미지(Cloud Build) → Cloud Run
#   bash scripts/deploy_mcp.sh --stage-only   # build/mcp/ 에 이미지 재료만 만든다(배포 안 함)
#
# 이미지 재료는 build/mcp/(gitignore)에 모은다: 이 컨테이너에서 `dart compile exe`한 실행 파일 + 번들 JSON + Dockerfile.
# 컴파일을 Cloud Build에서 하지 않는 이유: pubspec이 Flutter SDK에 의존해 dart 이미지에서 `pub get`이 안 된다.
#
# F-010 중계의 키(ANTHROPIC_API_KEY)는 여기서 넣지 않는다 — 사용자가 Cloud Run 콘솔의 환경 변수에 직접 넣고,
# 이 배포는 환경 변수 플래그를 주지 않아 서비스에 있던 값이 새 리비전에 그대로 이어진다.
# --timeout 300: 중계의 스트리밍 답(thinking 포함)이 60초를 넘을 수 있다(F-010 G5).
#
# CLOUDSDK_AUTH_ACCESS_TOKEN: 클라우드 세션 환경이 넣는 토큰이 서비스 계정 로그인을 덮어써 인증이 실패한다(2026-10-02 실측)
# — gcloud 호출에서만 뺀다.
set -euo pipefail

service="findchem-mcp"
region="asia-northeast3"
stage="build/mcp"

rm -rf "$stage"
mkdir -p "$stage"
# Linux가 아닌 PC(Windows 등)에서 부르면 Cloud Run용 Linux x64 실행 파일로 교차 컴파일한다(Dart 3.8+, 2026-10-23)
target_flags=""
if [ "$(uname -s)" != "Linux" ]; then
  target_flags="--target-os linux --target-arch x64"
fi
# shellcheck disable=SC2086 — 플래그를 낱말로 나눠 넘긴다
dart compile exe $target_flags scripts/mcp_http_server.dart -o "$stage/server"
cp assets/data/findchem_data.json "$stage/findchem_data.json"
cp assets/form6/form6_constants.json "$stage/form6_constants.json"
cat > "$stage/Dockerfile" <<'EOF'
# dart 이미지는 /runtime(실행 파일이 쓰는 최소 libc)만 빌려 온다.
FROM dart:stable AS runtime
# Windows에서 올리면 실행 파일에 실행 권한이 없어(permission denied, 2026-10-23 실측) 여기서 준다 — scratch에는 chmod가 없다.
RUN mkdir /app
COPY server /app/server
RUN chmod 755 /app/server
FROM scratch
COPY --from=runtime /runtime/ /
COPY --from=runtime /app/server /app/server
COPY findchem_data.json /app/findchem_data.json
COPY form6_constants.json /app/form6_constants.json
ENV FINDCHEM_DATA=/app/findchem_data.json
ENV FORM6_DATA=/app/form6_constants.json
CMD ["/app/server"]
EOF
echo "이미지 재료: $stage ($(du -sh "$stage" | cut -f1))"

if [ "${1:-}" = "--stage-only" ]; then
  exit 0
fi

env -u CLOUDSDK_AUTH_ACCESS_TOKEN gcloud run deploy "$service" \
  --source "$stage" \
  --region "$region" \
  --allow-unauthenticated \
  --min-instances 0 \
  --max-instances 2 \
  --memory 256Mi \
  --cpu 1 \
  --concurrency 40 \
  --timeout 300 \
  --quiet

url="$(env -u CLOUDSDK_AUTH_ACCESS_TOKEN gcloud run services describe "$service" --region "$region" --format='value(status.url)')"
echo "MCP 주소: $url/mcp"
