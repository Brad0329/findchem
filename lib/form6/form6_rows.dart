/// A-010 3단계 MCP 도구 `build_form6_rows` — 제품 성분(CAS·함량·성상) → 함량기준 판정 → 별지 6호서식 행 정리
/// (REQUIREMENTS_AGENT A-010 '3단계').
///
/// - 범위 함량은 **상한으로** 판정한다(전문가 ①·사용자 정리 2026-10-26). 판정값에 `경계`는 없다.
///   상한은 충족하지만 중간값이 기준에 못 미치면 `대상` + 메모. 위가 열린 표기는 상한 100으로 본다(사용자 결정 2026-12-17).
/// - 함량기준은 `lib/calc`의 [thresholdOf](빈 칸 상속ㆍ'초과' strict), 분류ㆍ물질명은 A-008 [classifyCas] — 두 번째 구현 금지.
/// - 독성구분 대표ㆍ물질구분 범위는 고르지 않는다(F7 — 전문가 ⑦⑧ 대기). 혼합 설비 함량(⑤)은 범위 밖.
/// - 서버는 제품명ㆍ사업장명을 받지 않는다 — 입력은 `{key, cas, content, state, decision?, reason?}`.
///
/// 예외를 밖으로 던지지 않는다. Flutter를 import하지 않는다.
library;

import '../calc/calc.dart' show CalcOutcome, Threshold, thresholdOf;
import '../classify/classify_cas.dart';
import '../parser/models.dart';
import 'form6_tool.dart' show Form6Data;

const form6RowsToolName = 'build_form6_rows';

/// 한 번에 받는 성분 상한. 넘으면 조회하지 않고 받은 개수를 돌려준다(조용한 절단 금지).
const form6RowsCap = 200;

// ───── 함량 해석 ─────

/// 함량 원문을 해석한 구간. 열린 쪽([lowText]/[highText]가 null)은 0ㆍ100으로 둔다.
class ContentRange {
  const ContentRange(this.low, this.high,
      {required this.lowIncl, required this.highIncl, required this.raw, this.lowText, this.highText});

  final double low;
  final double high;
  final bool lowIncl;
  final bool highIncl;
  final String raw;

  /// 원문에 있던 숫자 문자열. 열린 쪽이면 null.
  final String? lowText;
  final String? highText;

  bool get openLow => lowText == null;
  bool get openHigh => highText == null;

  Map<String, Object?> toJson() => {'low': low, 'high': high, 'low_incl': lowIncl, 'high_incl': highIncl};
}

const _num = r'(\d+(?:\.\d+)?)';
final _units = RegExp(r'\s*(?:w\s*/\s*w\s*%|wt\s*\.?\s*%|%)', caseSensitive: false);
final _single = RegExp('^$_num\$');
final _range = RegExp('^$_num\\s*[-~]\\s*$_num\$');
final _geLow = RegExp('^(?:≥|>=)\\s*$_num\$|^$_num\\s*이상\$');
final _gtLow = RegExp('^>\\s*$_num\$|^$_num\\s*초과\$');
final _leHigh = RegExp('^(?:≤|<=)\\s*$_num\$|^$_num\\s*이하\$');
final _ltHigh = RegExp('^<\\s*$_num\$|^$_num\\s*미만\$');
final _both = RegExp('^(≥|>=|>)\\s*$_num\\s*[-~]\\s*(≤|<=|<)\\s*$_num\$');
final _negative = RegExp(r'^-\s*\d');
const _undisclosed = {'', '영업비밀', '자료없음', '-'};

/// 함량 원문 → 구간. 해석하지 못하면 range가 null이고 reason에 사유.
({ContentRange? range, String? reason}) parseContent(String raw) {
  final s = raw.trim().replaceAll(_units, '').replaceAll(RegExp(r'\s+'), ' ').trim();
  if (_undisclosed.contains(raw.trim()) || _undisclosed.contains(s)) {
    return (range: null, reason: '함유량 공란ㆍ비공개 — 공급사 확인 필요');
  }
  if (_negative.hasMatch(s)) return (range: null, reason: '음수 — 원문 확인');

  String? g(RegExpMatch m) => m.group(1) ?? m.group(2);
  ContentRange? r;
  if (_single.firstMatch(s) case final m?) {
    r = ContentRange(double.parse(m[1]!), double.parse(m[1]!),
        lowIncl: true, highIncl: true, raw: raw, lowText: m[1], highText: m[1]);
  } else if (_range.firstMatch(s) case final m?) {
    r = ContentRange(double.parse(m[1]!), double.parse(m[2]!),
        lowIncl: true, highIncl: true, raw: raw, lowText: m[1], highText: m[2]);
  } else if (_geLow.firstMatch(s) case final m?) {
    r = ContentRange(double.parse(g(m)!), 100, lowIncl: true, highIncl: true, raw: raw, lowText: g(m));
  } else if (_gtLow.firstMatch(s) case final m?) {
    r = ContentRange(double.parse(g(m)!), 100, lowIncl: false, highIncl: true, raw: raw, lowText: g(m));
  } else if (_leHigh.firstMatch(s) case final m?) {
    r = ContentRange(0, double.parse(g(m)!), lowIncl: true, highIncl: true, raw: raw, highText: g(m));
  } else if (_ltHigh.firstMatch(s) case final m?) {
    r = ContentRange(0, double.parse(g(m)!), lowIncl: true, highIncl: false, raw: raw, highText: g(m));
  } else if (_both.firstMatch(s) case final m?) {
    r = ContentRange(double.parse(m[2]!), double.parse(m[4]!),
        lowIncl: m[1] != '>', highIncl: m[3] != '<', raw: raw, lowText: m[2], highText: m[4]);
  }
  if (r == null) return (range: null, reason: '해석 미정 — 원문 확인');
  if (r.low > 100 || r.high > 100) return (range: null, reason: '100 초과 — 원문 확인');
  if (r.low > r.high) return (range: null, reason: '하한이 상한보다 크다 — 해석 미정(원문 확인)');
  if (r.low == r.high && (!r.lowIncl || !r.highIncl)) return (range: null, reason: '빈 구간 — 원문 확인');
  return (range: r, reason: null);
}

// ───── 판정 ─────

double _r(double v) => (v * 1e6).roundToDouble() / 1e6;

String _fmt(double v) {
  final s = _r(v).toString();
  return s.endsWith('.0') ? s.substring(0, s.length - 2) : s;
}

/// 별지 주② 물질구분 표기.
String? _classOf(Entry e, String kind) {
  if (e.src == Source.byeolpyo3) return '사고대비';
  for (final part in kind.split(',')) {
    switch (ChemClass.ofKind(part.trim())) {
      case ChemClass.acute:
        return '급성';
      case ChemClass.chronic:
        return '만성';
      case ChemClass.eco:
        return '생태';
    }
  }
  return null; // 저확산ㆍ용액 등은 분류가 아니다
}

/// 상한 비교(전문가 ①). 상한이 미포함(`<b`)이면 b가 기준과 같아도 미달.
bool _upperMeets(Threshold t, ContentRange c) => c.highIncl ? t.met(c.high) : _r(c.high) > _r(t.pct);

/// 열린 상한을 빼고 하한만으로도 충족하는가.
bool _lowerMeets(Threshold t, ContentRange c) => c.lowIncl ? t.met(c.low) : _r(c.low) >= _r(t.pct);

({bool met, Map<String, Object?> json, String? note}) _judgeRow(Entry e, QuantityRow row, ContentRange c) {
  final t = thresholdOf(e, row);
  final cls = _classOf(e, row.kind);
  final base = <String, Object?>{
    'src': e.src.id,
    'no': e.no,
    if (cls != null) 'class': cls else 'kind': row.kind,
  };
  if (t == null) {
    const note = '숫자 함량기준이 없는 행 — 함량과 비교하지 않고 대상으로 본다';
    return (met: true, json: {...base, 'threshold': null, 'met': true}, note: note);
  }
  final met = _upperMeets(t, c);
  String? note;
  if (met && c.openHigh && !_lowerMeets(t, c)) {
    note = '위가 열린 표기 — 상한 100 가정';
  } else if (met && !c.openLow && !c.openHigh) {
    final mid = (c.low + c.high) / 2;
    if (!t.met(mid)) {
      note = '중간값 ${_fmt(mid)}% — 기준 ${_fmt(t.pct)}% ${t.strict ? '이하' : '미만'}, 여러 제품을 섞는 설비에서는 달라질 수 있음';
    }
  }
  return (
    met: met,
    // threshold = 기준 원문('10' = 이상, '70% 초과' = 초과).
    json: {...base, 'threshold': t.raw, 'met': met},
    note: note,
  );
}

// ───── 도구 ─────

const form6RowsToolDescription = '''제품 성분 목록(CAS·함량·성상)으로 함량기준을 판정하고 화학사고예방관리계획서 별지 제6호서식(유해화학물질 목록 및 명세)의 행을 정리한다.
get_form6_constants로 상수를 받아 손으로 판정ㆍ합치지 말고 이것을 쓴다. 제품명ㆍ사업장명은 보내지 않는다 — key(예: "1-2" = 제품 1의 성분 2)로 되찾는다.
- 판정: 범위 함량은 상한으로 비교한다(실무 관행 — 전문가 답, 문서화된 지침 없음). 상한이 함량기준 이상이면 대상. 중간값이 기준 미만이면 note로 알린다.
  위가 열린 표기(>x)는 상한 100으로 본다(note). 해석 못 한 함량ㆍ공란ㆍ영업비밀은 불명 — 지어 판정하지 말고 사용자에게 묻고 decision으로 다시 부른다.
- components: 입력과 같은 순서ㆍ같은 개수. judgement = 대상 / 함량미만 / 불명, 근거 행(rows)과 note.
- rows: 6호 행(키 = CAS + 성상, 연번 1부터). 칸마다 value/status/note — status가 확인필요ㆍ자료없음이면 채우지 말고 확인 요청.
  독성구분ㆍ물질구분은 고르지 않았다(후보만) — 사용자가 고른다.
- pending_rows: 대상 성분이 없고 불명만 있는 CAS. excluded: 함량미만ㆍ별표 2ㆍ3 미해당ㆍ입력 오류(사유별 건수).
- 위험노출수준의 ERPG 값은 AIHA 자료다 — 결과를 내보낼 때 aiha_notice를 함께 싣는다.
한 번에 최대 $form6RowsCap개.''';

List<Map<String, Object?>> form6RowsToolDefinitions() => [
      {
        'name': form6RowsToolName,
        'description': form6RowsToolDescription,
        'input_schema': {
          'type': 'object',
          'properties': {
            'items': {
              'type': 'array',
              'description': '성분 목록. 최대 $form6RowsCap개',
              'items': {
                'type': 'object',
                'properties': {
                  'key': {'type': 'string', 'description': '성분 식별자(중복 금지), 예: "1-2"'},
                  'cas': {'type': 'string', 'description': 'CAS 번호'},
                  'content': {'type': 'string', 'description': '함유량 원문 그대로(예: "58-68%", ">99", "영업비밀")'},
                  'state': {'type': 'string', 'description': '취급 성상(제품 MSDS 9절): 고체ㆍ액체ㆍ기체'},
                  'decision': {'type': 'string', 'enum': ['대상', '함량미만'], 'description': '사용자 판정(있으면 이 값으로)'},
                  'reason': {'type': 'string', 'description': 'decision의 근거(decision이 있으면 필수)'},
                },
                'required': ['key', 'cas', 'content'],
              },
            },
          },
          'required': ['items'],
        },
      },
    ];

/// 이름이 [form6RowsToolName]이 아니면 null(다른 도구).
CalcOutcome? runForm6RowsTool(Dataset ds, Form6Data? data, String name, Map<String, Object?> args) {
  if (name != form6RowsToolName) return null;
  if (data == null) {
    return const CalcOutcome({}, error: '이 서버에 6호서식 상수 데이터가 없어 조회하지 못했습니다');
  }
  return buildForm6Rows(ds, data, args);
}

class _Comp {
  _Comp(this.key, this.raw);
  final String key;
  final Map raw;
  String? cas;
  String? name;
  String state = '';
  String contentRaw = '';
  ContentRange? range;
  String? judgement;
  final notes = <String>[];
  final metClasses = <String>{};
  String? excludeReason;
  late Map<String, Object?> json;
}

CalcOutcome buildForm6Rows(Dataset ds, Form6Data data, Map<String, Object?> args) {
  final list = args['items'];
  if (list is! List || list.isEmpty) {
    return const CalcOutcome({}, error: 'items는 비어 있지 않은 배열이어야 합니다');
  }
  if (list.length > form6RowsCap) {
    return CalcOutcome(const {}, error: '성분이 ${list.length}개로 상한 $form6RowsCap개를 넘어 조회하지 않았습니다 — 나눠 부르세요');
  }
  final comps = <_Comp>[];
  final seen = <String>{};
  for (var i = 0; i < list.length; i++) {
    final it = list[i];
    final key = it is Map ? it['key'] : null;
    if (key is! String || key.trim().isEmpty) {
      return CalcOutcome(const {}, error: 'items[$i]의 key가 비어 있거나 문자열이 아닙니다');
    }
    // 오류 문구에 입력 값을 넣지 않는다 — MCP 층이 도구 오류를 로그에 남긴다(수용 기준 d: 입력 내용은 로그에 남기지 않는다).
    if (!seen.add(key)) return CalcOutcome(const {}, error: 'items[$i]의 key가 앞 항목과 중복입니다');
    comps.add(_Comp(key, it as Map));
  }

  final classified = classifyCas(ds, {'cas': [for (final c in comps) c.raw['cas']]});
  if (classified.error != null) return classified;
  final cItems = (classified.response['items'] as List).cast<Map<String, Object?>>();

  final byCas = <String, List<Entry>>{};
  for (final e in ds.entries) {
    if (e.deleted) continue;
    for (final c in e.cas) {
      byCas.putIfAbsent(c, () => []).add(e);
    }
  }
  for (final l in byCas.values) {
    l.sort((a, b) => a.src == b.src ? a.no.compareTo(b.no) : (a.src == Source.byeolpyo3 ? -1 : 1));
  }

  for (var i = 0; i < comps.length; i++) {
    _judge(comps[i], cItems[i], byCas);
  }

  // ── 행 정리(수용 기준 b) ──
  final rowOrder = <String>[];
  final rowComps = <String, List<_Comp>>{};
  for (final c in comps.where((c) => c.judgement == '대상')) {
    final k = '${c.cas}|${c.state}';
    if (!rowComps.containsKey(k)) rowOrder.add(k);
    rowComps.putIfAbsent(k, () => []).add(c);
  }
  final pendingByRow = <String, List<String>>{};
  final pendingRows = <String, Map<String, Object?>>{};
  for (final c in comps.where((c) => c.judgement == '불명')) {
    final k = '${c.cas}|${c.state}';
    if (rowComps.containsKey(k)) {
      pendingByRow.putIfAbsent(k, () => []).add(c.key);
    } else {
      final p = pendingRows.putIfAbsent(k, () => {
            'cas': c.cas,
            'state': c.state,
            'name': c.name,
            'keys': <String>[],
          });
      (p['keys'] as List<String>).add(c.key);
    }
  }

  final rows = <Map<String, Object?>>[
    for (var i = 0; i < rowOrder.length; i++)
      _row(i + 1, rowComps[rowOrder[i]]!, pendingByRow[rowOrder[i]] ?? const [], data, byCas),
  ];

  final excluded = [
    for (final c in comps)
      if (c.excludeReason != null) {'key': c.key, 'cas': c.cas, 'reason': c.excludeReason},
  ];
  final excludedCounts = <String, int>{};
  for (final e in excluded) {
    excludedCounts.update(e['reason']!, (n) => n + 1, ifAbsent: () => 1);
  }
  int count(String j) => comps.where((c) => c.judgement == j).length;

  return CalcOutcome({
    'total': comps.length,
    'counts': {
      '대상': count('대상'),
      '함량미만': count('함량미만'),
      '불명': count('불명'),
      'not_listed': cItems.where((c) => c['status'] == 'not_listed').length,
      'invalid': comps.where((c) => c.excludeReason == 'CAS 오류' || c.excludeReason == '입력 오류').length,
    },
    'components': [for (final c in comps) c.json],
    'rows': rows,
    'pending_rows': pendingRows.values.toList(),
    'excluded': excluded,
    'excluded_counts': excludedCounts,
    'field_notes': {
      'material_class': '함량 충족 분류(met)만 적을지 전체(all)를 적을지 고르지 않았다(전문가 ⑧ 대기) — 사용자가 고른다',
      'toxicity': 'candidates에서 대표 1개를 고르지 않았다(별지 주⑧, 전문가 ⑦ 대기) — 사용자가 고른다',
    },
    'aiha_notice': data.header['aihaNotice'],
  });
}

void _judge(_Comp c, Map<String, Object?> cls, Map<String, List<Entry>> byCas) {
  final raw = c.raw;
  final content = raw['content'];
  c.contentRaw = content == null ? '' : (content is String ? content : content.toString());
  final state = raw['state'];
  c.state = state is String ? state.trim() : '';
  final status = cls['status'] as String;
  // 입력 CAS 표기는 정리한 CAS와 다를 때만 싣는다(크기 — 수용 기준 d).
  final base = <String, Object?>{'key': c.key, 'content': c.contentRaw, 'state': c.state};

  if (status == 'invalid') {
    c.excludeReason = 'CAS 오류';
    c.json = {...base, 'input': raw['cas'], 'status': 'invalid', 'judgement': null, 'reason': cls['reason']};
    return;
  }
  c.cas = cls['cas'] as String;
  final withCas = {...base, 'cas': c.cas, if (raw['cas'] != c.cas) 'input': raw['cas']};
  if (status == 'not_listed') {
    c.excludeReason = '별표 2ㆍ3 미해당';
    c.json = {...withCas, 'status': 'not_listed', 'judgement': null};
    return;
  }
  final entries = (cls['entries'] as List).cast<Map<String, Object?>>();
  c.name = entries.first['name'] as String?;
  final common = <String, Object?>{...withCas, 'status': 'listed'};

  final decision = raw['decision'];
  final reason = raw['reason'];
  if (decision != null && decision != '대상' && decision != '함량미만') {
    c.excludeReason = '입력 오류';
    c.json = {...common, 'judgement': null, 'reason': "decision은 '대상' 또는 '함량미만'이어야 합니다"};
    return;
  }
  if (decision != null && (reason is! String || reason.trim().isEmpty)) {
    c.excludeReason = '입력 오류';
    c.json = {...common, 'judgement': null, 'reason': 'decision에는 reason(근거)이 필요합니다'};
    return;
  }

  final parsed = parseContent(c.contentRaw);
  c.range = parsed.range;
  String auto;
  final evidence = <Map<String, Object?>>[];
  if (parsed.range == null) {
    auto = '불명';
    c.notes.add(parsed.reason!);
  } else {
    var any = false;
    for (final e in byCas[c.cas] ?? const <Entry>[]) {
      for (final row in e.rows) {
        final j = _judgeRow(e, row, parsed.range!);
        evidence.add(j.json);
        if (j.met) {
          any = true;
          if (j.json['class'] case final String k) c.metClasses.add(k);
          if (j.note != null && !c.notes.contains(j.note)) c.notes.add(j.note!);
        }
      }
    }
    auto = any ? '대상' : '함량미만';
    if (!any) c.notes.clear();
  }

  c.judgement = (decision as String?) ?? auto;
  if (c.judgement == '함량미만') c.excludeReason = '함량미만';
  c.json = {
    ...common,
    if (parsed.range != null) 'range': parsed.range!.toJson(),
    'judgement': c.judgement,
    if (decision != null) ...{
      'user_decided': true,
      'decision_reason': reason,
      if (decision != auto) 'auto_judgement': auto,
    },
    if (evidence.isNotEmpty) 'rows': evidence,
    if (c.notes.isNotEmpty) 'notes': c.notes,
  };
}

Map<String, Object?> _cell(Object? value, String status, {String? note, String? source, String? condition, String? unit}) => {
      'value': value,
      if (unit != null) 'unit': unit,
      'status': status,
      if (note != null) 'note': note,
      if (source != null) 'source': source,
      if (condition != null) 'condition': condition,
    };

/// [withUnit]: TWA만 — ppm과 mg/㎥가 섞여 단위 없이는 칸을 못 채운다. 다른 칸의 단위는 서식 머리글(%ㆍmmHg)이 정한다(크기 — 수용 기준 d).
Map<String, Object?> _fromField(Map<String, Object?>? f, {bool withUnit = false}) {
  if (f == null) return _cell(null, '자료없음', note: '6호 상수 데이터에 없음 — MSDS 등에서 채운다');
  return _cell(f['value'], f['status'] as String,
      note: f['note'] as String?,
      source: (f['source'] as Map?)?['kind'] as String?,
      condition: f['condition'] as String?,
      unit: withUnit ? f['unit'] as String? : null);
}

Map<String, Object?> _row(int no, List<_Comp> comps, List<String> pending, Form6Data data, Map<String, List<Entry>> byCas) {
  final first = comps.first;
  final cas = first.cas!;
  final entries = byCas[cas] ?? const <Entry>[];
  final sub = data.byCas[cas];
  final fields = (sub?['fields'] as Map?)?.cast<String, Object?>();
  Map<String, Object?>? field(String k) => (fields?[k] as Map?)?.cast<String, Object?>();

  // 물질상태 = 입력 성상(F3). 상수와 다르면 확인필요.
  final constState = field('state');
  final Map<String, Object?> stateCell;
  if (first.state.isEmpty) {
    stateCell = _cell('', '확인필요', note: '성상 입력 없음 — 제품 MSDS 9절에서');
  } else if (constState != null && constState['status'] == '확정' && constState['value'] != first.state) {
    stateCell = _cell(first.state, '확인필요', note: "상수 물질상태 '${constState['value']}'와 다르다");
  } else {
    stateCell = _cell(first.state, '확정', source: '제품 MSDS');
  }

  // 고유번호(F5): 사고대비이면 사고대비물질 N번, 아니면 별표 2 uid.
  final acc = entries.where((e) => e.src == Source.byeolpyo3).firstOrNull;
  final Map<String, Object?> uniqueCell;
  if (acc != null) {
    uniqueCell = _cell('사고대비물질 ${acc.no}번', '확정', source: '별표 3');
  } else {
    final uids = {for (final e in entries) ?e.uid}.toList()..sort();
    uniqueCell = uids.isEmpty
        ? _cell('', '자료없음', note: '별표 2 고유번호 없음')
        : uids.length == 1
            ? _cell(uids.single, '확정', source: '별표 2')
            : _cell(uids.first, '확인필요', note: '고유번호 후보 ${uids.join(', ')}', source: '별표 2');
  }

  // 물질구분(F7): 고르지 않는다.
  final all = <String>{
    for (final e in entries)
      for (final r in e.rows) ?_classOf(e, r.kind),
  };
  const order = ['사고대비', '급성', '만성', '생태'];
  final met = {for (final c in comps) ...c.metClasses};
  final classCell = {
    ..._cell(null, '확인필요'), // 사유는 응답 머리 field_notes 한 곳(크기)
    'met': [for (final k in order) if (met.contains(k)) k],
    'all': [for (final k in order) if (all.contains(k)) k],
  };

  // 함량 칸 = 대상 성분들의 최소 하한 ~ 최대 상한. 숫자는 원문 문자열 그대로.
  final ranged = [for (final c in comps) ?c.range];
  final Map<String, Object?> contentCell;
  if (ranged.isEmpty) {
    contentCell = _cell('', '확인필요', note: '함량 불명 — 사용자 판정으로 대상');
  } else {
    final lows = ranged.where((r) => !r.openLow).toList()..sort((a, b) => a.low.compareTo(b.low));
    final highs = ranged.where((r) => !r.openHigh).toList()..sort((a, b) => b.high.compareTo(a.high));
    final lo = lows.firstOrNull;
    final hi = highs.firstOrNull;
    final String value;
    if (lo == null || hi == null || hi.high <= lo.low) {
      value = (lo ?? hi)!.lowText ?? (lo ?? hi)!.highText!;
    } else {
      value = '${lo.lowText}~${hi.highText}';
    }
    final open = [for (final r in ranged) if (r.openLow || r.openHigh) r.raw];
    final missing = comps.length - ranged.length;
    contentCell = open.isEmpty && missing == 0
        ? _cell(value, '확정')
        : _cell(value, '확인필요', note: [
            if (open.isNotEmpty) '열린 구간 원문 ${open.map((s) => '`$s`').join(', ')} — 숫자만 적었다(전문가 ⑩ 대기)',
            if (missing > 0) '함량 불명 성분 $missing개는 범위에 넣지 않았다',
          ].join(' / '));
  }

  // 독성구분(F7): 후보만.
  final ghs = field('ghs');
  final Map<String, Object?> toxCell = ghs == null
      ? _fromField(null)
      : {
          // 고르지 않은 사유는 응답 머리 field_notes 한 곳. 원천 상태가 확정이 아니면 그 메모를 싣는다.
          ..._cell(null, '확인필요',
              note: ghs['status'] == '확정' ? null : ghs['note'] as String? ?? '원천 ${ghs['status']}',
              source: (ghs['source'] as Map?)?['kind'] as String?),
          'candidates': [
            for (final g in (ghs['value'] as List? ?? const []))
              '${(g as Map)['item']} 구분 ${g['grade']}${g['hCode'] == null ? '' : ' (${g['hCode']})'}',
          ],
        };

  // 위험노출수준 = exposure 목록의 첫 값.
  final exp = field('exposure');
  final expList = (exp?['value'] as List?) ?? const [];
  final Map<String, Object?> expCell;
  if (exp == null) {
    expCell = _fromField(null);
  } else if (expList.isEmpty) {
    expCell = _cell('', '확인필요', note: '주⑨ IDLH 미수집 — 사업장 확인값');
  } else {
    final f = (expList.first as Map).cast<String, Object?>();
    expCell = _cell('${f['kind']} ${f['number'] ?? f['raw']} ${f['unit'] ?? ''}'.trim(),
        f['needsReview'] == true ? '확인필요' : exp['status'] as String,
        note: f['note'] as String?, source: (f['source'] as Map?)?['kind'] as String?);
  }

  return {
    'no': no,
    'cas': cas,
    'components': [for (final c in comps) c.key],
    if (pending.isNotEmpty) 'pending': pending,
    'fields': {
      'name': _cell(first.name, '확정', source: '고시'),
      'material_class': classCell,
      'unique_number': uniqueCell,
      'content': contentCell,
      'state': stateCell,
      'specificGravity': _fromField(field('specificGravity')),
      'lel': _fromField(field('lel')),
      'uel': _fromField(field('uel')),
      'toxicity': toxCell,
      'exposure': expCell,
      'twa': _fromField(field('twa'), withUnit: true),
      'vaporPressure': _fromField(field('vaporPressure')),
      'corrosive': _fromField(field('corrosive')),
    },
  };
}
