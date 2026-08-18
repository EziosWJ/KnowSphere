# CLAUDE.md

请使用中文交流和思考！

## 项目

**知域 KnowSphere** —— 通用可定制的行业知识问答与智能应用平台（标准标识 `knowsphere`）。

本项目是正式目标产品，**不是通用脚手架或模板项目**。产品通过应用、知识库、Prompt、RAG 策略、模型配置和回答模板等可配置能力，面向政务及行业窗口场景。行业差异通过配置和知识数据表达，核心代码禁止写死行业判断（如 `if industry == "veteran"`）。

产品总体架构：React → Go Platform Backend → Python RAG Engine → PostgreSQL + pgvector → Embedding / Reranker / LLM。

当前仓库承载 React 前端、Go 平台后台与独立的 Python RAG Engine。Python 服务使用根目录同级的 `knowsphere-rag/`，但保持独立构建、镜像、迁移和部署边界；当前仅完成工程设计，实施须在设计获批后开始。

## 项目结构

```
project/
├── react-admin/   # 前端项目（React），直接在此开发
├── base-go-api/   # 后端项目（Go），直接在此开发
├── knowsphere-rag/ # Python RAG 服务，获批后在此开发
```

## 上下文管理规则

**先恢复工作状态，再按需读取；以仓库和 tracker 中可验证的产物为准：**

1. 每次开始先读取根目录 `AGENTS.md`、`CLAUDE.md` 和贡献指南，运行 `git status --short --branch`，再检查 `CONTEXT.md`/`CONTEXT-MAP.md`、相关 ADR、`docs/agents/` 配置，以及当前 feature 已有的 spec、tickets 和 agent 回报。
2. **不要递归列出** `react-admin/` 或 `base-go-api/` 全部文件；先根据上下文和 ticket 确定写入范围。
3. **用 Explore agent 搜索**，而不是直接 Read 整个目录；事实优先通过文件、Issue、diff 和测试输出确认。
4. **一次只读一个子模块**（如 `src/components/UserTable.tsx`），不要批量读整个目录。
5. **需要架构参考时**，只读 `docs/` 或 `experience/` 下与当前决策相关的摘要文件。
6. 新任务以 GitHub Issue 中的 spec 和 tickets 为权威。

## 非平凡变更的开发流程

非平凡变更包括新功能、跨模块修改、API 或数据库契约变化、架构决策、较大重构、性能或安全修复。简单文档修正、格式化、锁文件同步、已明确原因的单点机械修复和只读检查可以沿用轻量流程，但仍须保护工作区并完成必要验证。

非平凡变更默认先由用户显式调用 `$orchestrate-development`，并依次经过以下闸门：

1. **建立状态**：确认项目、feature slug、基线、已有上下文/ADR/spec/tickets、未提交改动和约束。
2. **检查依赖**：验证 `setup-matt-pocock-skills`、`grill-with-docs`、`to-spec`、`to-tickets` 可被当前 agent 发现；缺失时只给出安装命令，不自动安装。
3. **验证项目设置**：检查 issue tracker、triage labels 和 domain docs 配置。只有配置缺失或失效时才请求用户执行 `$setup-matt-pocock-skills`；有效配置直接复用。
4. **对齐并记录**：默认使用 `$grill-with-docs`。如果用户明确选择 `$grill-me` 或 `$grilling`，它们只完成访谈；之后必须使用 `$domain-modeling` 或等价流程更新并验证 `CONTEXT.md`/相关 ADR，不能直接进入 spec。
5. **生成 spec**：请求用户执行 `$to-spec`，确认用户故事、实现边界、测试 seam 和 out-of-scope 已落盘。
6. **拆解 tickets**：请求用户执行 `$to-tickets`，确认每个 ticket 有稳定标识、验收标准、验证命令、写入范围和 blocker。
7. **开始闸门**：上下文、ADR、spec 和 tickets 均可追溯后，明确告知执行模式、并行批次和验证命令，并等待用户明确同意开始实施。闸门前不得修改业务代码。
8. **执行与收尾**：默认按 blocker 并行分派 subagent；只有用户明确选择 `$implement` 才走 implement 分支。完成后运行约定的测试/检查，复核 diff、文档和 ticket 状态。

已有产物只有在实际文件、Issue、diff 和测试证据验证通过后才能复用；不能仅凭对话中的完成声明跳过阶段。生产故障或安全问题可先做最小范围紧急修复，但必须记录绕过原因、保留验证证据，并事后补齐 spec/ticket 及必要的上下文记录。提交、push 和开 PR 均需另行获得用户授权。

## 工作模式

- **直接在所属工程内开发**；不得在仓库根目录新建散落的 `src/`，RAG 服务获批后使用 `knowsphere-rag/src/`
- push 已禁用，可以放心在 `react-admin/`、`base-go-api/` 和获批后的 `knowsphere-rag/` 中改动代码
- 参考脚手架结构时，按需读取具体文件，不要批量扫描

**Tradeoff:** These guidelines bias toward caution over speed. For trivial tasks, use judgment.

## 本地运行与测试（已确认约束）

- 本地跨服务编排统一由根目录 `deploy/` 与 `Makefile` 管理；不要再新增服务级开发 Compose 入口。
- `deploy/.env.local` 是唯一可编辑的本机配置且不得提交；容器、原生运行和 IDE 使用其派生环境。原生运行用于断点，Compose 用于集成验收。
- 开发 PostgreSQL 保持 `5432` 和既有数据卷；测试 PostgreSQL 固定 `15432`、独立项目和数据卷。测试绝不能连接、重置或删除开发库。
- migration 必须显式执行；日常启动、停止命令不得自动迁移或删除数据卷。数据库重置只能使用明确命名的目标命令。
- 新增 Web / Go API / RAG API 端口分别为 `15173` / `18080` / `18100`；真实模型 Worker 仅在配置完整时启动，测试 Mock 不得伪装为真实模型。

## 1. Think Before Coding

**Don't assume. Don't hide confusion. Surface tradeoffs.**

Before implementing:
- State your assumptions explicitly. If uncertain, ask.
- If multiple interpretations exist, present them - don't pick silently.
- If a simpler approach exists, say so. Push back when warranted.
- If something is unclear, stop. Name what's confusing. Ask.

## 2. Simplicity First

**Minimum code that solves the problem. Nothing speculative.**

- No features beyond what was asked.
- No abstractions for single-use code.
- No "flexibility" or "configurability" that wasn't requested.
- No error handling for impossible scenarios.
- If you write 200 lines and it could be 50, rewrite it.

Ask yourself: "Would a senior engineer say this is overcomplicated?" If yes, simplify.

## 3. Surgical Changes

**Touch only what you must. Clean up only your own mess.**

When editing existing code:
- Don't "improve" adjacent code, comments, or formatting.
- Don't refactor things that aren't broken.
- Match existing style, even if you'd do it differently.
- If you notice unrelated dead code, mention it - don't delete it.

When your changes create orphans:
- Remove imports/variables/functions that YOUR changes made unused.
- Don't remove pre-existing dead code unless asked.

The test: Every changed line should trace directly to the user's request.

## 4. Goal-Driven Execution

**Define success criteria. Loop until verified.**

Transform tasks into verifiable goals:
- "Add validation" → "Write tests for invalid inputs, then make them pass"
- "Fix the bug" → "Write a test that reproduces it, then make it pass"
- "Refactor X" → "Ensure tests pass before and after"

For multi-step tasks, state a brief plan:
```
1. [Step] → verify: [check]
2. [Step] → verify: [check]
3. [Step] → verify: [check]
```

Strong success criteria let you loop independently. Weak criteria ("make it work") require constant clarification.

---

---

**These guidelines are working if:** fewer unnecessary changes in diffs, fewer rewrites due to overcomplication, and clarifying questions come before implementation rather than after mistakes.

---

## Agent skills

### Issue tracker

工作项存放在本仓库的 GitHub Issues，skills 通过 `gh` CLI 读写。详见 `docs/agents/issue-tracker.md`。

### Triage labels

triage 流转使用 5 个默认标签（needs-triage / needs-info / ready-for-agent / ready-for-human / wontfix）。详见 `docs/agents/triage-labels.md`。

### Domain docs

单上下文：根目录 `CONTEXT.md` + `docs/adr/`。详见 `docs/agents/domain.md`。
