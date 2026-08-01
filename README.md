# A股交易分析团队（13 Agent）

DeepSeek 驱动的多 Agent 交易分析系统：主理人中转编排、五阶段流水线、四种工作模式。核心原则——**不让单一视角主导决策**，多空对撞、激进/保守交叉验证。

> 原始需求提示词见 [PROMPT.md](./PROMPT.md)；实现计划归档见 [PLAN.md](./PLAN.md)

## 架构

- **主理人**：不做分析，只调度、中转、编排报告（Agent 之间严禁直连）
- **P1** 数据收集（并行）：技术 / 基本面 / 新闻 / 情绪
- **P2** 串行辩论：多头 → 空头 → 研究主管（强制 BUY/SELL/HOLD）
- **P3** 交易员：入场/目标/止损/仓位/R-R（低于 1:1 则 PASS）
- **P4** 风险：激进 / 保守 / 中性（并行）→ 风险主管最终裁决

### 四种模式

| 模式 | 触发示例 | 人数 |
|------|----------|------|
| 完整分析 | 「帮我分析X」「该不该买」 | 12 |
| 快速分析 | 「快速看看X」「简单分析」 | 3 |
| 辩论模式 | 已有数据，只要决策 | 8 |
| 风险诊断 | 「风险大吗」/持仓风控 | 8 |

## 技术栈

- 后端：Python FastAPI + SSE + akshare（NeoData 可插拔，无 Key 跳过）
- LLM：DeepSeek（OpenAI 兼容）
- 前端：Vite + React + TypeScript（苹果风浅色 UI）

## 快速开始

### 1. 配置环境变量

```bash
copy .env.example .env
```

编辑 `.env`，填入：

```
DEEPSEEK_API_KEY=你的DeepSeek密钥
DEEPSEEK_BASE_URL=https://api.deepseek.com
DEEPSEEK_MODEL=deepseek-chat
```

### 2. 启动后端

```bash
cd backend
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
# 在项目根目录放 .env，或把 .env 复制到 backend/
copy ..\.env .env
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

健康检查：http://127.0.0.1:8000/api/health

### 3. 启动前端

```bash
cd frontend
npm install
npm run dev
```

打开：http://127.0.0.1:5173

## 功能特性

- **智能分析**：13 Agent 协作，五阶段流水线，四种模式
- **名称输入**：支持股票代码或名称（如「茅台」自动解析为 600519）
- **智能选股**：动量/价值/资金流/均衡四种策略，多维打分排序
- **持仓管理**：记录成本价、股数，一键风险诊断
- **历史沉淀**：自动记录每次分析与交易决策

## API 摘要

- `POST /api/analyze` — 启动分析，返回 `task_id`
- `GET /api/analyze/{task_id}/stream` — SSE 进度流
- `GET /api/analyze/{task_id}` — 结果快照
- `GET /api/resolve?q=茅台` — 名称解析为代码
- `GET /api/search?q=关键词` — 联想搜索
- `GET /api/screen?strategy=momentum&limit=20` — 选股
- `GET/POST/DELETE /api/positions` — 持仓管理
- `GET/POST/DELETE /api/history` — 历史记录
- `GET /api/modes` — 模式列表
- `GET /api/health` — 健康检查

## 数据源说明

- 主数据：akshare（行情、K线、财务、新闻公告、资金流向、北向资金）
- 可选：NeoData（配置 `NEODATA_API_KEY` + `NEODATA_BASE_URL` 后启用）

## 免责声明

本系统仅供研究与学习，不构成任何投资建议。A股有风险，决策需自行负责。
