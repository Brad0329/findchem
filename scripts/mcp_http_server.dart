// A-001 원격 MCP 서버 진입점 — Cloud Run에서 `dart compile exe`로 돈다(배포: scripts/deploy_mcp.sh).
//
//   dart run scripts/mcp_http_server.dart          → PORT(기본 8080)에서 POST /mcp
//   FINDCHEM_DATA=<번들 JSON 경로>                  → 데이터 위치(기본 assets/data/findchem_data.json)
//   FORM6_DATA=<6호 상수 JSON 경로>                 → A-010 get_form6_constants(기본 assets/form6/form6_constants.json, 없으면 그 도구만 실패)
//   MANUALS_DIR=<매뉴얼 폴더>                       → A-012 get_manual(기본 agent_skills/manuals, 못 읽으면 기동하지 않는다.
//                                                    빈 문자열이면 일부러 끈 것 — get_manual 없이 뜬다. 운영이 이것이다)
//   ANTHROPIC_API_KEY=<키>                         → F-010 중계(POST /assist/messages)에 쓴다. 없으면 중계만 503, /mcp는 그대로
//                                                    (Cloud Run 콘솔의 환경 변수 — 저장소·스크립트에 두지 않는다)
//
// 여기에는 규칙도 문장도 없다 — 프로토콜은 lib/mcp/, 도구는 lib/assist/(앱ㆍ웹과 같은 코드)ㆍlib/calc/(A-004 계산).
// 로그는 stderr 한 줄씩(Cloud Run이 Cloud Logging으로 모은다).
import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:findchem/form6/form6_tool.dart';
import 'package:findchem/mcp/assist_proxy.dart';
import 'package:findchem/mcp/manuals.dart';
import 'package:findchem/mcp/mcp_handler.dart';
import 'package:findchem/mcp/router.dart';
import 'package:findchem/parser/models.dart';
import 'package:http/http.dart' as http;

/// 배포 판 구분용. 서버 동작을 바꾸면 올린다.
const serverVersion = '0.11.5-a006';

void log(String message) => stderr.writeln(message);

Future<void> main() async {
  final dataPath = Platform.environment['FINDCHEM_DATA'] ?? 'assets/data/findchem_data.json';
  final Dataset ds;
  try {
    ds = Dataset.fromJson((jsonDecode(File(dataPath).readAsStringSync()) as Map).cast<String, Object?>());
  } catch (e) {
    // 데이터 없이 뜨면 모든 검색이 0건으로 "없음"을 답한다 — 기동을 거부한다(fail-closed).
    log('A-001 MCP: 번들 JSON을 읽지 못해 기동 중단($dataPath) — $e');
    exit(2);
  }
  final manualsDir = Platform.environment['MANUALS_DIR'] ?? 'agent_skills/manuals';
  final Manuals? manuals;
  try {
    manuals = manualsDir.isEmpty ? null : Manuals.load(manualsDir);
  } catch (e) {
    // 매뉴얼이 빠진 채 뜨면 연결용 스킬이 "맞는 매뉴얼 없음"으로 답한다 — 기동을 거부해 앞 리비전이 계속 받게 한다.
    log('A-012 매뉴얼을 읽지 못해 기동 중단($manualsDir) — $e');
    exit(2);
  }
  final port = int.tryParse(Platform.environment['PORT'] ?? '') ?? 8080;
  // 6호 상수는 없어도 뜬다 — 그 도구만 실패로 답한다(A-010 E5). 다른 도구는 번들만 쓴다
  final form6Path = Platform.environment['FORM6_DATA'] ?? 'assets/form6/form6_constants.json';
  final form6 = Form6Data.load(form6Path, log);
  final handler = McpHandler(ds, version: serverVersion, log: log, manuals: manuals, form6: form6);
  // 키가 없어도 뜬다 — 중계만 503으로 닫히고(fail-closed) MCP 도구는 키와 무관하다.
  final assist = AssistProxy(
    apiKey: Platform.environment['ANTHROPIC_API_KEY'] ?? '',
    upstream: http.Client(),
    log: log,
  );
  final server = await HttpServer.bind(InternetAddress.anyIPv4, port);
  log('A-001 MCP: $serverVersion 기동 — 포트 $port, 데이터 $dataPath, 6호 상수 ${form6 == null ? '없음' : 'CAS ${form6.byCas.length}개'}, '
      '매뉴얼 ${manuals == null ? '끔(get_manual 없음)' : manuals.all.map((m) => '${m.name}@${m.version}').join(' ')}, '
      '중계 키 ${assist.hasKey ? '있음' : '없음(중계 503)'}');
  await for (final req in server) {
    // 요청을 기다리지 않고 받는다(동시 요청). 예외는 각 처리기 안에서 로그로 남는다.
    unawaited(routeRequest(req, mcp: handler, assist: assist, log: log));
  }
}
