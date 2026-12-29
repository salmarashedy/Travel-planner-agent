import httpx
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


async def _ollama_has_model(base_url: str, model: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=3) as client:
            response = await client.get(f"{base_url.rstrip('/')}/api/tags")
            response.raise_for_status()
            models = response.json()["models"]
        return any(item["name"] in (model, f"{model}:latest") for item in models)
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return False


@router.get("/health/ready", summary="Whether everything a full trip needs is in place")
async def ready(request: Request) -> JSONResponse:
    """Checks that Ollama has the model and that the API keys are set.

    The keys are not tried out, because each call would use up quota.
    """
    settings = request.app.state.settings
    checks = {
        "ollama": await _ollama_has_model(settings.ollama_base_url, settings.ollama_model),
        "liteapi_key": bool(settings.liteapi_key),
        "geoapify_key": bool(settings.geoapify_api_key),
    }
    ok = all(checks.values())
    return JSONResponse(
        {"status": "ready" if ok else "not_ready", "checks": checks},
        status_code=200 if ok else 503,
    )
