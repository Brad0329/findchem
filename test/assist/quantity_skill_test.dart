/// A-006 수용 기준 — 스킬 `quantity-check`가 F-008 프롬프트ㆍMCP 도구와 어긋나지 않는다.
/// 규칙 원본은 `lib/assist/prompt.dart` 하나이고 스킬은 그 사본을 싣는다.
library;

import 'dart:io';

import 'package:findchem/assist/prompt.dart';
import 'package:findchem/mcp/mcp_handler.dart';
import 'package:flutter_test/flutter_test.dart';

const _begin = '<!-- prompt:begin -->';
const _end = '<!-- prompt:end -->';

void main() {
  final text = File('agent_skills/quantity-check/SKILL.md').readAsStringSync().replaceAll('\r\n', '\n');
  final b = text.indexOf(_begin);
  final e = text.indexOf(_end);

  test('표시 사이의 규칙이 assistSystemPrompt와 글자까지 같다', () {
    expect(b, greaterThan(0));
    expect(e, greaterThan(b));
    expect(text.substring(b + _begin.length, e).trim(), assistSystemPrompt.replaceAll('\r\n', '\n').trim());
  });

  test('표시 밖에 규정수량 값(숫자+톤, 숫자*)이 없다', () {
    final own = text.substring(text.indexOf('\n# '), b) + text.substring(e);
    expect(RegExp(r'\d\s*톤|\d\*').allMatches(own).map((m) => m[0]), isEmpty);
  });

  test('본문이 쓰는 도구 4개가 MCP 도구 목록에 있다', () {
    final own = text.substring(0, b) + text.substring(e);
    final served = {for (final t in mcpToolDefinitions()) t['name']};
    for (final name in ['search_chemical', 'get_rule', 'calc_writing_level', 'classify_cas']) {
      expect(own, contains('`$name`'));
      expect(served, contains(name));
    }
    // 밑줄 낱말은 도구 이름이거나 응답 값이다. 응답 값은 여기 적힌 것만 허용한다 — 오타 난 도구 이름이 빠져나가지 않게.
    final words = RegExp(r'\b[a-z]+(?:_[a-z0-9]+)+\b').allMatches(text).map((m) => m[0]!).toSet();
    expect(words.difference(served).difference({'partial_only', 'selection_required'}), isEmpty);
  });

  test('전문가 답으로 정한 규칙이 전문가 답이라고 적혀 있다(A-006 결정 3ㆍ4)', () {
    final own = text.substring(e);
    expect(own, isNot(contains('전문가 확인 전')));
    for (final key in ['별표 2로 본', '저확산 행으로 답', 'MSDS 9번']) {
      expect(own.split('\n').where((l) => l.contains(key) && l.contains('전문가 답')), isNotEmpty, reason: key);
    }
  });

  test('머리말 칸은 name·description뿐이고 name은 폴더 이름이다', () {
    final lines = text.split('\n');
    expect(lines.first, '---');
    final head = lines.sublist(1, lines.indexOf('---', 1));
    expect([for (final l in head) l.split(':').first], ['name', 'description']);
    expect(head.first, 'name: quantity-check');
  });
}
