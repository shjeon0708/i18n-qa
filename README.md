# i18n-qa — Translation File QA Checker

Zero-dependency Python tool that compares a base-language JSON against translations and catches missing keys, placeholder mismatches, broken HTML tags, and ICU message format errors before release. CI-friendly exit codes.

---

# i18n-qa — 번역 파일 QA 검수 도구

기준 언어 JSON과 번역 JSON을 비교해서, 배포 후에야 발견되는 번역 오류를
미리 잡아 주는 의존성 없는 Python 도구입니다.

## 무엇을 검사하나요

- **누락 키 / 여분 키** — 번역이 빠졌거나, 삭제된 키가 남아 있는 경우
- **빈 값, 타입 불일치**
- **플레이스홀더 불일치** — `{name}`, `{{count}}`, `%s`, `%1$s`, `%(name)s`, `${price}`
  번역에서 이름이 바뀌거나 빠지면 런타임에 깨지는 종류의 오류입니다.
- **HTML 태그 불일치와 짝 오류** — `<b>`가 `<strong>`으로 바뀌었거나 `</a>`가 빠진 경우
- **ICU 메시지 형식 오류** — `{count, plural, one {...} other {...}}`에서
  필수 선택지 `other` 누락, 잘못된 복수형 선택지, 닫히지 않은 중괄호 등
- 앞뒤 공백, 줄바꿈 수 불일치 (경고)

## 사용법

Python 3.9 이상이면 됩니다. 설치할 패키지가 없습니다.

```bash
python3 i18n_qa.py en.json ko.json ja.json
```

마크다운 리포트가 출력되고, 오류가 있으면 종료 코드 1을 반환하므로
CI에 그대로 붙일 수 있습니다.

```bash
# GitHub Actions 예시
- run: python3 i18n_qa.py locales/en.json locales/ko.json locales/ja.json

# 경고까지 실패로 처리
python3 i18n_qa.py en.json ko.json --fail-on warning

# JSON 출력 / 파일 저장 / 미번역 의심까지 검사
python3 i18n_qa.py en.json ko.json --format json -o report.json
python3 i18n_qa.py en.json ko.json --check-untranslated
```

중첩 JSON(`{"app": {"title": "..."}}`)을 지원하고, 키는 `app.title` 형태로
리포트에 표시됩니다. 언어 코드는 파일명(`ko.json`, `ko-KR.json`, `en_US.json`)에서
자동으로 읽습니다.

## 샘플

`sample/` 폴더에 일부러 오류를 심은 en/ko/ja 파일이 있습니다.

```bash
python3 i18n_qa.py sample/en.json sample/ko.json sample/ja.json
```

플레이스홀더 이름 변경, `other` 선택지 누락, 닫히지 않은 `<a>` 태그,
누락 키 등을 잡아내는 것을 확인할 수 있습니다.

## Pro 리포트 (유료)

무료 도구가 "깨지는 오류"를 잡는다면, Pro 검수는 "깨지지는 않지만
문제가 되는 것"까지 봅니다.

- **문자열 길이 초과 위험** — 언어별 예상 팽창률과 시각적 너비(전각 문자 고려)
  기준으로, 버튼·탭 같은 고정 UI에서 넘칠 번역 경고
- **복수형 카테고리 누락** — CLDR 규칙 기준. 러시아어의 `few/many`,
  아랍어의 `zero/two`처럼 영어에 없는 카테고리가 빠진 경우,
  한국어·일본어에서 쓰이지 않는 `one`을 넣은 경우까지 검사
  (ICU plural과 i18next식 `_one/_other` 접미사 키 모두 지원)
- **용어집 일관성** — 선호 번역어 누락, 금지 변형 사용 검사

Pro 검수는 번역 파일을 보내 주시면 리포트로 돌려드립니다. 

**[Get the i18n QA Report on Gumroad ($19)](https://fwanyo.gumroad.com/l/ifoud)**

## 라이선스

MIT
