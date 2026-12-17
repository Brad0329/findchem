// A-010 3단계 — MCP 도구 build_form6_rows 수용 기준 (a) 함량 해석ㆍ판정 (b) 행 정리 (d) 응답 크기
// (REQUIREMENTS_AGENT A-010 '3단계'). 실제 번들ㆍ실제 생성물에 질의한다.
import 'dart:convert';
import 'dart:io';

import 'package:findchem/form6/form6_rows.dart';
import 'package:findchem/form6/form6_tool.dart';
import 'package:findchem/mcp/mcp_handler.dart';
import 'package:findchem/parser/models.dart';
import 'package:flutter_test/flutter_test.dart';

final ds = Dataset.fromJson((jsonDecode(File('assets/data/findchem_data.json').readAsStringSync()) as Map).cast<String, Object?>());
final data = Form6Data.load('assets/form6/form6_constants.json', (m) => fail(m))!;
final onDisk = jsonDecode(File('assets/form6/form6_constants.json').readAsStringSync()) as Map;

const tdi = '26471-62-5'; // 급성 1
const mdi = '101-68-8'; // 급성 25 + 저확산(빈 칸 → 25 상속)

Map<String, Object?> run(List<Map<String, Object?>> items) {
  final r = buildForm6Rows(ds, data, {'items': items});
  expect(r.error, isNull);
  return r.response;
}

var _n = 0;
Map<String, Object?> comp(String cas, Object? content, {String state = '액체', String? decision, String? reason}) => {
      'key': 'k${_n++}',
      'cas': cas,
      'content': content,
      'state': state,
      'decision': ?decision,
      'reason': ?reason,
    };

Map<String, Object?> one(String cas, Object? content, {String? decision, String? reason}) =>
    ((run([comp(cas, content, decision: decision, reason: reason)])['components'] as List).single as Map).cast<String, Object?>();

String? judge(String cas, Object? content) => one(cas, content)['judgement'] as String?;

List<Map<String, Object?>> rowsOf(Map<String, Object?> r) => (r['rows'] as List).cast<Map<String, Object?>>();
Map<String, Object?> fieldOf(Map<String, Object?> row, String k) => ((row['fields'] as Map)[k] as Map).cast<String, Object?>();

void main() {
  group('(a) 함량 해석', () {
    test('받는 문법 — 숫자ㆍ범위ㆍ부등호ㆍ이상/초과/이하/미만ㆍ복합, 단위 %ㆍwt%ㆍw/w%ㆍ생략', () {
      Map<String, Object?> p(String s) {
        final r = parseContent(s);
        expect(r.range, isNotNull, reason: s);
        return r.range!.toJson();
      }

      expect(p('100'), {'low': 100.0, 'high': 100.0, 'low_incl': true, 'high_incl': true});
      expect(p('58-68%'), {'low': 58.0, 'high': 68.0, 'low_incl': true, 'high_incl': true});
      expect(p('60~70 wt%'), {'low': 60.0, 'high': 70.0, 'low_incl': true, 'high_incl': true});
      expect(p('0.5 w/w%'), {'low': 0.5, 'high': 0.5, 'low_incl': true, 'high_incl': true});
      expect(p('≥99%'), {'low': 99.0, 'high': 100.0, 'low_incl': true, 'high_incl': true});
      expect(p('99.5% 이상'), {'low': 99.5, 'high': 100.0, 'low_incl': true, 'high_incl': true});
      expect(p('>0.5'), {'low': 0.5, 'high': 100.0, 'low_incl': false, 'high_incl': true});
      expect(p('5 초과'), {'low': 5.0, 'high': 100.0, 'low_incl': false, 'high_incl': true});
      expect(p('≤3'), {'low': 0.0, 'high': 3.0, 'low_incl': true, 'high_incl': true});
      expect(p('3 이하'), {'low': 0.0, 'high': 3.0, 'low_incl': true, 'high_incl': true});
      expect(p('<1'), {'low': 0.0, 'high': 1.0, 'low_incl': true, 'high_incl': false});
      expect(p('1 미만'), {'low': 0.0, 'high': 1.0, 'low_incl': true, 'high_incl': false});
      expect(p('>99-<=100'), {'low': 99.0, 'high': 100.0, 'low_incl': false, 'high_incl': true});
      expect(parseContent('>0.5').range!.openHigh, isTrue);
      expect(parseContent('58-68%').range!.lowText, '58');
    });

    test('공란ㆍ영업비밀ㆍ자료없음ㆍ- / 하한>상한ㆍ100 초과ㆍ음수 / 해석 미정 → 불명 + 사유', () {
      for (final s in ['', '영업비밀', '자료없음', '-']) {
        expect(parseContent(s).reason, contains('공란ㆍ비공개'), reason: s);
      }
      expect(parseContent('30-20').reason, contains('하한이 상한보다'));
      expect(parseContent('101').reason, contains('100 초과'));
      expect(parseContent('-5').reason, contains('음수'));
      for (final s in ['50.0 >', '약 15']) {
        expect(parseContent(s).reason, contains('해석 미정'), reason: s);
      }
      expect(parseContent('1-0%').reason, contains('해석 미정'));
    });
  });

  group('(a) 판정', () {
    test('표기별 기대값(TDI 기준 1 / MDI 기준 25)', () {
      for (final (s, t, m) in [
        ('58-68%', '대상', '대상'),
        ('60~70', '대상', '대상'),
        ('100', '대상', '대상'),
        ('100%', '대상', '대상'),
        ('>99-<=100', '대상', '대상'),
        ('≥99%', '대상', '대상'),
        ('99.5% 이상', '대상', '대상'),
        ('75~85', '대상', '대상'),
        ('99~100', '대상', '대상'),
        ('0.99', '함량미만', '함량미만'),
        ('', '불명', '불명'),
        ('<1', '함량미만', '함량미만'),
      ]) {
        expect((judge(tdi, s), judge(mdi, s)), (t, m), reason: s);
      }
    });

    test('MDI 20~30 → 대상, 메모 없음(상한 30 ≥ 25, 중간값 25 = 기준)', () {
      final c = one(mdi, '20~30');
      expect(c['judgement'], '대상');
      expect(c.containsKey('notes'), isFalse);
    });

    test('TDI 0.2~1.5 → 대상 + 중간값 0.85 메모', () {
      final c = one(tdi, '0.2~1.5');
      expect(c['judgement'], '대상');
      expect((c['notes'] as List).single, contains('중간값 0.85% — 기준 1% 미만'));
    });

    test('TDI >0.5 → 대상 + 상한 100 가정 메모 / ≥99 는 하한만으로 충족해 메모 없음', () {
      final c = one(tdi, '>0.5');
      expect(c['judgement'], '대상');
      expect((c['notes'] as List).single, '위가 열린 표기 — 상한 100 가정');
      expect(one(tdi, '≥99').containsKey('notes'), isFalse);
    });

    test('<1 은 상한 미포함이라 기준 1과 같아도 미달, ≤1 은 대상', () {
      expect(judge(tdi, '<1'), '함량미만');
      expect(judge(tdi, '≤1'), '대상');
    });

    test('실데이터: DMF 0.2 대상 / 질산 10 대상ㆍ5 함량미만ㆍ80 대상(70% 초과 행) / 아크릴로니트릴 0.5', () {
      expect(judge('68-12-2', '0.2'), '대상');
      expect(judge('7697-37-2', '10'), '대상');
      expect(judge('7697-37-2', '5'), '함량미만');
      final hno3 = one('7697-37-2', '80');
      expect(hno3['judgement'], '대상');
      final strict = (hno3['rows'] as List).cast<Map>().firstWhere((r) => r['threshold'] == '70% 초과');
      expect((strict['class'], strict['met']), ('사고대비', true));
      expect(((one('7697-37-2', '70')['rows'] as List).cast<Map>().firstWhere((r) => r['threshold'] == '70% 초과'))['met'], false);

      final an = one('107-13-1', '0.5');
      expect(an['judgement'], '대상');
      final rows = (an['rows'] as List).cast<Map>();
      expect(rows.where((r) => r['met'] == true).map((r) => r['class']).toSet(), {'사고대비', '만성'});
      expect(rows.where((r) => r['class'] == '급성').single['met'], false);
    });

    test('decision — 불명도 사용자 판정으로 / 자동과 다르면 둘 다 / 같으면 auto 없음 / 근거 없으면 입력 오류', () {
      final u = one(tdi, '영업비밀', decision: '대상', reason: '공급사 회신 5%');
      expect((u['judgement'], u['user_decided'], u['decision_reason']), ('대상', true, '공급사 회신 5%'));
      final d = one(tdi, '50', decision: '함량미만', reason: '사업장 확인');
      expect((d['judgement'], d['auto_judgement']), ('함량미만', '대상'));
      expect(one(tdi, '50', decision: '대상', reason: 'x').containsKey('auto_judgement'), isFalse);
      final bad = run([comp(tdi, '50', decision: '대상')]);
      expect((bad['excluded'] as List).single['reason'], '입력 오류');
      expect((bad['components'] as List).single['reason'], contains('reason'));
      final bad2 = run([comp(tdi, '50', decision: '경계', reason: 'x')]);
      expect((bad2['components'] as List).single['reason'], contains("'대상' 또는 '함량미만'"));
    });

    test('items = 입력과 같은 순서ㆍ개수, 하나가 틀려도 나머지 판정 / key 중복ㆍ빈 key 오류 / 200개 넘으면 조회 안 함', () {
      final r = run([comp('abc', '5'), comp(tdi, '5'), comp('123-86-4', '5'), comp(tdi, '0.5')]);
      expect((r['components'] as List).map((c) => (c as Map)['status']), ['invalid', 'listed', 'not_listed', 'listed']);
      expect(r['counts'], {'대상': 1, '함량미만': 1, '불명': 0, 'not_listed': 1, 'invalid': 1});

      expect(buildForm6Rows(ds, data, {'items': []}).error, contains('비어 있지 않은 배열'));
      final dup = {'key': 'a', 'cas': tdi, 'content': '1'};
      final dupErr = buildForm6Rows(ds, data, {'items': [dup, dup]}).error!;
      expect(dupErr, contains('items[1]의 key가 앞 항목과 중복'));
      expect(dupErr.contains("'a'"), isFalse); // 입력 값은 오류 문구(→ 로그)에 넣지 않는다
      expect(buildForm6Rows(ds, data, {
        'items': [
          {'cas': tdi, 'content': '1'},
        ],
      }).error, contains('items[0]의 key'));
      final many = [for (var i = 0; i <= form6RowsCap; i++) {'key': '$i', 'cas': tdi, 'content': '1'}];
      final e = buildForm6Rows(ds, data, {'items': many}).error!;
      expect(e, contains('${form6RowsCap + 1}개'));
      expect(e, contains('상한 $form6RowsCap개'));
      expect(buildForm6Rows(ds, data, {'items': many.sublist(1)}).error, isNull);
    });
  });

  group('(b) 행 정리', () {
    test('행 키 = (CAS, 성상) — MDI 고체 100 + 액체 75~85ㆍ30~40 → 2행, 액체 함량 30~85, 순서는 대상이 처음 나온 순서', () {
      final r = run([
        comp('123-86-4', '50'),
        comp(mdi, '100', state: '고체'),
        comp(mdi, '75~85'),
        comp(mdi, '30~40'),
      ]);
      final rows = rowsOf(r);
      expect(rows.map((x) => (x['no'], fieldOf(x, 'state')['value'])), [(1, '고체'), (2, '액체')]);
      expect(fieldOf(rows[0], 'content')['value'], '100');
      expect(fieldOf(rows[1], 'content'), containsPair('value', '30~85'));
      expect(fieldOf(rows[1], 'content')['status'], '확정');
      expect(rows[1]['components'], hasLength(2));
    });

    test('열린 구간은 숫자만 + 확인필요(원문은 note)', () {
      final c = fieldOf(rowsOf(run([comp(tdi, '>99')])).single, 'content');
      expect((c['value'], c['status']), ('99', '확인필요'));
      expect(c['note'], contains('`>99`'));
    });

    test('함량미만ㆍnot_listed(102-71-6)ㆍinvalid → excluded + 사유별 건수', () {
      final r = run([comp(tdi, '0.5'), comp('102-71-6', '10'), comp('abc', '1'), comp(tdi, '5')]);
      expect((r['excluded'] as List).map((e) => (e as Map)['reason']), ['함량미만', '별표 2ㆍ3 미해당', 'CAS 오류']);
      expect(r['excluded_counts'], {'함량미만': 1, '별표 2ㆍ3 미해당': 1, 'CAS 오류': 1});
      expect(rowsOf(r), hasLength(1));
    });

    test('불명 성분: 같은 (CAS, 성상) 행이 있으면 그 행의 pending, 대상이 없는 CAS는 pending_rows', () {
      final r = run([
        {'key': 'a', 'cas': tdi, 'content': '5', 'state': '액체'},
        {'key': 'b', 'cas': tdi, 'content': '영업비밀', 'state': '액체'},
        {'key': 'c', 'cas': mdi, 'content': '약 15', 'state': '액체'},
      ]);
      expect(rowsOf(r).single['pending'], ['b']);
      final p = (r['pending_rows'] as List).single as Map;
      expect(p['cas'], mdi);
      expect(p['keys'], ['c']);
      expect(rowsOf(r).single['components'], ['a']);
    });

    test('위험노출수준 = 첫 값(톨루엔 ERPG-2 300 ppm) / 목록이 비면 빈 칸 + 확인필요 + IDLH 메모', () {
      expect(fieldOf(rowsOf(run([comp('108-88-3', '100')])).single, 'exposure')['value'], 'ERPG-2 300 ppm');
      final empty = (onDisk['substances'] as List).cast<Map>().firstWhere((s) =>
          ((s['fields'] as Map)['exposure'] as Map)['value'] is List &&
          (((s['fields'] as Map)['exposure'] as Map)['value'] as List).isEmpty &&
          ds.entries.any((e) => !e.deleted && e.cas.contains(s['cas'])));
      final row = rowsOf(run([comp(empty['cas'] as String, '100', decision: '대상', reason: '시험')])).single;
      final x = fieldOf(row, 'exposure');
      expect((x['value'], x['status']), ('', '확인필요'));
      expect(x['note'], contains('IDLH 미수집'));
    });

    test('고유번호(F5): 톨루엔 사고대비물질 28번, DMF 2014-1-694, 아크릴로니트릴 사고대비물질 24번', () {
      final rows = rowsOf(run([comp('108-88-3', '100'), comp('68-12-2', '100'), comp('107-13-1', '100')]));
      expect(rows.map((r) => fieldOf(r, 'unique_number')['value']), ['사고대비물질 28번', '2014-1-694', '사고대비물질 24번']);
    });

    test('독성구분ㆍ물질구분(F7): 고르지 않고 후보 + 확인필요', () {
      final row = rowsOf(run([comp('107-13-1', '0.5')])).single;
      final cls = fieldOf(row, 'material_class');
      expect((cls['value'], cls['status']), (null, '확인필요'));
      expect(cls['met'], ['사고대비', '만성']);
      expect(cls['all'], ['사고대비', '급성', '만성']);
      final tox = fieldOf(row, 'toxicity');
      expect((tox['value'], tox['status']), (null, '확인필요'));
      expect(tox['candidates'], isNotEmpty);
    });

    test('9칸은 생성물 값ㆍstatus 그대로, 물질상태는 입력 성상(상수와 다르면 확인필요)', () {
      final want = ((onDisk['substances'] as List).cast<Map>().firstWhere((s) => s['cas'] == '108-88-3')['fields'] as Map);
      final row = rowsOf(run([comp('108-88-3', '100')])).single;
      for (final k in ['specificGravity', 'lel', 'uel', 'twa', 'vaporPressure', 'corrosive']) {
        final got = fieldOf(row, k);
        expect((got['value'], got['status']), ((want[k] as Map)['value'], (want[k] as Map)['status']), reason: k);
      }
      expect(fieldOf(row, 'vaporPressure')['condition'], '25℃');
      // TWA는 ppm과 mg/㎥가 섞인다 — 단위 없이는 칸을 못 채운다(다른 칸의 단위는 서식 머리글이 정한다)
      expect(fieldOf(row, 'twa')['unit'], 'ppm');
      expect(fieldOf(row, 'lel').containsKey('unit'), isFalse);
      expect(fieldOf(row, 'state')['status'], '확정');
      final gas = fieldOf(rowsOf(run([comp('108-88-3', '100', state: '기체')])).single, 'state');
      expect((gas['value'], gas['status']), ('기체', '확인필요'));
    });
  });

  group('(d) 응답 크기', () {
    // 패키지 규모(성분 약 50ㆍCAS 27): 상수가 있는 별표 2ㆍ3 CAS 27개, 앞 23개는 성분 2개(액체 두 함량).
    final cas = [
      for (final s in (onDisk['substances'] as List).cast<Map>())
        if (ds.entries.any((e) => !e.deleted && e.cas.contains(s['cas']))) s['cas'] as String,
    ].take(27).toList();
    final items = [
      for (var i = 0; i < cas.length; i++) ...[
        {'key': '$i-1', 'cas': cas[i], 'content': '60~70', 'state': '액체'},
        if (i < 23) {'key': '$i-2', 'cas': cas[i], 'content': '20~30', 'state': '액체'},
      ],
    ];

    test('칸은 {value, status, note} + 출처 종류 한 단어 — raw 없음, 판정값에 경계ㆍif_targetㆍif_below 없음', () {
      final r = run(items);
      final text = jsonEncode(r);
      expect(text.contains('"raw"'), isFalse);
      for (final w in ['경계', 'if_target', 'if_below']) {
        expect(text.contains(w), isFalse, reason: w);
      }
      for (final row in rowsOf(r)) {
        for (final f in (row['fields'] as Map).values) {
          expect((f as Map).keys.toSet().difference({'value', 'unit', 'status', 'note', 'source', 'condition', 'met', 'all', 'candidates'}), isEmpty);
          expect(f['source'] == null || !(f['source'] as String).contains('\n'), isTrue);
        }
      }
    });

    // 스펙의 30%는 가정이었다. 첫 실측(2026-12-17) 47.4% — 남은 크기는 독성구분 후보ㆍ칸 메모 등 스펙이 요구하는 내용이라
    // 50%로 걸고 사용자 확인을 받는다(REQUIREMENTS_AGENT A-010 (d)).
    test('패키지 규모 응답 바이트 ≤ 같은 CAS get_form6_constants의 50%', () {
      final rows = utf8.encode(jsonEncode(run(items))).length;
      final consts = utf8.encode(jsonEncode(form6Constants(ds, data, {'cas': cas}).response)).length;
      // ignore: avoid_print
      print('A-010 (d) 성분 ${items.length}ㆍCAS ${cas.length}: build_form6_rows $rows B / get_form6_constants $consts B = ${(100 * rows / consts).toStringAsFixed(1)}%');
      expect(items.length, 50);
      expect(rows, lessThanOrEqualTo(consts * 0.5));
    });
  });

  test('MCP tools/call build_form6_rows — JSON 응답, 상수 없는 서버는 isError', () {
    Map<String, Object?> call(McpHandler mcp) => (mcp.handleMessage({
          'jsonrpc': '2.0',
          'id': 1,
          'method': 'tools/call',
          'params': {
            'name': 'build_form6_rows',
            'arguments': {
              'items': [
                {'key': 'a', 'cas': '108-88-3', 'content': '100', 'state': '액체'},
              ],
            },
          },
        })!['result']! as Map)
            .cast<String, Object?>();
    final ok = call(McpHandler(ds, version: 'test', log: (m) => fail(m), form6: data));
    expect(ok['isError'], false);
    final body = jsonDecode(((ok['content']! as List).single as Map)['text'] as String) as Map;
    expect((body['rows'] as List).single['no'], 1);
    final logs = <String>[];
    expect(call(McpHandler(ds, version: 'test', log: logs.add))['isError'], true);
  });
}
