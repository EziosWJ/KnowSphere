"""真实模型产品检查的无网络配置预检。"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from urllib.parse import urlsplit

from knowsphere_rag.bootstrap.config import Settings, load_settings


_REQUIRED_FIELDS = (
    ("base_url", "BASE_URL"),
    ("model", "MODEL"),
    ("api_key", "API_KEY"),
    ("health_url", "HEALTH_URL"),
)
_MODEL_ENDPOINTS = ("embedding", "reranker", "chat")


@dataclass(frozen=True)
class RealModelConfigurationError(ValueError):
    missing: tuple[str, ...] = ()
    invalid: tuple[str, ...] = ()

    def __str__(self) -> str:
        sections: list[str] = []
        if self.missing:
            sections.append("缺少配置：" + ", ".join(self.missing))
        if self.invalid:
            sections.append("配置不能指向仓库 Mock 或无效地址：" + ", ".join(self.invalid))
        return "真实模型检查" + "；".join(sections)


def validate_real_model_configuration(settings: Settings) -> None:
    """确认 T10 所有必需模型均可被安全地启动检查。

    这里严格只检查配置，不探测 URL；随后由隔离 Compose 中 RAG 的 /ready 和
    /v1/capabilities 执行真实健康检查。这样缺少配置时不会意外消耗真实模型资源。
    """

    missing: list[str] = []
    invalid: list[str] = []
    for name in _MODEL_ENDPOINTS:
        endpoint = getattr(settings.models, name)
        for field, suffix in _REQUIRED_FIELDS:
            value = getattr(endpoint, field)
            environment_name = f"RAG_{name.upper()}_{suffix}"
            if not isinstance(value, str) or not value.strip():
                missing.append(environment_name)
                continue
            if field in {"base_url", "health_url"} and _invalid_model_url(value):
                invalid.append(environment_name)
    if missing or invalid:
        raise RealModelConfigurationError(tuple(missing), tuple(invalid))


def _invalid_model_url(value: str) -> bool:
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return True
    return parsed.hostname.lower() == "mock-models" or parsed.path.startswith("/__mock__")


def main() -> int:
    try:
        validate_real_model_configuration(load_settings())
    except RealModelConfigurationError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    except ValueError:
        # Pydantic 的默认诊断会回显输入值，其中可能包含密钥；真实模型入口只给出
        # 可操作且不泄露值的提示。
        print("真实模型检查配置无效：无法加载 RAG 运行时配置。", file=sys.stderr)
        return 2
    print("真实模型配置预检通过。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
