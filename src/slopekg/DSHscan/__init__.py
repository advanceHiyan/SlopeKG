"""智能识别与受控模型会话。

从 service.py（页面请求适配）进入 pipeline.py（资料准备、执行、交付校验）。
models/prompts.py 定义实际提示；gateway.py 转发请求；files.py 管理图片附件；
trace.py 读取过程记录；review.py 保存候选更正；cache.py 回收 SDK 临时产物。
settings.py 管理本次执行设置，不决定原文语义。
Node SDK 与阅读工具位于 scripts/agent_sdk/。

调用链：web/agent-recognition.js → server/jobs → slopekg.pipeline → service
→ pipeline → scripts/agent_sdk/run.mjs；上层 slopekg.pipeline 处理入库。
默认产物位于 output/demo/agent-recognition/runs/<run_id>/：
  workspace/inputs：选页图与辅助文字；归档后由 page_cache 核验并释放可重绘页图。
  workspace/manifest.json 保存输入指纹；control/released-pages.json 记录重绘范围。
  workspace/outputs：对象、事实、覆盖、图片位置和报告。
  workspace/scratch：阅读进度与临时笔记；control：协议、冻结源码及回执。
cache 仅回收受管理的 SDK 临时目录，不能替代任务删除和引用保护。

本包由原 agent_*.py 迁入；HTTP 路由和历史任务目录仍沿用原名。

本包不集中导入子模块，避免 service 与 pipeline 的按需依赖形成初始化循环。
"""
