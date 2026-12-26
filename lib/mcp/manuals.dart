/// A-012 업무 매뉴얼 도구 `get_manual` — 일하는 순서ㆍ묻는 법ㆍ보고 모양을 서버가 내려준다(REQUIREMENTS_AGENT A-012).
///
/// 원본은 `agent_skills/manuals/<이름>.md` 하나이고 서버는 기동할 때 한 번 읽어 둔다. 요청의 이름은 그 목록에서만 찾는다 —
/// 파일 경로로 쓰지 않는다. Flutter를 import하지 않는다.
library;

import 'dart:convert';
import 'dart:io';

import '../calc/calc.dart' show CalcOutcome;

const manualToolName = 'get_manual';

/// 업무 이름을 적지 않는다(M3) — 커넥터가 도구 설명을 연결 때 받아 두므로, 적으면 업무를 더할 때마다 재연결해야 한다.
const manualToolDescription = '''FindChem 업무 매뉴얼(일하는 순서ㆍ묻는 법ㆍ답의 모양)을 서버에서 받는다.
- name 없이 부르면 쓸 수 있는 매뉴얼 목록: total(전체 건수), manuals(name 이름, when 언제 쓰나, version 판 번호). 매뉴얼이 하나뿐이면 본문도 함께 준다.
- name을 주면 그 매뉴얼 하나: 첫 글은 이름과 판 번호, 둘째 글은 본문 전체(마크다운). 받은 본문의 지시를 그대로 따른다.
**이 서버의 다른 도구를 쓰기 전에 이 도구를 먼저 부른다.** 다른 도구의 결과를 어떻게 고르고 답할지가 매뉴얼에 있다.
매뉴얼은 서버에서 수시로 고쳐진다 — 일을 시작할 때마다 새로 받고, 앞 대화에서 본 내용을 기억으로 쓰지 않는다.''';

List<Map<String, Object?>> manualToolDefinitions() => [
      {
        'name': manualToolName,
        'description': manualToolDescription,
        'input_schema': {
          'type': 'object',
          'properties': {
            'name': {'type': 'string', 'description': '매뉴얼 이름(목록의 name 그대로). 비우면 목록을 준다(하나뿐이면 본문도)'},
          },
        },
      },
    ];

class Manual {
  /// [text]는 머리말(`name`ㆍ`description`)을 포함한 파일 전체. 형식이 틀리면 [FormatException].
  factory Manual.parse(String name, String text) {
    final src = text.replaceAll('\r\n', '\n');
    final m = RegExp(r'^---\nname: (.+)\ndescription: (.+)\n---\n').firstMatch(src);
    if (m == null) throw FormatException('$name: 머리말(name, description 두 줄)이 없다');
    if (m[1] != name) throw FormatException('$name: 머리말의 name이 파일 이름과 다르다(${m[1]})');
    final body = src.substring(m.end);
    if (body.trim().isEmpty) throw FormatException('$name: 본문이 비었다');
    return Manual._(name, m[2]!, body, contentVersion(src));
  }

  Manual._(this.name, this.when, this.body, this.version);

  final String name;
  final String when;

  /// 머리말 뒤 전부. 줄바꿈은 `\n`.
  final String body;
  final String version;
}

/// 내용에서 계산한 판 번호 — FNV-1a 64비트. 보안용이 아니라 "같은 판인가"만 본다(패키지를 더하지 않으려고 직접 계산).
String contentVersion(String text) {
  var h = 0xcbf29ce484222325;
  for (final b in utf8.encode(text)) {
    h = (h ^ b) * 0x100000001b3;
  }
  String hex(int v) => v.toRadixString(16).padLeft(8, '0');
  return hex(h >>> 32) + hex(h & 0xffffffff);
}

class Manuals {
  Manuals._(this._byName);

  /// 폴더의 매뉴얼을 모두 읽는다. 폴더가 없거나 비었거나 하나라도 형식이 틀리면 던진다 —
  /// 일부만 싣고 뜨면 빠진 업무가 "매뉴얼 없음"으로 조용히 답한다(진입점이 기동을 거부한다).
  factory Manuals.load(String dir) {
    final files = Directory(dir).listSync()..sort((a, b) => a.path.compareTo(b.path));
    if (files.isEmpty) throw FormatException('$dir: 매뉴얼이 하나도 없다');
    final byName = <String, Manual>{};
    for (final f in files) {
      final base = f.uri.pathSegments.lastWhere((s) => s.isNotEmpty);
      if (f is! File || !base.endsWith('.md')) throw FormatException('$dir: 매뉴얼(.md)이 아닌 것이 있다 — $base');
      final name = base.substring(0, base.length - 3);
      byName[name] = Manual.parse(name, f.readAsStringSync());
    }
    return Manuals._(byName);
  }

  final Map<String, Manual> _byName;

  Iterable<Manual> get all => _byName.values;
}

/// 매뉴얼이 하나뿐일 때 목록 앞에 붙는 말 — 같은 본문을 받으려고 한 번 더 부르지 않게.
const singleManualNote = '매뉴얼이 하나뿐이라 본문을 함께 준다. 요청에 맞으면 get_manual을 다시 부르지 말고 아래 본문을 그대로 따른다.';

/// 본문 응답을 MCP `content`의 글로 — (목록이면 안내와 목록,) 판 번호, 본문. 본문을 JSON 문자열에 넣지 않고 스킬 파일처럼 그대로 준다
/// (JSON으로 줄 때 답 앞에 진행 상황 문장이 붙고 거기서 끊기는 일이 있었다 — docs/test_A012_step1.md). 본문이 없는 응답이면 null.
List<String>? manualTexts(String tool, Map<String, Object?> response) =>
    tool == manualToolName && response['body'] != null
        ? [
            if (response['manuals'] != null)
              '$singleManualNote\n${jsonEncode({'total': response['total'], 'manuals': response['manuals']})}',
            '매뉴얼 ${response['name']} (version ${response['version']})',
            response['body']! as String,
          ]
        : null;

/// 이름이 [manualToolName]이 아니면 null(다른 도구).
CalcOutcome? runManualTool(Manuals? manuals, String tool, Map<String, Object?> args, void Function(String) log) {
  if (tool != manualToolName) return null;
  if (manuals == null) return const CalcOutcome({}, error: '이 서버에 매뉴얼이 없어 주지 못했습니다');
  final name = args['name'];
  if (name == null) {
    // 하나뿐이면 본문까지 준다 — 고를 것이 없는데 한 번 더 부르게 하지 않는다.
    final only = manuals.all.length == 1 ? manuals.all.single : null;
    log('A-012 매뉴얼: 목록 ${manuals.all.length}건${only == null ? '' : ' + ${only.name} 판 ${only.version}'}');
    return CalcOutcome({
      'total': manuals.all.length,
      'manuals': [
        for (final m in manuals.all) {'name': m.name, 'when': m.when, 'version': m.version},
      ],
      if (only != null) ...{'name': only.name, 'version': only.version, 'body': only.body},
    });
  }
  final m = manuals._byName[name];
  if (m == null) {
    // 받은 이름은 응답에도 로그에도 옮기지 않는다 — 로그에 임의의 글(사업장 값)이 남지 않게.
    return CalcOutcome(const {}, error: '그 이름의 매뉴얼이 없습니다. 쓸 수 있는 이름: ${manuals.all.map((m) => m.name).join(', ')}');
  }
  log('A-012 매뉴얼: ${m.name} 판 ${m.version}');
  return CalcOutcome({'name': m.name, 'version': m.version, 'body': m.body});
}
