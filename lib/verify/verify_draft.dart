/// A-005 `verify_draft` — 계획서 초안의 표끼리 어긋난 곳과 산술이 안 맞는 곳을 찾는다(1차: 기계적 불일치).
///
/// - **어느 값이 맞는지 정하지 않는다** — 모든 값을 원문ㆍ위치와 함께 돌려주고 사람이 고른다.
/// - 값은 적힌 글자 그대로 받아 여기서만 해석ㆍ환산한다. 해석하지 못하면 추측하지 않고 `unparsed`.
/// - 오차는 적힌 자릿수의 반올림만 허용한다(REQUIREMENTS_AGENT A-005 D3).
/// - 예외를 던지지 않는다. [CalcOutcome.error]는 서버 로그에 남으므로 받은 값을 싣지 않는다.
/// - Flutter를 import하지 않는다(`dart compile exe`).
library;

import 'dart:math' as math;

import '../calc/calc.dart' show CalcOutcome, maxSpecificGravity;

const verifyToolName = 'verify_draft';

/// 한 번에 받는 행(rows + totals) 상한. 넘으면 비교하지 않고 전체 건수를 돌려준다(조용한 절단 금지).
const verifyRowCap = 500;

const verifySheets = ['별지1', '별지6', '별지9', '산정표', '도면'];
const _checks = ['capacity', 'amount', 'formula', 'gravity', 'total'];

/// 계산한 범위의 반폭이 가운데 값의 이 비율을 넘으면 느슨한 비교(`coarse`)로 표시한다.
const _coarseRatio = 0.1;
const _eps = 1e-9;

double _round(double v) => (v * 1e9).roundToDouble() / 1e9;

// ───── 값 해석 ─────

enum _Kind { volume, mass }

/// 해석한 양. [each]ㆍ[half]는 기준 단위(부피 m³, 무게 ton), [half] = 적힌 마지막 자리의 절반.
class _Qty {
  const _Qty(this.kind, this.each, this.half, this.count);
  final _Kind kind;
  final double each;
  final double half;
  final int count;

  double get total => each * count;
  _Range get range => _Range((each - half) * count, (each + half) * count);
}

class _Range {
  const _Range(this.lo, this.hi);
  final double lo;
  final double hi;

  bool overlaps(_Range o) => lo <= o.hi + _eps && o.lo <= hi + _eps;
  _Range operator *(_Range o) => _Range(lo * o.lo, hi * o.hi);
  _Range operator +(_Range o) => _Range(lo + o.lo, hi + o.hi);
  _Range operator /(int n) => _Range(lo / n, hi / n);
  bool get coarse => (hi - lo) / 2 > _coarseRatio * ((hi + lo) / 2).abs() + _eps;
  List<double> toJson() => [_round(lo), _round(hi)];
}

/// 두 값이 거친 쪽 마지막 자리의 절반 안에서 같은가.
bool _same(double a, double halfA, double b, double halfB) => (a - b).abs() <= math.max(halfA, halfB) + _eps;

const _num = r'(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)';
final _qtyRe = RegExp('^$_num\\s*([^\\d\\s.,()xX×*]+3?)?\\s*(?:[xX×*]\\s*(\\d{1,2})\\s*(?:EA|ea|Ea|개|대|기)?)?\$');
final _sgRe = RegExp('^$_num\\s*([^\\d\\s()][^\\s()]*)?\\s*(?:\\(([^()]*)\\))?\$');

const _qtyUnits = <String, (_Kind, double)>{
  'm3': (_Kind.volume, 1),
  'kl': (_Kind.volume, 1),
  'l': (_Kind.volume, 0.001),
  'ton': (_Kind.mass, 1),
  't': (_Kind.mass, 1),
  'kg': (_Kind.mass, 0.001),
  'g': (_Kind.mass, 0.000001),
};
const _sgUnits = <String, double>{
  '물=1': 1,
  'g/cm3': 1,
  'g/cc': 1,
  'g/ml': 1,
  'kg/l': 1,
  'g/l': 0.001,
  'kg/m3': 0.001,
};

String _unit(String s) => s
    .replaceAll(RegExp(r'[\s()]'), '')
    .replaceAll('㎥', 'm3')
    .replaceAll('㎤', 'cm3')
    .replaceAll('³', '3')
    .replaceAll('㎘', 'kl')
    .replaceAll('ℓ', 'l')
    .replaceAll('리터', 'l')
    .replaceAll('톤', 'ton')
    .toLowerCase();

(double, double) _number(String s) {
  final t = s.replaceAll(',', '');
  final dot = t.indexOf('.');
  final decimals = dot < 0 ? 0 : t.length - dot - 1;
  return (double.parse(t), math.pow(10, -decimals) / 2);
}

/// 값이 없다는 표기. 해석 실패가 아니라 빈 칸이다.
bool _blank(String? s) => s == null || s.trim().isEmpty || RegExp(r'^[-–—]$').hasMatch(s.trim());

/// 용량ㆍ취급량. 실패면 사유 문자열.
Object _parseQty(String raw, String? columnUnit) {
  final m = _qtyRe.firstMatch(raw.trim());
  if (m == null) return '숫자, 숫자+단위, 값 x 개수 모양이 아니다';
  final unitText = m.group(2) ?? columnUnit;
  if (_blank(unitText)) return '단위가 값에도 열 제목에도 없다';
  final u = _qtyUnits[_unit(unitText!)];
  if (u == null) return '모르는 단위다';
  final count = m.group(3) == null ? 1 : int.parse(m.group(3)!);
  if (count == 0) return '개수가 0이다';
  final (v, half) = _number(m.group(1)!);
  return _Qty(u.$1, v * u.$2, half * u.$2, count);
}

class _Sg {
  const _Sg(this.value, this.half);
  final double value;
  final double half;
  _Range get range => _Range(value - half, value + half);
}

/// 비중(물=1). 단위가 의심스러우면 [suspect], 못 읽으면 사유 문자열.
({_Sg? value, String? unparsed, String? suspect}) _parseSg(String raw, String? columnUnit) {
  ({_Sg? value, String? unparsed, String? suspect}) no(String why) => (value: null, unparsed: why, suspect: null);
  final m = _sgRe.firstMatch(raw.trim());
  if (m == null) return no('비중 숫자 하나가 아니다');
  var unitText = m.group(2);
  final cond = m.group(3);
  if (cond != null) {
    final c = cond.replaceAll(' ', '');
    if (c.contains('공기=1')) return no('증기밀도(공기=1)는 비중이 아니다');
    if (!RegExp(r'℃|°C|도|물=1').hasMatch(c)) {
      if (unitText != null || !_sgUnits.containsKey(_unit(c))) return no('괄호 안을 해석하지 못했다');
      unitText = c;
    }
  }
  unitText ??= columnUnit;
  final (v, half) = _number(m.group(1)!);
  var scale = 1.0;
  if (!_blank(unitText)) {
    final s = _sgUnits[_unit(unitText!)];
    if (s == null) return no('모르는 비중 단위다');
    scale = s;
  }
  final value = v * scale;
  if (value <= 0) return no('비중이 0이다');
  if (value > maxSpecificGravity) {
    return (value: null, unparsed: null, suspect: '물=1 비중으로는 너무 크다($maxSpecificGravity 초과) — g/L 등 다른 단위인지 확인');
  }
  return (value: _Sg(value, half * scale), unparsed: null, suspect: null);
}

/// 설비 이름 정규화 — 대문자, 하이픈 앞뒤 공백 제거, 잇단 공백 하나로(D7).
String normalizeFacility(String s) =>
    s.trim().toUpperCase().replaceAll(RegExp(r'\s*-\s*'), '-').replaceAll(RegExp(r'\s+'), ' ');

// ───── 행 ─────

const _rowFields = [
  'sheet', 'where', 'facility', 'facility_key', 'substance', 'cas', 'content', 'capacity', 'capacity_unit', //
  'specific_gravity', 'specific_gravity_unit', 'amount', 'amount_unit', 'amount_basis',
];
const _totalFields = ['substance', 'cas', 'total', 'unit', 'where'];

class _Row {
  _Row(this.index, this.f);
  final int index;
  final Map<String, String> f;
  _Qty? capacity;
  _Qty? amount;
  _Sg? sg;

  /// 해석하지 못한 칸(필드 이름).
  final bad = <String>{};
  String? substanceKey;

  String get sheet => f['sheet']!;
  String? get facilityKey {
    final k = _blank(f['facility_key']) ? f['facility'] : f['facility_key'];
    return _blank(k) ? null : normalizeFacility(k!);
  }

  /// 함량 — 숫자면 숫자로(`25%` = `25`), 아니면 공백만 뺀 원문.
  String? get content {
    if (_blank(f['content'])) return null;
    final t = f['content']!.replaceAll(RegExp(r'[\s%]'), '');
    return double.tryParse(t)?.toString() ?? t;
  }

  Map<String, Object?> cell(String field) {
    final q = field == 'capacity' ? capacity : (field == 'amount' ? amount : null);
    return {
      'row': index,
      'sheet': sheet,
      'where': f['where'],
      'facility': ?f['facility'],
      'field': field,
      'raw': f[field],
      if (q != null) ...{
        'value': _round(q.total),
        'unit': q.kind == _Kind.volume ? 'm3' : 'ton',
        if (q.count > 1) 'each': _round(q.each),
        if (q.count > 1) 'count': q.count,
      },
      if (field == 'specific_gravity' && sg != null) 'value': _round(sg!.value),
      if (field == 'specific_gravity') 'content': ?f['content'],
    };
  }
}

/// 객체의 문자열 필드를 꺼낸다. 형식이 틀리면 사유(필드 이름만, 값은 싣지 않는다).
Object _strings(Object? raw, List<String> fields, List<String> required, {List<String> other = const []}) {
  if (raw is! Map) return '객체가 아니다';
  final out = <String, String>{};
  for (final MapEntry(:key, :value) in raw.entries) {
    if (other.contains(key) || value == null) continue;
    if (!fields.contains(key)) return '모르는 필드가 있다: $key';
    if (value is! String) return '$key는 적힌 글자 그대로의 문자열이어야 한다(숫자로 넘기면 자릿수가 사라진다)';
    out[key as String] = value;
  }
  for (final r in required) {
    if (_blank(out[r])) return '$r가 없다';
  }
  return out;
}

class _Tally {
  int compared = 0, matched = 0, mismatched = 0, countNotation = 0, notChecked = 0;
  Map<String, Object?> toJson() => {
        'compared': compared,
        'matched': matched,
        'mismatched': mismatched,
        if (countNotation > 0) 'count_notation': countNotation,
        'not_checked': notChecked,
      };
}

// ───── 실행 ─────

CalcOutcome verifyDraft(Map<String, Object?> args) {
  final rawRows = args['rows'];
  final rawTotals = args['totals'] ?? const [];
  if (rawRows is! List || rawRows.isEmpty) return const CalcOutcome({}, error: 'rows는 비어 있지 않은 배열이어야 합니다');
  if (rawTotals is! List) return const CalcOutcome({}, error: 'totals는 배열이어야 합니다');
  final n = rawRows.length + rawTotals.length;
  if (n > verifyRowCap) {
    return CalcOutcome(const {},
        error: 'rows와 totals가 모두 $n행으로 상한 $verifyRowCap행을 넘어 비교하지 않았습니다 — 단위공장 등으로 나눠 부르세요');
  }
  return CalcOutcome(_Run(rawRows, rawTotals).run());
}

class _Run {
  _Run(this.rawRows, this.rawTotals);
  final List rawRows;
  final List rawTotals;

  final rows = <_Row>[];
  final rowErrors = <Map<String, Object?>>[];
  final findings = <Map<String, Object?>>[];
  final notices = <Map<String, Object?>>[];
  final unread = <Map<String, Object?>>[];
  final tally = {for (final c in _checks) c: _Tally()};

  /// 검사 + 사유 → 행 번호(같은 사유는 한 건으로 묶되 행은 모두 싣는다).
  final skipped = <(String, String), List<Object>>{};

  void skip(String check, String why, Iterable<Object> where) {
    tally[check]!.notChecked++;
    skipped.putIfAbsent((check, why), () => []).addAll(where);
  }

  Map<String, Object?> run() {
    _read();
    final nameToCas = _nameToCas();
    for (final r in rows) {
      r.substanceKey = _substanceKey(r.f, nameToCas);
    }
    _capacity();
    _amount();
    _gravity();
    _formula();
    _totals(nameToCas);

    final compared = tally.values.fold(0, (s, t) => s + t.compared);
    return {
      'tool': verifyToolName,
      'status': compared == 0
          ? 'nothing_compared'
          : rowErrors.isEmpty
              ? 'compared'
              : 'compared_with_row_errors',
      'summary': {for (final c in _checks) c: tally[c]!.toJson()},
      'findings': findings,
      'notices': notices,
      'unread': unread,
      'not_checked': [
        for (final MapEntry(key: (check, why), value: at) in skipped.entries) {'check': check, 'reason': why, 'rows': at},
      ],
      'only_in': _onlyIn(),
      'row_errors': rowErrors,
      'rules': [
        '어느 값이 맞는지는 이 도구가 정하지 않는다 — 원문을 다시 열어 잘못 옮긴 것인지부터 확인할 것',
        '오차는 적힌 자릿수의 반올림만 허용한다. 식과 합계는 반올림 전일 수 있는 범위끼리 겹치면 맞는 것으로 본다',
        '환산: L → m³, kg → ton, 비중 g/Lㆍkg/m³ → 1000으로 나눔',
      ],
    };
  }

  void _read() {
    for (var i = 0; i < rawRows.length; i++) {
      final s = _strings(rawRows[i], _rowFields, ['sheet', 'where']);
      if (s is String) {
        rowErrors.add({'row': i, 'reason': s});
        continue;
      }
      final r = _Row(i, s as Map<String, String>);
      if (!verifySheets.contains(r.sheet)) {
        rowErrors.add({'row': i, 'reason': 'sheet는 ${verifySheets.join('ㆍ')} 중 하나여야 한다'});
        continue;
      }
      rows.add(r);
      void bad(String field, String kind, String why) {
        r.bad.add(field);
        unread.add({'kind': kind, ...r.cell(field), 'reason': why});
      }

      if (!_blank(r.f['capacity'])) {
        final q = _parseQty(r.f['capacity']!, r.f['capacity_unit']);
        q is _Qty ? r.capacity = q : bad('capacity', 'unparsed', q as String);
      }
      if (!_blank(r.f['amount'])) {
        final q = _parseQty(r.f['amount']!, r.f['amount_unit']);
        if (q is _Qty && q.kind == _Kind.mass) {
          r.amount = q;
        } else {
          bad('amount', 'unparsed', q is String ? q : '취급량이 무게가 아니라 부피다');
        }
      }
      if (!_blank(r.f['specific_gravity'])) {
        final p = _parseSg(r.f['specific_gravity']!, r.f['specific_gravity_unit']);
        r.sg = p.value;
        if (p.unparsed != null) bad('specific_gravity', 'unparsed', p.unparsed!);
        if (p.suspect != null) bad('specific_gravity', 'unit_suspect', p.suspect!);
      }
    }
  }

  /// 이름 → CAS. 같은 이름에 CAS가 하나뿐일 때만(D8).
  Map<String, String> _nameToCas() {
    final all = <String, Set<String>>{};
    for (final f in [for (final r in rows) r.f, for (final t in rawTotals) if (t is Map) t]) {
      final name = f['substance'];
      final cas = f['cas'];
      if (name is String && cas is String && !_blank(name) && !_blank(cas)) {
        all.putIfAbsent(name.trim(), () => {}).add(cas.trim());
      }
    }
    return {
      for (final MapEntry(:key, :value) in all.entries)
        if (value.length == 1) key: value.single,
    };
  }

  String? _substanceKey(Map<String, String> f, Map<String, String> nameToCas) {
    if (!_blank(f['cas'])) return f['cas']!.trim();
    if (_blank(f['substance'])) return null;
    final name = f['substance']!.trim();
    return nameToCas[name] ?? name;
  }

  Map<K, List<_Row>> _group<K extends Object>(K? Function(_Row) key) {
    final out = <K, List<_Row>>{};
    for (final r in rows) {
      final k = key(r);
      if (k != null) out.putIfAbsent(k, () => []).add(r);
    }
    return out;
  }

  static bool _allSame<T>(List<T> v, bool Function(T, T) same) {
    for (var i = 0; i < v.length; i++) {
      for (var j = i + 1; j < v.length; j++) {
        if (!same(v[i], v[j])) return false;
      }
    }
    return true;
  }

  static bool _sameQty(_Qty a, _Qty b) => _same(a.total, a.half * a.count, b.total, b.half * b.count);

  /// 하나의 양과 합 중 무엇을 적었는지만 다른가 — 값마다 하나/합을 골라 모두 같아지는 기준값이 있는지 본다.
  static bool _countNotation(List<_Qty> v) {
    if (v.every((q) => q.count == 1)) return false;
    List<(double, double)> forms(_Qty q) => [(q.total, q.half * q.count), if (q.count > 1) (q.each, q.half)];
    return v.expand(forms).any((ref) => v.every((q) => forms(q).any((f) => _same(ref.$1, ref.$2, f.$1, f.$2))));
  }

  void _capacity() {
    for (final r in rows) {
      if (r.facilityKey == null && !_blank(r.f['capacity'])) skip('capacity', '설비 이름이 없다', [r.index]);
    }
    for (final MapEntry(key: fac, value: group) in _group((r) => r.facilityKey).entries) {
      final written = group.where((r) => !_blank(r.f['capacity'])).toList();
      if (written.length < 2) continue;
      final volumes = written.where((r) => r.capacity?.kind == _Kind.volume).toList();
      final masses = written.where((r) => r.capacity?.kind == _Kind.mass).toList();
      final rest = [
        if (masses.isNotEmpty && volumes.isNotEmpty) '무게와 부피는 비교하지 않는다',
        if (written.any((r) => r.capacity == null)) '해석하지 못한 용량이 있다',
      ];
      for (final why in rest) {
        skip('capacity', why, written.map((r) => r.index));
      }
      for (final set in [volumes, masses]) {
        if (set.length < 2) continue;
        final t = tally['capacity']!..compared += 1;
        final values = [for (final r in set) r.capacity!];
        if (_allSame(values, _sameQty)) {
          t.matched++;
          continue;
        }
        final cells = [for (final r in set) r.cell('capacity')];
        if (_countNotation(values)) {
          t.countNotation++;
          notices.add({
            'kind': 'count_notation',
            'facility': fac,
            'values': cells,
            'note': '설비 하나의 용량을 적은 곳과 여러 개의 합을 적은 곳이 섞여 있다',
          });
        } else {
          t.mismatched++;
          findings.add({'check': 'capacity', 'facility': fac, 'values': cells});
        }
      }
    }
  }

  void _amount() {
    for (final r in rows) {
      if (_blank(r.f['amount'])) continue;
      if (r.facilityKey == null || r.substanceKey == null) skip('amount', '설비 이름이나 물질이 없다', [r.index]);
    }
    final groups = _group((r) => r.facilityKey == null || r.substanceKey == null ? null : (r.facilityKey!, r.substanceKey!));
    for (final MapEntry(key: (fac, sub), value: group) in groups.entries) {
      final written = group.where((r) => !_blank(r.f['amount'])).toList();
      if (written.length < 2) continue;
      final set = written.where((r) => r.amount != null).toList();
      if (set.length < written.length) skip('amount', '해석하지 못한 취급량이 있다', written.map((r) => r.index));
      if (set.length < 2) continue;
      final t = tally['amount']!..compared += 1;
      final values = [for (final r in set) r.amount!];
      if (_allSame(values, _sameQty)) {
        t.matched++;
        continue;
      }
      t.mismatched++;
      // 같은 설비 용량에 적힌 개수로 나누면 같아지는가 — 불일치라는 판정은 바꾸지 않고 단서만 붙인다.
      final counts = {for (final r in rows) if (r.facilityKey == fac && (r.capacity?.count ?? 1) > 1) r.capacity!.count};
      final notes = [
        for (final c in counts)
          if (_sameByCount(values, c)) '개수 $c로 나누면 같다',
      ];
      findings.add({
        'check': 'amount',
        'facility': fac,
        'substance': sub,
        'values': [for (final r in set) r.cell('amount')],
        if (notes.isNotEmpty) 'notes': notes,
      });
    }
  }

  static bool _sameByCount(List<_Qty> v, int c) {
    List<(double, double)> forms(_Qty q) => [(q.total, q.half * q.count), (q.total / c, q.half * q.count / c)];
    return v.expand(forms).any((ref) => v.every((q) => forms(q).any((f) => _same(ref.$1, ref.$2, f.$1, f.$2))));
  }

  static bool _sameSg(_Sg a, _Sg b) => _same(a.value, a.half, b.value, b.half);

  void _gravity() {
    for (final r in rows) {
      if (_blank(r.f['specific_gravity'])) continue;
      if (r.substanceKey == null) {
        skip('gravity', '물질이 없다', [r.index]);
      } else if (r.sg == null) {
        skip('gravity', '비중을 해석하지 못했거나 단위가 의심스럽다', [r.index]);
      } else if (r.content == null) {
        skip('gravity', '함량이 없어 같은 함량인지 알 수 없다', [r.index]);
      }
    }
    final groups = _group((r) => r.sg == null || r.substanceKey == null || r.content == null ? null : (r.substanceKey!, r.content!));
    for (final MapEntry(key: (sub, content), value: set) in groups.entries) {
      if (set.length < 2) continue;
      final t = tally['gravity']!..compared += 1;
      if (_allSame([for (final r in set) r.sg!], _sameSg)) {
        t.matched++;
        continue;
      }
      t.mismatched++;
      findings.add({
        'check': 'gravity',
        'substance': sub,
        'content': content,
        'values': [for (final r in set) r.cell('specific_gravity')],
      });
    }
  }

  /// 비중 칸이 빈 행이 빌려 쓸 비중(D10). 없거나 서로 다르면 사유.
  Object _borrowSg(_Row r) {
    if (r.substanceKey == null || r.content == null) return '비중이 없고, 물질이나 함량이 없어 다른 표의 비중을 쓸 수 없다';
    final from = rows.where((x) => x.sg != null && x.substanceKey == r.substanceKey && x.content == r.content).toList();
    if (from.isEmpty) return '비중이 없고, 같은 물질ㆍ같은 함량의 비중이 다른 표에도 없다';
    if (!_allSame([for (final x in from) x.sg!], _sameSg)) return '비중이 없고, 다른 표의 비중이 서로 다르다';
    return from.reduce((a, b) => a.sg!.half <= b.sg!.half ? a : b);
  }

  void _formula() {
    for (final r in rows) {
      if (_blank(r.f['amount'])) continue;
      final basis = r.f['amount_basis'];
      final cap = r.capacity;
      final why = !_blank(basis)
          ? '용량 × 비중으로 구한 값이 아니다: ${basis!.trim()}'
          : r.amount == null
              ? '취급량을 해석하지 못했다'
              : r.bad.contains('capacity')
                  ? '용량을 해석하지 못했다'
                  : cap == null
                      ? '용량이 없다'
                      : cap.kind == _Kind.mass
                          ? '용량 칸이 무게다'
                          : r.bad.contains('specific_gravity')
                              ? '비중을 해석하지 못했거나 단위가 의심스럽다'
                              : null;
      if (why != null) {
        skip('formula', why, [r.index]);
        continue;
      }
      var source = r;
      if (r.sg == null) {
        final b = _borrowSg(r);
        if (b is String) {
          skip('formula', b, [r.index]);
          continue;
        }
        source = b as _Row;
        notices.add({'kind': 'borrowed_gravity', 'row': r.index, 'from': source.cell('specific_gravity')});
      }
      final sg = source.sg!;
      final expected = cap!.range * sg.range;
      final t = tally['formula']!..compared += 1;
      final detail = <String, Object?>{
        'facility': ?r.facilityKey,
        'substance': ?r.substanceKey,
        'values': [r.cell('capacity'), source.cell('specific_gravity'), r.cell('amount')],
        'expression': '${_round(cap.total)} m³ × ${_round(sg.value)} = ${_round(cap.total * sg.value)} ton',
        'expected_range_ton': expected.toJson(),
      };
      if (expected.overlaps(r.amount!.range)) {
        t.matched++;
        if (expected.coarse) notices.add({'kind': 'coarse', 'check': 'formula', ...detail});
      } else {
        t.mismatched++;
        findings.add({
          'check': 'formula',
          ...detail,
          if (cap.count > 1 && (expected / cap.count).overlaps(r.amount!.range)) 'notes': ['${cap.count}개가 아니라 하나로 계산하면 맞는다'],
        });
      }
    }
  }

  void _totals(Map<String, String> nameToCas) {
    for (var i = 0; i < rawTotals.length; i++) {
      final raw = rawTotals[i];
      final s = _strings(raw, _totalFields, ['total', 'where'], other: const ['complete']);
      final complete = raw is Map ? raw['complete'] : null;
      final error = s is String ? s : (complete is! bool ? 'complete는 true/false여야 한다' : null);
      if (error != null) {
        rowErrors.add({'total': i, 'reason': error});
        continue;
      }
      final f = s as Map<String, String>;
      final at = ['totals[$i]'];
      final key = _substanceKey(f, nameToCas);
      if (key == null) {
        skip('total', '물질이 없다', at);
        continue;
      }
      final q = _parseQty(f['total']!, f['unit']);
      final cell = <String, Object?>{'total': i, 'where': f['where'], 'field': 'total', 'raw': f['total']};
      if (q is! _Qty || q.kind != _Kind.mass) {
        final why = q is String ? q : '합계가 무게가 아니다';
        unread.add({'kind': 'unparsed', ...cell, 'reason': why});
        skip('total', '적힌 합계를 해석하지 못했다', at);
        continue;
      }
      final sheet1 = rows.where((r) => r.sheet == '별지1').toList();
      final parts = sheet1.where((r) => r.substanceKey == key).toList();
      final why = complete != true
          ? '별지 1의 행을 빠짐없이 넣지 않았다(complete: false)'
          : rowErrors.any((e) => e.containsKey('row'))
              ? '형식이 틀려 빠진 행이 있어 합이 모자랄 수 있다'
              : sheet1.any((r) => r.substanceKey == null)
                  ? '별지 1에 물질을 모르는 행이 있다'
                  : parts.isEmpty
                      ? '이 물질의 별지 1 행이 없다'
                      : parts.any((r) => r.amount == null)
                          ? '취급량이 비었거나 해석하지 못한 행이 있다'
                          : null;
      if (why != null) {
        skip('total', why, at);
        continue;
      }
      final sum = parts.map((r) => r.amount!.range).reduce((a, b) => a + b);
      final t = tally['total']!..compared += 1;
      final detail = <String, Object?>{
        'substance': key,
        'written': {...cell, 'value': _round(q.total), 'unit': 'ton'},
        'sum_ton': _round(parts.fold(0.0, (a, r) => a + r.amount!.total)),
        'expected_range_ton': sum.toJson(),
        'values': [for (final r in parts) r.cell('amount')],
      };
      if (sum.overlaps(q.range)) {
        t.matched++;
        if (sum.coarse) notices.add({'kind': 'coarse', 'check': 'total', ...detail});
      } else {
        t.mismatched++;
        findings.add({'check': 'total', ...detail});
      }
    }
  }

  /// 한 표에만 있는 설비. 설비가 적힌 표가 하나뿐이면 견줄 것이 없다.
  List<Map<String, Object?>> _onlyIn() {
    final groups = _group((r) => r.facilityKey);
    if ({for (final g in groups.values) for (final r in g) r.sheet}.length < 2) return const [];
    return [
      for (final MapEntry(key: fac, value: g) in groups.entries)
        if ({for (final r in g) r.sheet}.length == 1)
          {'facility': fac, 'written': g.first.f['facility'], 'sheet': g.first.sheet, 'where': [for (final r in g) r.f['where']]},
    ];
  }
}

// ───── 도구 설명 ─────

const verifyToolDescription = '''계획서 초안의 표끼리 어긋난 곳과 산술이 안 맞는 곳을 찾는다. 어느 값이 맞는지는 정하지 않는다.
검사 5가지: capacity(같은 설비의 설계용량) / amount(같은 설비ㆍ물질의 취급량) / formula(용량 × 비중 ↔ 취급량) /
gravity(같은 물질ㆍ같은 함량의 비중) / total(별지 1 설비별 취급량의 합 ↔ 적힌 최대보유량).
- 값은 **표에 적힌 글자 그대로** 문자열로 넣는다. 환산ㆍ반올림ㆍ오타 수정을 하지 않는다 — 고치면 찾아야 할 불일치가 사라진다.
  단위가 열 제목에만 있으면 *_unit에 넣는다. 못 읽은 칸은 비우고 짐작해 채우지 않는다.
- 설비 하나에 한 행. 같은 설비인데 표마다 이름이 다르면 사용자가 확인한 뒤 facility_key를 같게 준다.
- 물질은 되도록 cas로 준다(표마다 이름이 다르게 적힌다). 충전량처럼 용량×비중이 아닌 취급량은 amount_basis에 근거를 적는다.
- 사업장 이름ㆍ담당자ㆍ연락처는 넣지 않는다.
응답: summary(검사별 compared/matched/mismatched/not_checked), findings(불일치 — values에 모든 값의 원문ㆍ표ㆍ위치),
notices(count_notation = 하나와 합 표기 차이, coarse = 자릿수가 적어 느슨하게 맞은 것, borrowed_gravity = 다른 표의 비중을 쓴 행),
unread(unparsed = 해석 못 한 칸, unit_suspect = 단위가 의심되는 비중), not_checked(비교하지 못한 것과 사유), only_in(한 표에만 있는 설비),
row_errors(형식이 틀려 빠진 행). status가 nothing_compared면 비교한 것이 없다 — 이상이 없다는 뜻이 아니다.
불일치는 원문을 다시 열어 잘못 옮긴 것인지 확인한 뒤 알린다.''';

Map<String, Object?> _s(String d) => {'type': 'string', 'description': d};

List<Map<String, Object?>> verifyToolDefinitions() => [
      {
        'name': verifyToolName,
        'description': verifyToolDescription,
        'input_schema': {
          'type': 'object',
          'properties': {
            'rows': {
              'type': 'array',
              'description': '표의 행. totals와 합해 최대 $verifyRowCap개',
              'items': {
                'type': 'object',
                'properties': {
                  'sheet': {'type': 'string', 'enum': verifySheets, 'description': '어느 표인지(산정표 = 예비시나리오 대상 산정표)'},
                  'where': _s('위치 — 쪽ㆍ행, 예: "3쪽 5행"'),
                  'facility': _s('구분기호나 설비 이름, 적힌 그대로'),
                  'facility_key': _s('이름이 달라도 같은 설비라고 사용자가 확인했을 때만, 묶을 이름'),
                  'substance': _s('물질 이름'),
                  'cas': _s('CAS 번호'),
                  'content': _s('함량, 적힌 그대로(예: "25%")'),
                  'capacity': _s('설계용량, 적힌 그대로(예: "0.05 x 2", "20L")'),
                  'capacity_unit': _s('용량 열 제목의 단위(예: "m3")'),
                  'specific_gravity': _s('비중, 적힌 그대로'),
                  'specific_gravity_unit': _s('비중 열 제목의 단위(예: "g/L"). 없으면 물=1로 본다'),
                  'amount': _s('취급량, 적힌 그대로'),
                  'amount_unit': _s('취급량 열 제목의 단위(ton 또는 kg)'),
                  'amount_basis': _s('용량×비중이 아닌 취급량의 산정 근거(예: 실린더 충전량)'),
                },
                'required': ['sheet', 'where'],
              },
            },
            'totals': {
              'type': 'array',
              'description': "별지 1 '2. 유해화학물질별 최대보유량'의 행",
              'items': {
                'type': 'object',
                'properties': {
                  'substance': _s('물질 이름'),
                  'cas': _s('CAS 번호'),
                  'total': _s('적힌 최대보유량'),
                  'unit': _s('열 제목의 단위(ton)'),
                  'where': _s('위치'),
                  'complete': {'type': 'boolean', 'description': '이 물질의 별지 1 설비 행을 rows에 빠짐없이 넣었으면 true'},
                },
                'required': ['total', 'where', 'complete'],
              },
            },
          },
          'required': ['rows'],
        },
      },
    ];

/// 이름이 [verifyToolName]이 아니면 null(다른 도구).
CalcOutcome? runVerifyTool(String name, Map<String, Object?> args) => name == verifyToolName ? verifyDraft(args) : null;
