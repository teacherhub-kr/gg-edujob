#!/usr/bin/env python3
"""Targeted read-only evidence; never publishes, aliases, or declares closure."""
import hashlib
import io
import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urljoin, urlsplit

import requests
from bs4 import BeautifulSoup
from pypdf import PdfReader

TARGETS = (
    ("artmore:94583", "https://www.artmore.kr/sub/recruit/search_view.do?rec_idx=94583",
     ("고양문화재단", "어울림문화학교", "강사", "상시")),
    ("goyang:1334", "https://academy.artgy.or.kr/UIPage/BoardNotice/BoardNotice.aspx?IdBoard=1334&ViewMode=READ",
     ("고양문화재단", "어울림문화학교", "강사", "상시")),
    ("yjcf:2575", "https://www.yjcf.or.kr/brd/board/217/L/menu/342?bbIdx=2575&brdType=R",
     ("여주세종문화관광재단", "2026년", "제4회", "기간제근로자", "채용")),
    ("gcf:5677", "https://www.gcf.or.kr/main/pst/view.do?pst_id=culture&pst_sn=5677&search=",
     ("여주세종문화관광재단", "2026년", "제4회", "기간제", "채용")),
)
BLOCK = re.compile(r"access denied|자동등록방지|사람인지 확인|captcha|접근이 차단", re.I)
PERIOD = re.compile(r"(?:응시원서\s*접수|원서\s*접수|접수\s*기간|지원\s*기간|접수\s*마감|상시\s*모집)")
DATE = re.compile(r"20\d{2}\s*[.\-/년]\s*\d{1,2}\s*[.\-/월]\s*\d{1,2}")


def compact(s):
    return re.sub(r"\s+", "", s)


def snippets(text):
    # Bounded verbatim date evidence, never infer deadline or eligibility.
    normalized = " ".join(text.split())
    return [normalized[max(0, m.start()-15):m.end()+130]
            for m in list(PERIOD.finditer(normalized))[:8]]


def pdf_links(soup, base):
    """Only literal, same-origin HTTPS PDF links; no JS execution or guessed routes."""
    p = urlsplit(base)
    result = []
    for a in soup.find_all("a", href=True):
        href = urljoin(base, a["href"])
        q = urlsplit(href)
        if (q.scheme, q.netloc) != ("https", p.netloc) or q.fragment:
            continue
        if not q.path.lower().endswith(".pdf"):
            continue
        label = a.get_text(" ", strip=True)
        if not ("채용" in label or "공고" in label or "채용" in href or "공고" in href):
            continue
        if href not in result:
            result.append(href)
    return result[:1]


class Reader:
    def __init__(self, session):
        self.session = session
        self.start = time.monotonic()
        self.calls = 0

    def get(self, url, *, pdf=False):
        if self.calls >= 6 or time.monotonic() - self.start > 150:
            raise ValueError("diagnostic budget exhausted")
        if self.calls:
            time.sleep(2)
        self.calls += 1
        maximum = 8 * 1024 * 1024 if pdf else 2 * 1024 * 1024
        with self.session.get(url, timeout=(10, 20), allow_redirects=False, stream=True,
                              headers={"User-Agent": "MetroEdujob-public-detail-proof/1.0"}) as r:
            if r.status_code != 200:
                raise ValueError(f"HTTP {r.status_code}; no retry")
            if r.url != url:
                raise ValueError("unexpected final URL")
            ct = r.headers.get("Content-Type", "").lower()
            if not pdf and "html" not in ct:
                raise ValueError("non-HTML response")
            body = bytearray()
            for chunk in r.iter_content(65536):
                body.extend(chunk)
                if len(body) > maximum or time.monotonic() - self.start > 150:
                    raise ValueError("size/time budget exhausted")
            return bytes(body)


def inspect(reader, key, url, required):
    row = {"id": key, "url": url, "identityEvidence": False,
           "publicationEligible": False, "deadlineVerified": False}
    try:
        body = reader.get(url)
        soup = BeautifulSoup(body, "html.parser")
        text = soup.get_text(" ", strip=True)
        if soup.find("meta", attrs={"http-equiv": re.compile("^refresh$", re.I)}) or BLOCK.search(text):
            raise ValueError("interstitial or access restriction")
        row["htmlSha256"] = hashlib.sha256(body).hexdigest()
        row["htmlBytes"] = len(body)
        row["identityEvidence"] = all(compact(t) in compact(text) for t in required)
        if not row["identityEvidence"]:
            raise ValueError("required identity text missing")
        row["periodEvidence"] = snippets(text)
        row["pdfLinks"] = pdf_links(soup, url) if key in {"yjcf:2575", "gcf:5677"} else []
        if key in {"yjcf:2575", "gcf:5677"}:
            row["attachmentLabels"] = [a.get_text(" ", strip=True)[:160] for a in soup.find_all("a")
                                       if ".pdf" in a.get_text(" ", strip=True).lower()][:8]
        if row["pdfLinks"]:
            pdf = reader.get(row["pdfLinks"][0], pdf=True)
            if not pdf.startswith(b"%PDF-"):
                raise ValueError("attachment is not PDF")
            doc = PdfReader(io.BytesIO(pdf))
            if doc.is_encrypted or len(doc.pages) > 25:
                raise ValueError("encrypted or over-budget PDF")
            content = "\n".join(p.extract_text() or "" for p in doc.pages)
            row["attachment"] = {"url": row["pdfLinks"][0],
                "sha256": hashlib.sha256(pdf).hexdigest(), "pages": len(doc.pages),
                "identityEvidence": all(compact(t) in compact(content) for t in required),
                "periodEvidence": snippets(content)}
    except Exception as exc:
        row["error"] = f"{type(exc).__name__}: {str(exc)[:220]}"
    return row


def main():
    with requests.Session() as session:
        reader = Reader(session)
        evidence = [inspect(reader, *target) for target in TARGETS]
    print(json.dumps({"generatedAt": datetime.now(timezone.utc).isoformat(),
                      "requests": reader.calls, "diagnosticOnly": True,
                      "publicationEligible": False, "targets": evidence}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
