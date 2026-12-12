from collections import defaultdict
from typing import Any, Dict, Optional

from app.engines.evolution_engine import EvolutionEngine
from app.services.friction_service import FrictionService
from app.services.repository_service import repository_service

_STABLE_TREND = {m: "stable" for m in ("complexity", "churn", "bug_fixes", "reverts", "testing", "friction")}


class EvolutionService:
    """Repository evolution timeline from stored monthly activity."""

    def __init__(self):
        self.evolution_engine = EvolutionEngine()

    async def get_evolution(self, repository_id: str) -> Optional[Dict[str, Any]]:
        repo_data = await repository_service.get_repository(repository_id)
        if repo_data is None:
            return None
        monthly = [m for m in repo_data.get("monthly", []) if m.get("month")]
        commits = repo_data.get("commits", [])

        modules_by_month: Dict[str, set] = defaultdict(set)
        for c in commits:
            month = (c.get("date") or "")[:7]
            for entry in c.get("files", []):
                path = entry.get("path", "")
                modules_by_month[month].add(path.split("/")[0] if "/" in path else "root")

        friction_scores = {p["date"][:7]: p["score"] for p in FrictionService()._monthly_series(monthly)}

        events = []
        prev_complexity = prev_friction = None
        for i, m in enumerate(monthly, 1):
            complexity = float(m.get("complexity", 0))
            friction = float(friction_scores.get(m["month"], 0))
            events.append({
                "id": f"ev-{i}",
                "month": m["month"],
                "date": f"{m['month']}-15T00:00:00Z",
                "title": f"{m.get('commits', 0)} commits · {m.get('churn', 0)} lines churned",
                "description": (
                    f"{m.get('commits', 0)} commits, {m.get('churn', 0)} lines churned, "
                    f"{m.get('bug_fixes', 0)} bug-fix commits, {m.get('reverts', 0)} reverts, "
                    f"{m.get('testing', 0)} testing-related commits."
                ),
                "commits": m.get("commits", 0),
                "filesChanged": m.get("files_changed", 0),
                "modules": sorted(modules_by_month.get(m["month"], set())),
                "issues": 0,
                "prs": 0,
                "complexityChange": int(round(complexity - prev_complexity)) if prev_complexity is not None else 0,
                "frictionChange": int(round(friction - prev_friction)) if prev_friction is not None else 0,
                "evidenceLink": {"label": f"Git history · {m['month']}", "to": "git"},
            })
            prev_complexity, prev_friction = complexity, friction

        if len(monthly) >= 2:
            comparison = self.evolution_engine.build_repository_period_metrics(
                monthly, split_index=len(monthly) // 2)
            time_analysis = {
                "trend": comparison.get("trend", _STABLE_TREND),
                "deltas": comparison.get("deltas", {}),
                "attention_required": comparison.get("attention_required", False),
            }
            note = comparison.get("summary", "No significant change observed.")
        else:
            time_analysis = {"trend": dict(_STABLE_TREND), "deltas": {}, "attention_required": False}
            note = "Insufficient monthly data for period comparison; timeline shows available activity only."

        return {"events": events, "note": note, "time_analysis": time_analysis}
