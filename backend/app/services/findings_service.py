from typing import Any, Dict, List, Optional

from app.services.evidence_analysis_service import EvidenceAnalysisService
from app.services.repository_service import repository_service


class FindingsService:
    """Evidence-backed findings and mapped recommendations for a stored repo."""

    def __init__(self):
        self.evidence_service = EvidenceAnalysisService()

    async def _files(self, repository_id: str) -> Optional[List[Dict[str, Any]]]:
        repo_data = await repository_service.get_repository(repository_id)
        if repo_data is None:
            return None
        return repo_data.get("files", [])

    async def get_findings(self, repository_id: str,
                           severity: Optional[str] = None,
                           category: Optional[str] = None,
                           file_path: Optional[str] = None) -> Optional[List[Dict[str, Any]]]:
        files = await self._files(repository_id)
        if files is None:
            return None
        result = self.evidence_service.analyze_file_metrics(files)
        findings = result["findings"]

        if severity:
            findings = [f for f in findings if f["severity"] == severity]
        if category:
            findings = [f for f in findings if f.get("category") == category]
        if file_path:
            findings = [f for f in findings if f["file_path"] == file_path]

        return [self._to_frontend_shape(f) for f in findings]

    async def get_recommendations(self, repository_id: str) -> Optional[List[Dict[str, Any]]]:
        files = await self._files(repository_id)
        if files is None:
            return None
        result = self.evidence_service.analyze_file_metrics(files)
        return result["recommendations"]

    async def get_primary_finding(self, repository_id: str) -> Optional[Dict[str, Any]]:
        files = await self._files(repository_id)
        if files is None:
            return None
        result = self.evidence_service.analyze_file_metrics(files)
        findings = result["findings"]
        if not findings:
            return None
        top = findings[0]
        return {
            "area": top["file_path"],
            "filePath": top["file_path"],
            "summary": top["summary"],
            "severity": top["severity"],
            "evidence": [
                {"label": "Confidence", "value": f"{top['confidence']:.2f}", "tone": "neutral"}
            ] + [{"label": e, "value": "", "tone": "neutral"} for e in top["evidence"]],
        }

    def _to_frontend_shape(self, finding: Dict[str, Any]) -> Dict[str, Any]:
        area = finding.get("file_path", "")
        return {
            "id": finding["id"],
            "title": finding["title"],
            "area": area,
            "severity": finding["severity"],
            "observation": finding["summary"],
            "evidence": finding["evidence"],
            "impact": finding["impact"],
            "recommendation": finding["recommendation"],
            # Repository-relative: FindingCard prefixes /repository/{id}/.
            "evidenceLink": {"label": "View file", "to": f"file/{area}"},
            "confidence": finding["confidence"],
            "category": finding.get("category"),
            "patterns": finding.get("patterns", []),
        }
