# apptech-board-data

"돈버는 앱 for 피클 아끼기" 미니앱이 읽는 **공개 데이터 저장소**입니다.
매일 07:45 KST(22:45 UTC)에 GitHub Actions가 로그인 없이 볼 수 있는 공개 출처만 수집해
루트의 `data.json` 한 파일로 기록합니다.

> 이 저장소는 공개(public)입니다. 개인정보, 토큰, API 키, 이메일, 전화번호, 비공개 작업 경로는
> 절대 커밋하지 않습니다.

## 구성

| 경로 | 설명 |
| --- | --- |
| `data.json` | 오늘의 적립·퀴즈 정답·공공 설문 데이터 (아래 스키마) |
| `scripts/collect.py` | 수집 스크립트 (Python 3 표준 라이브러리만 사용) |
| `scripts/changed.py` | `content_hash`가 바뀐 날에만 커밋하기 위한 비교 스크립트 |
| `.github/workflows/collect.yml` | 매일 07:45 KST 자동 실행 + 수동 실행(`workflow_dispatch`) |
| `workflow/collect.yml` | 위 워크플로 파일의 복사본 (GitHub 웹 UI에서 `.github/workflows/collect.yml`로 옮겨 커밋할 때 사용) |

수동 실행:

```sh
gh workflow run collect.yml -R revenue9/apptech-board-data
```

## data.json 스키마

```jsonc
{
  "updated_at": "2026-12-28T15:31:00+09:00", // 수집 시각 (KST ISO 8601)
  "date": "2026-12-28",                       // 기준 날짜 (KST YYYY-MM-DD)
  "content_hash": "<sha256 hex>",             // rewards+quiz+public 정규화 해시 (시각 제외)
  "rewards": [
    {
      "id": "r101",                           // r101부터 (예시 항목 r1과 충돌 방지)
      "title": "[00시] SKT T로밍 12원",
      "amt": 12,
      "unit": "원",
      "source": "npaycoin.hkrinfo.pe.kr · 2026-12-28", // 지난 7일 보완분은 " · YYYY-MM-DD (지난 7일)"
      "url": "https://..."
    }
  ],
  "quiz": [
    {
      "id": "q1",
      "app": "캐시닥·타임스프레드·지니어트 용돈퀴즈",
      "quiz": "리비힐 전상품 10% 추가할인 — ...",
      "answer": "1",
      "factor": 0.7                            // 캐시닥·타임스프레드·지니어트 0.7, 그 외 1.0
    }
  ],
  "public": [
    {
      "id": "p1",
      "title": "연안상식 퀴즈 이벤트",
      "prize": "모바일 기프티콘 5,000원권(100명)",
      "due": "2026-12-28",                    // 마감일 KST (YYYY-MM-DD)
      "url": "https://..."
    }
  ],
  "sources": {
    "npaycoin": { "url": "...", "status": "ok", "items": 57, "message": "...", "checked_at": "..." },
    "daps_rss": { "...": "..." },             // status: ok | empty | error | fallback
    "quizday": { "...": "..." },
    "silsuryung": { "...": "..." }
  }
}
```

### 수집 규칙

- **rewards** — `https://npaycoin.hkrinfo.pe.kr` HTML에 내장된 `HISTORY_BY_DATE` JSON을 파싱합니다.
  오늘 항목 전부(시간 지정 + 수시 + 1회성)와 최근 7일 1회성 항목 중 10원 이상을 제목 중복 없이 더합니다.
  원문이 깨진 행(`ImageInfoBoardWidth` 등)은 건너뜁니다.
- **quiz** — `https://daps.vuedot.co.kr/rss.xml`에서 오늘 날짜로 표시되고 `확인됨`으로 검증된 정답만 모읍니다.
  `https://quiz.jjyu.co.kr/quiz/ok-cashbag/`의 오늘 OK캐쉬백 오퀴즈 상세 페이지로 교차 확인하고,
  DAPS에 OK캐쉬백 항목이 없을 때 보완합니다. 출처가 실패하거나 0건이면 기존 `quiz` 배열을 유지합니다.
- **public** — `https://silsuryung.com/events`의 `EVENTS_DATA`에서 마감이 남은 무로그인·무팔로우 공공 설문/퀴즈만
  마감 임박순으로 담습니다. 실물 경품이 섞인 항목은 prize 끝에 `[실물·확인필요]`를 붙입니다.
  출처가 실패하면 기존 `public` 중 마감일이 오늘 이후인 항목만 유지합니다.
- **커밋 규칙** — `content_hash`(rewards·quiz·public, 시각 제외)가 바뀐 경우에만 `data.json`을 커밋합니다.
  내용이 그대로인 날에는 커밋하지 않습니다.
