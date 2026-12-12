import uuid
from datetime import datetime
from typing import Any, Dict, Optional

from app.models.analysis import AnalysisJob, AnalysisStatus, AnalysisStepStatus
from app.repositories.analysis_repository import get_db
from app.services.repository_service import RepositoryService, repository_service

STEP_DEFS = [
    ("git_analysis", "Git History Analysis"),
    ("source_analysis", "Source Code Analysis"),
    ("metrics", "Metrics Calculation"),
    ("friction", "Development Friction Analysis"),
    ("findings", "Finding Generation"),
]


def _steps(status_by_key: Dict[str, str]) -> list:
    return [
        {"key": key, "name": name, "status": status_by_key.get(key, AnalysisStepStatus.PENDING.value)}
        for key, name in STEP_DEFS
    ]


class AnalysisService:
    def __init__(self, repo_service: Optional[RepositoryService] = None):
        # DB-backed and stateless, so the shared singleton is safe to reuse.
        self.repository_service = repo_service or repository_service

    async def create_analysis_job(self, analysis_id: str, url: str) -> None:
        """Persist a queued job. The (slow) clone happens in run_analysis."""
        db = next(get_db())
        try:
            db.add(AnalysisJob(
                id=uuid.UUID(analysis_id),
                url=url,
                status=AnalysisStatus.QUEUED,
                repository_id=None,
                steps=_steps({}),
            ))
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    async def get_analysis_job(self, analysis_id: str) -> Dict[str, Any]:
        try:
            job_uuid = uuid.UUID(analysis_id)
        except (ValueError, TypeError):
            return {}
        db = next(get_db())
        try:
            job = db.query(AnalysisJob).filter(AnalysisJob.id == job_uuid).first()
            if not job:
                return {}
            return {
                "id": str(job.id),
                "url": job.url,
                "status": job.status.value if job.status else "queued",
                "created_at": job.created_at.isoformat() if job.created_at else datetime.utcnow().isoformat(),
                "repository_id": str(job.repository_id) if job.repository_id else None,
                "error": job.error,
                "steps": job.steps or _steps({}),
                "current_step": job.current_step,
            }
        finally:
            db.close()

    def _update_job(self, analysis_id: str, *, step: Optional[str] = None,
                    step_status: Optional[str] = None, status: Optional[AnalysisStatus] = None,
                    repository_id: Optional[str] = None, error: Optional[str] = None) -> None:
        db = next(get_db())
        try:
            job = db.query(AnalysisJob).filter(AnalysisJob.id == uuid.UUID(analysis_id)).first()
            if not job:
                return
            if status is not None:
                job.status = status
            if error is not None:
                job.error = error
            if repository_id is not None:
                try:
                    job.repository_id = uuid.UUID(repository_id)
                except (ValueError, TypeError):
                    job.repository_id = None
            steps = job.steps or _steps({})
            if step is not None:
                job.current_step = step
            if step is not None and step_status is not None:
                steps = [
                    {**s, "status": step_status} if s.get("key") == step else s
                    for s in steps
                ]
                job.steps = steps  # new list so SQLAlchemy tracks the JSON change
            db.commit()
        finally:
            db.close()

    async def run_analysis(self, analysis_id: str) -> None:
        """Clone + analyze once, in the background, updating step statuses.

        Acquisition covers the git-history and source-analysis steps; the
        metrics/friction/findings steps are computed on demand from the
        persisted evidence by the query endpoints, so they complete as soon
        as the evidence is stored.
        """
        self._update_job(analysis_id, status=AnalysisStatus.RUNNING, step="git_analysis",
                         step_status=AnalysisStepStatus.RUNNING.value)
        try:
            job = await self.get_analysis_job(analysis_id)
            if not job:
                return
            repo_id = await self.repository_service.create_repository(name="repository", url=job["url"])
            for key in ("git_analysis", "source_analysis", "metrics", "friction", "findings"):
                self._update_job(analysis_id, step=key, step_status=AnalysisStepStatus.COMPLETED.value,
                                 repository_id=repo_id)
            self._update_job(analysis_id, status=AnalysisStatus.COMPLETED, step=None, repository_id=repo_id)
            # current_step must be cleared on completion
            db = next(get_db())
            try:
                row = db.query(AnalysisJob).filter(AnalysisJob.id == uuid.UUID(analysis_id)).first()
                if row:
                    row.current_step = None
                    db.commit()
            finally:
                db.close()
        except Exception as exc:
            self._update_job(analysis_id, status=AnalysisStatus.FAILED, error=str(exc))
            raise

    async def get_repository_analysis(self, repository_id: str) -> Dict[str, Any]:
        """Delegates to the DB-backed repository service."""
        result = await self.repository_service.get_repository_analysis(repository_id)
        return result or {}
