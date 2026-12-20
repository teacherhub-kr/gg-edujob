#!/usr/bin/env python3
"""Collect the complete Incheon official recruitment network.

Incheon uses two mandatory official NTT boards for the project population:
- the general Incheon Metropolitan Office of Education recruitment board; and
- the Neulbom Support Center individual-contractor/external-instructor board.

The general board explicitly redirects after-school postings to the Neulbom board, so production
is fail-closed unless both boards are traversed to the requested lookback boundary. Each row keeps
its source-native bbsId+nttSn identity; a network error, repeated page, malformed row population,
or emergency page ceiling never counts as complete evidence.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urljoin, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from ice_transport_evidence import MAX_EXCERPT_SOURCE_BYTES, transport_fingerprint
from source_registry import official_source_count
from stable_source_identity import canonical_source_id

ROOT = Path(__file__).resolve().parents[1]
JOBS_PATH = ROOT / "jobs.json"
REPORT_PATH = ROOT / "incheon_official_report.json"
SOURCES_PATH = ROOT / "sources.json"
KST = timezone(timedelta(hours=9))
NOW = datetime.now(KST)
SOURCE_NAME = "인천광역시교육청 채용공고"
LIST_URL = "https://www.ice.go.kr/ice/na/ntt/selectNttList.do?bbsId=1981&mi=10997"
DETAIL_PATH = "/ice/na/ntt/selectNttInfo.do"
BBS_ID = "1981"
MI = "10997"
AFTERSCHOOL_NAME = "인천광역시교육청 늘봄지원센터 개인위탁공고(외부강사)"
AFTERSCHOOL_LIST_URL = "https://www.ice.go.kr/afterschool/na/ntt/selectNttList.do?bbsId=1534&mi=10571"
AFTERSCHOOL_DETAIL_PATH = "/afterschool/na/ntt/selectNttInfo.do"
AFTERSCHOOL_BBS_ID = "1534"
AFTERSCHOOL_MI = "10571"
# Alternate official ICE hostnames serve the same first-party CMS. They are used only
# when www.ice.go.kr returns the observed tiny HTTP-200 placeholder on page 1.
OFFICIAL_FETCH_ALIASES = ("iss.ice.go.kr", "inpei.ice.go.kr", "iwee.ice.go.kr")

REQUIRED_BOARDS = (
    {
        "key": "central",
        "name": SOURCE_NAME,
        "url": LIST_URL,
        "detailPath": DETAIL_PATH,
        "bbsId": BBS_ID,
        "mi": MI,
        "idPrefix": "ice-central",
        "sourceType": "통합게시판",
        "bootstrapUrl": "https://www.ice.go.kr/ice/main.do",
    },
    {
        "key": "afterschool",
        "name": AFTERSCHOOL_NAME,
        "url": AFTERSCHOOL_LIST_URL,
        "detailPath": AFTERSCHOOL_DETAIL_PATH,
        "bbsId": AFTERSCHOOL_BBS_ID,
        "mi": AFTERSCHOOL_MI,
        "idPrefix": "ice-afterschool",
        "sourceType": "늘봄지원센터",
        "bootstrapUrl": "https://www.ice.go.kr/afterschool/main.do",
    },
)

UA = "Mozilla/5.0 (compatible; metro-edujob/3.2; public recruitment aggregator)"
DATE_RE = re.compile(r"(20\d{2})\s*[./-]\s*(\d{1,2})\s*[./-]\s*(\d{1,2})")
CSRF_UUID_RE = re.compile(
    r"(?<![0-9a-f])([0-9a-f]{8}-[0-9a-f]{4}-[1-5][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12})(?![0-9a-f])",
    re.IGNORECASE,
)
EXCLUDE_WORDS = re.compile(
    r"최종\s*합격|합격자|서류\s*심사|서류전형|면접\s*대상|선정\s*결과|"
    r"채용\s*결과|전형\s*결과|합격\s*공고|인사\s*발령"
)

RETRY = Retry(
    total=3,
    connect=3,
    read=3,
    status=3,
    backoff_factor=0.8,
    status_forcelist=(408, 429, 500, 502, 503, 504),
    allowed_methods=frozenset(("GET",)),
    respect_retry_after_header=True,
    raise_on_status=False,
)


def build_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({
        "User-Agent": UA,
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",
        "Accept-Language": "ko-KR,ko;q=0.9,en;q=0.6",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    })
    session.mount("https://", HTTPAdapter(max_retries=RETRY))
    session.mount("http://", HTTPAdapter(max_retries=RETRY))
    return session


SESSION = build_session()

# ICE replay window observed from the user's 2026-11-11 browser experiment.
# Publication still requires independent live completeness proof.
DEFAULT_MIN_REQUEST_INTERVAL_SECONDS = 12.5
MIN_REQUEST_INTERVAL_SECONDS = float(os.environ.get(
    "ICE_MIN_REQUEST_INTERVAL_SECONDS", DEFAULT_MIN_REQUEST_INTERVAL_SECONDS
))
_LAST_ICE_REQUEST_AT = None


def pace_ice_request() -> float:
    """Space ICE requests without changing fail-closed pagination evidence."""
    global _LAST_ICE_REQUEST_AT
    waited = 0.0
    now = time.monotonic()
    if _LAST_ICE_REQUEST_AT is not None:
        waited = max(0.0, MIN_REQUEST_INTERVAL_SECONDS - (now - _LAST_ICE_REQUEST_AT))
        if waited:
            time.sleep(waited)
    _LAST_ICE_REQUEST_AT = time.monotonic()
    return waited


def reset_session() -> None:
    """Drop cookies and pooled connections before a bounded transient retry."""
    global SESSION
    try:
        SESSION.close()
    finally:
        SESSION = build_session()


def bootstrap_board_session(board: dict) -> dict:
    """Prime ICE only for the observed tiny-empty first-page response.

    The bootstrap is bounded to one official landing-page GET. It never counts
    as completeness evidence; only parsed posting rows plus existing traversal
    guards can make a board complete.
    """
    landing_url = str(board.get("bootstrapUrl") or "")
    if not landing_url:
        return {"attempted": False, "ok": False, "status": 0, "contentLength": 0}
    try:
        pace_ice_request()
        response = SESSION.get(
            landing_url,
            timeout=(8, 25),
            allow_redirects=True,
            headers={"Referer": "https://www.ice.go.kr/"},
        )
        response.raise_for_status()
        return {
            "attempted": True,
            "ok": True,
            "status": int(response.status_code),
            "contentLength": len(response.content or b""),
            "finalUrl": str(response.url or ""),
        }
    except Exception as exc:
        return {
            "attempted": True,
            "ok": False,
            "status": 0,
            "contentLength": 0,
            "error": f"{type(exc).__name__}: {str(exc)[:160]}",
        }


def clean(value) -> str:
    return re.sub(r"\s+", " ", str(value or "")).strip()


def date_norm(value) -> str:
    match = DATE_RE.search(str(value or ""))
    if not match:
        return ""
    return f"{int(match.group(1)):04d}/{int(match.group(2)):02d}/{int(match.group(3)):02d}"


def as_date(value):
    value = date_norm(value)
    if not value:
        return None
    try:
        return datetime.strptime(value, "%Y/%m/%d").replace(tzinfo=KST)
    except ValueError:
        return None


def recent_enough(value, days: int) -> bool:
    dt = as_date(value)
    return dt is None or dt >= NOW - timedelta(days=days)


def with_page(url: str, page: int) -> str:
    parsed = urlparse(url)
    query = parse_qs(parsed.query, keep_blank_values=True)
    query["currPage"] = [str(page)]
    return urlunparse(
        (parsed.scheme, parsed.netloc, parsed.path, parsed.params, urlencode(query, doseq=True), parsed.fragment)
    )


def fetch(url: str):
    pace_ice_request()
    response = SESSION.get(url, timeout=(8, 25), allow_redirects=True)
    response.raise_for_status()
    if not response.encoding or response.encoding.lower() == "iso-8859-1":
        response.encoding = response.apparent_encoding or "utf-8"
    return response


def fetch_with_one_explicit_retry(url: str):
    last_error = None
    for attempt in range(2):
        try:
            return fetch(url)
        except Exception as exc:
            last_error = exc
            if attempt == 0:
                time.sleep(0.8)
    raise last_error


def extract_document_csrf(soup: BeautifulSoup) -> str:
    """Return one unambiguous CSRF token from DOM markup or its injector script."""
    candidates = [
        str(item.get("value") or "")
        for item in soup.find_all("input", attrs={"name": "CSRFToken"})
        if str(item.get("value") or "")
    ]
    for script in soup.find_all("script"):
        content = script.string or script.get_text() or ""
        if "CSRFTOKEN" not in content.upper():
            continue
        for marker in re.finditer(r"CSRFToken", content, re.IGNORECASE):
            start = max(0, marker.start() - 300)
            end = min(len(content), marker.end() + 500)
            candidates.extend(CSRF_UUID_RE.findall(content[start:end]))

    # ICE currently emits one session CSRF UUID in the raw document without a
    # CSRFToken label, then client-side code injects that same value into every
    # form. Accept it only when it is the sole UUID in the entire document.
    # Multiple UUIDs remain ambiguous and fail closed before any POST.
    candidates.extend(CSRF_UUID_RE.findall(str(soup)))
    unique = list(dict.fromkeys(candidates))
    return unique[0] if len(unique) == 1 else ""


def fetch_paging_form(previous_response, page: int, board: dict):
    """Submit the official ICE pagingForm with the current session and CSRF state.

    ICE pagination is a POST contract. The complete hidden form from the
    immediately preceding official response is replayed, changing only
    currPage. Host, path, board identity, and CSRF state are validated before
    any request is sent. A malformed contract fails closed.
    """
    soup = BeautifulSoup(previous_response.text, "html.parser")
    form = soup.find("form", attrs={"name": "pagingForm"})
    if form is None:
        raise ValueError("ICE official pagingForm missing")

    fields = []
    observed = {}
    for element in form.find_all(["input", "select", "textarea"]):
        name = clean(element.get("name"))
        field_type = clean(element.get("type")).lower()
        if not name or field_type in {"submit", "button", "image", "file"}:
            continue
        if element.name == "select":
            selected = element.find("option", selected=True) or element.find("option")
            value = clean(selected.get("value") if selected else "")
        else:
            value = str(element.get("value") or "")
        if name == "currPage":
            value = str(page)
        fields.append((name, value))
        observed[name] = value

    if not observed.get("CSRFToken"):
        document_token = extract_document_csrf(soup)
        if document_token:
            fields.append(("CSRFToken", document_token))
            observed["CSRFToken"] = document_token

    if observed.get("currPage") != str(page):
        raise ValueError("ICE official currPage field missing")
    if observed.get("bbsId") != str(board["bbsId"]) or observed.get("mi") != str(board["mi"]):
        raise ValueError("ICE official pagingForm board identity mismatch")
    if not observed.get("CSRFToken"):
        raise ValueError("ICE official pagingForm CSRF token missing or ambiguous")

    target = urljoin(str(previous_response.url or board["url"]), str(form.get("action") or ""))
    parsed_target = urlparse(target)
    canonical = urlparse(board["url"])
    allowed_hosts = {canonical.hostname, *OFFICIAL_FETCH_ALIASES}
    if parsed_target.scheme != "https" or parsed_target.hostname not in allowed_hosts:
        raise ValueError("ICE official pagingForm host is not allowlisted")
    if parsed_target.path != canonical.path:
        raise ValueError("ICE official pagingForm path mismatch")

    origin = f"{parsed_target.scheme}://{parsed_target.netloc}"
    pace_ice_request()
    response = SESSION.post(
        target,
        data=fields,
        headers={"Referer": str(previous_response.url or board["url"]), "Origin": origin},
        timeout=(8, 25),
        allow_redirects=True,
    )
    response.raise_for_status()
    if not response.encoding or response.encoding.lower() == "iso-8859-1":
        response.encoding = response.apparent_encoding or "utf-8"
    return response


def with_host(url: str, host: str) -> str:
    parsed = urlparse(url)
    return urlunparse((parsed.scheme, host, parsed.path, parsed.params, parsed.query, parsed.fragment))


def try_official_fetch_aliases(page_url: str, board: dict, lookback_days: int):
    """Try only first-party ICE host aliases after the canonical tiny-empty signature.

    An alias is accepted only when the normal parser finds real posting rows. No alias
    response can turn an empty or malformed board into completeness evidence.
    """
    evidence = []
    for host in OFFICIAL_FETCH_ALIASES:
        reset_session()
        alias_url = with_host(page_url, host)
        try:
            response = fetch_with_one_explicit_retry(alias_url)
            rows, meta = parse_table_rows(response.text, response.url, lookback_days, board)
            evidence.append({
                "host": host,
                "finalUrl": str(response.url or ""),
                "contentLength": len(response.content or b""),
                "rawRows": int(meta.get("rawRows") or 0),
            })
            if meta.get("rawRows"):
                return response, rows, meta, {"attempted": True, "success": True, "trials": evidence}
        except Exception as exc:
            evidence.append({"host": host, "error": f"{type(exc).__name__}: {str(exc)[:160]}"})
    return None, [], {}, {"attempted": True, "success": False, "trials": evidence}


def table_headers(table):
    best = []
    for row in table.find_all("tr"):
        headers = [clean(cell.get_text(" ", strip=True)) for cell in row.find_all("th")]
        if len(headers) > len(best):
            best = headers
    return best


def detail_ntt_sn(anchor, fallback_url: str) -> str:
    data_id = clean(anchor.get("data-id", ""))
    if data_id.isdigit():
        return data_id

    raw = " ".join((anchor.get("href", "") or "", anchor.get("onclick", "") or ""))
    parsed = urlparse(raw if raw.startswith(("http://", "https://")) else fallback_url)
    query = parse_qs(parsed.query)
    value = str((query.get("nttSn") or [""])[0])
    if value.isdigit():
        return value
    match = re.search(r"nttSn\s*[=:,'\"() ]+\s*(\d{4,})", raw, re.IGNORECASE)
    return match.group(1) if match else ""


def detail_url(board: dict, ntt_sn: str) -> str:
    return (
        f"https://www.ice.go.kr{board['detailPath']}?"
        f"bbsId={board['bbsId']}&mi={board['mi']}&nttSn={ntt_sn}"
    )


def guess_level(school: str, title: str) -> str:
    text = f"{school} {title}"
    if "유치원" in text or "병설유" in text:
        return "유치원"
    if "초등학교" in text or re.search(r"[가-힣]+초\b", text):
        return "초등학교"
    if "중학교" in text or re.search(r"[가-힣]+중\b", text):
        return "중학교"
    if "고등학교" in text or re.search(r"[가-힣]+고\b", text):
        return "고등학교"
    if "교육지원청" in text or "교육청" in text:
        return "교육행정기관"
    return "기타"


def guess_type(raw: str, title: str) -> str:
    text = f"{raw} {title}"
    if "기간제교사" in text or "기간제교원" in text or "계약제교원" in text:
        return "기간제교원"
    if "시간강사" in text or "강사" in text or "튜터" in text:
        return "시간강사/강사"
    if "교육공무직" in text or "근로자" in text or "조리" in text or "돌봄" in text:
        return "교육공무직/기간제근로자"
    if "자원봉사" in text or "봉사자" in text or "배움터지킴이" in text:
        return "자원봉사"
    if "신규교사" in text or "정규" in text:
        return "정규채용"
    return "기타"


def pick(values: dict, *names: str) -> str:
    for name in names:
        for key, value in values.items():
            if name in key and value:
                return clean(value)
    return ""


def parse_table_rows(html: str, page_url: str, lookback_days: int, board: dict):
    soup = BeautifulSoup(html, "html.parser")
    rows = []
    raw_rows = 0
    dated_rows = 0
    page_dates = []
    page_ids = []

    for table in soup.find_all("table"):
        headers = table_headers(table)
        if "등록일" not in headers or "제목" not in headers:
            continue
        for tr in table.find_all("tr"):
            cells = tr.find_all("td", recursive=False)
            if not cells:
                continue
            anchor = tr.select_one("a.nttInfoBtn[data-id]")
            if anchor is None:
                continue
            ntt_sn = detail_ntt_sn(anchor, board["url"])
            if not ntt_sn:
                continue

            raw_rows += 1
            page_ids.append(ntt_sn)
            values = {
                headers[index]: clean(cell.get_text(" ", strip=True))
                for index, cell in enumerate(cells)
                if index < len(headers) and headers[index]
            }
            registered = date_norm(pick(values, "등록일"))
            if registered:
                dated_rows += 1
                page_dates.append(registered)
            if registered and not recent_enough(registered, lookback_days):
                continue

            em = anchor.find("em")
            title = clean(anchor.get("title") or (em.get_text(" ", strip=True) if em else anchor.get_text(" ", strip=True)))
            title = re.sub(r"^N\s*", "", title).strip()
            if not title or EXCLUDE_WORDS.search(title):
                continue

            school = pick(values, "기관명", "학교명")
            raw_type = pick(values, "모집직종", "직종")
            apply_end = date_norm(pick(values, "모집종료일", "접수마감일", "마감일"))
            work_start = date_norm(pick(values, "채용시작일"))
            work_end = date_norm(pick(values, "채용종료일"))
            status = pick(values, "모집상태")
            url = detail_url(board, ntt_sn)
            rows.append({
                "id": f"{board['idPrefix']}-{ntt_sn}",
                "province": "인천",
                "school": school or "인천광역시교육청",
                "title": title,
                "subject": "",
                "region": "",
                "regions": [],
                "type": guess_type(raw_type, title),
                "schoolLevel": guess_level(school, title),
                "applyStart": "",
                "applyEnd": apply_end,
                "workStart": work_start,
                "workEnd": work_end,
                "registered": registered,
                "headcount": "",
                "source": SOURCE_NAME,
                "sourceBoard": board["name"],
                "checkedSources": [SOURCE_NAME, board["name"]],
                "sourceType": board["sourceType"],
                "recruitmentStatus": status,
                "url": url,
                "nttSn": ntt_sn,
                "bbsId": board["bbsId"],
            })

    return rows, {
        "rawRows": raw_rows,
        "datedRows": dated_rows,
        "pageDates": page_dates,
        "pageIds": page_ids,
        "pageText": clean(soup.get_text(" ", strip=True))[:5000],
        "pageUrl": page_url,
    }


def scrape_board(board: dict, lookback_days: int, max_pages: int, check_only: bool):
    all_rows = []
    seen_ids = set()
    previous_signature = None
    seen_page_signatures = set()
    pages_scanned = 0
    stop_reason = ""
    access_error = ""
    empty_page_evidence = {}
    alias_fallback_evidence = {}

    previous_response = None
    page_response_evidence = []
    for page in range(1, max_pages + 1):
        # Log only board identity and progress; never tokens, response bodies or job details.
        if page == 1 or page % 10 == 0:
            print(f"ICE_PAGE_PROGRESS board={board['bbsId']} next_page={page} scanned={pages_scanned}", flush=True)
        page_url = with_page(board["url"], page)
        paging_form_fallback_evidence = {}
        try:
            if page == 1 or previous_response is None:
                response = fetch_with_one_explicit_retry(page_url)
            else:
                response = fetch_paging_form(previous_response, page, board)
        except ValueError as exc:
            # A valid ICE list page can occasionally expose a pagingForm for a
            # different embedded board. Never submit that mismatched form. Make
            # one bounded GET to the canonical board+currPage URL and accept it
            # only after the normal parser proves a non-replayed ID population.
            if page <= 1 or str(exc) != "ICE official pagingForm board identity mismatch":
                access_error = f"{type(exc).__name__}: {str(exc)[:160]}"
                break
            paging_form_fallback_evidence = {
                "attempted": True,
                "reason": "board-identity-mismatch",
                "success": False,
            }
            reset_session()
            try:
                response = fetch_with_one_explicit_retry(page_url)
            except Exception as fallback_exc:
                access_error = (
                    "ValueError: ICE official pagingForm board identity mismatch; "
                    f"bounded GET failed: {type(fallback_exc).__name__}"
                )
                break
        except Exception as exc:
            access_error = f"{type(exc).__name__}: {str(exc)[:160]}"
            break

        pages_scanned += 1
        rows, meta = parse_table_rows(response.text, response.url, lookback_days, board)
        if paging_form_fallback_evidence:
            fallback_signature = tuple(meta.get("pageIds") or [])
            paging_form_fallback_evidence.update({
                "httpStatus": int(response.status_code),
                "responseBytes": len(response.content or b""),
                "rawRows": int(meta.get("rawRows") or 0),
                "distinct": bool(
                    fallback_signature
                    and fallback_signature not in seen_page_signatures
                ),
            })
            if not fallback_signature or fallback_signature in seen_page_signatures:
                access_error = (
                    "ValueError: ICE official pagingForm board identity mismatch; "
                    "bounded GET did not prove distinct official IDs"
                )
                break
            paging_form_fallback_evidence["success"] = True
        # ICE intermittently returns a tiny HTTP-200 body (~77 bytes) on the
        # first list page. Only for that narrow signature, reset the session,
        # visit the matching official landing page once, then retry the exact
        # list URL once. A still-empty retry remains fail-closed.
        bootstrap_evidence = {}
        if page == 1 and meta["rawRows"] == 0 and len(response.content or b"") <= 256:
            reset_session()
            bootstrap_evidence = bootstrap_board_session(board)
            try:
                response = fetch_with_one_explicit_retry(page_url)
                rows, meta = parse_table_rows(response.text, response.url, lookback_days, board)
            except Exception as exc:
                access_error = f"{type(exc).__name__}: {str(exc)[:160]}"
                break

        # If the canonical host still returns the same tiny placeholder after bootstrap,
        # try only known first-party ICE aliases. Keep fail-closed semantics unless the
        # normal parser sees actual posting rows.
        if page == 1 and meta["rawRows"] == 0 and len(response.content or b"") <= 256:
            alias_response, alias_rows, alias_meta, alias_fallback_evidence = try_official_fetch_aliases(
                page_url, board, lookback_days
            )
            if alias_response is not None and alias_meta.get("rawRows"):
                response, rows, meta = alias_response, alias_rows, alias_meta

        # ICE currently has two first-party paging contracts in the wild. Prefer
        # the official pagingForm POST, but if it replays the entire preceding
        # page, make one bounded GET using the same official currPage URL. Accept
        # that fallback only when it contains parseable, non-replayed IDs.
        get_fallback_evidence = {}
        candidate_signature = tuple(meta.get("pageIds") or [])
        if page > 1 and candidate_signature and candidate_signature in seen_page_signatures:
            get_fallback_evidence = {"attempted": True, "success": False}
            try:
                # A replaying POST can leave ICE session state pinned to page 1.
                # Start the single bounded GET fallback with a fresh session so
                # currPage is evaluated independently by the official server.
                reset_session()
                get_response = fetch_with_one_explicit_retry(page_url)
                get_rows, get_meta = parse_table_rows(
                    get_response.text, get_response.url, lookback_days, board
                )
                get_signature = tuple(get_meta.get("pageIds") or [])
                get_fallback_evidence.update({
                    "httpStatus": int(get_response.status_code),
                    "responseBytes": len(get_response.content or b""),
                    "rawRows": int(get_meta.get("rawRows") or 0),
                    "distinct": bool(get_signature and get_signature not in seen_page_signatures),
                })
                if get_signature and get_signature not in seen_page_signatures:
                    response, rows, meta = get_response, get_rows, get_meta
                    get_fallback_evidence["success"] = True
            except Exception as exc:
                get_fallback_evidence["errorType"] = type(exc).__name__

        # Redacted diagnostics: never log cookies, tokens, request bodies, or headers.
        page_response_evidence.append({
            "requestedPage": page,
            "httpStatus": int(response.status_code),
            "responseBytes": len(response.content or b""),
            "finalHost": urlparse(str(response.url or "")).hostname or "",
            "rawRows": int(meta.get("rawRows") or 0),
            "pageIdDigest": hashlib.sha256(
                "|".join(meta.get("pageIds") or []).encode("utf-8")
            ).hexdigest()[:16],
            "getFallback": get_fallback_evidence,
            "pagingFormFallback": paging_form_fallback_evidence,
        })
        if len(response.content or b"") <= MAX_EXCERPT_SOURCE_BYTES:
            # Identify whether the small body is a redirect, block notice, or template.
            page_response_evidence[-1]["transport"] = transport_fingerprint(response)

        previous_response = response
        signature = tuple(meta.get("pageIds") or [])
        if signature and signature in seen_page_signatures:
            # Diagnose the page-2 replay without recording session cookies,
            # CSRF tokens, form values, or raw request bodies.
            try:
                form = BeautifulSoup(previous_response.text, "html.parser").find(
                    "form", attrs={"name": "pagingForm"}
                )
                page_response_evidence[-1]["replayDiagnosis"] = {
                    "requestedPage": page,
                    "responseFinalPath": urlparse(str(response.url or "")).path,
                    "formPresent": form is not None,
                    "formMethod": clean(form.get("method") if form else "").upper(),
                    "formActionPath": urlparse(
                        urljoin(str(response.url or board["url"]), str(form.get("action") or ""))
                    ).path if form else "",
                    "formFieldNames": sorted({
                        clean(item.get("name")) for item in form.find_all(["input", "select", "textarea"])
                        if clean(item.get("name")) and clean(item.get("name")) != "CSRFToken"
                    }) if form else [],
                }
            except Exception:
                pass
            stop_reason = "repeated-page"
            break
        if signature:
            seen_page_signatures.add(signature)
        previous_signature = signature or previous_signature

        for row in rows:
            sid = canonical_source_id(row) or row.get("id", "")
            if sid and sid not in seen_ids:
                seen_ids.add(sid)
                all_rows.append(row)

        if meta["rawRows"] == 0:
            empty_page_evidence = {
                "finalUrl": str(response.url or ""),
                "contentLength": len(response.content or b""),
                "contentType": str(response.headers.get("content-type") or ""),
                "pageTextSample": clean(meta.get("pageText") or "")[:600],
                "bootstrap": bootstrap_evidence,
                "aliasFallback": alias_fallback_evidence,
            }
            # A tiny HTTP-200 placeholder is an access failure, not proof that
            # pagination reached the natural end of the official board.
            stop_reason = "tiny-empty-response" if len(response.content or b"") <= 256 else "empty-page"
            break

        parsed_dates = [as_date(value) for value in meta["pageDates"] if as_date(value) is not None]
        if meta["rawRows"] == meta["datedRows"] and parsed_dates and all(
            dt < NOW - timedelta(days=lookback_days) for dt in parsed_dates
        ):
            stop_reason = "lookback-exhausted"
            break

        if check_only and page >= max_pages:
            stop_reason = "check-page-limit"
            break
        # Request pacing is enforced in each ICE request helper.
    else:
        stop_reason = "emergency-page-ceiling"

    all_rows.sort(key=lambda job: (job.get("registered", ""), job.get("applyEnd", "")), reverse=True)
    # A check-only page cap proves only the sampled prefix, never full coverage.
    # Preserve the same fail-closed meaning for both diagnostic and publish runs.
    coverage_complete = bool(
        not access_error
        and stop_reason in {"empty-page", "lookback-exhausted"}
        and all_rows
    )

    return all_rows, {
        "key": board["key"],
        "name": board["name"],
        "url": board["url"],
        "bbsId": board["bbsId"],
        "lookbackDays": lookback_days,
        "pagesScanned": pages_scanned,
        "count": len(all_rows),
        "coverageComplete": coverage_complete,
        "accessError": access_error,
        "paginationRepeated": stop_reason == "repeated-page",
        "pageResponseEvidence": page_response_evidence[:3] + page_response_evidence[-17:] if len(page_response_evidence) > 20 else page_response_evidence,
        "stopReason": stop_reason,
        "emptyPageEvidence": empty_page_evidence,
        "latestRegistered": all_rows[0].get("registered", "") if all_rows else "",
        "sampleIds": [canonical_source_id(job) or job.get("id", "") for job in all_rows[:5]],
    }


def scrape_incheon_central(lookback_days: int = 90, max_pages: int = 1000, check_only: bool = False):
    all_rows = []
    board_health = []
    seen = set()

    for board in REQUIRED_BOARDS:
        print(f"ICE_BOARD_START board={board['bbsId']} lookback={lookback_days}", flush=True)
        rows, meta = scrape_board(board, lookback_days, max_pages, check_only)
        print(f"ICE_BOARD_END board={board['bbsId']} pages={meta.get('pagesScanned')} complete={meta.get('coverageComplete')} stop={meta.get('stopReason')}", flush=True)
        board_health.append(meta)
        for row in rows:
            sid = canonical_source_id(row) or row.get("id", "")
            if sid and sid not in seen:
                seen.add(sid)
                all_rows.append(row)

    all_rows.sort(key=lambda job: (job.get("registered", ""), job.get("applyEnd", "")), reverse=True)
    access_errors = [f"{x['name']}: {x['accessError']}" for x in board_health if x.get("accessError")]
    incomplete = [x["name"] for x in board_health if not x.get("coverageComplete")]
    meta = {
        "name": SOURCE_NAME,
        "url": LIST_URL,
        "boards": [board["url"] for board in REQUIRED_BOARDS],
        "requiredBoardCount": len(REQUIRED_BOARDS),
        "lookbackDays": lookback_days,
        "pagesScanned": sum(int(x.get("pagesScanned") or 0) for x in board_health),
        "count": len(all_rows),
        "coverageComplete": bool(board_health and not incomplete and all_rows),
        "accessError": "; ".join(access_errors),
        "paginationRepeated": any(x.get("paginationRepeated") for x in board_health),
        "stopReason": "all-required-boards-complete" if not incomplete else "incomplete-required-board",
        "incompleteBoards": incomplete,
        "boardHealth": board_health,
        "latestRegistered": all_rows[0].get("registered", "") if all_rows else "",
        "sampleIds": [canonical_source_id(job) or job.get("id", "") for job in all_rows[:5]],
    }
    return all_rows, meta


def is_transient_all_empty(meta: dict, rows: list) -> bool:
    """Return True only for the narrow two-board empty-page signature seen in transient ICE responses."""
    if rows or meta.get("accessError") or meta.get("paginationRepeated"):
        return False
    health = meta.get("boardHealth") or []
    if len(health) != len(REQUIRED_BOARDS):
        return False
    return all(
        int(item.get("count") or 0) == 0
        and item.get("stopReason") == "empty-page"
        and not item.get("accessError")
        for item in health
    )


def is_transient_repeated_page(meta: dict, rows: list) -> bool:
    """Return True only for a parsed ICE population whose next page repeated exactly.

    ICE has intermittently returned page 1 again for a valid official pagingForm POST.
    This is retryable only when rows were parsed, no board reports an access error, and
    at least one required board stopped on the explicit repeated-page guard. A retry
    never converts repeated evidence into completeness; it starts a fresh session and
    the normal traversal guards must independently pass.
    """
    if not rows or meta.get("accessError") or not meta.get("paginationRepeated"):
        return False
    health = meta.get("boardHealth") or []
    if len(health) != len(REQUIRED_BOARDS):
        return False
    if any(item.get("accessError") for item in health):
        return False
    return any(
        int(item.get("count") or 0) > 0
        and item.get("stopReason") == "repeated-page"
        and item.get("paginationRepeated") is True
        and item.get("coverageComplete") is False
        for item in health
    )


def is_retryable_transient(meta: dict, rows: list) -> bool:
    """Retry only bounded ICE transport/session failures; never declare them complete."""
    health = meta.get("boardHealth") or []
    tiny_placeholder = (
        len(health) == len(REQUIRED_BOARDS)
        and not meta.get("accessError")
        and any(item.get("stopReason") == "tiny-empty-response" for item in health)
    )
    return tiny_placeholder or is_transient_all_empty(meta, rows) or is_transient_repeated_page(meta, rows)


def scrape_incheon_with_transient_retry(
    lookback_days: int,
    max_pages: int,
    check_only: bool,
    transient_retries: int = 2,
    retry_delay_seconds: float = 15.0,
):
    """Retry bounded empty or repeated-page ICE transport failures with a fresh session.

    The same bounded contract is used by read-only completeness probes and production collection.
    A retry always starts from a fresh HTTP session so a stale cookie/connection state cannot make
    every attempt repeat the same empty response or page-1 replay. Exhausted retries still return
    the failed evidence and the caller fails closed.
    """
    rows, meta = scrape_incheon_central(lookback_days, max_pages, check_only)
    retries = max(0, int(transient_retries))
    for attempt in range(retries):
        if not is_retryable_transient(meta, rows):
            break
        delay = max(0.0, float(retry_delay_seconds)) * (attempt + 1)
        if delay:
            time.sleep(delay)
        print(f"ICE_TRANSIENT_RETRY attempt={attempt + 1} of {retries} delay={delay}", flush=True)
        reset_session()
        rows, meta = scrape_incheon_central(lookback_days, max_pages, check_only)
    return rows, meta


def merge_into_jobs(rows, meta) -> dict:
    payload = json.loads(JOBS_PATH.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("jobs"), list):
        raise SystemExit("jobs.json is not a valid publication payload")
    if not meta.get("coverageComplete") or not rows:
        raise SystemExit(f"Refusing Incheon merge without complete official evidence: {meta}")

    kept = [
        job for job in payload["jobs"]
        if not (job.get("province") == "인천" and job.get("source") == SOURCE_NAME)
    ]
    combined = kept + rows
    seen = set()
    deduped = []
    for job in sorted(combined, key=lambda j: (j.get("registered", ""), j.get("applyEnd", "")), reverse=True):
        sid = canonical_source_id(job) or str(job.get("id") or "") or hashlib.sha1(
            json.dumps(job, ensure_ascii=False, sort_keys=True).encode("utf-8")
        ).hexdigest()
        if sid in seen:
            continue
        seen.add(sid)
        strong_id = canonical_source_id(job)
        if strong_id:
            job["sourceIdentity"] = strong_id
        deduped.append(job)

    payload["jobs"] = deduped
    sources = payload.setdefault("sources", {})
    sources["incheon"] = {
        "central": {
            "name": SOURCE_NAME,
            "url": LIST_URL,
            "boards": meta.get("boards") or [],
            "requiredBoardCount": meta.get("requiredBoardCount"),
            "count": len(rows),
            "ok": True,
            "state": "ok",
            "coverageComplete": True,
            "pagesScanned": meta.get("pagesScanned"),
            "boardHealth": meta.get("boardHealth") or [],
        },
        "supportOffices": [],
    }
    payload["officialSourceCount"] = official_source_count()
    JOBS_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return payload


def write_report(meta, rows, merged: bool) -> None:
    report = {
        "generatedAt": datetime.now(KST).strftime("%Y-%m-%d %H:%M:%S KST"),
        **meta,
        "merged": bool(merged),
        "officialSample": [
            {
                "id": canonical_source_id(row) or row.get("id"),
                "school": row.get("school"),
                "title": row.get("title"),
                "registered": row.get("registered"),
                "sourceBoard": row.get("sourceBoard"),
                "url": row.get("url"),
            }
            for row in rows[:6]
        ],
    }
    REPORT_PATH.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")


def registry_is_complete(sources: dict) -> bool:
    group = sources.get("incheon") if isinstance(sources, dict) else None
    central = group.get("central") if isinstance(group, dict) else None
    if not isinstance(central, dict):
        return False
    if central.get("url") != LIST_URL or central.get("name") != SOURCE_NAME:
        return False
    boards = central.get("requiredBoards") or []
    if not isinstance(boards, list):
        return False
    registered = {
        (str(item.get("bbsId") or ""), str(item.get("url") or ""))
        for item in boards if isinstance(item, dict)
    }
    expected = {(board["bbsId"], board["url"]) for board in REQUIRED_BOARDS}
    return registered == expected


def main() -> int:
    global MIN_REQUEST_INTERVAL_SECONDS
    parser = argparse.ArgumentParser()
    parser.add_argument("--lookback-days", type=int, default=90)
    parser.add_argument("--max-pages", type=int, default=1000)
    parser.add_argument("--check-only", action="store_true")
    parser.add_argument("--transient-retries", type=int, default=2)
    parser.add_argument("--retry-delay-seconds", type=float, default=15.0)
    parser.add_argument("--min-request-interval-seconds", type=float,
                        default=MIN_REQUEST_INTERVAL_SECONDS,
                        help="Minimum seconds between ICE requests; default passes observed replay window.")
    args = parser.parse_args()
    MIN_REQUEST_INTERVAL_SECONDS = max(0.0, float(args.min_request_interval_seconds))

    sources = json.loads(SOURCES_PATH.read_text(encoding="utf-8"))
    if not registry_is_complete(sources):
        raise SystemExit("Incheon required official boards are absent or differ from the canonical registry")

    rows, meta = scrape_incheon_with_transient_retry(
        lookback_days=args.lookback_days,
        max_pages=args.max_pages,
        check_only=args.check_only,
        transient_retries=args.transient_retries,
        retry_delay_seconds=args.retry_delay_seconds,
    )
    # Persist read-only diagnostics before fail-closed exits so a failed
    # live probe still provides page counts/digests and redacted transport.
    # Never publish or update jobs.json when evidence is incomplete.
    if args.check_only:
        write_report(meta, rows, merged=False)
    if not rows:
        raise SystemExit(f"No Incheon official recruitment rows parsed: {meta}")
    if meta.get("accessError") or meta.get("paginationRepeated"):
        raise SystemExit(f"Incheon official traversal is not trustworthy: {meta}")
    if args.check_only:
        print(json.dumps(meta, ensure_ascii=False))
        return 0
    if not meta.get("coverageComplete"):
        raise SystemExit(f"Incheon official lookback traversal incomplete: {meta}")

    merge_into_jobs(rows, meta)
    write_report(meta, rows, merged=True)
    print(json.dumps(meta, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
