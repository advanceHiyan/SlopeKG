# SlopeKG 公路边坡知识图谱 Demo

**开发状态（2026-11-11）：知联 Knowledge 与多模态视读 Visual 暂时归档。** 保留现有代码、入口和历史记录，非必要不继续开发、调参或发起模型回归。后续开发重点为智能识别、整读 Document、基读 Basic 和边坡资料库。下文两条归档路线的命令及技术说明保留供历史查询，不代表仍在持续开发；必要兼容修复应限定范围，恢复专项开发须明确提出。

技术改进与验证记录见[内部优化记录](docs/内部优化记录_20260920.md)。项目计划、台账、沟通资料及月报仅在本地保存。

Git 仓库保留源码、测试和技术说明。`output/`、`outputs/` 下的 OCR 图片、解析中间数据、生成图谱、离线展示及交付归档不随 Git 上传；请使用本地原始资料运行下述流水线生成。移除 Git 跟踪不会删除本地已有成果。

旧任务的重复 SDK 事件包装可用 `python scripts/compact_sdk_results.py <任务目录>/control/sdk_result.json` 预览，确认后加 `--apply`；仅在任务已结束且逐条核对事件日志完全一致时精简，原始 `events.jsonl` 和最终回复保留。

三条识别路线统一简称：**基读 Basic**（`basic`，本地规则解析）、**知联 Knowledge**（`knowledge`，全文对象关联）、**视读 Visual**（`visual`，原页图像识别）。类和函数入口、兼容名称见[识别路线与代码分层](docs/识别路线与代码分层.md)。`legacy`与`multimodal`分别保留为`basic`与`visual`的兼容别名；不重写历史结果或缓存。

实验第四路 **整读 Document**（`document`）从原页与带坐标文字恢复完整段落、表格，再全文建立可重合资料组。v0.2按组提取后立即回原页复核，最后用紧凑索引检查跨组关系；结构有缺口才做受限修复。入口为[整读工作台](web/document-recognition.html)，CLI为`--recognizer document --pdf <PDF路径> --model-profile config/models/deepseek-knowledge.json`；可用`--document-settings <JSON路径>`配置容量。结果保存到`output/demo/document-recognition/`，`report.html`展示原图、恢复内容、分区、候选和完整调用记录。当前是短文档实验版，容量不足明确保留待处理项；不自动进入正式图谱。

视读 Visual 入口：`--recognizer visual --pdf <PDF路径> --model-profile config/models/deepseek.json`。默认`--recognizer basic`仅运行本地基读；旧文字deep已于2026-10-25删除。视读先识别版面和语义切分，再按区域细读、放大、核验和查漏；结果独立保存，暂不自动写入正式图谱。[方案、运行方式和执行对照](docs/多模态识别流程方案与执行.md)说明OCR协作、模型切换、预算和当前验收边界。增加`--prepare-only`可只在本地准备清单，不调用模型。

网页入口为[PDF识别工作台](web/pdf-ingestion.html)：选择已配置模型和资料目录内的PDF，可先做本地准备，再显式启动多模态识别；本地basic/OCR保留在独立操作区。结果支持状态筛选、分页、原文证据和PDF页码定位。自动核验通过仍需人工确认，不表示人工准确率或召回率。[识别路线与代码分层](docs/识别路线与代码分层.md)说明模块职责、独立复读、内容查漏和扩展方式。

[识别调试工作台](web/recognition-debug.html)逐步展示三条路线已保存的页面、OCR原文、表格、分块、对象归属、知识重组、校验及最终候选。支持页码与全文搜索、原页坐标定位、异常筛选、完整记录下载及当前页快照对照。大模型调用单独展示完整system/prompt、实际请求参数与图片、供应商原始回复、校验前后结果及失败原因。新建调试任务默认开启`record_model_inputs`，记录保存在对应路线的`inputs/`、`exchanges/`和`debug-trace.json`；不包含鉴权请求头。读取和下载不调用模型，历史未保存的原始请求/响应会标为缺失，缓存查找重建的输入也会明确标注。页面仅接入当前生产记录及具名开放样例，不扫描评测目录。

桌面启动器默认使用8766端口，会比对实际加载的后端代码及识别记录/数据集/历史接口；空闲旧服务会重载，正在运行的识别、规则或数据集任务不会被强制停止。调试页提示后端缺少接口时，重新打开桌面入口即可触发版本检查。

调试页的“数据集与测试点”支持四份已开放资料的21个检查点、选测部分点、保存当前资料为自定义数据集，以及检查已有预测或在隔离目录重新识别后检查。测试定义与答案不进入识别请求；自动字段条件、绑定原预测的历史结论、本地人工复核分别记录。网页知联/视读任务开启完整留痕后自动存历史，基读或其他已有记录可手动保存。历史冻结在`output/demo/debug-history/`，含原件、模型输入输出、中间结果、配置、检查点和校验哈希；支持独立链接重开、备注/标签、追加复核、ZIP导出、两次测试对照，以及重选未匹配/待复核或本地判为不通过的点。旧数据集定义和旧备注不覆盖；没有保存的历史原文仍标明缺失。

本项目是公路边坡多源多模态知识图谱的第一版工程 Demo。生产流水线不依赖人工种子，当前已实现：

- 全页自适应 PDF 解析 sidecar：documents/pages/text_blocks/tables/ocr_tasks；按页选择原生版面、表格抽取、整页 OCR 或图纸标题栏 OCR。
- OCR 队列：扫描页/图纸页可渲染为图片；PaddleOCR 可用时自动识别，不可用时标记为待处理。
- 边坡中心图谱：当前资料对应62处边坡，并区分灾害体、灾害类型、防护工程实例、稳定性分析和证据。
- 数据完整性：按边坡列出已有资料和缺失项。
- 后端 API：安全上传PDF、后台运行流水线、查询真实进度，以及读取图谱、Schema、边坡档案、完整性和预留接口状态。
- 多模态资产层：数据契约、STAC式资产清单、SHA-256校验、PDF视觉资产溯源和元数据质量报告；缺少原始空间数据时不生成伪分析结果。
- 多页面前端：总览、PDF解析、边坡档案、关系图谱、数据与接口、规则查阅与手工试算。

## 环境

内网模型的示例配置保存在 [config/model-examples](config/model-examples/)。需要使用时，将对应的 JSON 文件复制到 `config/models/`，保留文件名，再把 `base_url` 和 `credential_endpoint` 改成相同的实际服务地址。密钥保存在配置指定的 `.secrets/` 文件中。Git 会忽略本机的 `config/models/roadsdata-*.json` 和密钥文件。直接使用官方 DeepSeek 图文识别无需复制这些示例。

Conda:

```bash
conda env create -f environment.yml
conda activate slopekg
```

Windows / PowerShell 建议先切 UTF-8：

```powershell
$OutputEncoding = [Console]::OutputEncoding = [Text.UTF8Encoding]::new()
```

或 pip:

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

当前 Demo 不强制依赖云 OCR。未安装 PaddleOCR 时，OCR 页会渲染并进入 `engine_missing` 状态；安装 PaddleOCR 后再次运行流水线即可尝试本地识别。OCR/Paddle 运行缓存会写入 `output/demo/cache/`，避免污染用户目录。

## 运行流水线

知联 Knowledge：`/web/knowledge-recognition.html`。先发现全文对象，再关联非连续分块，重组为带原文证据的对象事实和关系；与基读 Basic、视读 Visual 分别运行和保存结果。v3复用基读表格及已有OCR，聚齐证据后合批重组对象档案；默认总调用上限64、仅有限歧义复核，原文对齐与模型复核分开计数。图形未读页单独列出。使用方式与边界见[识别路线与代码分层](docs/识别路线与代码分层.md)。

### 会昌监测样例

已有会昌原始资料时，运行 `python scripts/import_huichang_monitoring.py` 导入首轮八份表。然后启动或重启本地服务，从“数据与接口”进入“会昌监测历史回放”，或打开 `/web/monitoring.html`。

样例保留原始时间、数值、工作表、行号和校验和，支持日期回放、分量选择、原表下载及离线报告。默认回放2026-05-25至2026-09-01；无记录日不插值，零值原样保留。单位、分量含义、日累计基准和逐设备归属仍需确认。详见[会昌监测接入说明](docs/会昌监测样例接入说明.md)。

重复导出同名且内容相同的监测报告会复用已有文件；内容变化时保留旧文件并另存编号版本。

### 历史巡查检索

运行 `python scripts/import_inspection_history.py` 导入本批原始巡查表，从“数据与接口→历史巡查检索”打开 `/web/inspection-history.html`。2022年边坡与桥梁记录分开保存，可按日期、桩号、方向、桥名和病害原文检索，保留其他原始列及单元格位置，支持校验后的原表下载。

历史层不推测路线或对应边坡，不替代 `/api/inspections` 的近期巡检，也不进入当前风险计算。导入失败保留已发布版本；原表变化后需重导入，派生数据损坏会明确拒读。

### 全流程功能核查

`python scripts/check_workflow.py --isolated` 会用临时本机端口核对当前已发布成果，不启动目录监听、PDF重解析、OCR或模型。也可用 `--base-url http://127.0.0.1:8766` 检查已运行的服务。

加上 `--exports` 验证图谱和监测两类报告的生成与下载，测试报告使用独立名称，不覆盖已有文件。用 `--output 路径.json` 保存检查记录。检查失败退出码为1；缺少数据或未开启导出显示 `waiting`，整体显示 `partial`，不会冒充验收通过。这是功能和版本一致性检查，不代表抽取准确率、预测效果或工程风险验收。详见[全流程核查与下一步](docs/全流程核查与下一步.md)。

### 会昌原值基线实验

运行`python scripts/evaluate_huichang_baseline.py`，从“数据与接口→会昌原值基线实验”打开`/web/monitoring-baseline.html`。仅选择已接入的地表位移与裂缝两表，在相同历史目标上比较保持值和固定7日变化，不随机划分、不插值、不删零或跳变。

需要离线报告时加`--html output/demo/share/会昌原值基线实验.html`。来源或代码版本变化时需重跑。未知单位不阻止原值数值对照，但结果不能解释为物理速率、风险事件、概率或在线效果。完整能力与条件见[整体能力与数据条件](docs/整体能力与数据条件.md)。

```bash
python scripts/run_pipeline.py --ocr-pages 3
```

输出位于：

```text
output/demo/parsed/
output/demo/graph/
output/demo/assets/
output/demo/web/data/demo_graph.json
output/demo/schema.json
output/demo/completeness.json
output/demo/interfaces.json
output/demo/evaluation.json
output/demo/extracted/
output/demo/multimodal/
```

现有PDF视觉资产可先建立统一清单；如果以后取得无人机影像、GeoTIFF、LAS/LAZ或三维模型，可把目录作为参数追加扫描：

```bash
python scripts/build_multimodal_catalog.py
python scripts/build_multimodal_catalog.py data/multimodal D:/external/sample_assets
```

空间文件旁可放置同名的`.asset.json`元数据，例如`S01.laz.asset.json`，填写`slope_id`、`crs`、`bbox`、`acquisition_time`和`acquisition_event_id`。缺少这些字段时，质量报告只标记为待补，不会自动猜测。

PDF主流程和本地缓存重建现在会自动刷新图片目录，并将校验通过的图片接入图谱的“来源文档—图片—来源页”关系。文件不存在、图片损坏、校验和不一致、无效页码、无效文档/边坡编号或重复资产ID都会写入质量报告，有错误的资产不进入图谱。单个元数据文件损坏不会中断其他资产的盘点。

从“数据与接口”进入“图片资料”，或打开 `/web/assets.html`，可按文档、PDF页码、图片类型及核对状态筛选并查看原图和来源PDF。图片关联到文档不代表已经确认其边坡归属。即使元数据提供了`slope_id`，也只有明确记录`slope_review_status: "approved"`且编号有效时才建立边坡关系；程序不会自动填写这一审核状态。

文字识别保留原始文本框，对紧邻、居中且较短的中文换行标签额外生成可追溯的拼接候选；图纸标题栏保留完整底部区域。当前固定对照集为11页、55项，覆盖9份PDF，其中新增3页为AI原页核对样本，尚未经独立人工复核。此结果只用于内部回归，不代表全库准确率或风险判断效果。

## 启动前后端 Demo

本机桌面双击 **SlopeKG 一键启动**，会在后台启动服务，等待就绪后自动打开默认浏览器；服务已运行时直接打开页面。也可以运行：

```powershell
.\scripts\open_demo.ps1
```

后台启动日志位于 `output/demo/launcher.stdout.log` 和 `output/demo/launcher.stderr.log`。关闭浏览器后服务仍在后台运行，重启电脑后再次双击即可。

一键启动：

```powershell
.\scripts\start_demo.ps1
```

或者双击/命令行运行：

```bat
start_demo.bat
```

后端会同时托管前端页面，默认访问：

```text
http://127.0.0.1:8766/web/index.html
```

PDF上传、解析与提取任务页面：

```text
http://127.0.0.1:8766/web/pdf-ingestion.html
```

如果希望启动前先跑一次解析流水线：

```powershell
.\scripts\start_demo.ps1 -RunPipeline
```

`-RunPipeline` 默认只做基础解析和图谱更新，不跑 OCR。需要OCR时显式指定页数，例如：

```powershell
.\scripts\start_demo.ps1 -RunPipeline -OcrPages 10
```

OCR设备、并发渲染数和推理批量可显式配置：

```powershell
.\scripts\start_demo.ps1 -RunPipeline -OcrPages 10 -OcrDevice auto -OcrWorkers 4 -OcrBatchSize 0
```

`auto`采用GPU优先、CPU优雅降级的硬件自适应策略：PaddlePaddle支持CUDA且检测到GPU时选择GPU，否则选择CPU；批量值为0时使用CPU 1页/GPU 4页。并发参数用于PDF页面渲染，单GPU通过批量推理提高吞吐，避免同时加载多个模型副本。

新机器可运行下面的脚本自动选择OCR运行后端；有NVIDIA GPU时安装GPU版，没有时安装CPU版：

```powershell
.\scripts\setup_ocr_backend.ps1 -Backend auto
```

OCR初始化或首次下载模型时可能显示多个进度条，这是同一次解析任务的不同模型阶段，不表示服务启动了多次。服务自身有端口单实例检查，重复执行启动命令只会返回现有地址。

服务运行期间会自动监听 `data/rawPDF`。不要在前端解析任务尚未结束时同时运行 `scripts/run_pipeline.py`；程序已增加跨进程任务锁，检测到并发解析时会直接提示已有任务及其进程号，避免两个任务同时写入结果文件。

也可以手动启动：

```bash
python scripts/serve_demo.py --port 8765
```

访问：

```text
http://127.0.0.1:8765/web/index.html
```

## API

```text
GET  /api/status
GET  /api/documents
POST /api/documents/upload
POST /api/pipeline/jobs
GET  /api/pipeline/jobs/{job_id}
GET  /api/pipeline/jobs/latest
GET  /api/recognition/profiles
GET  /api/recognition/documents
GET  /api/recognition?status=pending&offset=0&limit=50
GET  /api/graph
GET  /api/schema
GET  /api/attribute-dictionary
GET  /api/slopes
GET  /api/slopes/{slope_id}
GET  /api/manual/schema
GET  /api/manual/slopes/{slope_id}
POST /api/manual/slopes/{slope_id}
DELETE /api/manual/slopes/{slope_id}
POST /api/manual/rules
DELETE /api/manual/rules/{rule_id}
GET  /api/completeness
GET  /api/completeness/{slope_id}
GET  /api/interfaces
GET  /api/multimodal/schema
GET  /api/multimodal/assets
GET  /api/multimodal/quality
GET  /api/evaluation
GET  /api/extracted/slopes
GET  /api/assertions
GET  /api/professional/slopes
GET  /api/professional/field?slope_id={slope_id}
GET  /api/monitoring/catalog
GET  /api/monitoring/observations
GET  /api/monitoring/replay
GET  /api/monitoring/graph
GET  /api/monitoring/baseline
GET  /api/monitoring/source?series_id={series_id}
GET  /api/inspections/history
GET  /api/inspections/history/catalog
GET  /api/inspections/history/source
POST /api/export/standalone
POST /api/export/monitoring
GET  /api/professional/rules
POST /api/professional/trial
GET  /api/parsed/documents
GET  /api/parsed/pages
GET  /api/parsed/text_blocks
GET  /api/parsed/tables
GET  /api/parsed/ocr_tasks
GET  /api/parsed/ocr_results
POST /api/pipeline/run
```

以下接口已预留但尚未连接真实数据源：

```text
GET  /api/environment/latest
GET  /api/maintenance/events
GET  /api/inspections
GET  /api/exposure
```

预留查询接口返回空数组只表示“数据源尚未接入”，不表示现场不存在相应数据。人工补录保存在独立数据层，PDF 重解析时仍可保留。从「专业工作台 → 规则库」可查阅原文、手工试算、选择边坡做专业分析。启动分析或重算会向设置中选定的图像与工具模型发送本坡相关资料和规则，按量计费。报告独立保存在 `output/demo/professional-analysis/reports.sqlite3`，可在同页复查原页、计算记录，添加复核意见或删除单份报告。分析不会改写档案，不生成跨体系整坡总等级。

`POST /api/pipeline/run` 示例：

```json
{
  "ocr_pages": 3,
  "force_ocr": false,
  "ocr_device": "auto",
  "ocr_workers": 4,
  "ocr_batch_size": 0
}
```

## 测试与代码分工

在已安装项目依赖的 Python 环境中运行：

```powershell
python scripts/run_tests.py
python scripts/run_tests.py --suite integration
python scripts/run_tests.py --suite all
```

默认只运行使用临时目录和匿名样例的单元测试，不需要原始 PDF、生成成果或 API 密钥。集成测试验证本地资料的抽取与图谱回归，需要先生成 `output/demo/parsed/` 下的解析数据；缺少输入时会明确报错。私有资料及生成数据仍保留在本地。

`identity.py` 统一桩号、路线与稳定标识；`jobs.py` 管理后台任务和 PDF 目录监听；`queries.py` 负责读取成果及合并人工修订；`server.py` 按业务分组处理 HTTP 路由。图谱构建按地质、防护、稳定性和观测分别组装。

## OCR

默认 OCR 方案是 PaddleOCR：

- 扫描规范 PDF。
- 图纸标题栏。
- 图片表格。
- 工程图纸文字标注。

小规模本地 OCR 不需要调用付费大模型；但 PaddleOCR/PaddlePaddle 本身需要安装本地依赖，并且首次运行会下载本地模型。本机 `slopekg` 环境已安装 PaddleOCR 3.7 / PaddlePaddle GPU 3.3，PP-OCRv6检测和识别模型已在RTX 4060上通过实测。Demo 会保留渲染截图、失败任务和错误信息，不阻塞原生文本与图谱生成。后续工程化建议优先：

- 安装与当前平台兼容的 `paddlepaddle-gpu` 后使用 `-OcrDevice gpu`；
- 保留 RapidOCR/ONNXRuntime 作为CPU轻量OCR fallback；
- 对扫描页、图纸标题栏按收益排序，不对所有PDF页面无差别OCR。

## 模型识别

旧文字deep已删除，包括其网页按钮、命令行、候选接口及导出选项；旧参数会报错。删除依据与历史记录边界见[移除说明](docs/旧文字deep移除说明.md)。

基础流程使用本地文字提取、表格、按需OCR和规则抽取，不调用外部模型。需要直接识读原图时，显式选择多模态路线：

```powershell
python scripts/run_pipeline.py --recognizer visual --pdf "data/rawPDF/资料.pdf" --model-profile config/models/deepseek.json --prepare-only
```

`--prepare-only`只做本地准备；正式模型识别需去掉该参数。多模态候选独立保存，不自动写入正式图谱。DeepSeek等模型配置继续保留。

`--reuse-parsed`只复用与当前原文件一致的基础解析缓存。离线导出支持basic/active；缓存重建只重建basic，不读取旧deep候选。原始资料和历史识别结果保留。

规范规则抽取的独立模型接口不属于已删除的PDF文字deep；仍使用项目专用密钥和端点限制。

## 当前数据说明

当前图谱主体是“自动发现 `data/rawPDF/` 下全部PDF + 全页自适应解析 + 规则字段抽取 + 自动构图；多模态识别另行显式运行”。人工复核可以纠错，但不是运行前置条件。自动化层包括：

- 截至2026年9月20日，现有9份PDF、651页逐页分类与策略路由（资料量随 `data/rawPDF/` 中文件增减而变化；该资料规模不代表9月新增量）。
- 带页面坐标的文本块和表格 sidecar。
- OCR 任务队列。
- 边坡清单、坐标、治理方案、安全系数、几何与岩性地层候选抽取。
- 回归检查、字段覆盖率和证据一致性检查。
- 图谱生成和存储。
- Schema、完整性报告和接口注册表。
- 前端触发流水线。

当前不具备正式风险评估条件。下一步应继续抽取坡高、坡度、结构面等静态字段，并接入巡检、养护、监测、近期环境和暴露对象数据，最后由交通部研究院确认风险规则和审核流程。
