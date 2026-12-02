# knowledge_collect · 大模型驱动的个人知识采集

粘贴链接或描述一个主题，系统自动抓取网页（真实浏览器指纹，可走本地代理），保留**原文 Markdown + 本地化图片 + HTML 快照**，由大模型生成**总结笔记**，并参考已有目录树**自动归类**到个人知识库目录（默认 `~/docs/知识/`）。已采集内容可手动或按周期更新，内容变化才重新总结，旧版本可对比、可回滚。

## 功能一览

| 能力 | 说明 |
| --- | --- |
| Agent-Native 全工具化采集 | 粘贴单个/多行链接、「链接 + 要求」或研究主题，12 个原子工具（`web_search`/`fetch_url`/`browser_interact`/`extract_content`/`run_python_transform`/`check_unchanged`/`mark_unchanged`/`localize_images`/`merge_sources`/`get_category_tree`/`summarize_sources`/`save_document`）交由大模型按提示词自主编排 |
| 诚实提取与模型自写转换 | `extract_content` 明确标注能力边界与结构诊断，支持 `format="inspect"` 探查 JSON 骨架/原始切片；结构不适配时由模型自写 Python 脚本在隔离沙箱中转换成干净的 Markdown |
| 最小权限与纵深隔离 | 主容器**仅挂载**知识库目录（默认 `~/docs/知识`，上级其他目录物理不可见）、启用 `no-new-privileges:true`、`/cache/camoufox` 默认只读 `:ro`、默认不挂载宿主机 `/tmp/.X11-unix`（`KC_ENABLE_X11=0` 按需开启）；抓取层全链路 SSRF 防护（拦截回环/私网/容器内网/302 内网跳转及浏览器子请求）；模型生成的 Python 脚本运行在同镜像无卷只读断网 sidecar（`transform-runner`，`internal: true` 纯内网） |
| 浏览器渲染与验证 | `curl_cffi` 抓取 HTTP 响应，需要浏览器渲染时使用 Camoufox。同一会话支持截图识别、选图、顺序点选、文字／算式输入、滑块／旋转路径拖动、长按和环境检测等待，需要采集模型支持图片输入。鼠标移动启用 Camoufox 原生拟真，点击、拖动、输入和滚动补充操作节奏。连续 3 轮提交失败后按设置转人工窗口，人工窗口可在「设置 → 抓取」为手动任务开启 |
| 提示词优化与热编排 | 编辑器内一键「AI 优化」流式对比；前端「设置 → 提示词模板」可直接热改 `research_agent` 编排规则 |
| 自动归类 | 模型调用 `get_category_tree` 参考 `知识/` 现有目录树，优先复用已有目录，必要时新建多级子目录；可在知识库中拖拽移动 |
| 更新与版本 | 模型通过 `check_unchanged` 比对规范化内容哈希，未变化即调用 `mark_unchanged` 跳过总结；每个版本完整快照，前端 diff 对比与一键回滚 |
| 周期调度 | 每小时 / 每 6 小时 / 每天 / 每周 / 自定义间隔或 Cron |
| 实时进度 | SSE 推送任务阶段、进度与日志；完成通知可直接跳转文档 |
| Git 同步（可选） | 当知识库根目录自身处于 Git 仓库内时，只 `add`/`commit` 本次写入的路径，绝不提交其他改动，不 push |

## 快速开始

### 方式一：Docker 一键部署（推荐）

```bash
./scripts/docker.sh                # 一键初始化、自动适配本机环境、构建并启动，访问 http://127.0.0.1:8600
./scripts/docker.sh doctor         # 一键诊断健康状态、Camoufox、知识库/Git、LLM 与代理连通性
./scripts/docker.sh rebuild        # 代码更新后重新构建并重启（加 --prefetch-camoufox 可打自包含镜像）
./scripts/docker.sh logs           # 查看实时日志
./scripts/docker.sh stop / down    # 停止 / 移除容器（宿主机数据与知识库均持久化保留）
```

> 说明：通用部署可直接修改 `.env`（参考 `.env.example`）后运行 `docker compose up -d`；`scripts/docker.sh` 会在需要时生成本地 `docker-compose.override.yml`（复用 `backend/data` 与 `~/.cache/camoufox`，按需桥接本机 LLM 容器与宿主代理，可选透传 X11 人工验证弹窗，并启动无卷断网 sidecar `transform-runner`），且不修改宿主机 `backend/config.yaml`，可随时切回 `./scripts/dev.sh`。

### 方式二：本机直接运行

```bash
./scripts/setup.sh                 # 初始化依赖与 Camoufox 内核，生成 backend/config.yaml
vi backend/config.yaml             # 填写 LLM 地址与 api_key（也可稍后在「设置」页修改）
./scripts/dev.sh                   # 开发：前端 http://127.0.0.1:5173 ，后端 http://127.0.0.1:8600/docs
./scripts/start.sh                 # 生产：构建前端并由后端托管，访问 http://127.0.0.1:8600
```

任意页面按 `Ctrl/⌘ + K` 打开命令面板：粘贴链接回车即采集；输入文字则作为研究主题，或搜索已有文档。

## 知识库文件布局

```text
~/docs/知识/
├── 技术/大数据/Flink/
│   └── Apache Flink 2.0.0 实时数据处理新纪元/      # 链接采集
│       ├── Apache Flink 2.0.0 实时数据处理新纪元.md  # 总结（YAML front matter：来源、哈希、版本、标签）
│       ├── 原文.md                                   # 完整正文 Markdown，图片为本地相对路径
│       ├── 原文.html                                 # HTML 快照
│       └── assets/                                   # 本地化图片
└── 技术/AI/Agent/
    └── 2026 年主流 Agent 框架对比/                    # 提示词采集
        ├── 2026 年主流 Agent 框架对比.md              # 综合总结（[n] 引用）
        └── sources/01-xxx/{原文.md, 原文.html, assets/}
```

版本快照存于 `backend/data/history/<文档ID>/v<N>/`，不污染知识库。

## 架构

```text
backend/app/
├── api/          路由层（REST + SSE），只依赖 services
├── services/     应用层：统一智能体采集、网页抓取辅助、文档、任务管理、设置、总览
├── jobs/         异步任务队列（并发/去重/取消/重启恢复）+ APScheduler 调度
├── fetcher/      抓取层：curl_cffi 指纹 HTTP、Camoufox 浏览器、反爬判定与人工验证、域名限速
├── extractor/    trafilatura 正文提取（多 article 保留与分页线索识别）、图片本地化、内容哈希
├── llm/          OpenAI 兼容客户端（重试预算）、工具调用 Agent、提示词模板（prompts/*.md）
├── search/       五源免 Key 搜索
├── storage/      路径规划/原子写入、目录树、版本快照、Git 选择性提交
├── db/           SQLAlchemy 异步 ORM（SQLite WAL + FTS5 trigram 全文检索）
└── core/         静态配置、运行时设置、依赖容器（设置热重建）、事件总线、代理解析
frontend/src/     Vue 3 + Vite 5 + Naive UI：总览 / 采集任务 / 知识库 / 运行记录 / 设置
```

`fetcher / extractor / llm / search / storage` 之间互不依赖，通过 `core/container.py` 组装注入；域名画像等持久化通过协议（`DomainProfileStore`）由 DB 层实现。

## 配置

- `backend/config.yaml`：启动级配置（监听地址、知识库根目录、数据目录、首次启动默认值）。
- 运行时配置（LLM、各角色模型、代理、抓取、Agent、Git、提示词模板）保存在数据库，于前端「设置」页修改后**立即生效**。
- 代理：默认 `http://127.0.0.1:10808`；本机/内网地址始终直连，可配置直连名单（支持 `*.cn` 通配）。

## 测试

```bash
cd backend && .venv/bin/pytest -q          # 单元 + 集成测试（本地 HTTP 服务器 + Fake LLM）
cd frontend && pnpm build                  # 类型检查 + 构建
```

## 许可证

本项目基于 [MIT](LICENSE) 许可证开源。
