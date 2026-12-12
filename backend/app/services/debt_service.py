from typing import Any, Dict, Optional

from app.services.repository_service import repository_service

_TYPE_MAP = {"TODO": "TODO", "FIXME": "FIXME", "HACK": "HACK", "XXX": "FIXME", "BUG": "FIXME"}
_SEVERITY_WEIGHT = {"critical": 4, "high": 3, "medium": 2, "low": 1, "informational": 0}
LARGE_FUNCTION_LOC = 50


def _marker_type(raw: str) -> str:
    return _TYPE_MAP.get(str(raw).upper(), "FIXME")


class DebtService:
    """Technical-debt register built from stored analyzer markers."""

    async def get_debt(self, repository_id: str) -> Optional[Dict[str, Any]]:
        repo_data = await repository_service.get_repository(repository_id)
        if repo_data is None:
            return None
        files = repo_data.get("files", [])

        register = []
        counts = {"todo": 0, "fixme": 0, "hack": 0, "largeFunctions": 0, "duplication": 0, "deprecated": 0}
        files_with_debt = 0

        for f in files:
            path = f.get("path", "unknown")
            markers = f.get("debt_markers") or []
            if markers:
                files_with_debt += 1
            elif f.get("debt_count", 0) > 0:
                files_with_debt += 1
                markers = [{"line": 0, "type": "TODO", "severity": "low",
                            "text": f"{f.get('debt_count', 0)} debt marker(s) in {path}"}]
            for m in markers:
                mtype = _marker_type(m.get("type", "TODO"))
                counts[mtype.lower()] += 1
                severity = m.get("severity", "low")
                if severity not in _SEVERITY_WEIGHT:
                    severity = "low"
                register.append({
                    "id": f"debt-{path}-{m.get('line', 0)}-{mtype}",
                    "location": path,
                    "line": m.get("line", 0),
                    "type": mtype,
                    "severity": severity,
                    "ageDays": 0,
                    "description": m.get("text", "") or f"{mtype} marker in {path}",
                })
            for fn in f.get("functions", []) or []:
                if fn.get("loc", 0) > LARGE_FUNCTION_LOC:
                    counts["largeFunctions"] += 1
                    register.append({
                        "id": f"debt-{path}-fn-{fn.get('name', 'function')}",
                        "location": path,
                        "line": 0,
                        "type": "Large Function",
                        "severity": "medium" if fn.get("loc", 0) > 100 else "low",
                        "ageDays": 0,
                        "description": f"Function {fn.get('name', 'anonymous')} spans {fn.get('loc', 0)} lines.",
                    })

        register.sort(key=lambda r: (-_SEVERITY_WEIGHT.get(r["severity"], 0), r["location"], r["line"]))

        return {
            "counts": counts,
            "register": register[:200],
            "note": (
                f"Debt markers detected in {files_with_debt} file(s); "
                f"{counts['largeFunctions']} function(s) exceed {LARGE_FUNCTION_LOC} lines. "
                "Duplication and deprecated-usage detectors are not enabled in this build, so those counts are 0 by design."
            ),
        }
