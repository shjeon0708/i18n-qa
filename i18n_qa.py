#!/usr/bin/env python3
"""번역 파일 QA 검수 도구 (무료/오픈코어).

기준 언어 JSON과 번역 JSON을 비교해 다음을 검사한다.
- 누락 키 / 여분 키
- 빈 값, 타입 불일치
- 플레이스홀더 불일치 ({name}, {{count}}, %s, %1$s, %(name)s 등)
- HTML 태그 불일치 및 태그 짝 오류
- ICU 메시지 형식 오류 ({count, plural, ...} 등)
- 앞뒤 공백 / 줄바꿈 수 불일치

의존성 없음(Python 3.9+ 표준 라이브러리만 사용).
종료 코드: 0 = 통과, 1 = 검사 실패(--fail-on 기준), 2 = 사용 오류.
CI에서 그대로 쓸 수 있다.

사용법:
    python3 i18n_qa.py en.json ko.json ja.json
    python3 i18n_qa.py en.json ko.json --format json --fail-on warning
    python3 i18n_qa.py en.json ko.json -o report.md
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

# ---------------------------------------------------------------- 데이터 모델


@dataclass
class Issue:
    severity: str  # "error" | "warning"
    locale: str
    key: str
    kind: str
    detail: str

    def to_dict(self) -> dict:
        return {
            "severity": self.severity,
            "locale": self.locale,
            "key": self.key,
            "kind": self.kind,
            "detail": self.detail,
        }


@dataclass
class FileResult:
    locale: str
    path: str
    total_keys: int
    issues: list = field(default_factory=list)

    @property
    def errors(self) -> int:
        return sum(1 for i in self.issues if i.severity == "error")

    @property
    def warnings(self) -> int:
        return sum(1 for i in self.issues if i.severity == "warning")


# ---------------------------------------------------------------- JSON 로딩


def load_json(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict):
        raise ValueError(f"{path}: 최상위 값이 객체(JSON object)가 아닙니다.")
    return data


def flatten(data: dict, prefix: str = "") -> dict:
    """중첩 JSON을 'a.b.c' 형태의 평탄한 키로 펼친다. 배열은 인덱스를 붙인다."""
    out = {}
    for k, v in data.items():
        key = f"{prefix}.{k}" if prefix else str(k)
        if isinstance(v, dict):
            out.update(flatten(v, key))
        elif isinstance(v, list):
            for idx, item in enumerate(v):
                ikey = f"{key}[{idx}]"
                if isinstance(item, dict):
                    out.update(flatten(item, ikey))
                else:
                    out[ikey] = item
        else:
            out[key] = v
    return out


def locale_of(path: str) -> str:
    stem = Path(path).stem
    # ko-KR, en_US, messages.ko 등에서 언어 코드만 뽑는다.
    m = re.search(r"([a-z]{2,3})(?:[-_][A-Za-z]{2,4})?$", stem)
    if m and len(stem) <= 12:
        return m.group(1)
    return stem


# ---------------------------------------------------------------- ICU 파싱

ICU_TYPES = {"plural", "select", "selectordinal", "number", "date", "time", "spellout", "ordinal", "duration"}
PLURAL_SELECTORS = {"zero", "one", "two", "few", "many", "other"}
_ARG_HEAD = re.compile(r"\{\s*([A-Za-z_][\w.]*|\d+)\s*(?:,\s*([A-Za-z]+)\s*)?")


@dataclass
class IcuArg:
    name: str
    type: str  # "" 이면 단순 {name}
    body: str  # 복합 인자의 본문 (plural/select의 선택지 부분)
    start: int
    end: int  # 닫는 중괄호 다음 위치
    selectors: list = field(default_factory=list)


def _scan_icu(s: str):
    """ICU 인자를 스캔한다. (args, errors) 반환.

    중괄호 짝, 복합 인자 문법, 'other' 선택지 누락 등을 검사한다.
    ICU 아포스트로피 인용('...', '')은 중괄호 해석에서 제외한다.
    """
    args: list[IcuArg] = []
    errors: list[str] = []
    i, n = 0, len(s)
    while i < n:
        c = s[i]
        if c == "'":
            if i + 1 < n and s[i + 1] == "'":
                i += 2
                continue
            # 인용 시작: 다음 ' 까지 건너뛴다 (없으면 문자열 끝까지)
            j = s.find("'", i + 1)
            i = n if j == -1 else j + 1
            continue
        if c == "}":
            errors.append(f"짝 없는 닫는 중괄호 '}}' (위치 {i})")
            i += 1
            continue
        if c != "{":
            i += 1
            continue
        # '{{count}}' 같은 이중 중괄호는 ICU가 아니라 템플릿 플레이스홀더
        if i + 1 < n and s[i + 1] == "{":
            j = s.find("}}", i + 2)
            i = n if j == -1 else j + 2
            continue
        m = _ARG_HEAD.match(s, i)
        if not m:
            errors.append(f"ICU 인자 형식이 아님: '{s[i:i + 20]}...' (위치 {i})")
            i += 1
            continue
        name, typ = m.group(1), m.group(2) or ""
        if typ and typ not in ICU_TYPES:
            errors.append(f"알 수 없는 ICU 타입 '{typ}' (인자 {name})")
        # 짝 맞는 닫는 중괄호 찾기
        depth, j = 0, i
        while j < n:
            ch = s[j]
            if ch == "'":
                if j + 1 < n and s[j + 1] == "'":
                    j += 2
                    continue
                k = s.find("'", j + 1)
                j = n if k == -1 else k + 1
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    break
            j += 1
        if j >= n:
            errors.append(f"닫히지 않은 ICU 인자 '{{{name}...' (위치 {i})")
            break
        body = s[m.end():j]
        arg = IcuArg(name=name, type=typ, body=body, start=i, end=j + 1)
        if typ in ("plural", "select", "selectordinal"):
            branches = _parse_branches(body)
            arg.selectors = [sel for sel, _ in branches]
            for _, branch_text in branches:
                errors.extend(_scan_icu(branch_text)[1])
            if not arg.selectors:
                errors.append(f"ICU {typ} 인자 '{name}'에 선택지가 없음")
            elif "other" not in arg.selectors:
                errors.append(f"ICU {typ} 인자 '{name}'에 필수 선택지 'other' 누락")
            if typ in ("plural", "selectordinal"):
                for sel in arg.selectors:
                    if sel not in PLURAL_SELECTORS and not re.fullmatch(r"=\d+", sel):
                        errors.append(
                            f"ICU {typ} 인자 '{name}'의 잘못된 복수형 선택지 '{sel}'"
                        )
        args.append(arg)
        i = j + 1
    return args, errors


def _parse_branches(body: str) -> list:
    """plural/select 본문에서 (선택지, 본문 텍스트) 목록을 뽑는다.

    본문 예: ', offset:1 =0 {없음} one {#개} other {#개}'
    """
    branches = []
    body = re.sub(r"^\s*,\s*", "", body)
    body = re.sub(r"^offset\s*:\s*\d+\s*", "", body)
    i, n = 0, len(body)
    while i < n:
        m = re.match(r"\s*(=[0-9]+|[A-Za-z_][\w-]*)\s*\{", body[i:])
        if not m:
            break
        j = i + m.end() - 1  # 여는 '{' 위치
        depth = 0
        k = j
        while k < n:
            if body[k] == "{":
                depth += 1
            elif body[k] == "}":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        branches.append((m.group(1), body[j + 1:k]))
        i = k + 1
    return branches


def validate_icu(s: str) -> list:
    return _scan_icu(s)[1]


def icu_args(s: str) -> list:
    return _scan_icu(s)[0]


# ---------------------------------------------------------------- 플레이스홀더

_DOUBLE_BRACE = re.compile(r"\{\{\s*([^{}]+?)\s*\}\}")
_PRINTF = re.compile(r"%(?:\((\w+)\))?(?:(\d+)\$)?[#0\- +]*\d*(?:\.\d+)?[diouxXeEfFgGcs%]")
_DOLLAR = re.compile(r"\$\{\s*([\w.]+)\s*\}")


def extract_placeholders(s: str) -> Counter:
    """플레이스홀더 멀티셋을 뽑는다.

    - ICU 복합 인자: {count:plural} 형태로 1개, 본문 안 단순 인자는 집합으로 추가
      (선택지마다 반복돼도 1개로 셈)
    - 단순 ICU: {name}, {0}
    - 이중 중괄호: {{count}}
    - printf: %s, %1$s, %(name)s (%% 제외)
    - 템플릿 리터럴: ${name}
    """
    result: Counter = Counter()
    args, _ = _scan_icu(s)
    masked = list(s)
    inner: set = set()
    for arg in args:
        token = f"{{{arg.name}:{arg.type}}}" if arg.type else f"{{{arg.name}}}"
        result[token] += 1
        if arg.type in ("plural", "select", "selectordinal"):
            for _, branch_text in _parse_branches(arg.body):
                inner.update(extract_placeholders(branch_text).keys())
        for k in range(arg.start, arg.end):
            masked[k] = " "
    rest = "".join(masked)
    for name in inner:
        result[name] += 1
    for m in _DOUBLE_BRACE.finditer(rest):
        result["{{" + m.group(1).strip() + "}}"] += 1
    rest = _DOUBLE_BRACE.sub(" ", rest)
    for m in _DOLLAR.finditer(rest):
        result["${" + m.group(1) + "}"] += 1
    rest = _DOLLAR.sub(" ", rest)
    for m in _PRINTF.finditer(rest):
        if m.group(0) == "%%":
            continue
        if m.group(1):
            result[f"%({m.group(1)})s"] += 1
        elif m.group(2):
            result[f"%{m.group(2)}$s"] += 1
        else:
            result["%" + m.group(0)[-1]] += 1
    return result


# ---------------------------------------------------------------- HTML 태그

_TAG = re.compile(r"<(/?)([A-Za-z][\w-]*)\b[^>]*?(/?)>")
VOID_TAGS = {"br", "hr", "img", "input", "meta", "link", "wbr", "col", "source"}


def extract_tags(s: str) -> Counter:
    out: Counter = Counter()
    for closing, name, selfclose in _TAG.findall(s):
        name = name.lower()
        if selfclose or name in VOID_TAGS:
            out[f"<{name}/>"] += 1
        elif closing:
            out[f"</{name}>"] += 1
        else:
            out[f"<{name}>"] += 1
    return out


def validate_tag_balance(s: str) -> list:
    errors = []
    stack: list[str] = []
    for closing, name, selfclose in _TAG.findall(s):
        name = name.lower()
        if selfclose or name in VOID_TAGS:
            continue
        if not closing:
            stack.append(name)
        elif stack and stack[-1] == name:
            stack.pop()
        elif name in stack:
            errors.append(f"HTML 태그 순서 오류: </{name}> 전에 {stack[-1]}가 닫히지 않음")
            while stack and stack[-1] != name:
                stack.pop()
            if stack:
                stack.pop()
        else:
            errors.append(f"짝 없는 닫는 HTML 태그 </{name}>")
    for name in stack:
        errors.append(f"닫히지 않은 HTML 태그 <{name}>")
    return errors


# ---------------------------------------------------------------- 검사 본체


def _fmt_counter_diff(base: Counter, target: Counter) -> str:
    missing = base - target
    extra = target - base
    parts = []
    if missing:
        parts.append("누락 " + ", ".join(f"{k}×{v}" if v > 1 else k for k, v in sorted(missing.items())))
    if extra:
        parts.append("여분 " + ", ".join(f"{k}×{v}" if v > 1 else k for k, v in sorted(extra.items())))
    return " / ".join(parts)


def check_pair(base: dict, target: dict, locale: str, check_untranslated: bool = False) -> list:
    """평탄화된 기준/번역 dict를 비교해 Issue 목록을 만든다."""
    issues: list[Issue] = []

    def add(sev, key, kind, detail):
        issues.append(Issue(sev, locale, key, kind, detail))

    for key in sorted(base.keys() - target.keys()):
        add("error", key, "missing-key", "번역 파일에 키가 없음")
    for key in sorted(target.keys() - base.keys()):
        add("warning", key, "extra-key", "기준 파일에 없는 여분 키 (오타/삭제된 키인지 확인)")

    for key in sorted(base.keys() & target.keys()):
        b, t = base[key], target[key]
        if type(b) is not type(t) and not (isinstance(b, (int, float)) and isinstance(t, (int, float))):
            add("error", key, "type-mismatch",
                f"타입 불일치: 기준 {type(b).__name__} vs 번역 {type(t).__name__}")
            continue
        if not isinstance(b, str):
            continue
        if t.strip() == "" and b.strip() != "":
            add("error", key, "empty-value", "번역 값이 비어 있음")
            continue
        # ICU 형식 (번역 쪽)
        for err in validate_icu(t):
            add("error", key, "icu-format", err)
        # 플레이스홀더
        bp, tp = extract_placeholders(b), extract_placeholders(t)
        if bp != tp:
            add("error", key, "placeholder-mismatch",
                "플레이스홀더 불일치: " + _fmt_counter_diff(bp, tp))
        # HTML 태그
        bt, tt = extract_tags(b), extract_tags(t)
        if bt != tt:
            add("error", key, "html-tag-mismatch",
                "HTML 태그 불일치: " + _fmt_counter_diff(bt, tt))
        for err in validate_tag_balance(t):
            add("error", key, "html-tag-balance", err)
        # 공백/줄바꿈
        if (b[:1].isspace() != t[:1].isspace()) or (b[-1:].isspace() != t[-1:].isspace()):
            add("warning", key, "whitespace", "앞뒤 공백이 기준 문자열과 다름")
        if b.count("\n") != t.count("\n"):
            add("warning", key, "newline",
                f"줄바꿈 수 불일치: 기준 {b.count(chr(10))}개 vs 번역 {t.count(chr(10))}개")
        if check_untranslated and b == t and len(b.strip()) >= 4 and re.search(r"[A-Za-z]{3,}", b):
            add("warning", key, "untranslated", "기준 문자열과 동일함 (미번역 의심)")

    return issues


def check_file(base_flat: dict, path: str, check_untranslated: bool = False) -> FileResult:
    locale = locale_of(path)
    target_flat = flatten(load_json(path))
    issues = check_pair(base_flat, target_flat, locale, check_untranslated)
    return FileResult(locale=locale, path=path, total_keys=len(base_flat), issues=issues)


# ---------------------------------------------------------------- 리포트


def render_markdown(results: list, base_path: str, title: str = "번역 파일 QA 리포트") -> str:
    lines = [f"# {title}", "", f"- 기준 파일: `{base_path}`"]
    total_err = sum(r.errors for r in results)
    total_warn = sum(r.warnings for r in results)
    lines.append(f"- 결과: 오류 {total_err}건, 경고 {total_warn}건")
    lines.append("")
    lines.append("| 파일 | 언어 | 기준 키 | 오류 | 경고 | 판정 |")
    lines.append("|---|---|---:|---:|---:|---|")
    for r in results:
        verdict = "❌ 실패" if r.errors else ("⚠️ 경고" if r.warnings else "✅ 통과")
        lines.append(f"| `{r.path}` | {r.locale} | {r.total_keys} | {r.errors} | {r.warnings} | {verdict} |")
    lines.append("")

    for r in results:
        lines.append(f"## {r.locale} — `{r.path}`")
        lines.append("")
        if not r.issues:
            lines.append("문제 없음 ✅")
            lines.append("")
            continue
        lines.append("| 심각도 | 키 | 종류 | 내용 |")
        lines.append("|---|---|---|---|")
        order = {"error": 0, "warning": 1}
        for issue in sorted(r.issues, key=lambda i: (order[i.severity], i.key, i.kind)):
            sev = "❌ 오류" if issue.severity == "error" else "⚠️ 경고"
            detail = issue.detail.replace("|", "\\|")
            lines.append(f"| {sev} | `{issue.key}` | {issue.kind} | {detail} |")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def render_json(results: list, base_path: str) -> str:
    payload = {
        "base": base_path,
        "summary": {
            "errors": sum(r.errors for r in results),
            "warnings": sum(r.warnings for r in results),
        },
        "files": [
            {
                "path": r.path,
                "locale": r.locale,
                "total_keys": r.total_keys,
                "errors": r.errors,
                "warnings": r.warnings,
                "issues": [i.to_dict() for i in r.issues],
            }
            for r in results
        ],
    }
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


# ---------------------------------------------------------------- CLI


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="번역 파일 QA 검수 도구")
    parser.add_argument("base", help="기준 언어 JSON (예: en.json)")
    parser.add_argument("targets", nargs="+", help="번역 JSON 파일들 (예: ko.json ja.json)")
    parser.add_argument("--format", choices=["md", "json"], default="md", help="출력 형식 (기본 md)")
    parser.add_argument("--fail-on", choices=["error", "warning", "never"], default="error",
                        help="종료 코드 1을 반환할 기준 (기본 error)")
    parser.add_argument("--check-untranslated", action="store_true",
                        help="기준 문자열과 동일한 값(미번역 의심)도 경고")
    parser.add_argument("-o", "--output", help="리포트를 파일로 저장")
    args = parser.parse_args(argv)

    try:
        base_flat = flatten(load_json(args.base))
        results = [check_file(base_flat, p, args.check_untranslated) for p in args.targets]
    except (OSError, ValueError, json.JSONDecodeError) as e:
        print(f"오류: {e}", file=sys.stderr)
        return 2

    report = render_json(results, args.base) if args.format == "json" else render_markdown(results, args.base)
    if args.output:
        Path(args.output).write_text(report, encoding="utf-8")
        print(f"리포트 저장: {args.output} (오류 {sum(r.errors for r in results)}건, "
              f"경고 {sum(r.warnings for r in results)}건)", file=sys.stderr)
    else:
        sys.stdout.write(report)

    errors = sum(r.errors for r in results)
    warnings = sum(r.warnings for r in results)
    if args.fail_on == "error" and errors:
        return 1
    if args.fail_on == "warning" and (errors or warnings):
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
