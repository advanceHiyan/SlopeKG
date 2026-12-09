"""基读：本地 PDF 解析、OCR、规则抽取和来源冲突审计。
从 basic_pipeline → legacy_pipeline 阅读；后者仍是当前实现，并非废弃文件。
source_candidates/source_conflicts 是抽取审计，不是资料库主档。

包初始化只声明职责，不集中导出子模块，保留业务代码的按需依赖边界。
"""
