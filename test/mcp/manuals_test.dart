/// A-012 ① 수용 기준 — 도구 `get_manual`, 매뉴얼 폴더 검사, 연결용 스킬 `findchem`.
library;

import 'dart:convert';
import 'dart:io';

import 'package:findchem/calc/calc.dart' show CalcOutcome;
import 'package:findchem/mcp/manuals.dart';
import 'package:findchem/mcp/mcp_handler.dart';
import 'package:findchem/parser/models.dart';
import 'package:flutter_test/flutter_test.dart';

const _dir = 'agent_skills/manuals';

String _read(String path) => File(path).readAsStringSync().replaceAll('\r\n', '\n');

void main() {
  final names = [
    for (final f in Directory(_dir).listSync()) f.uri.pathSegments.last.replaceAll('.md', ''),
  ]..sort();
  final logs = <String>[];
  late McpHandler mcp;

  setUpAll(() {
    final ds = Dataset.fromJson((jsonDecode(_read('assets/data/findchem_data.json')) as Map).cast<String, Object?>());
    mcp = McpHandler(ds, version: 'test', log: logs.add, manuals: Manuals.load(_dir));
  });
  setUp(logs.clear);

  (bool, List<String>) callAll(Map<String, Object?> args) {
    final r = mcp.handleMessage({
      'jsonrpc': '2.0',
      'id': 1,
      'method': 'tools/call',
      'params': {'name': 'get_manual', 'arguments': args},
    })!['result']! as Map;
    return (r['isError'] as bool, [for (final c in r['content'] as List) (c as Map)['text'] as String]);
  }

  /// 목록 응답 — 매뉴얼이 하나뿐이면 첫 글의 둘째 줄, 아니면 글 하나 전부.
  Map list() => jsonDecode(callAll({}).$2.first.split('\n').last) as Map;

  (bool, String) call(Map<String, Object?> args) {
    final (err, texts) = callAll(args);
    return (err, texts.single);
  }

  group('get_manual', () {
    test('name 없이 — 전부의 이름과 언제 쓰나 한 줄, 전체 건수', () {
      final j = list();
      final manuals = (j['manuals'] as List).cast<Map>();
      expect(callAll({}).$1, false);
      expect(names, contains('quantity-check'));
      expect(j['total'], names.length);
      expect(manuals.map((m) => m['name']), names);
      for (final m in manuals) {
        expect(_read('$_dir/${m['name']}.md'), contains('\ndescription: ${m['when']}\n'));
      }
    });

    test('name — 본문이 파일의 머리말 뒤와 글자까지 같고 목록과 같은 판 번호가 온다', () {
      final listed = {for (final m in list()['manuals'] as List) (m as Map)['name']: m['version']};
      for (final n in names) {
        final file = _read('$_dir/$n.md');
        final (err, texts) = callAll({'name': n});
        expect(err, false);
        expect(texts, ['매뉴얼 $n (version ${listed[n]})', file.substring(file.indexOf('\n---\n') + 5)]);
      }
    });

    test('한 글자만 바뀌어도 판 번호가 달라지고, 줄바꿈 방식은 영향이 없다', () {
      final file = _read('$_dir/quantity-check.md');
      final v = Manual.parse('quantity-check', file).version;
      expect(v, matches(RegExp(r'^[0-9a-f]{16}$')));
      expect(Manual.parse('quantity-check', '${file.substring(0, file.length - 2)}!\n').version, isNot(v));
      final crlf = Manual.parse('quantity-check', file.replaceAll('\n', '\r\n'));
      expect(crlf.version, v);
      expect(crlf.body, isNot(contains('\r')));
    });

    test('없는 이름·경로·문자열이 아닌 이름 — isError + 쓸 수 있는 이름, 받은 글은 응답에도 로그에도 없다', () {
      for (final bad in ['../quantity-check', '../../CLAUDE', 'quantity-check.md', '비밀회사', '', 7]) {
        logs.clear();
        final (err, text) = call({'name': bad});
        expect(err, true, reason: '$bad');
        expect(text, '그 이름의 매뉴얼이 없습니다. 쓸 수 있는 이름: ${names.join(', ')}');
        expect(logs.single, 'A-001 MCP: 도구 실패(get_manual) — $text');
      }
    });

    test('로그에 매뉴얼 이름과 판 번호가 남는다', () {
      final version = Manual.parse('quantity-check', _read('$_dir/quantity-check.md')).version;
      callAll({'name': 'quantity-check'});
      expect(logs.single, allOf(contains('quantity-check'), contains(version)));
    });

    test('매뉴얼 없이 뜬 서버(운영) — 도구 목록에 get_manual이 없고 앞 8개만', () {
      final ds = Dataset.fromJson((jsonDecode(_read('assets/data/findchem_data.json')) as Map).cast<String, Object?>());
      List<Object?> served(Manuals? m) {
        final h = McpHandler(ds, version: 'test', log: logs.add, manuals: m);
        final r = h.handleMessage({'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'})!['result']! as Map;
        return [for (final t in r['tools'] as List) (t as Map)['name']];
      }

      final all = served(Manuals.load(_dir));
      expect(all.last, 'get_manual');
      expect(served(null), all.sublist(0, 8));
    });

    test('도구 설명·입력 설명에 업무 이름이 없다(M3)', () {
      final d = jsonEncode(manualToolDefinitions());
      for (final word in [...names, '규정수량', '판정', '초안', '점검', 'MSDS', '별지', '계획서', '도면']) {
        expect(d, isNot(contains(word)));
      }
    });

    test('앞 도구 8개의 이름·설명·입력이 2026-12-26 배포본(0.10.0-a005)과 같다', () {
      // 값이 달라졌으면 옛 도구 설명을 바꾼 것이다. 일부러 바꿨다면 전문가가 커넥터를 재연결해야 하는지 보고 값을 고친다.
      final before = mcpToolDefinitions().where((t) => t['name'] != 'get_manual').toList();
      expect(before, hasLength(8));
      expect(contentVersion(jsonEncode(before)), 'e4f80efcc3822828');
    });
  });

  test('name 없이 — 매뉴얼이 하나면 목록과 본문을 함께, 둘이면 목록만', () {
    final dir = Directory.systemTemp.createTempSync('manuals');
    addTearDown(() => dir.deleteSync(recursive: true));
    void put(String n) => File('${dir.path}/$n.md').writeAsStringSync('---\nname: $n\ndescription: 언제 $n\n---\n\n본문 $n\n');
    CalcOutcome run() => runManualTool(Manuals.load(dir.path), 'get_manual', {}, logs.add)!;

    put('a');
    final one = run().response;
    final texts = manualTexts('get_manual', one)!;
    expect(texts, hasLength(3));
    expect(texts[0], startsWith('$singleManualNote\n{"total":1,'));
    expect(texts[1], '매뉴얼 a (version ${one['version']})');
    expect(texts[2], '\n본문 a\n');
    expect(logs.single, contains('a 판 ${one['version']}'));

    put('b');
    final two = run().response;
    expect(two.keys, ['total', 'manuals']);
    expect(two['total'], 2);
    expect(manualTexts('get_manual', two), isNull);
  });

  group('기동 검사 — 못 읽으면 던진다', () {
    late Directory tmp;
    setUp(() => tmp = Directory.systemTemp.createTempSync('manuals'));
    tearDown(() => tmp.deleteSync(recursive: true));

    void put(String name, String text) => File('${tmp.path}/$name').writeAsStringSync(text);

    test('폴더 없음·빈 폴더', () {
      expect(() => Manuals.load('${tmp.path}/none'), throwsA(isA<FileSystemException>()));
      expect(() => Manuals.load(tmp.path), throwsFormatException);
    });

    test('정상 파일 옆에 머리말 없음·이름 다름·본문 없음·md 아님이 하나라도 있으면', () {
      put('a.md', '---\nname: a\ndescription: 언제\n---\n본문\n');
      expect(Manuals.load(tmp.path).all.single.body, '본문\n');
      for (final (file, text) in [
        ('b.md', '본문만\n'),
        ('b.md', '---\nname: b\n---\n본문\n'),
        ('b.md', '---\nname: c\ndescription: 언제\n---\n본문\n'),
        ('b.md', '---\nname: b\ndescription: 언제\n---\n\n'),
        ('b.txt', '---\nname: b\ndescription: 언제\n---\n본문\n'),
      ]) {
        put(file, text);
        expect(() => Manuals.load(tmp.path), throwsFormatException, reason: text);
        File('${tmp.path}/$file').deleteSync();
      }
    });
  });

  test('모든 매뉴얼 — 부르는 도구가 서버 도구 목록에 있다', () {
    // 밑줄 낱말은 도구 이름이거나 응답 값이다. 응답 값은 여기 적힌 것만 허용한다 — 오타 난 도구 이름이 빠져나가지 않게.
    const responseValues = {'partial_only', 'selection_required'};
    final served = {for (final t in mcpToolDefinitions()) t['name']};
    for (final n in names) {
      final words = RegExp(r'\b[a-z]+(?:_[a-z0-9]+)+\b').allMatches(_read('$_dir/$n.md')).map((m) => m[0]!).toSet();
      expect(words.intersection(served), isNotEmpty, reason: n);
      expect(words.difference(served).difference(responseValues), isEmpty, reason: n);
    }
  });

  group('연결용 스킬 findchem', () {
    final text = _read('agent_skills/findchem/SKILL.md');
    final end = text.indexOf('\n---\n');
    final body = text.substring(end + 5);

    test('머리말은 name·description뿐, description은 claude.ai 상한 1,024자 안', () {
      final head = text.substring(4, end).split('\n');
      expect(text, startsWith('---\n'));
      expect([for (final l in head) l.split(':').first], ['name', 'description']);
      expect(head.first, 'name: findchem');
      expect(head.last.length - 'description: '.length, lessThanOrEqualTo(1024));
    });

    test('본문에 업무 규칙·규정수량 값이 없다', () {
      expect(RegExp(r'\d\s*톤|\d\*|별표|함량|성상|\d군').allMatches(body).map((m) => m[0]), isEmpty);
      final tools = RegExp(r'\b[a-z]+(?:_[a-z0-9]+)+\b').allMatches(body).map((m) => m[0]).toSet();
      expect(tools, {'get_manual'});
    });

    test('본문의 지시', () {
      for (final s in [
        '`get_manual`을 `name` 없이 부른다',
        '일을 시작할 때마다 새로 받는다',
        '기억하는 내용으로 대신하지 않는다',
        '`get_manual`을 쓸 수 없으면 시작하지 않는다',
        '커넥터를 켜 달라',
        '매뉴얼이 아직 없다',
        '진행 상황을 쓰지 않는다',
      ]) {
        expect(body, contains(s));
      }
    });
  });
}
