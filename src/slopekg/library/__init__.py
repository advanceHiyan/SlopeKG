"""边坡资料库：来源登记、候选快照、边坡身份、属性版本和人工采用。
从 slope_library_http → slope_library 阅读；source_catalog 只登记资料路径，
slope_identity 管主档，slope_attributes 管属性。manual 保留既有人工录入兼容。

包初始化只声明职责，不集中导出子模块，保留业务代码的按需依赖边界。
"""
