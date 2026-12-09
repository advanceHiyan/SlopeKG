"""SlopeKG 后端：资料识别、边坡资料库与证据驱动的风险研判。

核心阅读顺序：
  server.py / jobs.py：网页请求与后台任务；pipeline.py：分发五条识别路线。
  DSHscan/：智能识别；document_scan/：整读。
  basic_scan/：当前基读、解析、OCR、规则抽取及来源冲突审计。
  recognition/：识别共用的模型选择、路线名称和资料范围。
  library/：资料身份与路径、来源候选、边坡主档及人工采用。
  assessment/：当前页面的资料与规则研判、规则库、受控计算。
  standard_assessment/：仍在使用的共享存储和历史国标评估能力。
  graph/：图谱、Schema、资产归属建议和离线导出。
  monitoring/：监测历史、原值基线和巡查检索。
  engineering/：既有工程计算、观测和风险筛查。
  models/：模型配置、公共传输与输出上限。
  core/：存储、身份、依赖、流水线锁与源码版本。
  debug/：调试工作台、开放数据集、测试点和冻结历史。
  evaluation/：质量、事实对照、隔离协议与功能核查。
  knowledge_scan/、visual_scan/：知联与视读的既有实现，暂停专项开发。

目录关系：web/ 保存静态页面，scripts/ 保存显式运行入口，config/ 保存模型
与路线配置，data/ 与 output/ 含业务数据；路径定义及保留边界见 config.py。
退出执行链的旧代码集中放在项目根 retired-code/，不加入 Python 导入路径。
知联/视读暂停开发但保留现有入口和历史读取，不能等同于可删除的死代码。

run_id（一次执行）、资料编号/指纹（来源版本）和边坡编号是不同身份；
识别候选、人工采用、研判候选及人工复核也是不同状态，不能互相替代。
本文件只声明包信息，不在导入时启动服务、加载模型或读取业务数据库。
"""

__all__ = ["__version__"]

__version__ = "0.2.0"
