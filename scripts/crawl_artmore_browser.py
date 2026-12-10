#!/usr/bin/env python3
from __future__ import annotations

import asyncio
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urljoin

from playwright.async_api import async_playwright, Error as PlaywrightError, TimeoutError as PlaywrightTimeoutError

KST = timezone(timedelta(hours=9))
TODAY = datetime.now(KST).date()
URL = "https://www.artmore.kr/sub/recruit/search_list.do"
OUT = Path("artmore_jobs.candidate.json")
LEDGER = Path("artmore_source_id_ledger.candidate.json")
REPORT = Path("artmore_reconciliation_report.candidate.json")
STATE = Path("artmore_collection_state.candidate.json")
REGIONS = [("서울", "2001"), ("경기", "2083")]
REC_RE = re.compile(r"rec_idx=(\d+)")
DATE_RE = re.compile(r"20\d{2}[.-]\d{1,2}[.-]\d{1,2}")
BLOCK_RE = re.compile(r"captcha|사람인지|자동입력|비정상적인\s*접근|접근이\s*제한", re.I)
END_RE = re.compile(r"\b마감\b|\b종료\b|채용완료", re.I)
REGION_PATTERNS = {
    "서울": re.compile(r"(?<![가-힣])서울(?:특별시)?\s"),
    "경기": re.compile(r"(?<![가-힣])경기(?:도)?\s"),
}


REGION_LOCATION_PATTERNS = {
    "서울": re.compile(r"서울(?:특별시)?\s+[^\s]+(?:구|군)(?:\s+[^\s]+){0,4}"),
    "경기": re.compile(r"경기(?:도)?\s+[^\s]+(?:시|군)(?:\s+[^\s]+){0,4}"),
}


def verified_region_location(text: str, region: str) -> str:
    """Prefer address-shaped evidence; title keywords cannot create contamination."""
    other = "경기" if region == "서울" else "서울"
    desired_match = REGION_LOCATION_PATTERNS[region].search(text)
    other_match = REGION_LOCATION_PATTERNS[other].search(text)
    if desired_match and other_match:
        raise RuntimeError(f"ambiguous metro locations in {region}")
    # A source-side filter can leak a row from the other metro. Exclude that
    # row without treating it as evidence for this region or hiding later rows.
    if other_match:
        return ""
    return desired_match.group(0).strip() if desired_match else ""


def eligible_region_location(text: str, region: str) -> str:
    """Exclude already-ended rows before applying current-row location checks.

    Raw identity coverage is independent of eligibility. Preserve the existing
    ended/current predicate; ambiguous current rows still fail closed.
    """
    if END_RE.search(text) and "진행중" not in text:
        return ""
    return verified_region_location(text, region)


def iso_date(raw: str) -> str:
    try:
        y, m, d = [int(x) for x in re.split(r"[.-]", raw)]
        return f"{y:04d}-{m:02d}-{d:02d}"
    except Exception:
        return ""


async def visible_click(loc):
    for i in range(await loc.count()):
        try:
            if await loc.nth(i).is_visible():
                await loc.nth(i).click()
                return True
        except Exception:
            pass
    return False


async def wait_for_region_radio(page, region: str, code: str, timeout_ms: int = 10000):
    radio = page.locator(f"#area_level_{code}")
    try:
        await radio.wait_for(state="attached", timeout=timeout_ms)
    except Exception as exc:
        top_count = await page.locator('[id^="area_level_"]').count()
        raise RuntimeError(
            f"region radio missing after popup load: {region}/{code}; top_count={top_count}"
        ) from exc
    return radio


async def wait_for_region_all(page, region: str, code: str, timeout_ms: int = 10000):
    all_radio = page.locator("#all_3")
    try:
        await all_radio.wait_for(state="attached", timeout=timeout_ms)
    except Exception as exc:
        detail_count = await page.locator("#area_level_3 .area_level_3").count()
        raise RuntimeError(
            f"region all selector missing after ajax for {region}/{code}; detail_count={detail_count}"
        ) from exc
    return all_radio


async def select_region_all(page, region: str, code: str, attempts: int = 3):
    last_exc = None
    for attempt in range(1, attempts + 1):
        radio = await wait_for_region_radio(page, region, code)
        await radio.evaluate('e=>{e.checked=true;e.dispatchEvent(new Event("change",{bubbles:true}))}')
        try:
            all_radio = await wait_for_region_all(page, region, code, timeout_ms=6000)
            await all_radio.evaluate('e=>{e.checked=true;e.dispatchEvent(new Event("change",{bubbles:true}))}')
            return all_radio
        except Exception as exc:
            last_exc = exc
            if attempt < attempts:
                await page.wait_for_timeout(500 * attempt)
    raise RuntimeError(
        f"region child ajax failed after {attempts} attempts for {region}/{code}: {last_exc}"
    )


async def confirm_region_selection(page, region: str, timeout_ms: int = 10000):
    button = page.locator("#btn_area_ok")
    try:
        await button.wait_for(state="visible", timeout=timeout_ms)
        await button.click()
    except Exception as exc:
        raise RuntimeError(f"region confirm button missing while selecting {region}") from exc


async def restore_region_filter(page, region: str, code: str) -> str:
    expected = f"2000-{code}"
    if not await visible_click(page.get_by_role("button", name="지역 선택")):
        raise RuntimeError(f"region opener missing while restoring {region}")
    await select_region_all(page, region, code)
    await page.wait_for_timeout(200)
    vals = await page.locator('input[name="area_selector_val"]').evaluate_all("els=>els.map(e=>e.value)")
    if expected not in vals:
        raise RuntimeError(f"area selector not staged while restoring {region}: {expected}; got={vals}")
    await confirm_region_selection(page, region)
    await page.wait_for_timeout(350)
    vals = await page.locator('input[name="array_area_type"]').evaluate_all("els=>els.map(e=>e.value)")
    if expected not in vals:
        raise RuntimeError(f"area selector not recommitted while restoring {region}: {expected}; got={vals}")
    return expected


async def enable_current_only(page):
    hidden = page.locator("#exclude_end_yn")
    cur = page.locator("#jobs_ving_chk")
    if not await hidden.count() or not await cur.count():
        raise RuntimeError("current-only controls missing")
    if await hidden.input_value() == "Y":
        return
    if await cur.is_checked():
        await cur.evaluate("e=>{e.checked=false}")
    if not await page.evaluate("()=>typeof window.jQuery==='function'"):
        raise RuntimeError("jQuery unavailable for current-only handler")
    await page.evaluate("""()=>{const $=window.jQuery,$c=$('#jobs_ving_chk');$c.prop('checked',false);$c.trigger('click');}""")
    try:
        await page.wait_for_load_state("domcontentloaded", timeout=30000)
    except Exception:
        pass
    await page.wait_for_timeout(600)
    if await page.locator("#exclude_end_yn").input_value() != "Y":
        raise RuntimeError("current-only handler failed")


async def load_list_with_single_timeout_retry(page):
    """Retry only one transient Playwright list-navigation timeout.

    This is not a challenge/access-denial bypass: HTTP 4xx and block pages
    are handled by the existing fail-closed filter and identity checks.
    No retry is permitted for other navigation errors or a second timeout.
    """
    try:
        return await page.goto(URL, wait_until="domcontentloaded", timeout=60000)
    except PlaywrightError as exc:
        if not (isinstance(exc, PlaywrightTimeoutError) or "net::ERR_TIMED_OUT" in str(exc)):
            raise
        await asyncio.sleep(1.0)
        return await page.goto(URL, wait_until="domcontentloaded", timeout=60000)


async def establish_filter(page, region: str, code: str):
    """Submit ArtMore's verified search contract directly.

    The public region popup hydrates child controls through flaky Ajax. The server
    contract itself is stable: array_area_type=2000-<region> plus
    exclude_end_yn=Y. Submit that exact form payload, then verify the returned
    page preserved both values before any rows are accepted.
    """
    expected = f"2000-{code}"
    await load_list_with_single_timeout_retry(page)
    await page.wait_for_timeout(500)
    body = await page.locator("body").inner_text()
    if BLOCK_RE.search(body):
        raise RuntimeError("human-check/block page detected")

    page_input = page.locator("#page")
    if not await page_input.count():
        raise RuntimeError("ArtMore search page input missing")
    form = page_input.locator("xpath=ancestor::form[1]")
    if not await form.count():
        raise RuntimeError("ArtMore search form missing")

    await page.evaluate(
        """expected=>{
          const pageInput=document.querySelector('#page');
          const form=pageInput?.form;
          if(!form) throw new Error('search form missing');
          form.querySelectorAll('input[name="array_area_type"]').forEach(e=>e.remove());
          const area=document.createElement('input');
          area.type='hidden';
          area.name='array_area_type';
          area.value=expected;
          form.appendChild(area);

          let current=form.querySelector('input[name="exclude_end_yn"]');
          if(!current){
            current=document.createElement('input');
            current.type='hidden';
            current.name='exclude_end_yn';
            current.id='exclude_end_yn';
            form.appendChild(current);
          }
          current.value='Y';
          pageInput.value='1';
        }""",
        expected,
    )
    try:
        async with page.expect_navigation(wait_until="domcontentloaded", timeout=60000):
            await form.evaluate("f=>f.submit()")
    except Exception as exc:
        raise RuntimeError(f"direct region contract submit failed for {region}/{code}") from exc
    await page.wait_for_timeout(500)

    body = await page.locator("body").inner_text()
    if BLOCK_RE.search(body):
        raise RuntimeError("human-check/block page detected after region submit")
    vals = await page.locator('input[name="array_area_type"]').evaluate_all("els=>els.map(e=>e.value)")
    current = await page.locator("#exclude_end_yn").input_value() if await page.locator("#exclude_end_yn").count() else ""
    if expected not in vals or current != "Y":
        raise RuntimeError(
            f"direct region contract not preserved for {region}: area={vals} current={current}"
        )
    return expected

async def page_rows(page, region: str):
    anchors = page.locator('a[href*="rec_idx="]')
    rows = []
    seen = set()
    for i in range(await anchors.count()):
        a = anchors.nth(i)
        href = await a.get_attribute("href") or ""
        m = REC_RE.search(href)
        if not m:
            continue
        rid = m.group(1)
        if rid in seen:
            continue
        seen.add(rid)
        title = re.sub(r"\s+", " ", (await a.inner_text()).strip())
        text = await a.evaluate("""a=>{let n=a,b='';for(let i=0;i<8&&n;i++,n=n.parentElement){const t=(n.innerText||'').replace(/\s+/g,' ').trim();if(t.length>b.length&&t.length<1400)b=t}return b}""")
        dates = DATE_RE.findall(text)
        registered = iso_date(dates[0]) if dates else ""
        apply_end = iso_date(dates[-1]) if len(dates) >= 2 else ""
        location = ""
        if region == "서울":
            lm = re.search(r"서울(?:특별시)?\s+[^\s]+(?:구|군)(?:\s+[^\s]+){0,4}", text)
        else:
            lm = re.search(r"경기(?:도)?\s+[^\s]+(?:시|군)(?:\s+[^\s]+){0,4}", text)
        if lm:
            location = lm.group(0).strip()
        other = "경기" if region == "서울" else "서울"
        if not REGION_PATTERNS[region].search(text):
            continue
        if REGION_PATTERNS[other].search(text):
            raise RuntimeError(f"cross-metro contamination in {region}: {rid} {text[:180]}")
        if END_RE.search(text) and "진행중" not in text:
            raise RuntimeError(f"ended row on current-only surface: {rid} {text[:180]}")
        rows.append({
            "sourceIdentity": f"artmore:{rid}",
            "source": "아트모아",
            "sourceSurface": "culture-arts",
            "sourceSurfaceLabel": "아트모아 문화예술 채용",
            "stableId": rid,
            "province": region,
            "location": location,
            "title": title,
            "registered": registered,
            "applyEnd": apply_end,
            "originalUrl": urljoin(URL, href),
            "url": urljoin(URL, href),
            "linkedOfficialUrls": [],
            "rawListText": text,
        })
    return rows


async def goto_page(page, number: int):
    before = await page.locator('a[href*="rec_idx="]').evaluate_all("els=>els.slice(0,15).map(a=>a.href).join('|')")
    if await page.evaluate("()=>typeof window.goPageNavigation==='function'"):
        try:
            async with page.expect_navigation(wait_until="domcontentloaded", timeout=30000):
                await page.evaluate("n=>window.goPageNavigation(n)", number)
        except Exception:
            await page.wait_for_timeout(1200)
    else:
        p = page.locator("#page")
        if not await p.count():
            raise RuntimeError("no pagination function or #page input")
        await p.evaluate("(e,n)=>e.value=String(n)", number)
        form = page.locator("form").filter(has=page.locator("#page")).first
        if not await form.count():
            raise RuntimeError("pagination form missing")
        await form.evaluate("f=>f.submit()")
        await page.wait_for_load_state("domcontentloaded", timeout=30000)
    await page.wait_for_timeout(500)
    after = await page.locator('a[href*="rec_idx="]').evaluate_all("els=>els.slice(0,15).map(a=>a.href).join('|')")
    return before != after


def raw_page_progress(raw_ids, accepted_ids, seen_raw_ids):
    """Filtered-empty is not exhaustion; repeated raw IDs are not coverage."""
    raw = set(raw_ids)
    if not set(accepted_ids) <= raw:
        raise RuntimeError("accepted IDs not present on raw page")
    if not raw:
        return "empty-raw-page"
    if raw & seen_raw_ids:
        raise RuntimeError("raw source population repeated or overlapped before exhaustion")
    return "continue"


async def read_pager(page):
    """Read the source's actual navigation controls, never infer a last page from accepted rows."""
    return await page.evaluate(r"""()=>({
      page: document.querySelector('#page')?.value || '',
      size: document.querySelector('#listSize')?.value || '',
      targets: [...document.querySelectorAll('a[onclick*="goPageNavigation"],button[onclick*="goPageNavigation"],a[href*="goPageNavigation"]')]
        .map(e=>(e.getAttribute('onclick')||e.getAttribute('href')||'').match(/goPageNavigation\((\d+)\)/)?.[1])
        .filter(Boolean).map(Number)
    })""")


def consume_filter_restore(count: int, limit: int, page: int) -> int:
    """Permit a small bounded number of exact-contract restores in long scans."""
    if limit < 1 or limit > 10:
        raise RuntimeError(f"invalid filter restore limit: {limit}")
    next_count = count + 1
    if next_count > limit:
        raise RuntimeError(
            f"filter drift exceeded bounded restores page={page}: restores={count}/{limit}"
        )
    return next_count


def validate_pager(pager, requested, expected_last=None, expected_size=None):
    try:
        actual = int(pager["page"])
        size = int(pager["size"])
        targets = [int(n) for n in pager["targets"]]
    except (KeyError, TypeError, ValueError) as exc:
        raise RuntimeError("source pager identity missing") from exc
    if actual != requested or size < 1 or any(n < 1 for n in targets):
        raise RuntimeError("source pager identity mismatch")
    if expected_size is not None and size != expected_size:
        raise RuntimeError("source page size drift")
    advertised = max([actual, *targets])
    if expected_last is not None and advertised != expected_last:
        raise RuntimeError(f"source page range drift: {advertised} != {expected_last}")
    if actual < advertised and actual + 1 not in targets:
        raise RuntimeError("source next-page control missing")
    return advertised, size


async def verify_overlap_reread(page, region, code, expected, n, last, size,
                                first_raw_ids, seen_raw_ids):
    """One bounded re-read of a suspect page, never accept repeated source IDs.

    Re-establish the exact public filter, require the same initial population
    and pager range, then re-read the requested page under that contract.
    Any persistent overlap, changed head, block or filter drift fails closed.
    """
    if n <= 1:
        raise RuntimeError("overlap recovery cannot begin at page one")
    if await establish_filter(page, region, code) != expected:
        raise RuntimeError(f"overlap reread changed filter contract page={n}")
    validate_pager(await read_pager(page), 1, last, size)
    hrefs = await page.locator('a[href*="rec_idx="]').evaluate_all(
        "els=>els.map(a=>a.getAttribute('href')||'')"
    )
    head = list(dict.fromkeys(m.group(1) for href in hrefs if (m := REC_RE.search(href))))
    if head != first_raw_ids:
        raise RuntimeError(f"source head changed before overlap reread page={n}")
    if not await goto_page(page, n):
        raise RuntimeError(f"overlap reread did not navigate page={n}")
    if BLOCK_RE.search(await page.locator("body").inner_text()):
        raise RuntimeError(f"human-check/block on overlap reread page={n}")
    areas = await page.locator('input[name="array_area_type"]').evaluate_all(
        "els=>els.map(e=>e.value)"
    )
    current = await page.locator("#exclude_end_yn").input_value() if await page.locator("#exclude_end_yn").count() else ""
    if expected not in areas or current != "Y":
        raise RuntimeError(f"overlap reread filter drift page={n}")
    pager = await read_pager(page)
    validate_pager(pager, n, last, size)
    hrefs = await page.locator('a[href*="rec_idx="]').evaluate_all(
        "els=>els.map(a=>a.getAttribute('href')||'')"
    )
    raw_ids = list(dict.fromkeys(m.group(1) for href in hrefs if (m := REC_RE.search(href))))
    if not raw_ids or len(raw_ids) > size or (n < last and len(raw_ids) != size):
        raise RuntimeError(f"overlap reread population mismatch page={n}: {len(raw_ids)}/{size}")
    rows = await page_rows(page, region)
    raw_page_progress(raw_ids, [row["stableId"] for row in rows], seen_raw_ids)
    return pager, raw_ids, rows


async def collect_surface(browser, region: str, code: str):
    page = await browser.new_page(locale="ko-KR")
    try:
        expected = await establish_filter(page, region, code)
        first_pager = await read_pager(page)
        last, size = validate_pager(first_pager, 1)
        # Bound by the source's verified range, plus an independent hard resource ceiling.
        # 696 pages were observed in Gyeonggi in CI 47028218524. Never request
        # an invented page size or page beyond the advertised range.
        ceiling = int(__import__("os").environ.get("ARTMORE_MAX_PAGES", "1000"))
        if last > ceiling or ceiling < 1:
            raise RuntimeError(f"advertised page range exceeds safety ceiling for {region}: {last}/{ceiling}")
        out = []
        page_reports = []
        seen_ids = set()
        seen_raw_ids = set()
        filter_restore_count = 0
        overlap_reread_used = False
        max_filter_restores = int(
            __import__("os").environ.get("ARTMORE_MAX_FILTER_RESTORES", "3")
        )
        if not 1 <= max_filter_restores <= 10:
            raise RuntimeError(f"invalid filter restore limit: {max_filter_restores}")
        for n in range(1, last + 1):
            if n > 1:
                if not await goto_page(page, n):
                    raise RuntimeError(f"pagination did not advance at page={n}; exhaustion unproved")
            body = await page.locator("body").inner_text()
            if BLOCK_RE.search(body):
                raise RuntimeError(f"human-check/block on page {n}")
            area_vals = await page.locator('input[name="array_area_type"]').evaluate_all("els=>els.map(e=>e.value)")
            current = await page.locator("#exclude_end_yn").input_value() if await page.locator("#exclude_end_yn").count() else ""
            restored_here = False
            if expected not in area_vals or current != "Y":
                filter_restore_count = consume_filter_restore(
                    filter_restore_count, max_filter_restores, n
                )
                restored_here = True
                restored_expected = await establish_filter(page, region, code)
                if restored_expected != expected:
                    raise RuntimeError(
                        f"filter restore changed expected contract page={n}: {restored_expected} != {expected}"
                    )
                if n > 1 and not await goto_page(page, n):
                    raise RuntimeError(f"filter restore did not return to page={n}")
                body = await page.locator("body").inner_text()
                if BLOCK_RE.search(body):
                    raise RuntimeError(f"human-check/block after filter restore on page {n}")
                area_vals = await page.locator('input[name="array_area_type"]').evaluate_all(
                    "els=>els.map(e=>e.value)"
                )
                current = (
                    await page.locator("#exclude_end_yn").input_value()
                    if await page.locator("#exclude_end_yn").count()
                    else ""
                )
                if expected not in area_vals or current != "Y":
                    raise RuntimeError(
                        f"filter drift after one restore page={n}: area={area_vals} current={current}"
                    )
            pager = await read_pager(page)
            validate_pager(pager, n, last, size)
            hrefs = await page.locator('a[href*="rec_idx="]').evaluate_all(
                "els=>els.map(a=>a.getAttribute('href')||'')"
            )
            raw_ids = list(dict.fromkeys(m.group(1) for href in hrefs
                                         if (m := REC_RE.search(href))))
            # A short/empty middle page or empty advertised last page is not proof.
            if not raw_ids or len(raw_ids) > size or (n < last and len(raw_ids) != size):
                raise RuntimeError(f"raw page population mismatch at {n}/{last}: {len(raw_ids)}/{size}")
            if n == 1:
                first_raw_ids = raw_ids[:]
            rows = await page_rows(page, region)
            ids = [r["stableId"] for r in rows]
            overlap = set(raw_ids) & seen_raw_ids
            overlap_reread_here = False
            if overlap:
                if overlap_reread_used:
                    raise RuntimeError(
                        f"raw source population repeated or overlapped before exhaustion page={n}/{last}; "
                        f"overlap={sorted(overlap)[:10]}; reread budget exhausted"
                    )
                overlap_reread_used = True
                overlap_reread_here = True
                print(f"ArtMore {region}: raw overlap page={n}/{last}, IDs={sorted(overlap)[:10]}; bounded exact-contract reread", flush=True)
                pager, raw_ids, rows = await verify_overlap_reread(
                    page, region, code, expected, n, last, size, first_raw_ids, seen_raw_ids
                )
                ids = [row["stableId"] for row in rows]
            raw_page_progress(raw_ids, ids, seen_raw_ids)
            progress = "advertised-last-page" if n == last else "continue"
            page_reports.append({"page": n, "rowCount": len(rows), "newIdCount": len(set(ids)-seen_ids),
                                 "firstId": ids[0] if ids else None, "lastId": ids[-1] if ids else None,
                                 "rawIdCount": len(raw_ids), "rawNewIdCount": len(raw_ids),
                                 "rawFirstId": raw_ids[0], "rawLastId": raw_ids[-1],
                                 "advertisedLast": last, "pageSize": size,
                                 "forwardTargets": [x for x in pager["targets"] if x > n],
                                 "filteredEmpty": bool(not rows), "progress": progress,
                                 "filterRestored": restored_here,
                                 "filterRestoreCount": filter_restore_count,
                                 "overlapReread": overlap_reread_here})
            seen_raw_ids.update(raw_ids)
            for r in rows:
                if r["stableId"] not in seen_ids:
                    seen_ids.add(r["stableId"])
                    out.append(r)
        if len(page_reports) != last or page_reports[-1]["progress"] != "advertised-last-page" or page_reports[-1]["forwardTargets"]:
            raise RuntimeError(f"terminal proof missing for {region}")
        # Recheck page 1 once to detect source head movement during long scans.
        head_ids = await page.locator('a[href*="rec_idx="]').evaluate_all("els=>els.map(a=>a.getAttribute('href')||'')")
        if last > 1:
            if not await goto_page(page, 1):
                raise RuntimeError("source head recheck did not navigate")
            validate_pager(await read_pager(page), 1, last, size)
            area_vals = await page.locator('input[name="array_area_type"]').evaluate_all("els=>els.map(e=>e.value)")
            if expected not in area_vals or await page.locator("#exclude_end_yn").input_value() != "Y":
                raise RuntimeError("source head recheck filter drift")
            if BLOCK_RE.search(await page.locator("body").inner_text()):
                raise RuntimeError("source head recheck blocked")
            head_ids = await page.locator('a[href*="rec_idx="]').evaluate_all("els=>els.map(a=>a.getAttribute('href')||'')")
        head = list(dict.fromkeys(m.group(1) for href in head_ids if (m := REC_RE.search(href))))
        if head != first_raw_ids:
            raise RuntimeError("source head population changed during scan")
        if not out:
            raise RuntimeError(f"zero rows for {region}")
        return out, page_reports
    finally:
        await page.close()


def previous_ids():
    for path in (Path("artmore_source_id_ledger.json"), LEDGER):
        try:
            d = json.loads(path.read_text(encoding="utf-8"))
            entries = d.get("entries", {}) if isinstance(d, dict) else {}
            return set(entries)
        except Exception:
            pass
    return set()


async def main():
    generated = datetime.now(KST).isoformat(timespec="seconds")
    all_jobs = []
    surfaces = []
    errors = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        for region, code in REGIONS:
            try:
                jobs, pages = await collect_surface(browser, region, code)
                all_jobs.extend(jobs)
                surfaces.append({"region": region, "code": code, "pagesVisited": len(pages), "ids": len(jobs), "pages": pages})
            except Exception as exc:
                errors.append({"region": region, "error": f"{type(exc).__name__}: {exc}"})
        await browser.close()

    by_id = {j["sourceIdentity"]: j for j in all_jobs}
    all_jobs = list(by_id.values())
    discovered = set(by_id)
    prev = previous_ids()
    missing_after = []
    healthy = (len(surfaces) == 2 and not errors and bool(all_jobs) and not missing_after
               and all(x["pages"] and x["pages"][-1]["progress"] == "advertised-last-page"
                       and x["pagesVisited"] == x["pages"][-1]["advertisedLast"]
                       and not x["pages"][-1]["forwardTargets"] for x in surfaces))
    if prev and len(discovered) < max(10, int(len(prev) * 0.35)):
        healthy = False
        errors.append({"region": "all", "error": f"suspicious drop: previous={len(prev)} current={len(discovered)}"})

    ledger = {
        "generatedAt": generated,
        "source": "아트모아",
        "mode": "candidate-isolated",
        "entries": {sid: {"stableId": j["stableId"], "province": j["province"], "url": j["originalUrl"], "presentInLatestScan": True} for sid, j in by_id.items()},
    }
    report = {
        "generatedAt": generated,
        "source": "아트모아",
        "policy": "artmore-active-browser-v1-candidate",
        "publicationEnabled": False,
        "healthy": healthy,
        "traversalComplete": healthy,
        "candidateIdCount": len(discovered),
        "publishedIdCount": len(discovered),
        "missingAfterCount": len(missing_after),
        "missingAfter": missing_after,
        "sourceReports": surfaces,
        "errors": errors,
        "regionsAllowed": ["서울", "경기"],
        "nextGate": "detail-link validation + candidate promotion + unified validation",
    }
    state = {
        "generatedAt": generated,
        "source": "아트모아",
        "healthyCandidate": healthy,
        "candidateJobs": len(all_jobs),
        "previousLedgerIds": len(prev),
        "preservedPublishedDataset": True,
    }
    OUT.write_text(json.dumps({"generatedAt": generated, "source": "아트모아", "jobs": all_jobs}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    LEDGER.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")
    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"healthy": healthy, "jobs": len(all_jobs), "surfaces": [{"region": x["region"], "pagesVisited": x["pagesVisited"], "ids": x["ids"]} for x in surfaces], "errors": errors}, ensure_ascii=False, indent=2))
    return 0 if healthy else 2


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
