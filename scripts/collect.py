#!/usr/bin/env python3
"""apptech-board-data daily collector (Python 3 standard library only).

Collects public, login-free data for the "돈버는 앱 for 피클 아끼기" board:
  - rewards : https://npaycoin.hkrinfo.pe.kr  (embedded HISTORY_BY_DATE JSON)
  - quiz    : https://daps.vuedot.co.kr/rss.xml (confirmed answers for today)
              + https://quiz.jjyu.co.kr/quiz/ok-cashbag/ (OK캐쉬백 fallback)
  - public  : https://silsuryung.com/events (embedded EVENTS_DATA array)

Writes a single data.json at the repository root.

The repository is PUBLIC. Never write personal data, tokens, API keys, email
addresses, phone numbers, or private workspace paths here.
"""

from __future__ import annotations

import hashlib
import html
import json
import re
import sys
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

KST = timezone(timedelta(hours=9))
ROOT = Path(__file__).resolve().parent.parent
DATA_PATH = ROOT / "data.json"

UA = "apptech-board-collector/1.0 (+https://github.com/revenue9/apptech-board-data)"
MAX_BYTES = 2_000_000
TIMEOUT = 20

NPAY_URL = "https://npaycoin.hkrinfo.pe.kr"
DAPS_RSS_URL = "https://daps.vuedot.co.kr/rss.xml"
QUIZDAY_OK_URL = "https://quiz.jjyu.co.kr/quiz/ok-cashbag/"
SILSURYUNG_URL = "https://silsuryung.com/events"

# Broken rows seen on the source page (a stray JS snippet used as a name).
BROKEN_NAME_MARKERS = ("ImageInfoBoardWidth", "BoardWidth")

MAX_REWARDS = 120
MAX_QUIZ = 40
MAX_PUBLIC = 120
QUIZ_TEXT_LIMIT = 200
ANSWER_TEXT_LIMIT = 80

PHYSICAL_PRIZE_RE = re.compile(
    r"구명조끼|키링|키캡|굿즈|텀블러|우산|인형|담요|파우치|마우스|에코백|모자|티셔츠|배송|택배|실물"
)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def now_kst() -> datetime:
    return datetime.now(KST)


def iso_kst(dt: datetime) -> str:
    return dt.astimezone(KST).isoformat(timespec="seconds")


def fetch_text(url: str, accept: str = "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8") -> str:
    """GET a public URL and return decoded text (identity encoding only)."""
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": UA,
            "Accept": accept,
            "Accept-Encoding": "identity",
            "Cache-Control": "no-cache",
        },
    )
    with urllib.request.urlopen(req, timeout=TIMEOUT) as response:
        encoding = (response.headers.get("Content-Encoding") or "identity").strip().lower()
        if encoding not in ("identity", ""):
            raise ValueError(f"unsupported Content-Encoding: {encoding}")
        raw = response.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            raise ValueError("response too large")
        charset = response.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, errors="replace")


def clean_text(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value or "")
    value = html.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def load_existing() -> dict:
    try:
        data = json.loads(DATA_PATH.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def as_list(value) -> list:
    return value if isinstance(value, list) else []


def source_info(url: str, status: str, items: int, message: str, checked_at: str, **extra) -> dict:
    info = {
        "url": url,
        "status": status,  # ok | empty | fallback
        "items": items,
        "message": message,
        "checked_at": checked_at,
    }
    info.update(extra)
    return info


# --------------------------------------------------------------------------- #
# 1) rewards — npaycoin.hkrinfo.pe.kr
# --------------------------------------------------------------------------- #
AMOUNT_RE = re.compile(r"(\d[\d,]*)\s*원")


def parse_amount(item: dict):
    for field in ("hint", "name"):
        match = AMOUNT_RE.search(str(item.get(field) or ""))
        if match:
            return int(match.group(1).replace(",", ""))
    return None


def reward_entry(item: dict, day_key: str, suffix: str = "") -> dict | None:
    if not isinstance(item, dict):
        return None
    name = str(item.get("name") or "").strip()
    if not name or any(marker in name for marker in BROKEN_NAME_MARKERS):
        return None
    amt = parse_amount(item)
    if not amt or amt <= 0:
        return None
    url = str(item.get("url") or "").strip()
    if not re.match(r"^https?://", url):
        return None
    slot = str(item.get("slot") or "").strip()
    title = f"[{slot}] {name}" if slot and slot != "수시" else name
    return {
        "title": title,
        "amt": amt,
        "unit": "원",
        "source": f"npaycoin.hkrinfo.pe.kr · {day_key}{suffix}",
        "url": url,
    }


def collect_rewards(today: date) -> tuple[list[dict], str]:
    """Return (rewards, note). Raises on failure."""
    text = fetch_text(NPAY_URL)
    marker = text.find("HISTORY_BY_DATE")
    if marker < 0:
        raise ValueError("HISTORY_BY_DATE not found in page")
    eq = text.find("=", marker)
    if eq < 0:
        raise ValueError("HISTORY_BY_DATE assignment not found")
    decoder = json.JSONDecoder()
    payload, _ = decoder.raw_decode(text[eq + 1:].lstrip())
    if not isinstance(payload, dict) or not payload:
        raise ValueError("HISTORY_BY_DATE is empty")

    days = sorted(k for k in payload if isinstance(payload.get(k), dict) and re.match(r"^\d{4}-\d{2}-\d{2}$", k))
    if not days:
        raise ValueError("no dated history entries")

    today_key = today.isoformat()
    if today_key not in payload:
        # Timezone edge: fall back to the newest available day, but never older
        # than 2 days before today.
        candidates = [d for d in days if d <= today_key]
        if not candidates:
            raise ValueError(f"no history on or before {today_key} (keys: {days[:3]})")
        newest = max(candidates)
        if (today - date.fromisoformat(newest)).days > 2:
            raise ValueError(f"newest history {newest} is too old for {today_key}")
        today_key = newest

    rewards: list[dict] = []
    today_titles: set[str] = set()
    day = payload[today_key]
    for kind in ("recurring", "once"):
        for item in as_list(day.get(kind)):
            entry = reward_entry(item, today_key)
            if entry is None:
                continue
            rewards.append(entry)
            today_titles.add(re.sub(r"\s+", " ", entry["title"]))

    if not rewards:
        raise ValueError(f"no usable reward items for {today_key}")

    # Recent 7 days: one-time items >= 10원, deduplicated by title.
    past_days = sorted(
        (d for d in days if d < today_key and (date.fromisoformat(today_key) - date.fromisoformat(d)).days <= 7),
        reverse=True,
    )
    past_seen: set[str] = set()
    for day_key in past_days:
        for item in as_list(payload[day_key].get("once")):
            entry = reward_entry(item, day_key, suffix=" (지난 7일)")
            if entry is None or entry["amt"] < 10:
                continue
            key = re.sub(r"\s+", " ", entry["title"])
            if key in today_titles or key in past_seen:
                continue
            past_seen.add(key)
            rewards.append(entry)

    rewards = rewards[:MAX_REWARDS]
    for index, entry in enumerate(rewards, start=101):
        entry["id"] = f"r{index}"
    # Keep the documented key order: id, title, amt, unit, source, url
    ordered = [
        {
            "id": e["id"],
            "title": e["title"],
            "amt": e["amt"],
            "unit": e["unit"],
            "source": e["source"],
            "url": e["url"],
        }
        for e in rewards
    ]
    note = f"today={today_key} items={len(ordered)} (recent 7 days once>=10원 포함)"
    return ordered, note


# --------------------------------------------------------------------------- #
# 2) quiz — DAPS RSS + QUIZDAY OK캐쉬백
# --------------------------------------------------------------------------- #
def korean_date(d: date) -> str:
    return f"{d.year}년 {d.month}월 {d.day}일"


def quiz_factor(app: str) -> float:
    if any(name in app for name in ("캐시닥", "타임스프레드", "지니어트")):
        return 0.7
    return 1.0


def combine_quiz_text(title: str, question: str) -> str:
    title = clean_text(title)
    question = clean_text(question)
    if not title:
        text = question
    elif not question or question == title or title in question:
        text = question or title
    elif question in title:
        text = title
    else:
        text = f"{title} — {question}"
    if len(text) > QUIZ_TEXT_LIMIT:
        text = text[: QUIZ_TEXT_LIMIT - 1].rstrip() + "…"
    return text


def collect_daps(today: date) -> tuple[list[dict], dict]:
    """Parse DAPS RSS. Returns (items, stats); raises on fetch/parse failure."""
    xml = fetch_text(DAPS_RSS_URL, accept="application/rss+xml,application/xml,text/xml,*/*")
    items = re.findall(r"<item>(.*?)</item>", xml, re.S)
    if not items:
        raise ValueError("RSS has no <item> elements")
    today_ko = korean_date(today)
    today_iso = today.isoformat()
    results: list[dict] = []
    seen: set[tuple[str, str, str]] = set()
    unconfirmed = 0
    matched_feeds = 0

    for raw_item in items:
        title_match = re.search(r"<title>(.*?)</title>", raw_item, re.S)
        title = clean_text(title_match.group(1)) if title_match else ""
        if f"정답 {today_ko}" not in title:
            continue
        desc_match = re.search(r"<description>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</description>", raw_item, re.S)
        desc = desc_match.group(1) if desc_match else ""
        paragraphs = [clean_text(p) for p in re.findall(r"<p>(.*?)</p>", desc, re.S)]
        paragraphs = [p for p in paragraphs if p]
        if not paragraphs:
            continue
        header = paragraphs[0]
        if not header.startswith(today_iso):
            continue
        app = header[len(today_iso):].split(" 정답")[0].strip()
        if not app:
            continue
        matched_feeds += 1

        pending: list[str] = []
        for paragraph in paragraphs[1:]:
            answer_match = re.match(r"^정답\s*:\s*(.+)$", paragraph)
            if not answer_match:
                pending.append(paragraph)
                continue
            raw_answer = answer_match.group(1).strip()
            parts = [p.strip() for p in re.split(r"\s*[·•]\s*", raw_answer)]
            # The answer text itself may contain " · " (e.g. multiple blanks).
            if len(parts) >= 2 and parts[-1] in ("확인됨", "미확정"):
                status = parts[-1]
                answer = " · ".join(parts[:-1]).strip()
            else:
                status = ""
                answer = raw_answer
            if status != "확인됨":
                unconfirmed += 1
                pending = []
                continue
            if not answer or len(answer) > ANSWER_TEXT_LIMIT:
                pending = []
                continue
            if len(pending) >= 2:
                q_title, question = pending[-2], pending[-1]
            elif len(pending) == 1:
                q_title, question = "", pending[0]
            else:
                pending = []
                continue
            pending = []
            quiz_text = combine_quiz_text(q_title, question)
            if not quiz_text:
                continue
            key = (app, quiz_text, answer)
            if key in seen:
                continue
            seen.add(key)
            results.append({
                "app": app,
                "quiz": quiz_text,
                "answer": answer,
                "factor": quiz_factor(app),
            })

    stats = {"feeds": matched_feeds, "unconfirmed_skipped": unconfirmed}
    return results, stats


def collect_quizday_ok(today: date) -> tuple[list[dict], dict]:
    """Fetch today's OK캐쉬백 오퀴즈 answers from QUIZDAY detail pages."""
    today_iso = today.isoformat()
    listing = fetch_text(QUIZDAY_OK_URL)
    date_ko = korean_date(today)
    if date_ko not in listing and today_iso not in listing:
        # The page still might list today's links; only reject when clearly stale.
        pass
    numbers = sorted(
        set(re.findall(rf"/quiz/ok-cashbag/{re.escape(today_iso)}/(\d+)/", listing)),
        key=int,
    )
    items: list[dict] = []
    for number in numbers[:4]:
        detail_url = f"https://quiz.jjyu.co.kr/quiz/ok-cashbag/{today_iso}/{number}/"
        page = fetch_text(detail_url)
        q_match = re.search(r'<h2[^>]*class="[^"]*q-title[^"]*"[^>]*>(.*?)</h2>', page, re.S)
        a_match = re.search(r'<p[^>]*class="[^"]*af-value[^"]*"[^>]*>(.*?)</p>', page, re.S)
        if not q_match or not a_match:
            continue
        question = clean_text(q_match.group(1))
        answer = clean_text(a_match.group(1))
        if not question or not answer or len(answer) > ANSWER_TEXT_LIMIT:
            continue
        time_match = re.search(r'class="upd"[^>]*>(.*?)</span>', page, re.S)
        time_label = clean_text(time_match.group(1)).replace("업데이트", "").strip() if time_match else ""
        quiz_text = f"{time_label} {question}".strip() if time_label else question
        if len(quiz_text) > QUIZ_TEXT_LIMIT:
            quiz_text = quiz_text[: QUIZ_TEXT_LIMIT - 1].rstrip() + "…"
        items.append({
            "app": "OK캐쉬백 오퀴즈",
            "quiz": quiz_text,
            "answer": answer,
            "factor": 1.0,
        })
    return items, {"today_links": len(numbers)}


def is_ok_quiz(entry: dict) -> bool:
    app = str(entry.get("app") or "")
    return "OK캐쉬백" in app or "오퀴즈" in app


def finalize_quiz(entries: list[dict]) -> list[dict]:
    final: list[dict] = []
    seen: set[tuple[str, str]] = set()
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        try:
            app = str(entry["app"]).strip()
            quiz = str(entry["quiz"]).strip()
            answer = str(entry["answer"]).strip()
        except KeyError:
            continue
        if not app or not quiz or not answer:
            continue
        key = (app, quiz)
        if key in seen:
            continue
        seen.add(key)
        try:
            factor = float(entry.get("factor", 1.0))
        except (TypeError, ValueError):
            factor = 1.0
        final.append({"app": app, "quiz": quiz, "answer": answer, "factor": factor})
        if len(final) >= MAX_QUIZ:
            break
    ordered = []
    for index, entry in enumerate(final, start=1):
        ordered.append({
            "id": f"q{index}",
            "app": entry["app"],
            "quiz": entry["quiz"],
            "answer": entry["answer"],
            "factor": entry["factor"],
        })
    return ordered


# --------------------------------------------------------------------------- #
# 3) public — silsuryung.com/events (EVENTS_DATA)
# --------------------------------------------------------------------------- #
def parse_js_events(block: str) -> list[dict]:
    entries = []
    for body in re.findall(r"\{([^{}]*)\}", block):
        fields = dict(re.findall(r"(\w+)\s*:\s*'((?:[^'\\]|\\.)*)'", body))
        if not all(fields.get(k) for k in ("org", "title", "url", "deadline", "prize")):
            continue
        fields = {k: v.replace("\\'", "'") for k, v in fields.items()}
        if "sample" in body and re.search(r"sample\s*:\s*true", body):
            continue
        entries.append(fields)
    return entries


def collect_public(today: date, now: datetime) -> tuple[list[dict], str]:
    page = fetch_text(SILSURYUNG_URL)
    start = page.find("EVENTS_DATA")
    if start < 0:
        raise ValueError("EVENTS_DATA not found in page")
    end = page.find("];", start)
    if end < 0:
        raise ValueError("EVENTS_DATA end not found")
    raw_entries = parse_js_events(page[start:end])
    if not raw_entries:
        raise ValueError("EVENTS_DATA has no parsable entries")

    ongoing: list[tuple[datetime, dict]] = []
    expired = 0
    for entry in raw_entries:
        deadline_raw = entry["deadline"].strip()
        try:
            deadline = datetime.strptime(deadline_raw[:16], "%Y-%m-%dT%H:%M").replace(tzinfo=KST)
        except ValueError:
            continue
        if deadline <= now:
            expired += 1
            continue
        url = entry["url"].strip()
        if not re.match(r"^https?://", url):
            continue
        title = clean_text(entry["title"])
        prize = clean_text(entry["prize"])
        if PHYSICAL_PRIZE_RE.search(prize) and "[실물·확인필요]" not in prize:
            prize = f"{prize} [실물·확인필요]"
        ongoing.append((deadline, {
            "title": title,
            "prize": prize,
            "due": deadline.date().isoformat(),
            "url": url,
        }))

    ongoing.sort(key=lambda pair: pair[0])
    results = []
    for index, (_, entry) in enumerate(ongoing[:MAX_PUBLIC], start=1):
        results.append({
            "id": f"p{index}",
            "title": entry["title"],
            "prize": entry["prize"],
            "due": entry["due"],
            "url": entry["url"],
        })
    if not results:
        raise ValueError("no ongoing public events after filtering")
    note = f"ongoing={len(results)} expired_skipped={expired} total_parsed={len(raw_entries)}"
    return results, note


# --------------------------------------------------------------------------- #
# main
# --------------------------------------------------------------------------- #
def main() -> int:
    now = now_kst()
    today = now.date()
    checked_at = iso_kst(now)
    existing = load_existing()
    existing_rewards = as_list(existing.get("rewards"))
    existing_quiz = as_list(existing.get("quiz"))
    existing_public = as_list(existing.get("public"))
    sources: dict[str, dict] = {}

    # 1) rewards
    rewards: list[dict]
    try:
        rewards, note = collect_rewards(today)
        sources["npaycoin"] = source_info(NPAY_URL, "ok", len(rewards), note, checked_at)
    except Exception as error:  # noqa: BLE001 - keep the previous data on any source failure
        rewards = existing_rewards
        sources["npaycoin"] = source_info(
            NPAY_URL, "fallback", len(rewards),
            f"error={type(error).__name__}: {error}; kept previous rewards", checked_at,
        )
        print(f"[warn] npaycoin failed: {error}", file=sys.stderr)

    # 2) quiz
    daps_items: list[dict] = []
    daps_status = "error"
    daps_message = ""
    try:
        daps_items, daps_stats = collect_daps(today)
        if daps_items:
            daps_status = "ok"
            daps_message = f"confirmed={len(daps_items)} feeds={daps_stats['feeds']} unconfirmed_skipped={daps_stats['unconfirmed_skipped']}"
        else:
            daps_status = "empty"
            daps_message = f"no confirmed answers for today (feeds={daps_stats['feeds']} unconfirmed_skipped={daps_stats['unconfirmed_skipped']})"
    except Exception as error:  # noqa: BLE001
        daps_message = f"error={type(error).__name__}: {error}"
        print(f"[warn] daps rss failed: {error}", file=sys.stderr)

    quizday_items: list[dict] = []
    quizday_status = "error"
    quizday_message = ""
    try:
        quizday_items, quizday_stats = collect_quizday_ok(today)
        if quizday_items:
            quizday_status = "ok"
            quizday_message = f"ok_quiz={len(quizday_items)} today_links={quizday_stats['today_links']}"
        else:
            quizday_status = "empty"
            quizday_message = f"no OK quiz published for today yet (today_links={quizday_stats['today_links']})"
    except Exception as error:  # noqa: BLE001
        quizday_message = f"error={type(error).__name__}: {error}"
        print(f"[warn] quizday failed: {error}", file=sys.stderr)

    quiz_source = "existing"
    quiz_raw: list[dict] = []
    if daps_status == "ok":
        quiz_raw = list(daps_items)
        quiz_source = "daps"
        daps_ok = [item for item in daps_items if is_ok_quiz(item)]
        if quizday_items:
            if daps_ok:
                same = any(a["answer"] == b["answer"] for a in daps_ok for b in quizday_items)
                quizday_message += f"; cross_check={'match' if same else 'mismatch'}"
            else:
                quiz_raw.extend(quizday_items)
                quiz_source = "daps+quizday"
                quizday_message += "; supplemented OK quiz"
    elif quizday_items:
        # DAPS unavailable: keep previous non-OK answers and refresh the OK quiz.
        quiz_raw = [item for item in existing_quiz if not is_ok_quiz(item)] + quizday_items
        quiz_source = "quizday+existing"
        daps_message += "; kept previous quiz with quizday OK quiz"
    else:
        quiz_raw = list(existing_quiz)
        quiz_source = "existing"
        daps_message += "; kept previous quiz"

    sources["daps_rss"] = source_info(
        DAPS_RSS_URL, daps_status, len(daps_items), daps_message, checked_at,
        combined_with=quiz_source,
    )
    sources["quizday"] = source_info(
        QUIZDAY_OK_URL, quizday_status, len(quizday_items), quizday_message, checked_at,
    )
    quiz = finalize_quiz(quiz_raw)
    if not quiz:
        sources["daps_rss"]["message"] += "; quiz array is empty"

    # 3) public
    public: list[dict]
    try:
        public, note = collect_public(today, now)
        sources["silsuryung"] = source_info(SILSURYUNG_URL, "ok", len(public), note, checked_at)
    except Exception as error:  # noqa: BLE001
        today_iso = today.isoformat()
        public = [
            item for item in existing_public
            if isinstance(item, dict) and str(item.get("due") or "") >= today_iso
        ]
        sources["silsuryung"] = source_info(
            SILSURYUNG_URL, "fallback", len(public),
            f"error={type(error).__name__}: {error}; kept previous public entries (due>={today_iso})",
            checked_at,
        )
        print(f"[warn] silsuryung failed: {error}", file=sys.stderr)

    # 4) hash + write
    canonical = json.dumps(
        {"rewards": rewards, "quiz": quiz, "public": public},
        ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    )
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    payload = {
        "updated_at": checked_at,
        "date": today.isoformat(),
        "content_hash": digest,
        "rewards": rewards,
        "quiz": quiz,
        "public": public,
        "sources": sources,
    }
    tmp_path = DATA_PATH.with_suffix(".json.tmp")
    tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    tmp_path.replace(DATA_PATH)

    print(
        f"wrote {DATA_PATH.name}: date={payload['date']} rewards={len(rewards)} quiz={len(quiz)} "
        f"public={len(public)} hash={digest[:16]} sources="
        + ",".join(f"{k}:{v['status']}" for k, v in sources.items())
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
