# A股交易分析团队（13 Agent）实现计划

> 归档说明：本文档为立项时的实现计划原文归档，与 Cursor Plans 中的「交易分析团队系统」一致；实施状态见下方待办（均已完成）。  
> 原始需求提示词见 [PROMPT.md](./PROMPT.md)，使用说明见 [README.md](./README.md)。

## 概述

从零搭建 A 股交易分析团队：DeepSeek 驱动 13 Agent、主理人中转编排、五阶段流水线与四种工作模式；数据层以 akshare/东方财富为主并预留 NeoData 适配器；前端为苹果风简洁界面。

## 待办（归档时状态）

- [x] 项目骨架、PROMPT.md、.env.example、配置与数据模型
- [x] DataHub（akshare等）+ NeoData stub + DeepSeek 客户端
- [x] MessageBus + 13 Agent + 主理人编排 + 4 种模式
- [x] FastAPI 分析接口与 SSE 进度流
- [x] Vite React 苹果风 UI（流水线/报告/决策）
- [x] 联调验证与 README 启动说明

## 技术选型（已确认）

- **LLM**：DeepSeek（OpenAI 兼容 API，`base_url` + `DEEPSEEK_API_KEY`）
- **数据源**：`akshare` + 东方财富/新浪公开接口为主；`NeoData` 仅做可插拔适配器骨架（无 Key 时跳过）
- **后端**：Python 3.11+ / FastAPI / SSE 流式进度
- **前端**：Vite + React + TypeScript，苹果风浅色 UI（毛玻璃、大圆角、系统级排版）

## 架构总览

```mermaid
flowchart TB
  UI[Frontend_AppleUI] -->|HTTP_SSE| API[FastAPI]
  API --> Orch[Orchestrator_主理人]
  Orch --> Bus[MessageBus_唯一信道]
  Bus --> Agents[13_Agents]
  Orch --> DataHub[DataHub]
  DataHub --> AK[akshare_EastMoney_Sina]
  DataHub --> Neo[NeoDataAdapter_stub]
  Agents --> LLM[DeepSeekClient]
```

**铁律**：Agent 之间零直连；所有报告/论证只经主理人 `MessageBus` 中转后再分发给下一阶段。

## 目录结构

```
Agent_stock/
├── PROMPT.md                 # 保留原始需求提示词
├── PLAN.md                   # 本实现计划归档
├── README.md
├── .env.example
├── backend/
│   ├── requirements.txt
│   ├── app/
│   │   ├── main.py           # FastAPI 入口
│   │   ├── config.py
│   │   ├── models/           # 请求/报告/决策数据结构
│   │   ├── llm/deepseek.py
│   │   ├── data/             # DataHub + 各数据适配器
│   │   ├── agents/           # 13 个 Agent 定义与 system prompt
│   │   ├── bus/message_bus.py
│   │   ├── orchestrator/     # 主理人：模式路由 + 阶段编排
│   │   └── modes/            # full/quick/debate/risk 调度表
│   └── ...
└── frontend/
    ├── package.json
    └── src/                  # 分析页、流水线、报告面板
```

## 核心实现要点

### 1. 主理人编排（Orchestrator）

- 解析用户意图 → 选择模式（完整/快速/辩论/风险诊断），也可前端显式指定
- 按模式加载参与 Agent 列表与阶段图
- 每阶段：收集输入 → 经 Bus 投递 → 等待输出 → 汇总后再投递下一站
- P1：四路并行，**四份齐了才进 P2**
- P2：多头 → 空头（带多头论证）→ 研究主管（强制 BUY/SELL/HOLD）
- P3：交易员输出入场/目标/止损/仓位/R-R；**R-R &lt; 1:1 则 PASS**
- P4：三风险分析师并行 → 风险主管最终裁决（BUY/SELL/HOLD + 仓位）

### 2. 四种模式调度表

| 模式 | 参与者 | 阶段 |
|------|--------|------|
| 完整分析 | 12 人（不含主理人） | P1→P2→P3→P4 |
| 快速分析 | 技术+基本面+交易员 | P1(2人)→P3 |
| 辩论模式 | 多空+主管+交易员+三风险+风险主管 | P2→P3→P4（需已有数据报告） |
| 风险诊断 | 技术+情绪+交易员+三风险+风险主管 | 侧重风险，持仓场景 |

意图触发关键词按需求表做简单规则路由（如「快速看看」「风险大吗」）。

### 3. 数据层（A股）

`DataHub` 统一拉取并缓存：

- K 线 / 均线 / MACD / RSI / KDJ / 布林 / 量价（akshare）
- 财报指标：ROE、毛利率、负债率、成长、估值分位
- 新闻/公告/政策摘要（东方财富新闻接口）
- 资金：主力净流入、北向相关（akshare 资金流向）
- 预留：`neodata_adapter.py` 接口签名与配置项，无 Key 返回空并记录日志

### 4. Agent 与 LLM

- 每个 Agent：角色 system prompt（中文）+ 结构化输出 JSON schema（报告正文 + 结论字段）
- DeepSeek 客户端统一封装（温度、超时、重试）
- 无 Key / 调用失败时：返回明确错误事件到 SSE，不伪造决策

### 5. API

- `POST /api/analyze`：启动分析任务，返回 `task_id`
- `GET /api/analyze/{task_id}/stream`：SSE（阶段进度、Agent 状态、中间报告、最终决策）
- `GET /api/analyze/{task_id}`：完整结果快照
- `GET /api/health`

### 6. 前端（苹果风）

- 单页主流程：搜索框（代码/名称）+ 模式胶囊切换 + 一键分析
- 左侧/中部：五阶段流水线节点（进行中/完成/等待），Agent 卡片状态
- 右侧/下方：主理人中转时间线 + 各 Agent 报告折叠面板 + 最终决策卡（BUY/SELL/HOLD、仓位、价位、R-R）
- 视觉：浅灰底、白卡片、大圆角、细边框、SF 系字体栈（`-apple-system`）、克制动效（阶段推进、卡片淡入）
- 不堆仪表盘；首屏聚焦「标的 + 模式 + 分析」

### 7. 配置与文档

- `.env.example`：`DEEPSEEK_API_KEY`、`DEEPSEEK_BASE_URL`、可选 `NEODATA_*`
- `PROMPT.md`：完整保留用户原始提示词
- `README.md`：启动步骤（后端 uvicorn、前端 npm）

## 实现顺序

1. 骨架 + PROMPT + 配置 + 数据模型
2. DataHub + DeepSeek 客户端
3. MessageBus + 13 Agent + Orchestrator + 4 模式
4. FastAPI + SSE
5. React 苹果风 UI 对接 SSE
6. 本地联调说明（用样例股票代码如 `600519`）

## 范围边界

- 不做实盘下单、不做账户登录
- NeoData 仅适配器骨架，不伪造真实对接
- 辩论模式若无已有报告：API 要求传入已有 P1 报告或先跑快速/完整模式的数据快照
