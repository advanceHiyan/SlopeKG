"""Fixed output boundaries and source-bound conditions for project rules.

The model interprets observations; this module checks completeness, provenance
and unresolved conditions.  It does not turn qualitative opinions into a signed
engineering conclusion.  Editable rule text cannot relax this policy.
"""
from __future__ import annotations

import copy

from .evidence_binding import check_condition
from .evidence_contract import check_reference_scope, is_v2, validate_basis

LOW_RULE_ID = "PROJECT-DEFORMATION-LOW-GAP"
LOW_LABEL = "低风险—蠕变变形"
POLICY_ID = "project-creep-low/1"
SOURCE_SHA256 = "8b9b46a111e7b2ba97f8210a01ed1e845f783c2421aa96ffcab8da8621578261"
SCREENING_RULE_IDS = (
    "PROJECT-DEFORMATION-COLOR", "PROJECT-DEFORMATION-LARGE", "PROJECT-STRUCTURE-LARGE",
    "PROJECT-DEFORMATION-MEDIUM", "PROJECT-STRUCTURE-MEDIUM",
)


def validate_project_method_output(rule):
    """A numerical trial cannot acquire a risk label through editable metadata."""
    from .assessment_calculations import PROJECT_METHODS
    if rule.get("method_id") not in PROJECT_METHODS:
        return
    if (rule.get("kind") != "deterministic" or rule.get("output_kind") != "stability_factor"
            or rule.get("allowed_outputs", []) not in ([], ["计算稳定性系数Ks"])):
        raise ValueError("来件PPT试算只能输出计算稳定性系数Ks，不能通过编辑标签转为稳定状态或风险等级；"
                         "如需另行评估，应绑定独立标准规则并核对其证据与参数")


def _condition(identifier, title, group, description, **extra):
    return {"id": identifier, "title": title, "group": group, "description": description, **extra}


CONDITIONS = (
    _condition("deformation_stage", "属于本条适用的变形阶段", "适用前提",
               "确认同一边坡、评价范围、时段和工况属于变形阶段；非常稳定/不会变形分支不能按本条判低。"),
    _condition("creep_confirmed", "调查与趋势证据确认蠕变", "适用前提",
               "必须有调查和变形趋势依据；旧裂缝、单次无异常或缺少记录不能代替确认蠕变。"),
    *(_condition("screen_" + rule_id.removeprefix("PROJECT-").lower().replace("-", "_"),
                 title, "先核查中高风险",
                 "完整核对所绑定条款在本范围、时段、工况的适用依据，包含适用定量指标和观测时窗。"
                 "met表示已有充分证据排除该中高风险情形；明确存在为not_met；疑似、可能、未完成核查为unknown；"
                 "不同意见未解决为conflict。不得把缺资料视为排除，也不得把可能自动升级成中高风险。",
                 prerequisite_rule_id=rule_id)
      for rule_id, title in zip(SCREENING_RULE_IDS, (
          "已有预警与中高风险判定核查", "大变形迹象核查", "结构控制大变形可能核查",
          "中等变形迹象核查", "结构控制中等变形可能核查"))),
    _condition("deformation_minor_local", "变形轻微且局部", "坡体变形",
               "变形轻微、局部；若有裂缝，应核查浅表、不贯通等特征，不能把可见裂缝示例误作必须有裂缝。"),
    _condition("deformation_no_overall_signs", "未见明显错动、鼓胀、剪出或联动", "坡体变形",
               "调查覆盖后缘、前缘、侧缘及坡脚，无明显错动、鼓胀、剪出及联动；局部未见不能外推全坡，未记录不能认作无。"),
    _condition("trend_multiple_periods", "多期量测可比", "发展趋势",
               "已有多期量测，原始观测日期、部位、口径和对应评价时段明确可比；不要求新建实时接口，报告日期不替代观测日期。"),
    _condition("trend_slow_accumulation", "变形缓慢累积", "发展趋势",
               "多期同范围记录支持缓慢累积，不能用一次读数或无异常概括代替趋势。"),
    _condition("trend_nonaccelerating", "速率平稳或减小且无异常扩展", "发展趋势",
               "速率平稳或减小，且无突变、持续加速和变形范围明显扩展；各项都需有对应依据。"),
    _condition("facilities_inventory", "设施存在情况已调查", "防护与排水",
               "以原文确认支挡、锚固、坡面防护和截排水设施哪些存在或不存在。existing为有关设施均存在，"
               "absent为均不存在，mixed为部分不存在，unknown为存在情况未查清；没有记载不等于不存在。"),
    _condition("facilities_function", "既有设施功能正常", "防护与排水",
               "存在的支挡、锚固、坡面防护和截排水设施总体功能正常，局部缺损不影响安全或排水。",
               facilities_modes=["existing", "mixed"]),
    _condition("stability_conditions_checked", "无设施部位的稳定条件已核查", "无设施例外",
               "对缺少相应设施的部位，明确记录坡体稳定条件核查结论及依据；不能因设施不存在自动满足。",
               facilities_modes=["absent", "mixed"]),
    _condition("natural_drainage_checked", "无设施部位的自然排水已核查", "无设施例外",
               "对缺少相应设施的部位，明确记录自然排水条件核查结论及依据；无积水记载不等于排水正常。",
               facilities_modes=["absent", "mixed"]),
    _condition("consequences_minor", "预期影响较小", "影响后果",
               "综合变形方向、可能扩展范围、主要诱因和公路/构筑物/人员等受影响对象，有依据认定预期影响较小；未记载损失不等于影响小。"),
    _condition("evidence_consistent", "调查与量测无未决冲突", "一致性复核",
               "核对调查与量测对应范围和时期，不存在未解决的不一致或疑似中高风险意见；仅有一类资料不能据此认定一致。"),
)


def get_policy(rule):
    """Old incomplete revisions retain their original non-executable meaning."""
    if rule.get("rule_id", rule.get("id")) != LOW_RULE_ID or rule.get("kind") == "incomplete":
        return None
    return {"policy_id": POLICY_ID, "source_sha256": SOURCE_SHA256,
            "source_clause": "4.1.1、4.1.2、表4.4.1", "candidate_label": LOW_LABEL,
            "prerequisite_rule_ids": list(SCREENING_RULE_IDS),
            "conditions": copy.deepcopy(list(CONDITIONS)),
            "combination": "所有适用必要项均有据满足，才可提出待复核低风险候选；未知或冲突不视为否定。",
            "facilities_modes": ["existing", "absent", "mixed", "unknown"]}


def validate_policy_packet(packet):
    rules = {r["rule_id"]: r for r in packet.get("rules", [])}
    for rule in rules.values():
        validate_project_method_output(rule)
        if rule["rule_id"] != LOW_RULE_ID and LOW_LABEL in rule.get("allowed_outputs", []):
            raise ValueError("低风险蠕变候选标签只能由绑定固定政策的条款输出")
        if get_policy(rule) is None:
            continue
        if rule.get("kind") != "qualitative" or rule.get("allowed_outputs", []) not in ([], [LOW_LABEL]):
            raise ValueError("低风险固定政策不允许修改规则类型或扩大允许标签")
        if not any(s.get("sha256") == SOURCE_SHA256 for s in rule.get("sources", [])):
            raise ValueError("低风险固定政策必须绑定20261127来件原文")
        if not set(SCREENING_RULE_IDS) <= rules.keys():
            raise ValueError("低风险核查缺少冻结的五条中高风险相关规则")
        if any(rules[rid].get("kind") != "qualitative" for rid in SCREENING_RULE_IDS):
            raise ValueError("低风险前置核查规则不可被缺失条款替代")


def _text(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} requires nonempty text")


def _references(refs, evidence, packet):
    if not isinstance(refs, list):
        raise ValueError("condition evidence must be a list")
    for ref in refs:
        if not isinstance(ref, dict) or ref.get("evidence_id") not in evidence:
            raise ValueError("condition evidence reference not in frozen case")
        _text(ref.get("quote"), "condition quote")
        _text(ref.get("reason"), "condition evidence reason")
        row = evidence[ref["evidence_id"]]
        if is_v2(packet) and ref["quote"].strip() != row["quote"].strip():
            raise ValueError("条件引用须保留完整档案引句")
        if "".join(ref["quote"].split()) not in "".join(row["quote"].split()):
            raise ValueError("condition quote is not a continuous source excerpt")
        try:
            check_reference_scope(row, packet)
        except ValueError as exc:
            raise ValueError("condition evidence: " + str(exc)) from exc


def validate_rule_checks(answer, packet, used, *, question=False):
    """Return normalized checks; required rows cannot be removed by a model/editor."""
    rules = {r["rule_id"]: r for r in packet.get("rules", [])}
    protected = {rid: r for rid, r in rules.items() if get_policy(r)}
    checks = answer.get("rule_checks", [])
    if not isinstance(checks, list):
        raise ValueError("rule_checks must be a list")
    if question:
        if checks:
            raise ValueError("answer只解释既有结果，不得提交新的rule_checks")
        return []
    if not protected and not checks:
        if answer["decision"] == "no_match":
            raise ValueError("no_match requires a complete supported condition policy")
        return []
    evidence = {r["evidence_id"]: r for r in packet.get("evidence", [])}
    normalized, seen = [], set()
    for check in checks:
        if not isinstance(check, dict) or check.get("rule_id") not in protected:
            raise ValueError("rule_checks must bind a rule with a fixed condition policy")
        rid = check["rule_id"]
        rule = protected[rid]
        if rid in seen or type(check.get("revision")) is not int or check["revision"] != rule["revision"]:
            raise ValueError("duplicate or non-frozen rule_checks revision")
        seen.add(rid)
        if f"{rid}@{rule['revision']}" not in used:
            raise ValueError("rule_checks must cite its frozen rule")
        for prerequisite in SCREENING_RULE_IDS:
            if f"{prerequisite}@{rules[prerequisite]['revision']}" not in used:
                raise ValueError("低风险核查须引用并读取五条冻结的中高风险相关规则")
        mode = check.get("facilities_mode")
        if mode not in {"existing", "absent", "mixed", "unknown"}:
            raise ValueError("facilities_mode must be existing, absent, mixed or unknown")
        definitions = {c["id"]: c for c in CONDITIONS
                       if "facilities_modes" not in c or mode in c["facilities_modes"]}
        rows = check.get("conditions")
        if not isinstance(rows, list) or any(not isinstance(c, dict) for c in rows):
            raise ValueError("rule_checks.conditions must contain every required condition")
        ids = [c.get("condition_id") for c in rows]
        if any(not isinstance(cid, str) for cid in ids) or len(ids) != len(set(ids)) or set(ids) != definitions.keys():
            raise ValueError("rule_checks.conditions must contain each required condition exactly once: " + ", ".join(definitions))
        verified = []
        for row in rows:
            definition = definitions[row["condition_id"]]
            status = row.get("status")
            if status not in {"met", "not_met", "unknown", "conflict"}:
                raise ValueError("invalid condition status")
            _text(row.get("reason"), "condition reason")
            _references(row.get("support"), evidence, packet)
            _references(row.get("counterevidence"), evidence, packet)
            if is_v2(packet):
                validate_basis(row, condition=True, calculation_ids=answer.get("calculation_refs", []))
                check_condition(row, evidence, packet["scope"])
            if status in {"met", "not_met"} and not (row["support"] or row["counterevidence"]):
                raise ValueError("满足或不满足都必须有原文依据，不能用缺证据作否定")
            if status == "met" and (not row["support"] or row["counterevidence"]):
                raise ValueError("满足条件必须有支持原文；存在未决反证须标记conflict或not_met")
            if status == "conflict" and not (row["support"] and row["counterevidence"]):
                raise ValueError("conflict requires both supporting and contrary evidence")
            verified.append({**copy.deepcopy(row), "title": definition["title"], "group": definition["group"],
                             **({"semantic_review": "pending"} if is_v2(packet) else {})})
        states = {r["condition_id"]: r["status"] for r in verified}
        if mode == "unknown" and states["facilities_inventory"] not in {"unknown", "conflict"}:
            raise ValueError("设施存在情况未查清时，facilities_inventory必须明确为unknown或conflict")
        if states["deformation_stage"] == "not_met":
            outcome = "not_applicable"
        elif mode == "unknown" or any(v in {"unknown", "conflict"} for v in states.values()):
            outcome = "needs_review"
        elif any(v == "not_met" for v in states.values()):
            outcome = "no_match"
        else:
            outcome = "candidate"
        normalized.append({"rule_id": rid, "revision": rule["revision"], "policy_id": POLICY_ID,
                           "facilities_mode": mode, "conditions": verified, "outcome": outcome,
                           "outcome_label": {"candidate": "低风险候选（待复核）", "no_match": "本条未命中",
                                             "needs_review": "待复核", "not_applicable": "本条不适用"}[outcome]})
    if seen != protected.keys():
        raise ValueError("本案低风险规则必须提交完整rule_checks；证据不足应逐项明确unknown")
    by_id = {c["rule_id"]: c for c in normalized}
    for judgment in answer["judgments"]:
        if judgment.get("rule_id") in protected:
            if by_id[judgment["rule_id"]]["outcome"] != "candidate" or judgment.get("label") != LOW_LABEL:
                raise ValueError("低风险候选被阻断：必要条件未全部有据满足")
    for rid, check in by_id.items():
        if check["outcome"] == "candidate" and any(j.get("rule_id") in SCREENING_RULE_IDS for j in answer["judgments"]):
            raise ValueError("已提出中高风险相关判断或变形可能，不能同时声称排除并提出低风险")
        if (check["outcome"] == "candidate" and LOW_LABEL in protected[rid].get("allowed_outputs", [])
                and not any(j.get("rule_id") == rid and j.get("label") == LOW_LABEL for j in answer["judgments"])):
            raise ValueError("必要条件全部满足时应提交待复核低风险候选，不应伪装缺项或未命中")
    if answer["decision"] == "propose" and not answer["judgments"]:
        raise ValueError("propose requires at least one supported judgment")
    if answer["decision"] == "no_match":
        if any(c["outcome"] not in {"no_match", "not_applicable"} for c in normalized):
            raise ValueError("no_match不能代替证据不足或条件冲突")
        if any(rid not in protected and rid not in SCREENING_RULE_IDS for rid in rules):
            raise ValueError("no_match不能表示其它手动选用规则也未命中；请单独评价本条或核查其它条款，不应编造缺项")
    return normalized
