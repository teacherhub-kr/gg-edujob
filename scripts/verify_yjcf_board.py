"""Read-only YJCF board proof; not registered for production publication."""
import re
from datetime import date
from urllib.parse import parse_qs, urlencode, urljoin, urlsplit
from bs4 import BeautifulSoup

ROOT = "https://www.yjcf.or.kr/brd/board/217/L/menu/342"
HOSTS = {"www.yjcf.or.kr", "yjcf.or.kr"}
PATH = "/brd/board/217/L/menu/342"


def exact_route(url):
    p = urlsplit(url)
    return (p.scheme == "https" and p.netloc in HOSTS and p.path == PATH
            and not p.fragment)


def detail_id(url):
    if not exact_route(url):
        return None
    q = parse_qs(urlsplit(url).query, keep_blank_values=True)
    ids = q.get("bbIdx", [])
    if q.get("brdType") != ["R"] or len(ids) != 1:
        return None
    return ids[0] if re.fullmatch(r"[1-9][0-9]*", ids[0]) else None


def list_url(page):
    if type(page) is not int or page < 1:
        raise ValueError("invalid page")
    return ROOT + "?" + urlencode({"brdType": "L", "searchField": "",
                                   "searchText": "", "thisPage": page})


def parse_page(html, final_url, expected_page):
    if not exact_route(final_url) or detail_id(final_url):
        raise ValueError("wrong board route")
    q = parse_qs(urlsplit(final_url).query, keep_blank_values=True)
    if q.get("brdType", ["L"]) != ["L"] or q.get("bbIdx", [""]) != [""]:
        raise ValueError("not a list response")
    if q.get("searchText", [""]) != [""] or q.get("searchField", [""]) != [""]:
        raise ValueError("filtered board response")
    soup = BeautifulSoup(html, "html.parser")
    visible = soup.get_text(" ", strip=True)
    if "여주세종문화관광재단" not in visible:
        raise ValueError("board identity missing")
    m = re.search(r"총\s*:\s*([0-9,]+)\s*건\s*,?\s*페이지수\s*:\s*(\d+)\s*/\s*(\d+)", visible)
    if not m:
        raise ValueError("page counters missing")
    total, page, pages = int(m[1].replace(",", "")), int(m[2]), int(m[3])
    if page != expected_page or pages < page or total <= 0:
        raise ValueError("page counters disagree or empty state unproved")
    tables = [t for t in soup.find_all("table") if t.caption and
              "채용공고" in t.caption.get_text(" ", strip=True)]
    if len(tables) != 1:
        raise ValueError("unique recruitment table missing")
    rows = {}
    numbered = {}
    for tr in tables[0].find_all("tr"):
        cells = tr.find_all("td", recursive=False)
        if not cells:
            continue
        number = cells[0].get_text(" ", strip=True)
        pinned = number == "공지"
        if not pinned and not re.fullmatch(r"[1-9][0-9]*", number):
            raise ValueError("unrecognized board row")
        if len(cells) != 5:
            raise ValueError("unexpected recruitment row columns")
        links = [(a, urljoin(final_url, a.get("href", "")))
                 for a in cells[1].find_all("a", href=True)]
        links = [(a, u) for a, u in links if detail_id(u)]
        if len(links) != 1:
            raise ValueError("row lacks one native detail link")
        a, url = links[0]
        native = detail_id(url)
        title = a.get_text(" ", strip=True)
        registered = date.fromisoformat(cells[3].get_text(" ", strip=True))
        if not title:
            raise ValueError("empty row title")
        item = (title, registered.isoformat())
        if native in rows and rows[native] != item:
            raise ValueError("native ID metadata conflict")
        rows[native] = item
        if not pinned:
            if number in numbered or native in numbered.values():
                raise ValueError("duplicate numbered row")
            numbered[number] = native
    if not numbered:
        raise ValueError("numbered rows missing")
    return total, pages, rows, numbered


def scan_board(fetch, max_pages=40):
    """fetch(url) returns (html, final_url); caller owns transport, no retries."""
    if type(max_pages) is not int or not 1 <= max_pages <= 40:
        raise ValueError("invalid bounded page budget")
    first = parse_page(*fetch(list_url(1)), 1)
    total, pages, _, _ = first
    if pages > max_pages:
        raise ValueError("page budget exceeded")
    rows, numbered, identities = {}, {}, set()
    for page in range(1, pages + 1):
        current = first if page == 1 else parse_page(*fetch(list_url(page)), page)
        if current[:2] != (total, pages):
            raise ValueError("board population changed")
        for native, item in current[2].items():
            if native in rows and rows[native] != item:
                raise ValueError("native ID metadata changed")
            rows[native] = item
        for number, native in current[3].items():
            if number in numbered or native in identities:
                raise ValueError("pagination repeated or duplicate native ID")
            numbered[number] = native
            identities.add(native)
    if len(numbered) != total or set(rows) != identities:
        raise ValueError("declared count or pinned identity mismatch")
    # Cardinality alone allows an omitted ordinal and an out-of-range row
    # to cancel each other. Require the exact numbered board population.
    if set(numbered) != {str(n) for n in range(1, total + 1)}:
        raise ValueError("numbered board population has gaps or out-of-range rows")
    if parse_page(*fetch(list_url(1)), 1) != first:
        raise ValueError("board head changed during scan")
    return rows


def verify_detail(html, final_url, native, expected_title, expected_date):
    """Identity proof only. Missing explicit application deadline never becomes active."""
    if detail_id(final_url) != native:
        raise ValueError("detail native ID mismatch")
    soup = BeautifulSoup(html, "html.parser")
    visible = soup.get_text(" ", strip=True)
    if ("여주세종문화관광재단" not in visible or expected_title not in visible
            or not re.search(r"작성일\s*" + re.escape(expected_date), visible)):
        raise ValueError("detail title/date/organization mismatch")
    # Some actual notices carry only a PDF or image. Do not infer application
    # deadlines from registration dates, unrelated navigation or notice dates.
    return {"nativeId": native, "registered": expected_date, "identityVerified": True,
            "deadlineVerified": False, "publicationEligible": False}
