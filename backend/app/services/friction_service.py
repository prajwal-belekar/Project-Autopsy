from typing import Any, Dict, Optional

from app.engines.friction_engine import FrictionEngine
from app.services.evidence_analysis_service import EvidenceAnalysisService
from app.services.repository_service import repository_service


class FrictionService:
    """Development Friction Index backed by persisted repository evidence."""

    def __init__(self):
        self.evidence_service = EvidenceAnalysisService()

    async def get_friction(self, repository_id: str) -> Optional[Dict[str, Any]]:
        repo_data = await repository_service.get_repository(repository_id)
        if repo_data is None:
            return None
        files = repo_data.get("files", [])
        friction = self.evidence_service.compute_friction(files)

        factor_names = {
            "complexity": "Complexity",
            "coupling": "Coupling",
            "file_size": "File Size",
            "nesting": "Nesting Depth",
            "churn": "Code Churn",
            "revisions": "Revision Frequency",
            "bug_fixes": "Bug-Fix Activity",
            "reverts": "Revert Activity",
            "test_gap": "Testing Gap",
            "documentation_gap": "Documentation Gap",
            "debt": "Technical Debt",
        }

        factors = []
        for key, score in friction.get("factor_scores", {}).items():
            tone = "crit" if score >= 70 else ("warn" if score >= 40 else "ok")
            level = "high" if score >= 70 else ("moderate" if score >= 40 else "low")
            factors.append({
                "name": factor_names.get(key, key.replace("_", " ").title()),
                "level": level,
                "tone": tone,
                "score": int(round(score)),
                "weightPct": int(round(friction["weights"][key] * 100)),
                "description": f"{factor_names.get(key, key)} signal, normalized repository-relative.",
                "source": key,
            })

        weights = [
            {"factor": factor_names.get(k, k), "pct": int(round(w * 100))}
            for k, w in friction.get("weights", {}).items()
        ]

        series = self._monthly_series(repo_data.get("monthly", []))

        return {
            "score": int(round(friction.get("score", 0))),
            "level": friction.get("level", "low"),
            "description": self._describe(friction.get("score", 0), friction.get("category_contributions", {})),
            "series": series,
            "factors": factors,
            "weights": weights,
            "note": friction.get("methodology", "Evidence-based friction analysis."),
            "contributions": friction.get("contributions", {}),
            "category_contributions": friction.get("category_contributions", {}),
        }

    def _monthly_series(self, monthly: list) -> list:
        """Per-month friction proxy from the stored monthly aggregates.

        Each month is scored with the same friction engine, using the
        repository-wide monthly maxima as normalization references. Months
        carrying an explicit `friction` value (seeded demo data) use it
        directly.
        """
        rows = [m for m in monthly if m.get("month")]
        if not rows:
            return []
        engine = FrictionEngine()
        maxes = {
            "complexity": max((float(m.get("complexity", 0)) for m in rows), default=1) or 1,
            "churn": max((float(m.get("churn", 0)) for m in rows), default=1) or 1,
            "bug_fixes": max((float(m.get("bug_fixes", 0)) for m in rows), default=1) or 1,
            "reverts": max((float(m.get("reverts", 0)) for m in rows), default=1) or 1,
            "test_gap": 100,
            "coupling": 1, "file_size": 1, "nesting": 1, "revisions": 1,
            "documentation_gap": 100, "debt": 1,
        }
        series = []
        for m in rows:
            if m.get("friction") is not None:
                score = float(m["friction"])
            else:
                commits = float(m.get("commits", 0))
                testing_ratio = (float(m.get("testing", 0)) / commits) if commits else 0.0
                signals = {
                    "complexity": float(m.get("complexity", 0)),
                    "churn": float(m.get("churn", 0)),
                    "bug_fixes": float(m.get("bug_fixes", 0)),
                    "reverts": float(m.get("reverts", 0)),
                    "test_gap": round((1 - min(testing_ratio, 1.0)) * 100, 2),
                    "coupling": 0, "file_size": 0, "nesting": 0, "revisions": 0,
                    "documentation_gap": 0, "debt": 0,
                }
                score = engine.calculate_friction(signals, maxes)["score"]
            series.append({"date": f"{m['month']}-01", "score": int(round(score))})
        return series

    def _describe(self, score: float, categories: Dict[str, float]) -> str:
        if not categories:
            return "Development friction unavailable — no source evidence."
        top = max(categories, key=categories.get)
        label = {"historical": "historical change activity",
                 "structural": "structural complexity",
                 "quality": "quality signals (testing/docs)"}.get(top, top)
        return f"Development friction {int(round(score))}/100, driven primarily by {label}."
