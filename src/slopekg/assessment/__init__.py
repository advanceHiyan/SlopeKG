"""当前风险研判：冻结资料和规则、受控 Agent、确定性计算及人工复核。
从 hybrid_assessment_http → hybrid_assessment 阅读；assessment_agent 执行模型
研判，assessment_calculations/assessment_conditions 管计算与工况，规则库和规则抽取保留来源证据。
共享持久化与契约仍依赖 standard_assessment；候选不等于专业签认。

包初始化只声明职责，不集中导出子模块，保留业务代码的按需依赖边界。
"""
