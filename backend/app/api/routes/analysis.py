import re
import uuid

from fastapi import APIRouter, BackgroundTasks, HTTPException

from app.schemas.analysis import AnalysisJobCreate, AnalysisJobResponse, AnalysisJobStatus
from app.services.analysis_service import AnalysisService

router = APIRouter()

analysis_service = AnalysisService()

# Same rule as the frontend (frontend/src/services/api.ts GITHUB_URL_RE),
# applied to the normalized URL so bare "github.com/owner/repo" is accepted.
GITHUB_REPO_RE = re.compile(
    r"^https?://github\.com/[A-Za-z0-9][A-Za-z0-9-]*[A-Za-z0-9]/[A-Za-z0-9._-]+?$", re.IGNORECASE
)


def normalize_github_url(raw: str) -> str:
    url = raw.strip()
    if url.lower().startswith("http://"):
        url = "https://" + url[7:]
    elif not url.lower().startswith("https://"):
        url = "https://" + url.lstrip("/")
    url = url.rstrip("/")
    if url.lower().endswith(".git"):
        url = url[:-4]
    return url


@router.post("/analysis", response_model=AnalysisJobResponse)
async def analyzeRepository(url: AnalysisJobCreate, background_tasks: BackgroundTasks):
    repository_url = normalize_github_url(str(url.repository_url))

    if not GITHUB_REPO_RE.match(repository_url):
        raise HTTPException(status_code=400, detail="Only public github.com repositories are supported")

    analysis_id = str(uuid.uuid4())

    await analysis_service.create_analysis_job(analysis_id, repository_url)

    background_tasks.add_task(analysis_service.run_analysis, analysis_id)

    return {"analysis_id": analysis_id, "status": "queued"}


@router.get("/analysis/{analysisId}", response_model=AnalysisJobStatus)
async def getAnalysisStatus(analysisId: str):
    job = await analysis_service.get_analysis_job(analysisId)
    if not job:
        raise HTTPException(status_code=404, detail="Analysis job not found")
    return job
