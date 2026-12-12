import re
from collections import Counter, defaultdict
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from app.services.evidence_analysis_service import EvidenceAnalysisService
from app.services.repository_service import repository_service

CLASSIFICATION_COLORS = {
    "Feature": "#22D3EE", "Bug Fix": "#EF4444", "Chore": "#6B7785",
    "Refactor": "#8B5CF6", "Test": "#F59E0B", "Documentation": "#22C55E",
    "Revert": "#F97316", "Other": "#414D5C",
}
REPAIR_RE = re.compile(r"\b(fix|broken|hotfix|workaround|patch)\b", re.IGNORECASE)
UNCERTAINTY_RE = re.compile(r"\b(temporary|not sure|revert|why does)\b", re.IGNORECASE)


def _parse_date(value: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (ValueError, TypeError):
        return None


class GitAnalysisService:
    """Git forensics derived from the stored raw commit log."""

    async def get_git_forensics(self, repository_id: str) -> Optional[Dict[str, Any]]:
        repo_data = await repository_service.get_repository(repository_id)
        if repo_data is None:
            return None
        files = repo_data.get("files", [])
        monthly = [m for m in repo_data.get("monthly", []) if m.get("month")]
        commits = repo_data.get("commits", [])
        repository = repo_data.get("repository", {})

        type_counts = Counter(c.get("type", "Other") for c in commits)
        total_commits = len(commits) or repository.get("commits", 0)
        total_additions = sum(c.get("additions", 0) for c in commits)
        total_deletions = sum(c.get("deletions", 0) for c in commits)

        totals = {
            "commits": total_commits,
            "activeDays": repository.get("activeDays", len({(c.get("date") or "")[:10] for c in commits})),
            "avgChangesPerCommit": int(round((total_additions + total_deletions) / total_commits)) if total_commits else 0,
            "reverts": type_counts.get("Revert", 0),
            "bugFixCommits": type_counts.get("Bug Fix", 0),
            "refactorCommits": type_counts.get("Refactor", 0),
        }

        activity = [
            {"month": m["month"], "commits": m.get("commits", 0),
             "additions": m.get("additions", 0), "deletions": m.get("deletions", 0)}
            for m in monthly
        ]

        classification = [
            {
                "type": ctype,
                "count": count,
                "pct": round(count / total_commits * 100, 1) if total_commits else 0,
                "color": CLASSIFICATION_COLORS.get(ctype, "#414D5C"),
            }
            for ctype, count in type_counts.most_common()
        ] if commits else []

        high_churn_files = [
            {
                "path": f.get("path", ""),
                "added": f.get("additions", f.get("churn", 0) // 2),
                "deleted": f.get("deletions", f.get("churn", 0) // 2),
                "net": f.get("additions", f.get("churn", 0) // 2) - f.get("deletions", f.get("churn", 0) // 2),
                "revisions": f.get("revisions", 0),
            }
            for f in sorted(files, key=lambda x: x.get("churn", 0), reverse=True)
            if f.get("churn", 0) > 0
        ][:10]

        rework = self._rework_summary(files, commits)
        stalls = self._stalls(commits)
        patterns = self._patterns(commits)
        recent = [
            {
                "hash": (c.get("hash") or "")[:7],
                "message": c.get("message", ""),
                "date": (c.get("date") or "")[:10],
                "type": c.get("type", "Other"),
            }
            for c in reversed(commits[-10:])
        ]

        return {
            "totals": totals,
            "activity": activity,
            "classification": classification,
            "classificationNote": (
                "Commit types assigned by deterministic message heuristics "
                "(feat/fix/refactor/docs/test/revert…); approximate, for triage only."
            ),
            "churn": activity,
            "highChurnFiles": high_churn_files,
            "rework": rework,
            "stalls": stalls,
            "patterns": patterns,
            "recentCommits": recent,
        }

    def _rework_summary(self, files: List[Dict[str, Any]], commits: List[Dict[str, Any]]) -> Dict[str, Any]:
        evidence = EvidenceAnalysisService()
        per_file_scores = []
        repeatedly = repeated_bug = 0
        for f in files:
            if f.get("revisions", 0) >= 5:
                repeatedly += 1
            if f.get("bug_fixes", 0) >= 3:
                repeated_bug += 1
            result = evidence.rework_analysis({
                "revisions": f.get("revisions", 0), "churn": f.get("churn", 0),
                "bug_fixes": f.get("bug_fixes", 0), "reverts": f.get("reverts", 0),
            })
            per_file_scores.append(result.get("rework_score", 0))

        reverts_total = sum(1 for c in commits if c.get("type") == "Revert")
        top_score = max(per_file_scores, default=0)
        level = "high" if top_score >= 60 else ("moderate" if top_score >= 30 else "low")
        return {
            "repeatedlyModifiedFiles": repeatedly,
            "reverts": reverts_total,
            "repeatedBugFixes": repeated_bug,
            "highChurnHotspots": sum(1 for s in per_file_scores if s >= 30),
            "rework_score": int(round(top_score)),
            "rework_level": level,
            "description": (
                "Repository-wide rework aggregates: files revised 5+ times, files with 3+ "
                "bug-fix commits, and the strongest per-file rework signal."
            ),
            "signals": {
                "repeatedly_modified_files": repeatedly,
                "repeated_bug_fix_files": repeated_bug,
                "revert_commits": reverts_total,
            },
        }

    def _stalls(self, commits: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        dated = [(dt, c) for c in commits if (dt := _parse_date(c.get("date", "")))]
        if len(dated) < 2:
            return []
        avg_change = (sum(c.get("additions", 0) + c.get("deletions", 0) for _, c in dated) / len(dated)) or 1
        stalls = []
        for i in range(1, len(dated)):
            prev_dt, _ = dated[i - 1]
            cur_dt, _ = dated[i]
            gap_days = (cur_dt - prev_dt).days
            if gap_days < 4:
                continue
            window = [(dt, c) for dt, c in dated[i:] if dt <= cur_dt + timedelta(days=3)]
            change = sum(c.get("additions", 0) + c.get("deletions", 0) for _, c in window)
            if change <= avg_change:
                continue
            modules: Counter = Counter()
            for _, c in window:
                for entry in c.get("files", []):
                    path = entry.get("path", "")
                    modules[path.split("/")[0] if "/" in path else "root"] += 1
            area = modules.most_common(1)[0][0] if modules else "repository-wide"
            stalls.append({
                "id": f"stall-{len(stalls) + 1}",
                "period": f"{prev_dt.date().isoformat()} – {cur_dt.date().isoformat()}",
                "inactiveDays": gap_days,
                "subsequentChange": f"{change} lines",
                "affectedArea": area,
                "note": f"{gap_days}-day activity gap followed by {change} lines changed within 3 days (mostly {area}).",
            })
        return stalls[:10]

    def _patterns(self, commits: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        patterns = []
        late_hour = 0
        for c in commits:
            dt = _parse_date(c.get("date", ""))
            if dt and 0 <= dt.hour < 5:
                late_hour += 1
        if late_hour:
            patterns.append({
                "id": "late-hour", "name": "Late-Hour Activity", "commits": late_hour,
                "description": "Commits timestamped between 00:00 and 05:00 (recorded timezone).",
                "method": "Commit timestamp hour-of-day aggregation.",
            })
        repair = sum(1 for c in commits if REPAIR_RE.search(c.get("message", "")))
        if repair:
            patterns.append({
                "id": "repair-language", "name": "Repair-Oriented Commit Language", "commits": repair,
                "description": "Commit messages containing repair vocabulary (fix, broken, hotfix, workaround, patch).",
                "method": "Deterministic keyword match against commit message text.",
            })
        uncertainty = sum(1 for c in commits if UNCERTAINTY_RE.search(c.get("message", "")))
        if uncertainty:
            patterns.append({
                "id": "uncertainty", "name": "Uncertainty / Friction Keywords", "commits": uncertainty,
                "description": "Commit messages containing temporary, not sure, revert, or why does.",
                "method": "Deterministic keyword match against commit message text.",
            })
        return patterns
