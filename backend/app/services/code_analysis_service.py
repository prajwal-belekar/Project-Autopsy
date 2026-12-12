from collections import defaultdict
from typing import Any, Dict, List, Optional

from app.services.evidence_analysis_service import EvidenceAnalysisService
from app.services.repository_service import repository_service

SEVERITY_ORDER = {"critical": 0, "high": 1, "medium": 2, "low": 3, "informational": 4}


def _level(score: float) -> str:
    return "high" if score >= 70 else ("moderate" if score >= 30 else "low")


def _marker_type(raw: str) -> str:
    mapping = {"TODO": "TODO", "FIXME": "FIXME", "HACK": "HACK", "XXX": "FIXME", "BUG": "FIXME"}
    return mapping.get(str(raw).upper(), "FIXME")


class CodeAnalysisService:
    def __init__(self):
        self.evidence_service = EvidenceAnalysisService()

    async def get_code_health(self, repository_id: str) -> Optional[Dict[str, Any]]:
        """Code-health metrics derived from stored analyzer evidence."""
        repo_data = await repository_service.get_repository(repository_id)
        if repo_data is None:
            return None
        files = repo_data.get("files", [])
        if not files:
            return {"metrics": [], "complexityDistribution": [], "largestFiles": [],
                    "largestFunctions": [], "coupling": []}

        friction = self.evidence_service.compute_friction(files)
        factor_scores = friction.get("factor_scores", {}) if friction else {}

        def metric(label, key):
            score = factor_scores.get(key, 0)
            severity = "high" if score >= 70 else ("medium" if score >= 40 else "low")
            return {
                "label": label,
                "score": int(round(score)),
                "status": {"high": "at risk", "medium": "watch", "low": "stable"}[severity],
                "severity": severity,
                "hint": f"{label} signal: {score:.0f}/100",
            }

        metrics = [metric("Complexity", "complexity"), metric("Churn", "churn"), metric("Test Coverage Gap", "test_gap")]

        bands = [(0, 10, "0-10"), (11, 20, "11-20"), (21, 30, "21-30"), (31, 50, "31-50"), (51, None, "51+")]
        complexity_distribution = [
            {"band": label, "files": sum(1 for f in files if lo <= f.get("complexity", 0) and (hi is None or f.get("complexity", 0) <= hi))}
            for lo, hi, label in bands
        ]

        largest_files = [
            {"path": f.get("path", ""), "loc": f.get("loc", 0), "complexity": int(round(f.get("complexity", 0)))}
            for f in sorted(files, key=lambda x: x.get("loc", 0), reverse=True)[:8]
        ]

        functions = []
        for f in files:
            for fn in f.get("functions", []) or []:
                functions.append({
                    "name": fn.get("name", "anonymous"),
                    "path": f.get("path", ""),
                    "loc": fn.get("loc", 0),
                    "complexity": fn.get("complexity", 0),
                })
        largest_functions = sorted(functions, key=lambda x: x["loc"], reverse=True)[:8]

        coupling = self._coupling_summary(files)

        return {
            "metrics": metrics,
            "complexityDistribution": complexity_distribution,
            "largestFiles": largest_files,
            "largestFunctions": largest_functions,
            "coupling": coupling,
        }

    def _coupling_summary(self, files: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        fan_out: Dict[str, int] = defaultdict(int)
        importers: Dict[str, set] = defaultdict(set)
        modules = {f.get("module") or (f.get("path", "").split("/")[0] if "/" in f.get("path", "") else "root") for f in files}
        for f in files:
            module = f.get("module") or (f.get("path", "").split("/")[0] if "/" in f.get("path", "") else "root")
            for imp in f.get("imports", []) or []:
                fan_out[module] += 1
                source = str(imp.get("source", ""))
                for other in modules:
                    if other != module and other in source:
                        importers[other].add(module)
        rows = []
        max_total = max((fan_out.get(m, 0) + len(importers.get(m, set())) for m in modules), default=1) or 1
        for module in modules:
            fan_in = len(importers.get(module, set()))
            out = fan_out.get(module, 0)
            total = fan_in + out
            rows.append({
                "module": module,
                "fanIn": fan_in,
                "fanOut": out,
                "score": int(round(total / max_total * 100)) if total else 0,
            })
        return sorted(rows, key=lambda r: r["score"], reverse=True)

    async def get_file_details(self, repository_id: str, file_path: str) -> Optional[Dict[str, Any]]:
        """File investigation payload from stored evidence; None → 404."""
        repo_data = await repository_service.get_repository(repository_id)
        if repo_data is None:
            return None
        files = repo_data.get("files", [])
        matching = [f for f in files if f.get("path") == file_path]
        if not matching:
            # Tolerate leading-slash / partial paths from links.
            matching = [f for f in files if f.get("path", "").endswith("/" + file_path.lstrip("/"))]
        if not matching:
            return None
        f = matching[0]
        path = f.get("path", file_path)

        analysis = self.evidence_service.analyze_file_metrics(files)
        hotspot = next((h for h in analysis.get("hotspots", []) if h.get("file_path") == path), None)
        risk = int(round(hotspot["score"])) if hotspot else 0
        risk_severity = hotspot["risk_severity"] if hotspot else "low"
        churn_level = _level(hotspot["signals"]["churn"]) if hotspot else "low"
        test_signal = _level(100 - hotspot["signals"]["test_gap"]) if hotspot else \
            ("high" if f.get("test_signal", 0) >= 50 else "low")

        from app.services.findings_service import FindingsService
        svc = FindingsService()
        all_findings = [svc._to_frontend_shape(x) for x in analysis.get("findings", [])]
        file_findings = [x for x in all_findings if x.get("area") == path]

        history = []
        for c in repo_data.get("commits", []):
            entry = next((x for x in c.get("files", []) if x.get("path") == path), None)
            if entry:
                history.append({
                    "hash": (c.get("hash") or "")[:7],
                    "date": (c.get("date") or "")[:10],
                    "type": c.get("type", "Other"),
                    "message": c.get("message", ""),
                    "added": entry.get("additions", 0),
                    "deleted": entry.get("deletions", 0),
                    "author": c.get("author", ""),
                })
        history.reverse()

        debt = [
            {
                "line": m.get("line", 0),
                "type": _marker_type(m.get("type", "TODO")),
                "severity": m.get("severity", "low") if m.get("severity") in SEVERITY_ORDER else "low",
                "ageDays": 0,
                "text": m.get("text", ""),
            }
            for m in f.get("debt_markers", []) or []
        ]

        afferent = sum(
            1 for other in files if other.get("path") != path
            and any(path.replace("/", ".").removesuffix(".py") in str(i.get("source", ""))
                    or path.split("/")[0] in str(i.get("source", "")) for i in (other.get("imports", []) or []))
        )

        return {
            "path": path,
            "module": f.get("module") or (path.split("/")[0] if "/" in path else "root"),
            "language": f.get("language") or self._detect_language(path),
            "loc": f.get("loc", 0),
            "functions": len(f.get("functions", []) or []),
            "classes": len(f.get("classes", []) or []),
            "imports": len(f.get("imports", []) or []),
            "complexity": int(round(f.get("complexity", 0))),
            "revisions": f.get("revisions", 0),
            "linesAdded": f.get("additions", f.get("churn", 0) // 2),
            "linesDeleted": f.get("deletions", f.get("churn", 0) // 2),
            "bugFixes": f.get("bug_fixes", 0),
            "reverts": f.get("reverts", 0),
            "risk": risk,
            "riskSeverity": risk_severity,
            "churnLevel": churn_level,
            "testSignal": test_signal,
            "debtCount": f.get("debt_count", len(debt)),
            "coupling": {"afferent": afferent, "efferent": len(f.get("imports", []) or [])},
            "summary": (
                f"Complexity {int(round(f.get('complexity', 0)))}, churn {f.get('churn', 0)} lines over "
                f"{f.get('revisions', 0)} revisions, {f.get('bug_fixes', 0)} bug-fix commits, "
                f"{f.get('debt_count', 0)} debt marker(s)."
            ),
            "structure": {
                "functions": f.get("functions", []) or [],
                "classes": f.get("classes", []) or [],
                "imports": [
                    {"source": i.get("source", ""), "kind": "import", "symbols": i.get("symbols", [])}
                    for i in f.get("imports", []) or []
                ],
            },
            "history": history,
            "findings": file_findings,
            "debt": debt,
        }

    @staticmethod
    def _detect_language(path: str) -> str:
        ext = path.rsplit(".", 1)[-1].lower() if "." in path else ""
        return {"py": "Python", "js": "JavaScript", "jsx": "JavaScript",
                "ts": "TypeScript", "tsx": "TypeScript"}.get(ext, "Other")
