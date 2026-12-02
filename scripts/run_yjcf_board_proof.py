"""Bounded, read-only YJCF transport and population diagnostic (never publishes)."""
import argparse
import json
import time
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

try:
    from .verify_yjcf_board import exact_route, detail_id, scan_board, verify_detail
    from .yjcf_population_manifest import population_manifest
except ImportError:
    from verify_yjcf_board import exact_route, detail_id, scan_board, verify_detail
    from yjcf_population_manifest import population_manifest


class BoardTransport:
    def __init__(self, session, *, clock=time.monotonic, sleep=time.sleep):
        self.session = session
        self.clock = clock
        self.sleep = sleep
        self.started = clock()
        self.requests = 0
        self.links = {}

    def __call__(self, url):
        if not exact_route(url):
            raise ValueError("unapproved official URL")
        if self.requests >= 46 or self.clock() - self.started >= 300:
            raise ValueError("diagnostic request/time budget exhausted")
        if self.requests:
            self.sleep(2)
        self.requests += 1
        # The official board exceeded the former 20-second read ceiling on the
        # GitHub runner. Keep one attempt only, inside the unchanged 300-second
        # total budget; this is not a retry or an access workaround.
        with self.session.get(url, timeout=(10, 30), allow_redirects=False,
                              stream=True, headers={"User-Agent": "MetroEdujob-YJCF-readonly-proof/1.0"}) as response:
            if response.status_code != 200:
                raise ValueError(f"official HTTP status {response.status_code}; no retry")
            if not exact_route(response.url):
                raise ValueError("unexpected response URL")
            if "text/html" not in response.headers.get("Content-Type", "").lower():
                raise ValueError("unexpected response content type")
            body = bytearray()
            for chunk in response.iter_content(chunk_size=65536):
                body.extend(chunk)
                if len(body) > 2 * 1024 * 1024 or self.clock() - self.started >= 300:
                    raise ValueError("response size/time budget exhausted")
            html = bytes(body).decode("utf-8-sig", errors="strict")
            soup = BeautifulSoup(html, "html.parser")
            if not detail_id(url):
                for table in soup.find_all("table"):
                    if table.caption and "채용공고" in table.caption.get_text(" ", strip=True):
                        for a in table.find_all("a", href=True):
                            link = urljoin(response.url, a["href"])
                            native = detail_id(link)
                            if native:
                                self.links.setdefault(native, link)
            return html, response.url


def diagnostic(fetch, sample_size=3):
    if type(sample_size) is not int or not 1 <= sample_size <= 5:
        raise ValueError("invalid detail sample size")
    rows = scan_board(fetch)
    manifest = population_manifest(rows, fetch.links, detail_id)
    samples = []
    for native, (title, registered) in sorted(rows.items(), key=lambda item: (item[1][1], int(item[0])), reverse=True)[:sample_size]:
        link = fetch.links.get(native)
        if not link or detail_id(link) != native:
            raise ValueError("original detail link missing")
        evidence = verify_detail(*fetch(link), native, title, registered)
        samples.append({**evidence, "url": link, "title": title})
    return {"populationComplete": True, **manifest,
            "detailSamples": samples, "detailSampleCount": len(samples),
            "deadlineCoverageComplete": False, "publicationEligible": False,
            "requests": fetch.requests}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sample-size", type=int, default=3, choices=range(1, 6))
    args = parser.parse_args()
    try:
        with requests.Session() as session:
            result = diagnostic(BoardTransport(session), args.sample_size)
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except (ValueError, requests.RequestException) as exc:
        print(json.dumps({"populationComplete": False, "publicationEligible": False,
                          "error": str(exc)[:300]}, ensure_ascii=False))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
