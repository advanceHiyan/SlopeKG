"""国标评估与共享的证据存储、版本契约。

service/workflow/rules 负责既有 GB/T 40112 有限试验流程；workspace_* 和
工作台负责已核对资料评估。contract/store 仍被
当前 hybrid_assessment 使用，不能将整个目录视为废弃代码。
http/workspace_http 是请求适配，debug_flow/debug_http 只读既有评估记录；
knowledge_bridge/adapters 转换既有知识输入。当前页面研判从包外的
assessment/hybrid_assessment.py 开始阅读。本文件保留服务导出以兼容现有调用者。
"""

from .service import StandardAssessmentService

__all__ = ["StandardAssessmentService"]
