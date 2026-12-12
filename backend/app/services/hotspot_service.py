from typing import Any, Dict, List, Optional

from app.services.evidence_analysis_service import EvidenceAnalysisService
from app.services.repository_service import repository_service


class HotspotService:
    """Sortable, evidence-backed list of hotspot files for a stored repo."""

    def __init__(self):
        self.evidence_service = EvidenceAnalysisService()

    async def get_hotspots(self, repository_id: str) -> Optional[List[Dict[str, Any]]]:
        repo_data = await repository_service.get_repository(repository_id)
        if repo_data is None:
            return None
        files = repo_data.get("files", [])
        fallback_date = repo_data.get("repository", {}).get("lastAnalyzedAt", "")
        by_path = {f.get("path", ""): f for f in files}
        result = self.evidence_service.analyze_file_metrics(files)
        hotspots = sorted(result["hotspots"], key=lambda h: h["score"], reverse=True)
        rendered = []
        for i, h in enumerate(hotspots, 1):
            src = by_path.get(h["file_path"], {})
            rendered.append({
                "id": f"hotspot-{i}",
                "path": h["file_path"],
                "module": src.get("module") or (h["file_path"].split("/")[0] if "/" in h["file_path"] else "root"),
                "language": src.get("language") or self._language(h["file_path"]),
                "ext": h["file_path"].rsplit(".", 1)[-1] if "." in h["file_path"] else "",
                "loc": src.get("loc", 0),
                "complexity": int(round(h["signals"]["complexity"])),
                "revisions": src.get("revisions", 0),
                "linesAdded": src.get("additions", int(round(src.get("churn", 0) / 2))),
                "linesDeleted": src.get("deletions", int(round(src.get("churn", 0) / 2))),
                "bugFixes": src.get("bug_fixes", 0),
                "reverts": src.get("reverts", 0),
                "churnLevel": self._level(h["signals"]["churn"]),
                "testSignal": self._level(100 - h["signals"]["test_gap"]),
                "lastTouched": src.get("last_touched") or fallback_date,
                "risk": int(round(h["score"])),
                "riskSeverity": h["risk_severity"],
                "signals": h["signals"],
                "weights": h["weights"],
            })
        return rendered

    def _level(self, score: float) -> str:
        if score >= 70:
            return "high"
        elif score >= 30:
            return "moderate"
        return "low"

    def _language(self, path: str) -> str:
        if path.endswith(".py"):
            return "Python"
        if path.endswith((".ts", ".tsx")):
            return "TypeScript"
        if path.endswith((".js", ".jsx")):
            return "JavaScript"
        return "Other"
