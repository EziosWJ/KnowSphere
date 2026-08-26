"""服务启动配置。

配置覆盖顺序固定为：代码默认值、基础 YAML、环境 YAML、RAG_* 环境变量。
运行配置和持久化的 RAG Profile 必须保持分离。
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator


class ServiceSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = "knowsphere-rag"
    host: str = "0.0.0.0"
    port: int = Field(default=8100, ge=1, le=65535)


class DatabaseSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: str = "postgresql://127.0.0.1:5432/base_go_api?sslmode=disable"
    username: str | None = None
    password: str | None = None
    connect_timeout_seconds: float = Field(default=3, gt=0)
    query_timeout_seconds: float = Field(default=5, gt=0)

    def psycopg_url(self) -> str:
        return _with_credentials(self.url, self.username, self.password, drop_sslmode=False)

    def alembic_url(self) -> str:
        return self.psycopg_url().replace("postgresql://", "postgresql+psycopg://", 1)

    def asyncpg_url(self) -> str:
        return _with_credentials(self.url, self.username, self.password, drop_sslmode=True)


class SecuritySettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    internal_api_key: str | None = None


class ModelEndpointSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    health_url: str | None = None
    max_concurrency: int = Field(default=4, ge=1, le=128)
    max_retries: int = Field(default=2, ge=0, le=5)


class ModelSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    timeout_seconds: float = Field(default=30, gt=0)
    health_timeout_seconds: float = Field(default=5, gt=0)
    embedding: ModelEndpointSettings = Field(default_factory=ModelEndpointSettings)
    reranker: ModelEndpointSettings = Field(default_factory=ModelEndpointSettings)
    chat: ModelEndpointSettings = Field(default_factory=ModelEndpointSettings)


class RequestSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    budget_seconds: float = Field(default=60, gt=0)
    cleanup_margin_seconds: float = Field(default=1, ge=0)


class IndexingSettings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    storage_dir: Path = Path("/var/lib/knowsphere-rag/documents")
    max_upload_bytes: int = Field(default=20 * 1024 * 1024, ge=1)
    worker_poll_seconds: float = Field(default=1, gt=0)
    worker_name: str = "indexing"
    worker_heartbeat_timeout_seconds: float = Field(default=30, gt=0)
    worker_lease_seconds: float = Field(default=60, gt=0)
    worker_lease_renew_interval_seconds: float = Field(default=20, gt=0)
    worker_max_attempts: int = Field(default=3, ge=1)


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")

    service: ServiceSettings = Field(default_factory=ServiceSettings)
    database: DatabaseSettings = Field(default_factory=DatabaseSettings)
    security: SecuritySettings = Field(default_factory=SecuritySettings)
    request: RequestSettings = Field(default_factory=RequestSettings)
    models: ModelSettings = Field(default_factory=ModelSettings)
    indexing: IndexingSettings = Field(default_factory=IndexingSettings)

    @model_validator(mode="after")
    def validate_request_budget(self) -> "Settings":
        if self.request.cleanup_margin_seconds >= self.request.budget_seconds:
            raise ValueError("request.cleanup_margin_seconds must be less than request.budget_seconds")
        return self


def load_settings(
    *,
    config_dir: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Settings:
    """加载运行时配置，不从数据库读取启动所需的配置。"""

    environment = dict(os.environ if environ is None else environ)
    resolved_config_dir = config_dir or Path(__file__).resolve().parents[3] / "configs"
    config: dict[str, Any] = {}
    _merge(config, _load_yaml(resolved_config_dir / "config.yaml"))

    app_env = environment.get("APP_ENV", "dev")
    _merge(config, _load_yaml(resolved_config_dir / f"config.{app_env}.yaml", optional=True))
    _merge(config, _environment_overrides(environment))
    return Settings.model_validate(config)


def _load_yaml(path: Path, *, optional: bool = False) -> dict[str, Any]:
    if not path.exists() and optional:
        return {}
    if not path.exists():
        raise FileNotFoundError(f"缺少基础配置文件：{path}")
    with path.open(encoding="utf-8") as config_file:
        data = yaml.safe_load(config_file) or {}
    if not isinstance(data, dict):
        raise ValueError(f"配置文件根节点必须是对象：{path}")
    return data


def _environment_overrides(environ: Mapping[str, str]) -> dict[str, Any]:
    overrides: dict[str, Any] = {}
    aliases = {
        "RAG_INTERNAL_API_KEY": ("security", "internal_api_key"),
    }
    for name, value in environ.items():
        if name in aliases:
            _set_nested(overrides, aliases[name], _parse_environment_value(value))
        elif name.startswith("RAG_"):
            path = tuple(part.lower() for part in name.removeprefix("RAG_").split("__"))
            _set_nested(overrides, path, _parse_environment_value(value))
    return overrides


def _parse_environment_value(value: str) -> Any:
    """复用 YAML 标量语法，使 true、数字和 null 可从环境变量传入。"""

    return yaml.safe_load(value)


def _set_nested(target: dict[str, Any], path: tuple[str, ...], value: Any) -> None:
    current = target
    for part in path[:-1]:
        current = current.setdefault(part, {})
    current[path[-1]] = value


def _merge(target: dict[str, Any], source: Mapping[str, Any]) -> None:
    for key, value in source.items():
        if isinstance(value, Mapping) and isinstance(target.get(key), dict):
            _merge(target[key], value)
        elif isinstance(value, Mapping):
            nested: dict[str, Any] = {}
            _merge(nested, value)
            target[key] = nested
        else:
            target[key] = value


def _with_credentials(
    database_url: str,
    username: str | None,
    password: str | None,
    *,
    drop_sslmode: bool,
) -> str:
    parsed = urlsplit(database_url)
    if parsed.scheme not in {"postgres", "postgresql"}:
        raise ValueError("database.url 仅支持 postgres 或 postgresql URL")
    host = parsed.hostname or ""
    if not host:
        raise ValueError("database.url 缺少主机名")
    netloc = host if parsed.port is None else f"{host}:{parsed.port}"
    if username:
        credentials = quote(username, safe="")
        if password is not None:
            credentials += f":{quote(password, safe='')}"
        netloc = f"{credentials}@{netloc}"

    query_items = parse_qsl(parsed.query, keep_blank_values=True)
    if drop_sslmode:
        query_items = [(key, value) for key, value in query_items if key != "sslmode"]
    return urlunsplit(("postgresql", netloc, parsed.path, urlencode(query_items), ""))
