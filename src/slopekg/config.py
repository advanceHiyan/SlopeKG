"""项目路径与 OCR/模型运行缓存配置。

output/demo 是日常服务的工作数据区，包含来源归档、人工记录和识别/研判历史，
不能整目录当缓存清空。根目录 outputs 则保存按日期或任务组织的研究、验证和
交付产物；部分开放样例仍被调试页直接引用，不受这里的 OUTPUT_DIR 统一管理。
"""
from __future__ import annotations

from dataclasses import dataclass
import os
import tempfile
from pathlib import Path


# 项目根目录以源码位置定位，不随启动命令的工作目录变化。
ROOT = Path(__file__).resolve().parents[2]
# 原始业务 PDF 输入；文件是否被任务或资料库引用需核查，不能按临时产物清理。
RAW_DIR = ROOT / "data" / "rawPDF"
# 人工维护的属性字典原件，和 data/ 下的需求、规范资料一起作为输入保存。
ATTRIBUTE_DICTIONARY_FILE = ROOT / "data" / "初步需求" / "slope_attribute_data_dictionary_v0.2_feedback.json"
# 默认服务工作区：识别任务、资料库、规则和研判记录都在其下，含持久业务数据。
OUTPUT_DIR = ROOT / "output" / "demo"
WEB_DIR = ROOT / "web"
# 仅此子目录用于 OCR/ML 的运行缓存；模型权重可能需要复用，活跃任务期间不能清理。
CACHE_DIR = OUTPUT_DIR / "cache"


@dataclass(frozen=True)
class DemoPaths:
    """集中传递工作区路径；测试可注入独立路径，日常服务使用默认工作区。"""

    root: Path = ROOT
    raw_dir: Path = RAW_DIR
    output_dir: Path = OUTPUT_DIR
    # PDF 解析侧车、图谱与前端发布数据：可由输入重建，但重建前仍要核查引用及活动任务。
    parsed_dir: Path = OUTPUT_DIR / "parsed"
    graph_dir: Path = OUTPUT_DIR / "graph"
    web_data_dir: Path = OUTPUT_DIR / "web" / "data"
    assets_dir: Path = OUTPUT_DIR / "assets"
    # 候选抽取结果与规则库，不是可无条件丢弃的通用缓存。
    extracted_dir: Path = OUTPUT_DIR / "extracted"
    rules_dir: Path = OUTPUT_DIR / "rules"
    # 多模态资产清单、契约及质量记录；资产原件与引用关系须另外核查。
    multimodal_dir: Path = OUTPUT_DIR / "multimodal"
    cache_dir: Path = CACHE_DIR
    web_dir: Path = WEB_DIR
    attribute_dictionary_file: Path = ATTRIBUTE_DICTIONARY_FILE
    assessment_test_only: bool = False

    @property
    def graph_json(self) -> Path:
        return self.web_data_dir / "demo_graph.json"

    @property
    def basic_graph_json(self) -> Path:
        return self.web_data_dir / "basic_graph.json"

    @property
    def state_json(self) -> Path:
        return self.output_dir / "pipeline_state.json"

    @property
    def basic_state_json(self) -> Path:
        return self.output_dir / "pipeline_state.basic.json"

    @property
    def schema_json(self) -> Path:
        return self.output_dir / "schema.json"

    @property
    def completeness_json(self) -> Path:
        return self.output_dir / "completeness.json"

    @property
    def interfaces_json(self) -> Path:
        return self.output_dir / "interfaces.json"

    @property
    def evaluation_json(self) -> Path:
        return self.output_dir / "evaluation.json"

    @property
    def rules_json(self) -> Path:
        return self.rules_dir / "rule_library.json"

    @property
    def rules_state_json(self) -> Path:
        return self.rules_dir / "state.json"

    @property
    def manual_dir(self) -> Path:
        """人工录入、更正、规则和审计记录，实际位于 output/demo/manual，须持久保存。"""
        return self.output_dir / "manual"

    @property
    def slope_overrides_json(self) -> Path:
        return self.manual_dir / "slope_overrides.json"

    @property
    def manual_rules_json(self) -> Path:
        return self.manual_dir / "rules.json"

    @property
    def manual_audit_jsonl(self) -> Path:
        return self.manual_dir / "audit.jsonl"

    @property
    def multimodal_catalog_json(self) -> Path:
        return self.multimodal_dir / "asset_catalog.json"

    @property
    def multimodal_quality_json(self) -> Path:
        return self.multimodal_dir / "quality_report.json"

    @property
    def multimodal_contract_json(self) -> Path:
        return self.multimodal_dir / "data_contract.json"

    @property
    def monitoring_dir(self) -> Path:
        """已接入的监测原值与回放产物；不等同于在线实时监测或可随意删除的缓存。"""
        return self.output_dir / "monitoring"

    @property
    def inspection_history_dir(self) -> Path:
        """导入的历史巡查记录及其来源定位；清理前应确认原表与引用仍可追溯。"""
        return self.output_dir / "inspection_history"


PATHS = DemoPaths()


def configure_runtime_cache() -> Path:
    """Keep OCR/ML runtime caches inside the project workspace."""
    home_dir = CACHE_DIR / "home"
    temp_dir = CACHE_DIR / "tmp"
    home_dir.mkdir(parents=True, exist_ok=True)
    temp_dir.mkdir(parents=True, exist_ok=True)
    for name, value in {
        "HOME": home_dir,
        "USERPROFILE": home_dir,
        "TEMP": temp_dir,
        "TMP": temp_dir,
        "TMPDIR": temp_dir,
        "XDG_CACHE_HOME": CACHE_DIR / "xdg",
        "PADDLE_HOME": CACHE_DIR / "paddle",
        "PADDLEOCR_HOME": CACHE_DIR / "paddleocr",
        "HF_HOME": CACHE_DIR / "huggingface",
    }.items():
        os.environ[name] = str(value)
    os.environ.setdefault("FLAGS_use_mkldnn", "0")
    os.environ.setdefault("FLAGS_enable_pir_api", "0")
    os.environ.setdefault("FLAGS_enable_pir_in_executor", "0")
    tempfile.tempdir = str(temp_dir)
    return CACHE_DIR
