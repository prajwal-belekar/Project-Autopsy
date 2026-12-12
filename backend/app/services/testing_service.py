from collections import defaultdict
from typing import Any, Dict, Optional

from app.engines.testing_gap_engine import TestingGapEngine
from app.services.evidence_analysis_service import EvidenceAnalysisService
from app.services.repository_service import repository_service


def _level(score: float) -> str:
    return "high" if score >= 70 else ("moderate" if score >= 30 else "low")


def _is_test_file(f: Dict[str, Any]) -> bool:
    if f.get("is_test"):
        return True
    path = f.get("path", "").lower()
    parts = path.split("/")
    stem = parts[-1]
    return (
        "test" in parts[:-1]
        or stem.startswith(("test_", "test."))
        or ".test." in stem
        or ".spec." in stem
        or stem.endswith(("_test.py",))
    )


class TestingService:
    """Testing structure/activity reconstructed from stored evidence."""

    def __init__(self):
        self.testing_gap_engine = TestingGapEngine()

    async def get_testing_health(self, repository_id: str) -> Optional[Dict[str, Any]]:
        repo_data = await repository_service.get_repository(repository_id)
        if repo_data is None:
            return None
        files = repo_data.get("files", [])
        test_files = [f for f in files if _is_test_file(f)]
        source_files = [f for f in files if not _is_test_file(f)]
        ratio_pct = int(round(len(test_files) / max(len(source_files), 1) * 100)) if files else 0

        # Infrastructure suites detected from repository structure.
        py_tests = [f for f in test_files if f.get("path", "").endswith(".py")]
        js_tests = [f for f in test_files if not f.get("path", "").endswith(".py")]
        in_tests_tree = [f for f in test_files if "/tests/" in f.get("path", "") or f.get("path", "").startswith("tests/")]
        colocated = [f for f in test_files if f not in in_tests_tree]

        def suite(name, group, evidence):
            return {"name": name, "status": "available" if group else "none", "evidence": evidence}

        suites = [
            suite("Python Test Files", py_tests, f"{len(py_tests)} Python test file(s) detected by path convention."),
            suite("JavaScript/TypeScript Test Files", js_tests, f"{len(js_tests)} JS/TS test file(s) detected by path convention."),
            suite("Centralized tests/ Tree", in_tests_tree, f"{len(in_tests_tree)} test file(s) under a tests/ directory."),
            suite("Co-located Tests", colocated, f"{len(colocated)} test file(s) outside a tests/ directory."),
        ]

        # Monthly activity from the stored commit log.
        commits = repo_data.get("commits", [])
        monthly = {m.get("month"): m for m in repo_data.get("monthly", []) if m.get("month")}
        test_files_by_month: Dict[str, set] = defaultdict(set)
        for c in commits:
            month = (c.get("date") or "")[:7]
            for entry in c.get("files", []):
                if _is_test_file({"path": entry.get("path", "")}):
                    test_files_by_month[month].add(entry.get("path", ""))
        activity = []
        for month in sorted(monthly):
            row = monthly[month]
            activity.append({
                "month": month,
                "testCommits": row.get("testing", 0),
                "testFiles": len(test_files_by_month.get(month, set())),
            })

        # High-risk areas: normalized risk high, test signal low.
        evidence = EvidenceAnalysisService()
        analysis = evidence.analyze_file_metrics(files) if files else {"hotspots": []}
        hotspot_by_path = {h.get("file_path"): h for h in analysis.get("hotspots", [])}
        risk_areas = []
        for f in source_files:
            hotspot = hotspot_by_path.get(f.get("path", ""))
            if not hotspot:
                continue
            if hotspot["score"] >= 40 and hotspot["signals"].get("test_gap", 0) >= 50:
                risk_areas.append({
                    "path": f.get("path", ""),
                    "module": f.get("module") or (f.get("path", "").split("/")[0] if "/" in f.get("path", "") else "root"),
                    "risk": int(round(hotspot["score"])),
                    "complexity": int(round(f.get("complexity", 0))),
                    "testSignal": _level(100 - hotspot["signals"].get("test_gap", 100)),
                    "churn": _level(hotspot["signals"].get("churn", 0)),
                })
        risk_areas.sort(key=lambda r: r["risk"], reverse=True)

        gap = self.testing_gap_engine.compute_gap(
            {"source_changes": len(source_files), "test_changes": len(test_files)},
            {"source_changes": max(len(source_files), 1), "test_changes": max(len(test_files), 1)},
        )

        return {
            "testFiles": len(test_files),
            "sourceFiles": len(source_files),
            "ratioPct": ratio_pct,
            "suites": suites,
            "activity": activity,
            "riskAreas": risk_areas[:50],
            "note": gap.get("note", "Testing gap analysis completed."),
        }
