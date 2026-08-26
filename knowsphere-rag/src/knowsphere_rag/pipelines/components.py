"""Haystack 缺少 KnowSphere 产品规则时使用的小型 Component。"""

from __future__ import annotations

import inspect
import asyncio
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from haystack import Document, component
from haystack.components.builders import ChatPromptBuilder
from haystack.components.generators.chat import OpenAIChatGenerator
from haystack.components.joiners import DocumentJoiner
from haystack.components.routers import ConditionalRouter
from haystack.dataclasses import ChatMessage

from knowsphere_rag.domain.ids import new_prefixed_ulid
from knowsphere_rag.domain.chat import Citation
from knowsphere_rag.domain.retrieval import RetrievalCandidate, RetrievalResult
from knowsphere_rag.infrastructure.model_clients import ModelClientError
from knowsphere_rag.application.deadline import RequestBudget, RequestBudgetExceeded


@component
class AsyncCompatibleComponent:
    """让官方同步 Component 可在 AsyncPipeline 中继续向下游调度。"""

    def __init__(self, wrapped: Any) -> None:
        self.wrapped = wrapped
        for socket in wrapped.__haystack_input__._sockets_dict.values():
            if socket.is_mandatory:
                component.set_input_type(self, socket.name, socket.type)
            else:
                component.set_input_type(self, socket.name, socket.type, socket.default_value)
        component.set_output_types(
            self,
            **{
                name: socket.type
                for name, socket in wrapped.__haystack_output__._sockets_dict.items()
            },
        )

    def run(self, **kwargs: Any) -> dict[str, Any]:
        return self.wrapped.run(**kwargs)

    async def run_async(self, **kwargs: Any) -> dict[str, Any]:
        return self.wrapped.run(**kwargs)


@component
class AsyncDocumentJoiner:
    """在路由汇合后委托官方 DocumentJoiner。"""

    def __init__(self) -> None:
        self._joiner = DocumentJoiner(sort_by_score=False)

    @component.output_types(documents=list[Document])
    def run(self, documents: list[Document]) -> dict[str, Any]:
        return self._joiner.run(documents=[documents])

    @component.output_types(documents=list[Document])
    async def run_async(self, documents: list[Document]) -> dict[str, Any]:
        return self._joiner.run(documents=[documents])


class TokenWindowSplitter:
    """为官方 DocumentSplitter 提供中英文 token 窗口函数。"""

    _token = re.compile(r"[\u3400-\u9fff]|[A-Za-z0-9_]+|[^\s]", re.UNICODE)

    def __init__(self, chunk_size: int, chunk_overlap: int) -> None:
        if chunk_size < 1 or not 0 <= chunk_overlap < chunk_size:
            raise ValueError("分块参数无效")
        self._chunk_size = chunk_size
        self._chunk_overlap = chunk_overlap

    def __call__(self, content: str) -> list[str]:
        matches = list(self._token.finditer(content))
        if not matches:
            return []
        chunks: list[str] = []
        step = self._chunk_size - self._chunk_overlap
        for start in range(0, len(matches), step):
            selected = matches[start : start + self._chunk_size]
            if not selected:
                break
            text = content[selected[0].start() : selected[-1].end()].strip()
            if text:
                chunks.append(text)
            if start + self._chunk_size >= len(matches):
                break
        return chunks


@component
class IndexMetadataComponent:
    """写入版本可见性、引用定位与业务 Metadata。"""

    @component.output_types(documents=list[Document])
    def run(
        self,
        documents: list[Document],
        knowledge_base_id: str,
        knowledge_base_index_version: int,
        document_id: str,
        document_index_version: int,
        source_filename: str,
        metadata: dict[str, Any],
        index_claim_token: str | None = None,
    ) -> dict[str, list[Document]]:
        title = Path(source_filename).stem
        enriched: list[Document] = []
        for ordinal, document in enumerate(documents):
            page = document.meta.get("page") or document.meta.get("page_number")
            product_meta = dict(metadata)
            product_meta.update(
                {
                    "knowledge_base_id": knowledge_base_id,
                    "knowledge_base_index_version": knowledge_base_index_version,
                    "document_id": document_id,
                    "document_index_version": document_index_version,
                    "document_version_key": f"{document_id}:{document_index_version}",
                    "ordinal": ordinal,
                    "title": title,
                    "page": page if isinstance(page, int) and page > 0 else None,
                    "source_filename": source_filename,
                }
            )
            if index_claim_token:
                product_meta["index_claim_token"] = index_claim_token
                product_meta["document_claim_key"] = (
                    f"{document_id}:{document_index_version}:{index_claim_token}"
                )
            enriched.append(
                Document(
                    id=new_prefixed_ulid("chunk_"),
                    content=document.content,
                    meta=product_meta,
                )
            )
        return {"documents": enriched}

    @component.output_types(documents=list[Document])
    async def run_async(
        self,
        documents: list[Document],
        knowledge_base_id: str,
        knowledge_base_index_version: int,
        document_id: str,
        document_index_version: int,
        source_filename: str,
        metadata: dict[str, Any],
        index_claim_token: str | None = None,
    ) -> dict[str, list[Document]]:
        return self.run(
            documents=documents,
            knowledge_base_id=knowledge_base_id,
            knowledge_base_index_version=knowledge_base_index_version,
            document_id=document_id,
            document_index_version=document_index_version,
            source_filename=source_filename,
            metadata=metadata,
            index_claim_token=index_claim_token,
        )


@component
class VectorScoreFilter:
    """保留达到 Profile 最低向量分数的文档。"""

    @component.output_types(documents=list[Document])
    def run(self, documents: list[Document], min_score: float = 0.0) -> dict[str, list[Document]]:
        return {
            "documents": [
                document
                for document in documents
                if document.score is not None and document.score >= min_score
            ]
        }

    @component.output_types(documents=list[Document])
    async def run_async(
        self, documents: list[Document], min_score: float = 0.0
    ) -> dict[str, list[Document]]:
        return self.run(documents=documents, min_score=min_score)


@component
class QueryRewriteComponent:
    """使用官方 PromptBuilder/ChatGenerator 改写，失败时回退原问题。"""

    _template = [
        ChatMessage.from_system("将问题改写为简洁的知识库检索查询；只输出改写后的查询。"),
        ChatMessage.from_user("{{ query }}"),
    ]

    def __init__(self, generator: OpenAIChatGenerator | None) -> None:
        self._prompt = ChatPromptBuilder(template=self._template, required_variables=["query"])
        self._generator = generator

    @component.output_types(query=str, fallback_reason=str)
    def run(self, query: str, enabled: bool = False) -> dict[str, str]:
        if not enabled:
            return {"query": query, "fallback_reason": "disabled"}
        if self._generator is None:
            return {"query": query, "fallback_reason": "rewriter_not_configured"}
        try:
            messages = self._prompt.run(query=query)["prompt"]
            candidate = (self._generator.run(messages=messages)["replies"][0].text or "").strip()
        except Exception:
            return {"query": query, "fallback_reason": "rewriter_unavailable"}
        return {
            "query": candidate or query,
            "fallback_reason": "" if candidate else "empty_rewrite",
        }

    @component.output_types(query=str, fallback_reason=str)
    async def run_async(self, query: str, enabled: bool = False) -> dict[str, str]:
        if not enabled:
            return {"query": query, "fallback_reason": "disabled"}
        if self._generator is None:
            return {"query": query, "fallback_reason": "rewriter_not_configured"}
        try:
            messages = self._prompt.run(query=query)["prompt"]
            result = await self._generator.run_async(messages=messages)
            candidate = (result["replies"][0].text or "").strip()
        except Exception:
            return {"query": query, "fallback_reason": "rewriter_unavailable"}
        return {
            "query": candidate or query,
            "fallback_reason": "" if candidate else "empty_rewrite",
        }


@component
class RerankComponent:
    """调用本地 vLLM/llama.cpp Rerank 契约，并实施降级策略。"""

    def __init__(self, reranker: Any | None) -> None:
        self._reranker = reranker

    @component.output_types(documents=list[Document], degraded=bool)
    def run(
        self,
        query: str,
        documents: list[Document],
        enabled: bool = True,
        required: bool = False,
        top_k: int = 5,
        stage_timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        raise RuntimeError("RerankComponent 仅支持 AsyncPipeline")

    @component.output_types(documents=list[Document], degraded=bool)
    async def run_async(
        self,
        query: str,
        documents: list[Document],
        enabled: bool = True,
        required: bool = False,
        top_k: int = 5,
        stage_timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        if not enabled or not documents:
            return {"documents": documents[:top_k], "degraded": False}
        if self._reranker is None:
            if required:
                raise ModelClientError(
                    "rerank", "强制 Reranker 未配置", code="RERANKER_NOT_CONFIGURED"
                )
            return {"documents": documents[:top_k], "degraded": True}
        try:
            run = self._reranker.rerank(query, [document.content or "" for document in documents])
            results = (
                await asyncio.wait_for(run, timeout=stage_timeout_seconds)
                if stage_timeout_seconds is not None
                else await run
            )
        except Exception as exc:
            if required:
                if isinstance(exc, ModelClientError):
                    raise
                raise ModelClientError(
                    "rerank", "Reranker 服务不可用", code="RERANKER_UNAVAILABLE", retryable=True
                ) from exc
            return {"documents": documents[:top_k], "degraded": True}
        scores = {
            result.index: result.score
            for result in results
            if 0 <= result.index < len(documents)
        }
        ranked = [
            replace(
                document,
                score=scores[index],
                meta={**document.meta, "vector_score": document.score},
            )
            for index, document in enumerate(documents)
            if index in scores
        ]
        ranked.sort(key=lambda document: document.score or 0.0, reverse=True)
        return {"documents": ranked[:top_k], "degraded": False}


@component
class RetrievalComponent:
    """将领域检索用例作为问答 Pipeline 的可观测节点。"""

    def __init__(self, retrieval_service: Any) -> None:
        self._retrieval = retrieval_service

    @component.output_types(result=RetrievalResult, query=str)
    def run(
        self,
        request_id: str,
        query: str,
        knowledge_base_ids: list[str],
        metadata_filter: dict[str, Any],
        debug: bool,
        event_sink: Any | None = None,
        deadline: float | None = None,
        stage_cap_seconds: float | None = None,
        cleanup_margin_seconds: float = 0,
    ) -> dict[str, Any]:
        raise RuntimeError("RetrievalComponent 仅支持 AsyncPipeline")

    @component.output_types(result=RetrievalResult, query=str)
    async def run_async(
        self,
        request_id: str,
        query: str,
        knowledge_base_ids: list[str],
        metadata_filter: dict[str, Any],
        debug: bool,
        event_sink: Any | None = None,
        deadline: float | None = None,
        stage_cap_seconds: float | None = None,
        cleanup_margin_seconds: float = 0,
    ) -> dict[str, Any]:
        result = await self._retrieval.retrieve(
            request_id=request_id,
            query=query,
            knowledge_base_ids=knowledge_base_ids,
            metadata_filter=metadata_filter,
            debug=debug,
            deadline=deadline,
            stage_cap_seconds=stage_cap_seconds,
            cleanup_margin_seconds=cleanup_margin_seconds,
        )
        await _emit(event_sink, "retrieval", result)
        await _emit(event_sink, "rerank", result)
        return {"result": replace(result, original_query=query), "query": query}


@component
class ContextComponent:
    """按重排顺序选择完整 Chunk，并分配请求级 [cN]。"""

    @component.output_types(
        context=str, candidates=list[RetrievalCandidate], query=str, sufficient=bool
    )
    def run(
        self, retrieval: RetrievalResult, sufficient: bool, event_sink: Any | None = None
    ) -> dict[str, Any]:
        context, candidates = _build_context(
            retrieval.candidates, retrieval.context_max_tokens
        )
        return {
            "context": context,
            "candidates": candidates,
            "query": retrieval.original_query,
            "sufficient": sufficient,
        }

    @component.output_types(
        context=str, candidates=list[RetrievalCandidate], query=str, sufficient=bool
    )
    async def run_async(
        self, retrieval: RetrievalResult, sufficient: bool, event_sink: Any | None = None
    ) -> dict[str, Any]:
        context, candidates = _build_context(
            retrieval.candidates, retrieval.context_max_tokens
        )
        await _emit(event_sink, "citation", _evidence(candidates) if sufficient else [])
        return {
            "context": context,
            "candidates": candidates,
            "query": retrieval.original_query,
            "sufficient": sufficient,
        }


@component
class CitationValidator:
    """删除模型伪造的引用编号，并返回可定位引用。"""

    @component.output_types(
        answer=str, citations=list[Citation], invalid_citation_ids=list[str], usage=dict[str, Any]
    )
    def run(
        self, replies: list[ChatMessage], candidates: list[RetrievalCandidate]
    ) -> dict[str, Any]:
        reply = replies[0]
        answer, citations, invalid_ids = _validate_citations(reply.text or "", candidates)
        return {
            "answer": answer,
            "citations": citations,
            "invalid_citation_ids": invalid_ids,
            "usage": dict(reply.meta.get("usage", {})),
        }

    @component.output_types(
        answer=str, citations=list[Citation], invalid_citation_ids=list[str], usage=dict[str, Any]
    )
    async def run_async(
        self, replies: list[ChatMessage], candidates: list[RetrievalCandidate]
    ) -> dict[str, Any]:
        return self.run(replies=replies, candidates=candidates)


@component
class UnavailableChatGenerator:
    """未配置 Chat 时保留 Pipeline 拓扑，并显式失败。"""

    @component.output_types(replies=list[ChatMessage])
    def run(
        self,
        messages: list[ChatMessage] | str,
        streaming_callback: Any | None = None,
        generation_kwargs: dict[str, Any] | None = None,
    ) -> dict[str, list[ChatMessage]]:
        raise ModelClientError("chat", "Chat 模型未配置")

    @component.output_types(replies=list[ChatMessage])
    async def run_async(
        self,
        messages: list[ChatMessage] | str,
        streaming_callback: Any | None = None,
        generation_kwargs: dict[str, Any] | None = None,
    ) -> dict[str, list[ChatMessage]]:
        raise ModelClientError("chat", "Chat 模型未配置")


@component
class EvidenceGateComponent:
    """用官方 ConditionalRouter 判定证据分支，并线性输出分支状态。"""

    def __init__(self) -> None:
        self._router = ConditionalRouter(
            [
                {
                    "condition": "{{ result.status == 'sufficient' }}",
                    "output": "result",
                    "output_passthrough": True,
                    "output_name": "sufficient",
                    "output_type": RetrievalResult,
                },
                {
                    "condition": "{{ true }}",
                    "output": "result",
                    "output_passthrough": True,
                    "output_name": "insufficient",
                    "output_type": RetrievalResult,
                },
            ]
        )

    @component.output_types(result=RetrievalResult, sufficient=bool)
    def run(self, result: RetrievalResult) -> dict[str, Any]:
        route = self._router.run(result=result)
        return {"result": result, "sufficient": "sufficient" in route}

    @component.output_types(result=RetrievalResult, sufficient=bool)
    async def run_async(self, result: RetrievalResult) -> dict[str, Any]:
        return self.run(result=result)


@component
class ConditionalChatGenerator:
    """证据不足时不调用模型；充足时委托官方 Generator。"""

    def __init__(self, generator: Any) -> None:
        self._generator = generator

    @component.output_types(replies=list[ChatMessage])
    def run(
        self,
        messages: list[ChatMessage] | str,
        sufficient: bool,
        streaming_callback: Any | None = None,
        stage_timeout_seconds: float | None = None,
    ) -> dict[str, list[ChatMessage]]:
        if not sufficient:
            return {"replies": [ChatMessage.from_assistant("")]}
        return self._generator.run(messages=messages, streaming_callback=streaming_callback)

    @component.output_types(replies=list[ChatMessage])
    async def run_async(
        self,
        messages: list[ChatMessage] | str,
        sufficient: bool,
        streaming_callback: Any | None = None,
        stage_timeout_seconds: float | None = None,
    ) -> dict[str, list[ChatMessage]]:
        if not sufficient:
            return {"replies": [ChatMessage.from_assistant("")]}
        run_async = getattr(self._generator, "run_async", None)
        try:
            if run_async is not None:
                run = run_async(messages=messages, streaming_callback=streaming_callback)
                return (
                    await asyncio.wait_for(run, timeout=stage_timeout_seconds)
                    if stage_timeout_seconds is not None
                    else await run
                )
            return self._generator.run(messages=messages, streaming_callback=streaming_callback)
        except asyncio.TimeoutError as exc:
            raise ModelClientError(
                "chat", "Chat 请求超时", code="RAG_STAGE_TIMEOUT", retryable=True
            ) from exc


@component
class AnswerPromptComponent:
    """委托官方 ChatPromptBuilder，同时向生成节点传递证据门状态。"""

    def __init__(self) -> None:
        self._builder = ChatPromptBuilder(
            template=[
                ChatMessage.from_system(
                    "仅根据以下证据回答。每个事实性结论必须引用 [cN]；"
                    "不得引用未提供的编号，资料不足时明确说明。\n\n{{ context }}"
                ),
                ChatMessage.from_user("{{ query }}"),
            ],
            required_variables=["context", "query"],
        )

    @component.output_types(prompt=list[ChatMessage], sufficient=bool, stage_timeout_seconds=float)
    def run(
        self,
        context: str,
        query: str,
        sufficient: bool,
        deadline: float | None = None,
        stage_cap_seconds: float | None = None,
        cleanup_margin_seconds: float = 0,
    ) -> dict[str, Any]:
        stage_timeout = None
        if deadline is not None and stage_cap_seconds is not None:
            stage_timeout = RequestBudget(
                deadline=deadline,
                cleanup_margin_seconds=cleanup_margin_seconds,
            ).stage_timeout("chat", stage_cap_seconds)
        return {
            "prompt": self._builder.run(context=context, query=query)["prompt"],
            "sufficient": sufficient,
            "stage_timeout_seconds": stage_timeout,
        }

    @component.output_types(prompt=list[ChatMessage], sufficient=bool, stage_timeout_seconds=float)
    async def run_async(
        self,
        context: str,
        query: str,
        sufficient: bool,
        deadline: float | None = None,
        stage_cap_seconds: float | None = None,
        cleanup_margin_seconds: float = 0,
    ) -> dict[str, Any]:
        return self.run(
            context=context,
            query=query,
            sufficient=sufficient,
            deadline=deadline,
            stage_cap_seconds=stage_cap_seconds,
            cleanup_margin_seconds=cleanup_margin_seconds,
        )


def _build_context(
    candidates: list[RetrievalCandidate], budget: int
) -> tuple[str, list[RetrievalCandidate]]:
    selected: list[RetrievalCandidate] = []
    parts: list[str] = []
    used = 0
    for candidate in candidates:
        cost = len(re.findall(r"[\u3400-\u9fff]|[A-Za-z0-9_]+|[^\s]", candidate.content))
        if cost > budget - used:
            continue
        selected.append(candidate)
        parts.append(f"[c{len(selected)}]\n{candidate.content}")
        used += cost
    return "\n\n".join(parts), selected


def _validate_citations(
    answer: str, candidates: list[RetrievalCandidate]
) -> tuple[str, list[Citation], list[str]]:
    valid = {f"c{index}": candidate for index, candidate in enumerate(candidates, start=1)}
    referenced = re.findall(r"\[(c\d+)\]", answer)
    invalid_ids = sorted({citation_id for citation_id in referenced if citation_id not in valid})
    cleaned = re.sub(
        r"\[(c\d+)\]",
        lambda match: match.group(0) if match.group(1) in valid else "",
        answer,
    )
    citations = [
        Citation(
            citation_id=citation_id,
            document_id=valid[citation_id].document_id,
            chunk_id=valid[citation_id].chunk_id,
            page=_positive_int(valid[citation_id].metadata.get("page")),
            title=_optional_text(valid[citation_id].metadata.get("title")),
        )
        for citation_id in dict.fromkeys(referenced)
        if citation_id in valid
    ]
    return cleaned, citations, invalid_ids


def _evidence(candidates: list[RetrievalCandidate]) -> list[dict[str, Any]]:
    return [
        Citation(
            citation_id=f"c{index}",
            document_id=candidate.document_id,
            chunk_id=candidate.chunk_id,
            page=_positive_int(candidate.metadata.get("page")),
            title=_optional_text(candidate.metadata.get("title")),
        ).__dict__
        for index, candidate in enumerate(candidates, start=1)
    ]


async def _emit(sink: Any | None, event: str, value: Any) -> None:
    if sink is None:
        return
    emitted = sink(event, value)
    if inspect.isawaitable(emitted):
        await emitted


def _positive_int(value: Any) -> int | None:
    return value if isinstance(value, int) and value > 0 else None


def _optional_text(value: Any) -> str | None:
    return value if isinstance(value, str) and value else None
