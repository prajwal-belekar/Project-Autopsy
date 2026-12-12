"""Repository store + health/issues aggregates.

All acquired evidence lives in the `repository_artifacts` table (SQLite by
default), so every service instance — however it was constructed — reads the
same persisted data, and repositories survive backend restarts. This class is
stateless apart from the database handle.
"""

import asyncio
import hashlib
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

from app.services.repository_acquisition_service import acquire

DEMO_REPOSITORY_IDS = ("project-atlas", "demo-repository")


def _parse_dt(value: str) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(value)
    except (ValueError, TypeError):
        return None


class RepositoryService:
    def __init__(self):
        pass

    # -- persistence -----------------------------------------------------

    def _session(self):
        from app.repositories.analysis_repository import init_db, SessionLocal
        init_db()
        return SessionLocal()

    def _persist(self, repository_id: str, acquired: Dict[str, Any]) -> None:
        from app.models.analysis import Repository as RepositoryRow, RepositoryArtifact

        repo_meta = dict(acquired.get("repository", {}))
        repo_meta["id"] = repository_id
        db = self._session()
        try:
            existing = db.query(RepositoryArtifact).filter(RepositoryArtifact.id == repository_id).first()
            if existing:
                existing.repository = repo_meta
                existing.files = acquired.get("files", [])
                existing.monthly = acquired.get("monthly", [])
                existing.commits = acquired.get("commits", [])
                existing.url = repo_meta.get("url", "")
            else:
                db.add(RepositoryArtifact(
                    id=repository_id,
                    url=repo_meta.get("url", ""),
                    repository=repo_meta,
                    files=acquired.get("files", []),
                    monthly=acquired.get("monthly", []),
                    commits=acquired.get("commits", []),
                ))
            # Keep the flat metadata row in sync for FK integrity when the id
            # is a UUID (real analyses); demo seed ids are non-UUID strings.
            try:
                row_id = uuid.UUID(repository_id)
            except (ValueError, TypeError):
                row_id = None
            if row_id is not None:
                row = db.query(RepositoryRow).filter(RepositoryRow.id == row_id).first()
                if row is None:
                    row = RepositoryRow(id=row_id)
                    db.add(row)
                row.name = repo_meta.get("name", "")
                row.url = repo_meta.get("url", "")
                row.branch = repo_meta.get("branch", "main")
                row.language = repo_meta.get("language")
                row.languages = repo_meta.get("languages", [])
                row.files = repo_meta.get("files", 0)
                row.lines_of_code = repo_meta.get("linesOfCode", 0)
                row.commit_count = repo_meta.get("commits", 0)
                row.contributors = repo_meta.get("contributors", 0)
                row.active_days = repo_meta.get("activeDays", 0)
                row.age_months = repo_meta.get("ageMonths", 0)
                row.last_analyzed_at = _parse_dt(repo_meta.get("lastAnalyzedAt", "")) or datetime.utcnow()
                row.analysis_status = repo_meta.get("analysisStatus", "complete")
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _load(self, repository_id: str) -> Optional[Dict[str, Any]]:
        from app.models.analysis import RepositoryArtifact

        if not repository_id:
            return None
        db = self._session()
        try:
            row = db.query(RepositoryArtifact).filter(RepositoryArtifact.id == str(repository_id)).first()
            if row is None:
                return None
            repository = dict(row.repository or {})
            repository["id"] = row.id
            return {
                "repository": repository,
                "files": row.files or [],
                "monthly": row.monthly or [],
                "commits": row.commits or [],
            }
        finally:
            db.close()

    # -- lifecycle -------------------------------------------------------

    async def create_repository(self, name: str, url: str, repository_id: Optional[str] = None) -> str:
        repository_id = repository_id or str(uuid.uuid4())
        acquired = await self._run_in_threadpool(acquire, url)
        self._persist(repository_id, acquired)
        return repository_id

    async def _run_in_threadpool(self, func, *args):
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(None, func, *args)

    async def get_repository(self, repository_id: str) -> Optional[Dict[str, Any]]:
        return self._load(repository_id)

    def seed_demo_repositories(self) -> None:
        """Persist the bundled demo dataset so the Landing sample link works.

        Idempotent: only seeds ids that are not already present. The seeded
        repository is explicitly the demonstration dataset (company/project-atlas),
        never a substitute for analyzing a real URL.
        """
        from app.data.synthetic_repo import SYNTHETIC_FILES, SYNTHETIC_MONTHLY

        files = []
        for f in SYNTHETIC_FILES:
            entry = dict(f)
            entry.setdefault("module", f["path"].split("/")[0])
            entry.setdefault("language", "Python" if f["path"].endswith(".py") else "TypeScript")
            entry.setdefault("additions", f.get("churn", 0) // 2)
            entry.setdefault("deletions", f.get("churn", 0) - entry["additions"])
            entry.setdefault("is_test", False)
            entry.setdefault("functions", [])
            entry.setdefault("classes", [])
            entry.setdefault("imports", [])
            entry.setdefault("last_touched", "2026-09-01T00:00:00Z")
            markers = []
            for i in range(f.get("debt_count", 0)):
                markers.append({
                    "line": (i + 1) * 10,
                    "type": "TODO" if i % 2 == 0 else "FIXME",
                    "severity": "low" if i % 2 == 0 else "medium",
                    "text": f"[{ 'TODO' if i % 2 == 0 else 'FIXME'}] demo dataset marker {i + 1} in {f['path']}",
                })
            entry["debt_markers"] = markers
            files.append(entry)

        monthly = []
        for i, m in enumerate(SYNTHETIC_MONTHLY):
            month = f"2026-{7 + i:02d}"
            row = dict(m)
            row["month"] = month
            row["additions"] = m.get("churn", 0) // 2
            row["deletions"] = m.get("churn", 0) - row["additions"]
            row["files_changed"] = max(1, m.get("commits", 0) // 2)
            monthly.append(row)

        commits: List[Dict[str, Any]] = []
        types_cycle = ["Feature", "Bug Fix", "Refactor", "Feature", "Test", "Bug Fix"]
        idx = 0
        for m in monthly:
            for _ in range(m.get("commits", 0)):
                idx += 1
                ctype = types_cycle[idx % len(types_cycle)]
                commit_hash = hashlib.sha1(f"project-atlas-demo-{idx}-{m['month']}".encode()).hexdigest()
                target = files[idx % len(files)]["path"]
                churn = max(1, m.get("churn", 0) // max(m.get("commits", 1), 1))
                commits.append({
                    "hash": commit_hash,
                    "author": "Demo Dataset",
                    "email": "demo@project-atlas.invalid",
                    "date": f"{m['month']}-15T10:00:00+00:00",
                    "message": f"{ctype.lower()}: demo dataset commit {idx} touching {target}",
                    "type": ctype,
                    "additions": churn // 2,
                    "deletions": churn - churn // 2,
                    "files": [{"path": target, "additions": churn // 2, "deletions": churn - churn // 2}],
                })

        base_repository = {
            "name": "Project Atlas",
            "url": "github.com/company/project-atlas",
            "branch": "main",
            "language": "TypeScript",
            "languages": [
                {"name": "TypeScript", "pct": 87},
                {"name": "CSS", "pct": 6},
                {"name": "SQL", "pct": 3},
                {"name": "Other", "pct": 4},
            ],
            "files": 184,
            "linesOfCode": 72431,
            "commits": 1284,
            "contributors": 8,
            "activeDays": 126,
            "ageMonths": 11,
            "lastAnalyzedAt": datetime.utcnow().isoformat(),
            "analysisStatus": "complete",
        }
        for demo_id in DEMO_REPOSITORY_IDS:
            if self._load(demo_id) is None:
                self._persist(demo_id, {
                    "repository": dict(base_repository),
                    "files": files,
                    "monthly": monthly,
                    "commits": commits,
                })

    # -- GitHub-backed aggregates ----------------------------------------

    async def get_issues(self, repository_id: str) -> Optional[Dict[str, Any]]:
        repo_data = self._load(repository_id)
        if repo_data is None:
            return None
        url = repo_data.get("repository", {}).get("url", "")
        if not url or "github.com" not in url:
            return {"open": 0, "closed": 0, "reopened": 0, "stale": 0, "bugs": 0,
                    "enhancements": 0, "trend": [], "top": []}
        from app.services.github_service import GithubService
        return await GithubService().fetch_issues(url)

    async def get_pulls(self, repository_id: str) -> Optional[Dict[str, Any]]:
        repo_data = self._load(repository_id)
        if repo_data is None:
            return None
        url = repo_data.get("repository", {}).get("url", "")
        if not url or "github.com" not in url:
            return {"open": 0, "merged": 0, "closed": 0, "longRunning": 0, "reopened": 0, "trend": [], "top": []}
        from app.services.github_service import GithubService
        return await GithubService().fetch_pulls(url)

    # -- health ----------------------------------------------------------

    async def get_health_metrics(self, repository_id: str) -> Optional[Dict[str, Any]]:
        """Health summary (HealthData shape) derived from stored evidence."""
        repo_data = self._load(repository_id)
        if repo_data is None:
            return None
        files = repo_data.get("files", [])
        if not files:
            return {
                "overall": 0, "status": "unknown", "statusSeverity": "low",
                "metrics": [], "methodology": "No source files available for analysis.",
            }

        from app.services.evidence_analysis_service import EvidenceAnalysisService
        analysis_service = EvidenceAnalysisService()
        analysis = analysis_service.analyze_file_metrics(files)
        friction = analysis_service.compute_friction(files)
        friction_score = friction.get("score", 0) if friction else 0

        severity_counts = {"critical": 0, "high": 0, "medium": 0, "low": 0, "informational": 0}
        for finding in analysis.get("findings", []):
            sev = finding.get("severity", "low")
            if sev in severity_counts:
                severity_counts[sev] += 1

        overall = int(round(friction_score * 0.7))
        if severity_counts.get("critical", 0) > 0:
            overall = max(overall - 20, 0)
        elif severity_counts.get("high", 0) > 0:
            overall = max(overall - 10, 0)
        overall = max(0, min(100, overall))

        if overall >= 70:
            status, status_severity = "critical", "critical"
        elif overall >= 40:
            status, status_severity = "unhealthy", "high"
        elif overall >= 20:
            status, status_severity = "degraded", "medium"
        else:
            status, status_severity = "healthy", "low"

        factor_scores = friction.get("factor_scores", {}) if friction else {}

        def _metric(label: str, key: str, high_cut: float = 70) -> Dict[str, Any]:
            score = factor_scores.get(key, 0)
            severity = "high" if score >= high_cut else ("medium" if score >= 40 else "low")
            return {
                "label": label,
                "score": int(round(score)),
                "status": {"high": "at risk", "medium": "watch", "low": "stable"}[severity],
                "severity": severity,
                "hint": f"{label} signal: {score:.0f}/100",
            }

        return {
            "overall": overall,
            "status": status,
            "statusSeverity": status_severity,
            "metrics": [
                _metric("Complexity", "complexity"),
                _metric("Churn", "churn"),
                _metric("Test Coverage Gap", "test_gap"),
            ],
            "methodology": (
                "Evidence-based analysis with repository-relative normalization. "
                "Each metric is derived from normalized signals and documented weights; "
                "the overall score combines the friction index with finding-severity penalties."
            ),
        }

    async def get_repository_analysis(self, repository_id: str) -> Optional[Dict[str, Any]]:
        """Comprehensive analysis object (kept for internal/tests use)."""
        repo_data = self._load(repository_id)
        if repo_data is None:
            return None
        files = repo_data.get("files", [])
        repository = repo_data.get("repository", {})

        if not files:
            return {
                "id": repository_id, **{k: repository.get(k) for k in
                    ("name", "url", "branch", "language", "languages", "files", "linesOfCode",
                     "commits", "contributors", "activeDays", "ageMonths", "lastAnalyzedAt", "analysisStatus")},
                "evidence_based_analysis": True, "raw_evidence_count": 0,
                "normalized_metrics_available": False, "correlations_identified": 0,
                "findings_generated": 0, "confidence_level": 0.0,
                "hotspot_analysis": {"file_hotspots": [], "risk_factors": [], "methodology": "No source files."},
                "friction_analysis": {"score": 0, "level": "low", "description": "No friction signals detected."},
                "technical_debt_analysis": {"count": 0},
                "findings": [], "evolution_analysis": self._empty_evolution(),
            }

        from app.services.evidence_analysis_service import EvidenceAnalysisService
        service = EvidenceAnalysisService()
        result = service.analyze_file_metrics(files)
        friction = service.compute_friction(files)

        return {
            "id": repository_id,
            "name": repository.get("name", ""),
            "url": repository.get("url", ""),
            "branch": repository.get("branch", "main"),
            "language": repository.get("language", "Unknown"),
            "languages": repository.get("languages", []),
            "files": repository.get("files", len(files)),
            "linesOfCode": repository.get("linesOfCode", sum(f.get("loc", 0) for f in files)),
            "commits": repository.get("commits", 0),
            "contributors": repository.get("contributors", 0),
            "activeDays": repository.get("activeDays", 0),
            "ageMonths": repository.get("ageMonths", 0),
            "lastAnalyzedAt": repository.get("lastAnalyzedAt", datetime.utcnow().isoformat()),
            "analysisStatus": repository.get("analysisStatus", "complete"),
            "evidence_based_analysis": True,
            "raw_evidence_count": len(files),
            "normalized_metrics_available": True,
            "correlations_identified": len(result.get("findings", [])),
            "findings_generated": len(result.get("findings", [])),
            "confidence_level": result.get("findings", [{}])[0].get("confidence", 0.0) if result.get("findings") else 0.0,
            "hotspot_analysis": {
                "file_hotspots": [
                    {
                        "file_path": h.get("file_path", ""),
                        "complexity": h.get("signals", {}).get("complexity", 0),
                        "churn": h.get("signals", {}).get("churn", 0),
                        "revisions": h.get("signals", {}).get("revisions", 0),
                        "risk_score": h.get("score", 0),
                        "risk_severity": h.get("risk_severity", "low"),
                    }
                    for h in result.get("hotspots", [])
                ],
                "risk_factors": [],
                "methodology": "Repository-relative normalization with transparent weighting",
            },
            "friction_analysis": {
                "score": friction.get("score", 0) if friction else 0,
                "level": friction.get("level", "low") if friction else "low",
                "description": friction.get("methodology", "") if friction else "",
                "weights": friction.get("weights", {}) if friction else {},
                "contributions": friction.get("contributions", {}) if friction else {},
            },
            "technical_debt_analysis": self._compute_debt_analysis(files),
            "findings": result.get("findings", []),
            "evolution_analysis": self._compute_evolution_analysis(repo_data.get("monthly", [])),
        }

    @staticmethod
    def _empty_evolution() -> Dict[str, Any]:
        return {
            "periods": [],
            "note": "Insufficient monthly data for evolution analysis.",
            "time_analysis": {
                "trend": {m: "stable" for m in ("complexity", "churn", "bug_fixes", "reverts", "testing", "friction")},
                "deltas": {"complexity": 0, "churn": 0, "bug_fixes": 0, "reverts": 0, "testing": 0, "friction": 0},
                "attention_required": False,
            },
        }

    def _compute_debt_analysis(self, files: List[Dict[str, Any]]) -> Dict[str, Any]:
        markers = [f for f in files if f.get("debt_count", 0) > 0]
        return {
            "count": len(markers),
            "severity_levels": {
                "high": sum(1 for f in markers if f.get("debt_count", 0) > 5),
                "medium": sum(1 for f in markers if 1 < f.get("debt_count", 0) <= 5),
                "low": sum(1 for f in markers if f.get("debt_count", 0) <= 1),
            },
            "note": f"Technical debt markers found in {len(markers)} file(s).",
        }

    def _compute_evolution_analysis(self, monthly: List[Dict[str, Any]]) -> Dict[str, Any]:
        from app.engines.evolution_engine import EvolutionEngine

        if not monthly or len(monthly) < 2:
            return self._empty_evolution()
        try:
            comparison = EvolutionEngine().build_repository_period_metrics(monthly, split_index=len(monthly) // 2)
        except Exception as exc:  # fall back to an explicit empty state
            result = self._empty_evolution()
            result["note"] = f"Evolution analysis error: {exc}"
            return result
        return {
            "periods": [
                {"period": "Historical period", "commits": comparison.get("total_commits", {}).get("historical", 0),
                 "files_changed": 0, "complexity_change": comparison.get("deltas", {}).get("complexity", 0),
                 "friction_change": 0, "bug_fixes": comparison.get("deltas", {}).get("bug_fixes", 0),
                 "features": 0, "refactors": 0, "reverts": comparison.get("deltas", {}).get("reverts", 0)},
                {"period": "Current period", "commits": comparison.get("total_commits", {}).get("current", 0),
                 "files_changed": 0, "complexity_change": -comparison.get("deltas", {}).get("complexity", 0),
                 "friction_change": 0, "bug_fixes": 0, "features": 0, "refactors": 0, "reverts": 0},
            ],
            "note": comparison.get("summary", "No significant change observed."),
            "time_analysis": {
                "trend": comparison.get("trend", {}),
                "deltas": comparison.get("deltas", {}),
                "attention_required": comparison.get("attention_required", False),
            },
        }


# Shared instance used by the API layer. The service is stateless (DB-backed),
# so constructing additional instances is also safe.
repository_service = RepositoryService()
