# V0.1 初始性能基线

采集日期：2026-08-03。环境为本仓库 Python 3.12 单进程、`pytest` ASGI Transport 与 Mock Embedding/Reranker/Chat；因此不包含外部模型网络延迟，不能作为生产容量指标。

| 项目 | 口径 | 初始结果 |
| --- | --- | --- |
| 非生成检索链路 | `/v1/retrieval` Mock API 契约测试 | < 10 ms（单次） |
| SSE 首事件 | `/v1/chat/stream` Mock API 契约测试，含 heartbeat 与终止 error | < 10 ms（单次） |
| 向量检索功能 | Compose 中 PostgreSQL 17 + pgvector，1024 维 HNSW、活动索引及 Metadata 过滤 | 已通过自清理实库验证；未配置模型端点，暂不记录端到端毫秒值 |

复现命令：

```zsh
cd knowsphere-rag
HAYSTACK_TELEMETRY_ENABLED=false UV_CACHE_DIR=/tmp/uv-cache \
  uv run pytest tests/unit/test_retrieval.py tests/unit/test_chat_stream.py --durations=10
```

真实模型性能基线应在固定模型、并发、数据集与硬件环境下另行记录，不能与本文件混用。

## Haystack 核心 Pipeline 回归

采集日期：2026-08-12。退役军人与房地产两套夹具通过同一套 Haystack 索引、检索、重排和回答 Pipeline；Embedding、Reranker 与 Chat 均为可重复的确定性 Mock。

| Recall@K | Rerank Recall@K | 引用准确率 | 资料不足准确率 | 单次测试总耗时 |
| --- | --- | --- | --- | --- |
| 1.0 | 1.0 | 1.0 | 1.0 | 约 2.1 秒 |

复现命令：

```zsh
cd knowsphere-rag
HAYSTACK_TELEMETRY_ENABLED=false UV_CACHE_DIR=/tmp/uv-cache \
  uv run pytest tests/unit/test_evaluation_pipeline.py -vv --durations=1
```

真实模型受控检查由仓库根目录的 `make rag-real-models` 提供；未显式执行时不会调用任何真实模型。
