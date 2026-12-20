"""Authoritative Guri recruitment scope shared by all cache readers/writers."""
from urllib.parse import parse_qs, urlparse

GURI = "구리남양주교육지원청"

def official_support_board_urls(src, cached):
    """Use the authoritative board registry, not unrelated auto-discovered menus.

    Guri-Namyangju's cache previously contained free/community and internal
    office boards (bbsId=8411, 8401, 8403), and three legacy bbsId=8653
    aliases mislabelled as afterschool/other. Those are NOT independent
    employment-recruitment boards. The current official menu exposes five
    recruitment categories; every one must still pass coverageComplete.
    Other offices retain existing configured+cached discovery behavior.
    """
    configured = [u for u in src.get("boardUrls", []) if u]
    if src.get("name") == GURI:
        expected = (
            ("8653", "16003"),  # 기간제교사
            ("8654", "14082"),  # 행정실무사
            ("8655", "14083"),  # 조리실무사
            ("8714", "14162"),  # 방과후강사
            ("8656", "14084"),  # 기타
        )
        actual = []
        for u in configured:
            q = parse_qs(urlparse(u).query)
            actual.append(((q.get("bbsId") or [""])[0], (q.get("mi") or [""])[0]))
        if tuple(actual) != expected:
            raise ValueError(
                f"Guri recruitment menu registry drift: expected={expected} got={tuple(actual)}"
            )
        # Every authoritative category is scanned; no completeness bypass.
        # Cached URLs that are already explicitly in the board registry add
        # no extra coverage, while non-recruitment cached URLs are out of scope.
        return configured
    boards = []
    for u in configured + list(cached or []):
        if u and u not in boards:
            boards.append(u)
    return boards
