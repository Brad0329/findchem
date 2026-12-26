/// A-006ㆍA-012 수용 기준 — 매뉴얼 `quantity-check`가 F-008 프롬프트ㆍMCP 도구와 어긋나지 않는다.
/// 규칙 원본은 `lib/assist/prompt.dart` 하나이고 매뉴얼은 그 사본을 싣는다. 옛 zip 스킬의 본문은 매뉴얼과 같아야 한다.
library;

import 'dart:io';

import 'package:findchem/assist/prompt.dart';
import 'package:findchem/mcp/mcp_handler.dart';
import 'package:flutter_test/flutter_test.dart';

const _begin = '<!-- prompt:begin -->';
const _end = '<!-- prompt:end -->';

void main() {
  String read(String path) => File(path).readAsStringSync().replaceAll('\r\n', '\n');
  final text = read('agent_skills/manuals/quantity-check.md');
  final skill = read('agent_skills/quantity-check/SKILL.md');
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
  });

  // A-012 ④에서 옛 zip을 내리면 아래 두 검사를 지운다.
  test('옛 스킬 SKILL.md와 매뉴얼의 본문이 같다', () {
    String body(String s) => s.substring(s.indexOf('\n---\n'));
    expect(body(skill), body(text));
  });

  test('옛 스킬 머리말 칸은 name·description뿐이고 name은 폴더 이름이다', () {
    final lines = skill.split('\n');
    expect(lines.first, '---');
    final head = lines.sublist(1, lines.indexOf('---', 1));
    expect([for (final l in head) l.split(':').first], ['name', 'description']);
    expect(head.first, 'name: quantity-check');
  });
}
