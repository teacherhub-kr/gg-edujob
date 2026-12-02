"""Offline evidence for an already verified YJCF listing population."""
import hashlib
import json


def population_manifest(rows, links, detail_id):
    """Bind every native ID to a source-observed URL; never infer a link."""
    if not rows or set(rows) != set(links):
        raise ValueError("population and source link sets disagree")
    entries = []
    for native, (title, registered) in sorted(rows.items(), key=lambda item: int(item[0])):
        url = links[native]
        if detail_id(url) != native:
            raise ValueError("population link native ID mismatch")
        entries.append({"nativeId": native, "registered": registered, "title": title, "url": url})
    encoded = json.dumps(entries, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"nativeIdCount": len(entries), "populationSha256": hashlib.sha256(encoded).hexdigest(),
            "populationEntries": entries}
