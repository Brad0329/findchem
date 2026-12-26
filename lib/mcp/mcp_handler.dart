/// A-001 원격 MCP — JSON-RPC 메시지 하나를 받아 응답 하나를 돌려주는 층(HTTP와 무관).
///
/// - 도구 실행은 앱ㆍ웹 판정 도우미와 **같은 [AssistTools.run]**, 도구 설명ㆍ시스템 프롬프트는
///   `lib/assist/prompt.dart` 하나다 — 두 번째 구현 금지(REQUIREMENTS_AGENT A-001).
/// - 상태가 없다: 세션 ID를 쓰지 않고, `initialize` 없이 온 `tools/call`도 처리한다
///   (Cloud Run이 인스턴스를 바꿔도 깨지지 않게).
/// - Flutter를 import하지 않는다 — `dart compile exe`로 돈다.
library;

import 'dart:convert';

import '../assist/prompt.dart';
import '../assist/tools.dart';
import '../calc/calc.dart';
import '../calc/calc_definitions.dart';
import '../classify/classify_cas.dart';
import '../form6/form6_rows.dart';
import '../form6/form6_tool.dart';
import '../parser/models.dart';
import '../verify/verify_draft.dart';
import 'manuals.dart';

/// 지원하는 MCP 프로토콜 판(최신이 앞). 클라이언트가 보낸 판이 여기 있으면 그대로 돌려준다.
const mcpProtocolVersions = ['2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05'];

/// JSON-RPC 오류 코드.
abstract final class RpcError {
  static const parse = -32700;
  static const invalidRequest = -32600;
  static const methodNotFound = -32601;
  static const invalidParams = -32602;
  static const internal = -32603;
}

class McpHandler {
  McpHandler(Dataset dataset, {required this.version, required this.log, this.form6, this.manuals})
      : _tools = AssistTools(dataset, log: log);

  /// `serverInfo.version`(배포 판 구분용).
  final String version;
  final void Function(String message) log;
  final AssistTools _tools;

  /// A-012 업무 매뉴얼 — 기동할 때 읽어 둔 것(진입점은 못 읽으면 뜨지 않는다). null이면 `get_manual`을 목록에서 뺀다(운영 — A-012 ① 중단).
  final Manuals? manuals;

  /// A-010 6호 상수 생성물. 없으면 `get_form6_constants`만 실패로 답한다(E5).
  final Form6Data? form6;

  /// 요청 본문(JSON 문자열) 하나를 처리한다. 돌려줄 응답이 없으면(알림뿐) null.
  /// 배치(배열)도 받는다 — 2025-03-26 판 클라이언트가 보낼 수 있다.
  Object? handleBody(String body) {
    final Object? decoded;
    try {
      decoded = jsonDecode(body);
    } on FormatException catch (e) {
      // 예외를 통째로 찍으면 본문 일부(사업장 값)가 로그에 남는다 — 사유와 위치만.
      log('A-001 MCP: JSON 아님 — ${e.message} (위치 ${e.offset})');
      return _error(null, RpcError.parse, 'Parse error');
    }
    if (decoded is List) {
      if (decoded.isEmpty) return _error(null, RpcError.invalidRequest, 'Empty batch');
      final out = [for (final m in decoded) handleMessage(m)].whereType<Map<String, Object?>>().toList();
      return out.isEmpty ? null : out;
    }
    return handleMessage(decoded);
  }

  /// 메시지 하나. 알림(`id` 없음)이나 응답이면 null.
  Map<String, Object?>? handleMessage(Object? msg) {
    if (msg is! Map) return _error(null, RpcError.invalidRequest, 'Invalid Request');
    final id = msg['id'];
    final method = msg['method'];
    final isNotification = !msg.containsKey('id');
    if (method is! String) {
      // 클라이언트가 보낸 응답(서버가 요청한 적 없음) — 무시하되 남긴다.
      if (msg.containsKey('result') || msg.containsKey('error')) {
        log('A-001 MCP: 요청하지 않은 응답을 받아 무시함(id=$id)');
        return null;
      }
      return _error(id, RpcError.invalidRequest, 'Invalid Request');
    }
    final params = msg['params'] is Map ? (msg['params'] as Map).cast<String, Object?>() : const <String, Object?>{};

    if (isNotification) {
      // notifications/initialized·cancelled 등 — 상태 없는 서버라 할 일이 없다.
      if (!method.startsWith('notifications/')) log('A-001 MCP: 모르는 알림 무시 — $method');
      return null;
    }

    switch (method) {
      case 'initialize':
        return _result(id, _initialize(params));
      case 'ping':
        return _result(id, const <String, Object?>{});
      case 'tools/list':
        return _result(id, {'tools': mcpToolDefinitions(withManuals: manuals != null)});
      case 'tools/call':
        return _toolsCall(id, params);
      default:
        return _error(id, RpcError.methodNotFound, 'Method not found: $method');
    }
  }

  Map<String, Object?> _initialize(Map<String, Object?> params) {
    final asked = params['protocolVersion'];
    return {
      'protocolVersion': asked is String && mcpProtocolVersions.contains(asked) ? asked : mcpProtocolVersions.first,
      'capabilities': {
        'tools': {'listChanged': false},
      },
      'serverInfo': {'name': 'findchem', 'version': version},
      'instructions': assistSystemPrompt,
    };
  }

  Map<String, Object?> _toolsCall(Object? id, Map<String, Object?> params) {
    final name = params['name'];
    if (name is! String) return _error(id, RpcError.invalidParams, 'name은 문자열이어야 합니다');
    final args = params['arguments'];
    if (args != null && args is! Map) return _error(id, RpcError.invalidParams, 'arguments는 객체여야 합니다');
    final input = args == null ? const <String, Object?>{} : (args as Map).cast<String, Object?>();
    CalcOutcome? calc;
    try {
      calc = runCalcTool(_tools.dataset, name, input) ??
          runClassifyTool(_tools.dataset, name, input) ??
          runForm6Tool(_tools.dataset, form6, name, input) ??
          runForm6RowsTool(_tools.dataset, form6, name, input) ??
          runVerifyTool(name, input) ??
          runManualTool(manuals, name, input, log);
    } catch (e, st) {
      // 계산ㆍ분류ㆍ6호ㆍ검증 도구는 입력 오류를 결과로 돌려준다 — 여기 오는 것은 코드 결함이다. 사유 없이 실패로 알리고 원인은 로그에.
      // 검증 도구는 초안 값을 통째로 받으므로 예외 문구(값이 섞일 수 있다)는 빼고 종류와 위치만 남긴다.
      log('A-004ㆍA-005ㆍA-008ㆍA-010 도구 예외($name): ${name == verifyToolName ? e.runtimeType : e}\n$st');
      calc = CalcOutcome(const {}, error: '도구 실행에 실패했습니다: ${e.runtimeType}');
    }
    final outcome = calc == null
        ? _tools.run(name, input)
        : ToolOutcome(name: name, response: calc.response, error: calc.error);
    if (outcome.isError) {
      // 도구 실패는 프로토콜 오류가 아니라 결과다 — 모델이 사유를 읽고 다시 부르게 한다.
      log('A-001 MCP: 도구 실패($name) — ${outcome.error}');
      return _result(id, {
        'content': [
          {'type': 'text', 'text': outcome.error},
        ],
        'isError': true,
      });
    }
    return _result(id, {
      'content': [
        for (final t in manualTexts(name, outcome.response) ?? [jsonEncode(outcome.response)]) {'type': 'text', 'text': t},
      ],
      'isError': false,
    });
  }

  static Map<String, Object?> _result(Object? id, Map<String, Object?> result) =>
      {'jsonrpc': '2.0', 'id': id, 'result': result};

  static Map<String, Object?> _error(Object? id, int code, String message) => {
        'jsonrpc': '2.0',
        'id': id,
        'error': {'code': code, 'message': message},
      };

  /// HTTP 층이 처리 중 예외를 만났을 때 돌려줄 오류(사유 없음 — 원인은 로그에만).
  static Map<String, Object?> internalError() => _error(null, RpcError.internal, 'Internal error');
}

/// MCP `tools/list`의 도구 배열 — [assistToolDefinitions]를 MCP 이름(`inputSchema`)으로 옮긴 것.
/// 설명ㆍ스키마는 손대지 않는다(원본은 prompt.dart 하나).
/// A-004 계산 도구 2개는 F-008 도구 뒤에 붙는다(설명 원본은 `lib/calc/calc_definitions.dart`).
/// A-008 분류 도구는 그 뒤(설명 원본은 `lib/classify/classify_cas.dart`), A-010 6호 도구 2개가 그 뒤
/// (`lib/form6/form6_tool.dart`, `lib/form6/form6_rows.dart`), A-005 검증 도구(`lib/verify/verify_draft.dart`),
/// A-012 매뉴얼 도구가 맨 뒤(`lib/mcp/manuals.dart`).
List<Map<String, Object?>> mcpToolDefinitions({bool withManuals = true}) => [
      for (final t in [
        ...assistToolDefinitions(),
        ...calcToolDefinitions(),
        ...classifyToolDefinitions(),
        ...form6ToolDefinitions(),
        ...form6RowsToolDefinitions(),
        ...verifyToolDefinitions(),
        if (withManuals) ...manualToolDefinitions(),
      ])
        {
          'name': t['name'],
          'description': t['description'],
          'inputSchema': t['input_schema'],
          'annotations': {'readOnlyHint': true, 'openWorldHint': false},
        },
    ];
