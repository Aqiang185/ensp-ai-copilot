from __future__ import annotations

import uuid
import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.config import LLMProfile, LLMSettings, load_llm_settings, save_llm_settings
from app.core.agent import _infer_context_limit

router = APIRouter(prefix="/api/settings", tags=["settings"])


class LLMSettingsUpdate(BaseModel):
    base_url: str
    api_key: str | None = None
    model: str
    temperature: float = 0.2
    max_agent_turns: int = 12
    context_limit: int = 128000
    auto_approve_config: bool = True


class ProfileUpsert(BaseModel):
    id: str | None = None
    name: str
    base_url: str
    api_key: str | None = None
    model: str
    temperature: float = 0.2
    max_agent_turns: int = 12
    context_limit: int = 128000


class FetchModelsRequest(BaseModel):
    base_url: str
    api_key: str | None = None
    profile_id: str | None = None


def _mask_key(key: str) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "*" * len(key)
    return f"{key[:4]}{'*' * (len(key) - 8)}{key[-4:]}"


def _serialize_settings(s: LLMSettings) -> dict:
    s.ensure_profiles()
    return {
        "base_url": s.base_url,
        "model": s.model,
        "temperature": s.temperature,
        "max_agent_turns": s.max_agent_turns,
        "context_limit": s.context_limit,
        "auto_approve_config": s.auto_approve_config,
        "has_api_key": bool(s.api_key),
        "api_key_masked": _mask_key(s.api_key),
        "active_profile_id": s.active_profile_id,
        "profiles": [
            {
                "id": p.id,
                "name": p.name,
                "base_url": p.base_url,
                "model": p.model,
                "temperature": p.temperature,
                "max_agent_turns": p.max_agent_turns,
                "context_limit": p.context_limit,
                "has_api_key": bool(p.api_key),
                "api_key_masked": _mask_key(p.api_key),
            }
            for p in s.profiles
        ],
    }


def _extract_model_context(item: dict, model_id: str) -> int:
    for key in (
        "context_length",
        "context_window",
        "max_context_length",
        "max_model_len",
        "input_token_limit",
        "max_input_tokens",
    ):
        val = item.get(key)
        if isinstance(val, int) and val >= 1024:
            return val
    return _infer_context_limit(model_id)


@router.get("/llm")
async def get_llm_settings():
    return _serialize_settings(load_llm_settings())


@router.put("/llm")
async def update_llm_settings(payload: LLMSettingsUpdate):
    current = load_llm_settings()
    active = next((p for p in current.profiles if p.id == current.active_profile_id), current.profiles[0])
    new_key = (
        payload.api_key.strip()
        if (payload.api_key is not None and payload.api_key.strip() != "")
        else active.api_key
    )
    active.base_url = payload.base_url.strip()
    active.api_key = new_key
    active.model = payload.model.strip()
    active.temperature = payload.temperature
    active.max_agent_turns = payload.max_agent_turns
    active.context_limit = max(4096, int(payload.context_limit or 128000))
    if active.id == "default" and not active.name:
        active.name = active.model
    current.auto_approve_config = payload.auto_approve_config
    save_llm_settings(current)
    return {"saved": True, **_serialize_settings(current)}


@router.post("/llm/profiles")
async def upsert_profile(payload: ProfileUpsert):
    current = load_llm_settings()
    existing = next((p for p in current.profiles if payload.id and p.id == payload.id), None)
    ctx_lim = max(4096, int(payload.context_limit or 128000))
    if existing:
        existing.name = payload.name.strip() or payload.model.strip()
        existing.base_url = payload.base_url.strip()
        if payload.api_key is not None and payload.api_key.strip() != "":
            existing.api_key = payload.api_key.strip()
        existing.model = payload.model.strip()
        existing.temperature = payload.temperature
        existing.max_agent_turns = payload.max_agent_turns
        existing.context_limit = ctx_lim
        current.active_profile_id = existing.id
    else:
        prof = LLMProfile(
            id=f"prof-{uuid.uuid4().hex[:6]}",
            name=payload.name.strip() or payload.model.strip(),
            base_url=payload.base_url.strip(),
            api_key=(payload.api_key or "").strip(),
            model=payload.model.strip(),
            temperature=payload.temperature,
            max_agent_turns=payload.max_agent_turns,
            context_limit=ctx_lim,
        )
        current.profiles.append(prof)
        current.active_profile_id = prof.id
    save_llm_settings(current)
    return {"saved": True, **_serialize_settings(current)}


@router.post("/llm/profiles/{profile_id}/activate")
async def activate_profile(profile_id: str):
    current = load_llm_settings()
    target = next((p for p in current.profiles if p.id == profile_id), None)
    if not target:
        raise HTTPException(status_code=404, detail="模型配置方案不存在")
    current.active_profile_id = target.id
    save_llm_settings(current)
    return {"activated": profile_id, **_serialize_settings(current)}


@router.delete("/llm/profiles/{profile_id}")
async def delete_profile(profile_id: str):
    current = load_llm_settings()
    if len(current.profiles) <= 1:
        raise HTTPException(status_code=400, detail="至少需要保留一个模型配置方案")
    before = len(current.profiles)
    current.profiles = [p for p in current.profiles if p.id != profile_id]
    if len(current.profiles) == before:
        raise HTTPException(status_code=404, detail="模型配置方案不存在")
    if current.active_profile_id == profile_id:
        current.active_profile_id = current.profiles[0].id
    save_llm_settings(current)
    return {"deleted": True, **_serialize_settings(current)}


@router.post("/llm/models")
async def fetch_remote_models(payload: FetchModelsRequest):
    """Fetch available model IDs and context limits from an OpenAI-compatible /models endpoint."""
    base = payload.base_url.strip().rstrip("/")
    if not base:
        raise HTTPException(status_code=400, detail="请先填写 API Base URL")

    api_key = (payload.api_key or "").strip()
    if not api_key:
        current = load_llm_settings()
        prof = next(
            (p for p in current.profiles if payload.profile_id and p.id == payload.profile_id),
            None,
        )
        api_key = prof.api_key if prof else current.api_key

    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    url = f"{base}/models"
    try:
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code >= 400:
                raise HTTPException(
                    status_code=400,
                    detail=f"获取模型列表失败 (HTTP {resp.status_code}): {resp.text[:200]}",
                )
            data = resp.json()
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"请求 {url} 失败: {exc}") from exc

    raw_items = data.get("data") if isinstance(data, dict) else (data if isinstance(data, list) else [])
    if not raw_items and isinstance(data, dict) and isinstance(data.get("models"), list):
        raw_items = data["models"]

    seen: set[str] = set()
    models: list[dict] = []
    for item in raw_items:
        if isinstance(item, str):
            mid = item.strip()
            item_dict: dict = {}
        elif isinstance(item, dict):
            mid = str(item.get("id") or item.get("name") or "").strip()
            item_dict = item
        else:
            continue
        if not mid or mid in seen:
            continue
        seen.add(mid)
        models.append(
            {
                "id": mid,
                "context_limit": _extract_model_context(item_dict, mid),
                "owned_by": str(item_dict.get("owned_by") or ""),
            }
        )

    models.sort(key=lambda m: m["id"].lower())
    return {"count": len(models), "models": models}
