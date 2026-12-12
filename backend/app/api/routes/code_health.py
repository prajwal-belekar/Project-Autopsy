from fastapi import APIRouter, HTTPException

from app.schemas.analysis import CodeHealthData, HealthData
from app.services.code_analysis_service import CodeAnalysisService
from app.services.repository_service import repository_service

router = APIRouter()

code_analysis_service = CodeAnalysisService()


@router.get("/repositories/{repository_id}/health", response_model=HealthData)
async def get_health_metrics(repository_id: str):
    health = await repository_service.get_health_metrics(repository_id)
    if health is None:
        raise HTTPException(status_code=404, detail="Repository not found")
    return health


@router.get("/repositories/{repository_id}/code-health", response_model=CodeHealthData)
async def get_code_health(repository_id: str):
    health = await code_analysis_service.get_code_health(repository_id)
    if health is None:
        raise HTTPException(status_code=404, detail="Repository not found")
    return health
