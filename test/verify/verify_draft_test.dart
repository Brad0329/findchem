/// A-005 수용 기준 — 초안 표끼리의 기계적 불일치. 수치와 설비 이름은 모두 지어낸 예다(사업장 값은 저장소에 넣지 않는다).
library;

import 'dart:convert';
import 'dart:io';

import 'package:findchem/mcp/mcp_handler.dart';
import 'package:findchem/parser/models.dart';
import 'package:findchem/verify/verify_draft.dart';
import 'package:flutter_test/flutter_test.dart';

typedef J = Map<String, Object?>;

void main() {
  J run(List<Object?> rows, [List<Object?>? totals]) {
    final o = verifyDraft({'rows': rows, 'totals': ?totals});
    expect(o.isError, false, reason: o.error);
    return (jsonDecode(jsonEncode(o.response)) as Map).cast<String, Object?>();
  }

  J row(String sheet, J f) => {'sheet': sheet, 'where': '1쪽', 'facility': 'TK-1', 'cas': '1310-73-2', ...f};
  J cap(String sheet, String v, {String? unit = 'm3', String fac = 'TK-1'}) =>
      row(sheet, {'facility': fac, 'capacity': v, 'capacity_unit': ?unit});
  J amt(String sheet, String v, String unit, [J more = const {}]) => row(sheet, {'amount': v, 'amount_unit': unit, ...more});
  List<Map> list(J r, String k) => (r[k]! as List).cast<Map>();
  Map sum(J r, String check) => (r['summary']! as Map)[check] as Map;
  List<Map> found(J r, String check) => list(r, 'findings').where((f) => f['check'] == check).toList();
  List<Map> notice(J r, String kind) => list(r, 'notices').where((f) => f['kind'] == kind).toList();
  Iterable<Object?> reasons(J r, String check) => list(r, 'not_checked').where((f) => f['check'] == check).map((f) => f['reason']);

  /// 용량 하나를 해석한 결과(견줄 상대를 붙여 값이 응답에 나오게 한다).
  Map parsedCap(String raw, [String? unit = 'm3']) =>
      (found(run([cap('별지1', raw, unit: unit), cap('별지9', '987')]), 'capacity').single['values'] as List).first as Map;

  group('값 해석', () {
    test('값 x 개수, 쉼표, L, kg', () {
      for (final raw in ['0.05 x 2', '0.05 X 2EA', '0.05 × 2', '0.05 * 2EA']) {
        final c = parsedCap(raw);
        expect([c['each'], c['count'], c['value'], c['raw']], [0.05, 2, 0.1, raw]);
      }
      expect(parsedCap('1,200')['value'], 1200);
      expect(parsedCap('20L')['value'], 0.02);
      expect(parsedCap('0.5', '㎥')['value'], 0.5);
      final r = run([amt('별지1', '100kg', 'ton'), amt('산정표', '9', 'ton')]);
      expect((found(r, 'amount').single['values'] as List).first, containsPair('value', 0.1));
    });

    test('해석하지 못하는 모양은 원문ㆍ위치ㆍ사유와 함께 unparsed이고 비교에 쓰이지 않는다', () {
      for (final (raw, unit) in [('1미만', 'm3'), ('10~20', 'm3'), ('3,000 X 10,100H', 'm3'), ('30kg (20L)', 'm3'), ('5.0', null)]) {
        final r = run([cap('별지1', raw, unit: unit), cap('별지9', '7'), cap('산정표', '7')]);
        final u = list(r, 'unread').single;
        expect([u['kind'], u['raw'], u['where'], u['field']], ['unparsed', raw, '1쪽', 'capacity'], reason: raw);
        expect(u['reason'], isNotEmpty);
        expect(list(r, 'findings'), isEmpty);
        expect(sum(r, 'capacity'), {'compared': 1, 'matched': 1, 'mismatched': 0, 'not_checked': 1});
      }
    });

    test('비중 단위 — g/L는 1000으로 나누고, 단위 없는 1200은 unit_suspect, 공기=1은 unparsed', () {
      J sg(String v, [String? unit]) => row('별지6', {'content': '25%', 'specific_gravity': v, 'specific_gravity_unit': ?unit});
      for (final a in [sg('1200 g/L'), sg('1200', 'g/L'), sg('1.2 (물=1)'), sg('1200 (20℃)', 'g/L'), sg('1.2 g/cm³')]) {
        expect(sum(run([a, sg('1.2')]), 'gravity')['matched'], 1, reason: '$a');
      }
      final s = run([sg('1200'), sg('1.2')]);
      expect(list(s, 'unread').single['kind'], 'unit_suspect');
      expect(sum(s, 'gravity')['compared'], 0);
      expect(list(run([sg('2.5 (공기=1)'), sg('1.2')]), 'unread').single['kind'], 'unparsed');
    });

    test('빈 칸과 "-"는 해석 실패가 아니다', () {
      final r = run([cap('별지1', '-'), cap('별지9', '5'), cap('산정표', '')]);
      expect(list(r, 'unread'), isEmpty);
      expect(r['status'], 'nothing_compared');
    });

    test('숫자로 넘기면 자릿수가 사라지므로 행 오류', () {
      final r = run([
        {'sheet': '별지1', 'where': '1쪽', 'facility': 'TK-1', 'capacity': 5.0},
        cap('별지9', '5'),
        cap('산정표', '5'),
      ]);
      expect(list(r, 'row_errors').single, containsPair('row', 0));
      expect(sum(r, 'capacity')['matched'], 1);
      expect(r['status'], 'compared_with_row_errors');
    });
  });

  group('capacity', () {
    test('세 표 2.0ㆍ2.0ㆍ0.2 → 불일치 1건에 값 3개와 위치', () {
      final r = run([cap('별지1', '2.0'), cap('별지9', '2.0'), cap('산정표', '0.2')]);
      final v = (found(r, 'capacity').single['values'] as List).cast<Map>();
      expect(v.map((c) => [c['sheet'], c['raw'], c['where']]), [
        ['별지1', '2.0', '1쪽'],
        ['별지9', '2.0', '1쪽'],
        ['산정표', '0.2', '1쪽'],
      ]);
      expect(sum(r, 'capacity'), {'compared': 1, 'matched': 0, 'mismatched': 1, 'not_checked': 0});
    });

    test('적힌 자릿수의 반올림만 허용', () {
      int bad(String a, String b) => found(run([cap('별지1', a), cap('별지9', b)]), 'capacity').length;
      expect(bad('5.0', '5.04'), 0);
      expect(bad('5.0', '5.05'), 0);
      expect(bad('5.0', '5.06'), 1);
      expect(bad('0.2', '0.200'), 0);
      expect(bad('20L', '0.02'), 0);
    });

    test('하나와 합의 차이는 count_notation, 그래도 안 맞으면 불일치', () {
      for (final other in ['0.05']) {
        final r = run([cap('별지1', '0.05 x 2'), cap('별지9', other)]);
        expect(found(r, 'capacity'), isEmpty);
        expect(notice(r, 'count_notation').single['facility'], 'TK-1');
        expect(sum(r, 'capacity')['count_notation'], 1);
      }
      expect(sum(run([cap('별지1', '0.05 x 2'), cap('별지9', '0.10')]), 'capacity')['matched'], 1);
      expect(found(run([cap('별지1', '0.05 x 2'), cap('별지9', '0.07')]), 'capacity'), hasLength(1));
    });

    test('무게와 부피는 비교하지 않는다', () {
      final r = run([cap('별지1', '30kg'), cap('별지9', '0.03')]);
      expect(list(r, 'findings'), isEmpty);
      expect(reasons(r, 'capacity'), ['무게와 부피는 비교하지 않는다']);
    });

    test('설비 이름 — 공백ㆍ대소문자는 같고, 글자가 다르면 다른 설비, facility_key는 묶는다', () {
      int compared(String a, String b, [J more = const {}]) =>
          sum(run([{...cap('별지1', '1', fac: a), ...more}, {...cap('별지9', '1', fac: b), ...more}]), 'capacity')['compared'] as int;
      expect(compared('TK- 104', 'tk-104'), 1);
      expect(compared('TK-104', 'TK-104A'), 0);
      expect(compared('QT 201', 'QT-201 CAB', {'facility_key': 'QT-201'}), 1);
      final r = run([{...cap('별지1', '1', fac: 'QT 201'), 'facility_key': 'Q'}, {...cap('별지9', '9', fac: '보관함'), 'facility_key': 'Q'}]);
      expect((found(r, 'capacity').single['values'] as List).map((c) => (c as Map)['facility']), ['QT 201', '보관함']);
    });
  });

  group('amount', () {
    test('톤과 kg을 맞춰 비교한다', () {
      expect(sum(run([amt('별지1', '12.0', 'ton'), amt('산정표', '12000', 'kg')]), 'amount')['matched'], 1);
      final r = run([amt('별지1', '0.4', 'ton'), amt('산정표', '46', 'kg')]);
      expect(found(r, 'amount').single, isNot(contains('notes')));
    });

    test('개수로 나누면 같아도 불일치이고 단서를 붙인다', () {
      final r = run([amt('별지1', '100kg', 'ton', {'capacity': '0.05 x 2', 'capacity_unit': 'm3'}), amt('산정표', '50', 'kg')]);
      expect(found(r, 'amount').single['notes'], ['개수 2로 나누면 같다']);
    });

    test('물질이 다르면 비교하지 않는다. 이름만 있는 행은 같은 이름의 CAS로 묶는다', () {
      final other = {...amt('산정표', '9', 'ton'), 'cas': '7782-50-5'};
      expect(sum(run([amt('별지1', '1', 'ton'), other]), 'amount')['compared'], 0);
      final byName = {...amt('산정표', '9', 'ton'), 'substance': '가성소다'}..remove('cas');
      final r = run([amt('별지1', '1', 'ton', {'substance': '가성소다'}), byName]);
      expect(found(r, 'amount').single['substance'], '1310-73-2');
    });
  });

  group('formula', () {
    J f(String c, String? sg, String a, String unit, [J more = const {}]) => row('산정표',
        {'content': '25', 'capacity': c, 'capacity_unit': 'm3', 'specific_gravity': ?sg, 'amount': a, 'amount_unit': unit, ...more});

    test('10.0 × 1.20 — 12.0톤ㆍ12000kg은 맞고 15.0톤은 불일치 + 식과 범위', () {
      for (final (a, u) in [('12.0', 'ton'), ('12000', 'kg')]) {
        final r = run([f('10.0', '1.20', a, u)]);
        expect(sum(r, 'formula')['matched'], 1);
        expect(notice(r, 'coarse'), isEmpty);
      }
      final x = found(run([f('10.0', '1.20', '15.0', 'ton')]), 'formula').single;
      expect(x['expression'], '10.0 m³ × 1.2 = 12.0 ton');
      expect(x['expected_range_ton'], [11.89025, 12.11025]);
      expect((x['values'] as List).map((c) => (c as Map)['raw']), ['10.0', '1.20', '15.0']);
    });

    test('한 자리 숫자는 맞음이되 coarse로 드러낸다', () {
      final r = run([f('2', '1.2', '3', 'ton')]);
      expect(sum(r, 'formula')['matched'], 1);
      expect(notice(r, 'coarse').single['check'], 'formula');
    });

    test('amount_basis가 있으면 건너뛰고 근거를 남긴다', () {
      final r = run([f('10.0', '1.20', '15.0', 'ton', {'amount_basis': '실린더 충전량'})]);
      expect(found(r, 'formula'), isEmpty);
      expect(reasons(r, 'formula').single, contains('실린더 충전량'));
    });

    test('비중이 없는 행은 같은 물질ㆍ함량의 비중을 빌리고 출처를 적는다. 서로 다르면 비교하지 않는다', () {
      J b1(String a) => {...f('10.0', null, a, 'ton'), 'sheet': '별지1', 'facility': 'TK-9'};
      final r = run([b1('15.0'), f('10.0', '1.20', '12.0', 'ton')]);
      expect(found(r, 'formula').single['facility'], 'TK-9');
      expect(notice(r, 'borrowed_gravity').single['from'], allOf(containsPair('sheet', '산정표'), containsPair('raw', '1.20')));

      final d = run([b1('15.0'), f('10.0', '1.20', '12.0', 'ton'), f('10.0', '1.50', '15.0', 'ton', {'facility': 'TK-3'})]);
      expect(found(d, 'formula'), isEmpty);
      expect(reasons(d, 'formula'), ['비중이 없고, 다른 표의 비중이 서로 다르다']);

      final c = run([{...b1('15.0'), 'content': '50%'}, f('10.0', '1.20', '12.0', 'ton')]);
      expect(sum(c, 'formula'), containsPair('not_checked', 1));
    });
  });

  group('gravity', () {
    J sg(String v, String? content) => row('산정표', {'content': ?content, 'specific_gravity': v});
    test('같은 함량끼리만 비교한다', () {
      expect(found(run([sg('1.37', '25%'), sg('1.27', '25')]), 'gravity').single['content'], '25.0');
      expect(sum(run([sg('1.5', '25'), sg('1.48', '25')]), 'gravity')['matched'], 1);
      expect(sum(run([sg('1.37', '25%'), sg('2.13', '100%')]), 'gravity')['compared'], 0);
    });
    test('함량이 없으면 not_checked', () {
      final r = run([sg('1.37', null), sg('1.27', '25')]);
      expect(sum(r, 'gravity'), {'compared': 0, 'matched': 0, 'mismatched': 0, 'not_checked': 1});
      expect(reasons(r, 'gravity').single, contains('함량이 없어'));
    });
  });

  group('total', () {
    final parts = [
      for (final (i, a) in ['1.2', '0.4', '100kg'].indexed) {...amt('별지1', a, 'ton'), 'facility': 'TK-$i'},
    ];
    J total(String v, {Object? complete = true}) =>
        {'cas': '1310-73-2', 'total': v, 'unit': 'ton', 'where': '2쪽', 'complete': complete};

    test('합이 1.7이면 맞고 2.0이면 불일치 + 더한 행', () {
      expect(sum(run(parts, [total('1.7')]), 'total')['matched'], 1);
      final x = found(run(parts, [total('2.0')]), 'total').single;
      expect(x['sum_ton'], 1.7);
      expect((x['values'] as List).map((c) => (c as Map)['row']), [0, 1, 2]);
      expect((x['written'] as Map)['raw'], '2.0');
    });

    test('다른 표의 취급량은 더하지 않는다', () {
      final r = run([...parts, {...amt('산정표', '5', 'ton'), 'facility': 'TK-7'}], [total('1.7')]);
      expect(sum(r, 'total')['matched'], 1);
    });

    test('빠진 행이 있을 수 있으면 비교하지 않는다', () {
      final cases = <(List<Object?>, J)>[
        (parts, total('9', complete: false)),
        ([...parts, {...amt('별지1', '1미만', 'ton'), 'facility': 'TK-8'}], total('9')),
        ([...parts, amt('별지1', '', 'ton')], total('9')),
        ([...parts, {'sheet': '별지1'}], total('9')),
        ([...parts, {'sheet': '별지1', 'where': '1쪽', 'facility': 'TK-8', 'amount': '3ton'}], total('9')),
      ];
      for (final (rows, t) in cases) {
        final r = run(rows, [t]);
        expect(found(r, 'total'), isEmpty);
        expect(sum(r, 'total'), {'compared': 0, 'matched': 0, 'mismatched': 0, 'not_checked': 1});
        expect(reasons(r, 'total').single, isNotEmpty);
      }
      expect(list(run(parts, [total('9', complete: null)]), 'row_errors').single, containsPair('total', 0));
    });
  });

  group('응답 전체', () {
    test('불일치에 맞는 값ㆍ고칠 값 필드가 없다', () {
      final r = run([cap('별지1', '2.0'), cap('별지9', '0.2')]);
      expect(list(r, 'findings').single.keys, ['check', 'facility', 'values']);
    });

    test('한 표에만 있는 설비를 알리고, 표가 하나뿐이면 알리지 않는다', () {
      final r = run([cap('별지1', '1'), cap('산정표', '1'), cap('산정표', '1', fac: 'Tank Lorry')]);
      expect(list(r, 'only_in').single, allOf(containsPair('written', 'Tank Lorry'), containsPair('sheet', '산정표')));
      expect(list(r, 'findings'), isEmpty);
      expect(list(run([cap('별지1', '1')]), 'only_in'), isEmpty);
    });

    test('상한 500 — rows와 totals를 합해 넘으면 전체 건수를 알리고 비교하지 않는다', () {
      final t = {'total': '1', 'where': '1쪽', 'complete': false};
      expect(verifyDraft({'rows': List.filled(499, cap('별지1', '1')), 'totals': [t]}).isError, false);
      final o = verifyDraft({'rows': List.filled(500, cap('별지1', '1')), 'totals': [t]});
      expect(o.error, allOf(contains('501'), contains('500')));
    });

    test('불일치 목록은 자르지 않는다', () {
      final r = run([
        for (var i = 0; i < 240; i++) ...[cap('별지1', '1.0', fac: 'T-$i'), cap('별지9', '2.0', fac: 'T-$i')],
      ]);
      expect(found(r, 'capacity'), hasLength(240));
    });

    test('형식이 틀린 행만 빠지고 나머지는 비교된다', () {
      final r = run([
        cap('별지1', '1'), cap('별지9', '1'), '문자열', //
        {'sheet': '별지3', 'where': '1쪽'}, {'sheet': '별지1'}, {'sheet': '별지1', 'where': '1쪽', '용량': '3'},
      ]);
      expect(list(r, 'row_errors').map((e) => e['row']), [2, 3, 4, 5]);
      expect(sum(r, 'capacity')['matched'], 1);
      expect(verifyDraft({}).isError, true);
      expect(verifyDraft({'rows': [cap('별지1', '1')], 'totals': 3}).isError, true);
    });
  });

  group('MCP', () {
    late McpHandler mcp;
    final logs = <String>[];
    setUpAll(() {
      final ds = Dataset.fromJson(
        (jsonDecode(File('assets/data/findchem_data.json').readAsStringSync()) as Map).cast<String, Object?>(),
      );
      mcp = McpHandler(ds, version: 'test', log: logs.add);
    });
    setUp(logs.clear);
    Map call(J args) => (mcp.handleMessage({
          'jsonrpc': '2.0', 'id': 1, 'method': 'tools/call', 'params': {'name': verifyToolName, 'arguments': args}, //
        })!['result']! as Map);

    test('도구 호출 → JSON 응답, 설명에 개인정보 안내', () {
      final r = call({'rows': [cap('별지1', '2.0'), cap('별지9', '0.2')]});
      expect(r['isError'], false);
      expect((jsonDecode(((r['content'] as List).single as Map)['text'] as String) as Map)['findings'], hasLength(1));
      expect(verifyToolDescription, contains('사업장 이름ㆍ담당자ㆍ연락처는 넣지 않는다'));
    });

    test('실패해도 로그에 받은 값이 없다', () {
      final secret = cap('별지1', '77.7', fac: '비밀설비');
      expect(call({'rows': List.filled(501, secret)})['isError'], true);
      call({'rows': [{...secret, 'sheet': '비밀설비'}]});
      mcp.handleBody('{"rows": [{"facility": "비밀설비", "capacity": 77.7 oops');
      expect(logs, hasLength(2));
      expect(logs.join(), isNot(anyOf(contains('비밀설비'), contains('77.7'))));
    });
  });

  test('스킬 draft-check — 머리말 두 칸, 쓰는 도구가 목록에 있고, 네 가지 지시와 실측에서 고친 지시가 있다', () {
    final text = File('agent_skills/draft-check/SKILL.md').readAsStringSync().replaceAll('\r\n', '\n');
    final lines = text.split('\n');
    final head = lines.sublist(1, lines.indexOf('---', 1));
    expect([for (final l in head) l.split(':').first], ['name', 'description']);
    expect(head.first, 'name: draft-check');
    final served = {for (final t in mcpToolDefinitions()) t['name']};
    expect(text, contains('`verify_draft`'));
    expect(served, contains('verify_draft'));
    for (final rule in [
      '적힌 글자 그대로', '못 읽은 칸', '원문을 다시', '고칠 값을 정하지 않는다', //
      // 1차 실측(2026-12-22)에서 어긴 것
      '짝을 잃은 설비를 잇는다', '넣지 않은 행은 하나도 빠짐없이', '`findings`에 있는 것만', '직접 읽다 찾은 것', '위치(쪽ㆍ행)',
    ]) {
      expect(text, contains(rule));
    }
  });
}
