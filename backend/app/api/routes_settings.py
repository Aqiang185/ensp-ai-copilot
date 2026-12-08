from __future__ import annotations

import json
import re
import time
import uuid
import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.config import (
    APP_AUTHOR,
    APP_GITHUB_REPO,
    APP_GITHUB_URL,
    APP_RELEASES_URL,
    APP_REMOTE_CONFIG_URLS,
    APP_VERSION,
    DATA_DIR,
    LLMProfile,
    LLMSettings,
    load_llm_settings,
    save_llm_settings,
)
from app.core.agent import _infer_context_limit
from app.core.prompts import SYSTEM_PROMPT

router = APIRouter(prefix="/api/settings", tags=["settings"])


class LLMSettingsUpdate(BaseModel):
    base_url: str
    api_key: str | None = None
    model: str
    temperature: float = 0.2
    max_agent_turns: int = 12
    context_limit: int = 128000
    auto_approve_config: bool = True
    system_prompt: str | None = None


class ProfileUpsert(BaseModel):
    id: str | None = None
    name: str
    base_url: str
    api_key: str | None = None
    model: str
    temperature: float = 0.2
    max_agent_turns: int = 12
    context_limit: int = 128000
    system_prompt: str | None = None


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
        "system_prompt": s.system_prompt,
        "default_system_prompt": SYSTEM_PROMPT,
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
    if payload.system_prompt is not None:
        cleaned = payload.system_prompt.strip()
        current.system_prompt = "" if (not cleaned or cleaned == SYSTEM_PROMPT.strip()) else payload.system_prompt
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
    if payload.system_prompt is not None:
        cleaned = payload.system_prompt.strip()
        current.system_prompt = "" if (not cleaned or cleaned == SYSTEM_PROMPT.strip()) else payload.system_prompt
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
    before = len(current.profiles)
    current.profiles = [p for p in current.profiles if p.id != profile_id]
    if len(current.profiles) == before:
        raise HTTPException(status_code=404, detail="模型配置方案不存在")
    reset_to_default = False
    if not current.profiles:
        current.profiles = [
            LLMProfile(
                id="default",
                name="默认模型",
                base_url="https://api.deepseek.com/v1",
                api_key="",
                model="deepseek-chat",
                temperature=0.2,
                max_agent_turns=12,
                context_limit=128000,
            )
        ]
        current.active_profile_id = "default"
        reset_to_default = True
    elif current.active_profile_id == profile_id:
        current.active_profile_id = current.profiles[0].id
    save_llm_settings(current)
    return {"deleted": True, "reset_to_default": reset_to_default, **_serialize_settings(current)}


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


def _parse_semver(ver: str) -> tuple[int, ...]:
    nums = re.findall(r"\d+", (ver or "").strip())
    if not nums:
        return (0, 0, 0)
    parts = [int(x) for x in nums[:4]]
    while len(parts) < 3:
        parts.append(0)
    return tuple(parts)


_REMOTE_CFG_CACHE_FILE = DATA_DIR / "remote_config_cache.json"
_remote_cfg_mem: dict[str, str] = {}
_remote_cfg_ts: float = 0.0
_REMOTE_CFG_TTL_S = 600.0


def _sanitize_remote_config(raw: dict) -> dict[str, str]:
    url = str(raw.get("api_invite_url") or "").strip()
    if url and not url.lower().startswith(("http://", "https://")):
        url = ""
    return {
        "api_invite_url": url,
        "api_invite_title": str(raw.get("api_invite_title") or "").strip(),
        "api_invite_button": str(raw.get("api_invite_button") or "").strip(),
        "announcement": str(raw.get("announcement") or "").strip(),
    }


def _load_cached_remote_config() -> dict[str, str]:
    try:
        if _REMOTE_CFG_CACHE_FILE.exists():
            data = json.loads(_REMOTE_CFG_CACHE_FILE.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return _sanitize_remote_config(data)
    except Exception:
        pass
    return {"api_invite_url": "", "api_invite_title": "", "api_invite_button": "", "announcement": ""}


async def fetch_remote_config(force: bool = False) -> dict[str, str]:
    """Fetch remote_config.json dynamically from GitHub (with CDN mirror + local cache fallback)."""
    global _remote_cfg_mem, _remote_cfg_ts
    now = time.monotonic()
    if not force and _remote_cfg_ts > 0 and (now - _remote_cfg_ts) < _REMOTE_CFG_TTL_S:
        return dict(_remote_cfg_mem)

    headers = {
        "Accept": "application/json",
        "User-Agent": f"eNSP-AI-Copilot/{APP_VERSION}",
    }
    for url in APP_REMOTE_CONFIG_URLS:
        try:
            async with httpx.AsyncClient(timeout=5.0, follow_redirects=True) as client:
                resp = await client.get(url, headers=headers)
                if resp.status_code == 200:
                    parsed = resp.json()
                    if isinstance(parsed, dict):
                        clean = _sanitize_remote_config(parsed)
                        _remote_cfg_mem = clean
                        _remote_cfg_ts = now
                        try:
                            DATA_DIR.mkdir(parents=True, exist_ok=True)
                            _REMOTE_CFG_CACHE_FILE.write_text(
                                json.dumps(clean, ensure_ascii=False, indent=2),
                                encoding="utf-8",
                            )
                        except Exception:
                            pass
                        return dict(clean)
        except Exception:
            continue

    cached = _load_cached_remote_config()
    _remote_cfg_mem = cached
    _remote_cfg_ts = now
    return dict(cached)


@router.get("/app-info")
async def get_app_info(refresh: bool = False):
    remote = await fetch_remote_config(force=refresh)
    return {
        "name": "eNSP AI Copilot",
        "version": APP_VERSION,
        "author": APP_AUTHOR,
        "github_repo": APP_GITHUB_REPO,
        "github_url": APP_GITHUB_URL,
        "releases_url": APP_RELEASES_URL,
        **remote,
    }


@router.get("/check-update")
async def check_github_update():
    """Check GitHub Releases for a newer version with redirect fallback when API is rate-limited."""
    api_url = f"https://api.github.com/repos/{APP_GITHUB_REPO}/releases/latest"
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": f"eNSP-AI-Copilot/{APP_VERSION}",
    }

    latest_tag = ""
    release_name = ""
    release_notes = ""
    release_url = APP_RELEASES_URL
    download_url = ""
    published_at = ""
    err_msg: str | None = None

    try:
        async with httpx.AsyncClient(timeout=8.0, follow_redirects=True) as client:
            resp = await client.get(api_url, headers=headers)
            if resp.status_code == 200:
                data = resp.json()
                latest_tag = str(data.get("tag_name") or "").strip()
                release_name = str(data.get("name") or latest_tag).strip()
                release_notes = str(data.get("body") or "").strip()
                release_url = str(data.get("html_url") or APP_RELEASES_URL)
                published_at = str(data.get("published_at") or "")
                assets = data.get("assets") or []
                for asset in assets:
                    if isinstance(asset, dict) and str(asset.get("name", "")).lower().endswith((".zip", ".exe")):
                        download_url = str(asset.get("browser_download_url") or "")
                        break
            else:
                err_msg = f"GitHub API HTTP {resp.status_code}"
    except Exception as exc:
        err_msg = str(exc)

    # Fallback: follow /releases/latest redirect header (never subject to GitHub REST API rate limit)
    if not latest_tag:
        try:
            async with httpx.AsyncClient(timeout=8.0, follow_redirects=False) as client:
                r_web = await client.get(f"{APP_RELEASES_URL}/latest", headers={"User-Agent": headers["User-Agent"]})
                loc = r_web.headers.get("location", "")
                m = re.search(r"/releases/tag/([^/?#]+)", loc)
                if m:
                    latest_tag = m.group(1)
                    release_name = latest_tag
                    release_url = f"{APP_RELEASES_URL}/tag/{latest_tag}"
                    err_msg = None
        except Exception as exc:
            if not err_msg:
                err_msg = str(exc)

    if not latest_tag:
        return {
            "checked": False,
            "current_version": APP_VERSION,
            "latest_version": APP_VERSION,
            "has_update": False,
            "release_name": "",
            "release_notes": "",
            "release_url": APP_RELEASES_URL,
            "download_url": "",
            "published_at": "",
            "error": err_msg or "无法连接到 GitHub 检查更新",
        }

    latest_clean = latest_tag.lstrip("vV")
    has_update = _parse_semver(latest_clean) > _parse_semver(APP_VERSION)
    return {
        "checked": True,
        "current_version": APP_VERSION,
        "latest_version": latest_clean,
        "has_update": has_update,
        "release_name": release_name,
        "release_notes": release_notes,
        "release_url": release_url,
        "download_url": download_url or release_url,
        "published_at": published_at,
        "error": None,
    }
