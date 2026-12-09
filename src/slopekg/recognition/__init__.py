"""识别共用接口：模型配置和资料选择、路线名称、正文/图片识别范围。
具体算法分别位于 DSHscan、basic_scan、document_scan、knowledge_scan、visual_scan。
本包不统一执行各路算法；总调度入口仍在包外 pipeline.py。

包初始化只声明职责，不集中导出子模块，保留业务代码的按需依赖边界。
"""
