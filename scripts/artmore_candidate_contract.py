"""Fail-closed candidate contract shared by collection and canonical promotion."""
import json
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path


# The existing ArtMore hard freshness budget (not the 4h refresh target).
ARTMORE_HARD_FRESHNESS_HOURS = 6


def candidate_stamp(report):
    try:
        stamp = datetime.fromisoformat(str(report.get("generatedAt") or "").replace("Z", "+00:00"))
        return stamp if stamp.utcoffset() is not None else None
    except (TypeError, ValueError, AttributeError):
        return None


def candidate_fresh(report, now):
    stamp = candidate_stamp(report)
    return bool(stamp is not None and now.utcoffset() is not None
                and timedelta(0) <= now - stamp < timedelta(hours=ARTMORE_HARD_FRESHNESS_HOURS))


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def verify(report, payload, ledger, state):
    require(report.get("publicationEnabled") is False, "candidate must not publish")
    require(report.get("healthy") is True and report.get("traversalComplete") is True,
            "candidate unhealthy")
    require(report.get("missingAfterCount") == 0 and not report.get("errors"),
            "candidate reconciliation failed")
    stamp = report.get("generatedAt")
    require(bool(stamp) and all(x.get("generatedAt") == stamp for x in (payload, ledger, state)),
            "candidate artifact timestamps differ")
    require(state.get("healthyCandidate") is True, "candidate state unhealthy")
    jobs = payload.get("jobs") or []
    require(bool(jobs), "zero candidate jobs")
    ids = set()
    counts = Counter()
    for job in jobs:
        sid = job.get("sourceIdentity")
        stable = job.get("stableId")
        require(bool(stable) and sid == f"artmore:{stable}" and bool(job.get("originalUrl")),
                "candidate identity/link missing")
        require(sid not in ids, "candidate duplicate identity")
        require(job.get("province") in {"서울", "경기"}, "non-metro candidate")
        ids.add(sid)
        counts[job["province"]] += 1
    require(set((ledger.get("entries") or {}).keys()) == ids, "candidate ledger identity mismatch")
    require(report.get("candidateIdCount") == len(ids) == state.get("candidateJobs"),
            "candidate count mismatch")
    surfaces = report.get("sourceReports") or []
    require(len(surfaces) == 2 and {x.get("region") for x in surfaces} == {"서울", "경기"},
            "both regions required")
    for surface in surfaces:
        region = surface["region"]
        pages = surface.get("pages") or []
        last = len(pages)
        require(0 < last <= 1000 and surface.get("pagesVisited") == last,
                f"{region}: page range missing")
        require(surface.get("ids") == counts[region] and counts[region] > 0,
                f"{region}: selected identity count mismatch")
        size = pages[0].get("pageSize")
        require(isinstance(size, int) and size > 0, f"{region}: page size missing")
        accepted = 0
        for n, page in enumerate(pages, 1):
            require(page.get("page") == n and page.get("advertisedLast") == last
                    and page.get("pageSize") == size, f"{region}: page identity/range drift")
            raw = page.get("rawIdCount")
            require(isinstance(raw, int) and 0 < raw <= size and (n == last or raw == size)
                    and page.get("rawNewIdCount") == raw, f"{region}: raw page incomplete or repeated")
            selected = page.get("newIdCount")
            require(isinstance(selected, int) and 0 <= selected <= raw
                    and page.get("rowCount") == selected, f"{region}: selection count mismatch")
            accepted += selected
            targets = page.get("forwardTargets")
            require(isinstance(targets, list), f"{region}: pager evidence missing")
            if n < last:
                require(page.get("progress") == "continue" and n+1 in targets,
                        f"{region}: early terminal or missing next page")
            else:
                require(page.get("progress") == "advertised-last-page" and not targets,
                        f"{region}: terminal evidence missing")
        require(accepted == counts[region], f"{region}: page/job reconciliation mismatch")
    return len(ids)


def main():
    def load(name):
        return json.loads(Path(name).read_text(encoding="utf-8"))
    count = verify(load("artmore_reconciliation_report.candidate.json"),
                   load("artmore_jobs.candidate.json"),
                   load("artmore_source_id_ledger.candidate.json"),
                   load("artmore_collection_state.candidate.json"))
    print(f"ArtMore both-region terminal candidate verified: {count} jobs")


if __name__ == "__main__":
    main()
