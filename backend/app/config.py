from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path
from pydantic import BaseModel, Field

APP_VERSION = "0.4.3"
APP_AUTHOR = "阿强"
APP_GITHUB_REPO = "Aqiang185/ensp-ai-copilot"
APP_GITHUB_URL = f"https://github.com/{APP_GITHUB_REPO}"
APP_RELEASES_URL = f"{APP_GITHUB_URL}/releases"
APP_REMOTE_CONFIG_URLS = (
    f"https://raw.githubusercontent.com/{APP_GITHUB_REPO}/main/remote_config.json",
    f"https://cdn.jsdelivr.net/gh/{APP_GITHUB_REPO}@main/remote_config.json",
)

IS_FROZEN = getattr(sys, "frozen", False)

if IS_FROZEN:
    BUNDLE_DIR = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    RUNTIME_DIR = Path(sys.executable).resolve().parent
    FRONTEND_DIST = BUNDLE_DIR / "frontend_dist"
    SAMPLES_DIR = BUNDLE_DIR / "samples"
else:
    BUNDLE_DIR = Path(__file__).resolve().parent.parent
    RUNTIME_DIR = BUNDLE_DIR
    FRONTEND_DIST = BUNDLE_DIR.parent / "frontend" / "dist"
    SAMPLES_DIR = BUNDLE_DIR / "samples"

DATA_DIR = RUNTIME_DIR / "data"
SNAPSHOTS_DIR = DATA_DIR / "snapshots"
SETTINGS_FILE = DATA_DIR / "settings.json"
LAST_TOPO_FILE = DATA_DIR / "last_topology.json"
CHAT_HISTORY_FILE = DATA_DIR / "chat_history.json"

DATA_DIR.mkdir(parents=True, exist_ok=True)
SNAPSHOTS_DIR.mkdir(parents=True, exist_ok=True)
if not IS_FROZEN:
    SAMPLES_DIR.mkdir(parents=True, exist_ok=True)


class LLMProfile(BaseModel):
    id: str = Field(default_factory=lambda: f"prof-{uuid.uuid4().hex[:6]}")
    name: str = "默认模型"
    base_url: str = "https://api.deepseek.com/v1"
    api_key: str = ""
    model: str = "deepseek-chat"
    temperature: float = 0.2
    max_agent_turns: int = 12
    context_limit: int = 128000


class LLMSettings(BaseModel):
    base_url: str = Field(
        default_factory=lambda: os.getenv("OPENAI_BASE_URL", "https://api.deepseek.com/v1")
    )
    api_key: str = Field(default_factory=lambda: os.getenv("OPENAI_API_KEY", ""))
    model: str = Field(default_factory=lambda: os.getenv("OPENAI_MODEL", "deepseek-chat"))
    temperature: float = 0.2
    max_agent_turns: int = 12
    context_limit: int = 128000
    auto_approve_config: bool = True
    system_prompt: str = ""
    active_profile_id: str = "default"
    profiles: list[LLMProfile] = Field(default_factory=list)

    def ensure_profiles(self) -> "LLMSettings":
        if not self.profiles:
            self.profiles = [
                LLMProfile(
                    id="default",
                    name=self.model or "默认模型",
                    base_url=self.base_url,
                    api_key=self.api_key,
                    model=self.model,
                    temperature=self.temperature,
                    max_agent_turns=self.max_agent_turns,
                    context_limit=self.context_limit,
                )
            ]
            self.active_profile_id = "default"
        else:
            active = next((p for p in self.profiles if p.id == self.active_profile_id), None)
            if not active:
                active = self.profiles[0]
                self.active_profile_id = active.id
            self.base_url = active.base_url
            self.api_key = active.api_key
            self.model = active.model
            self.temperature = active.temperature
            self.max_agent_turns = active.max_agent_turns
            self.context_limit = active.context_limit
        return self


def load_llm_settings() -> LLMSettings:
    if SETTINGS_FILE.exists():
        try:
            data = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            return LLMSettings(**data).ensure_profiles()
        except Exception:
            pass
    return LLMSettings().ensure_profiles()


def save_llm_settings(settings: LLMSettings) -> LLMSettings:
    settings.ensure_profiles()
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    SETTINGS_FILE.write_text(
        json.dumps(settings.model_dump(), indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return settings
