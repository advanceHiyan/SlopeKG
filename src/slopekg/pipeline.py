"""五路识别的统一入口，以及识别返回后的资料库交接。

Basic 的本地实现仍来自 basic_scan/legacy_pipeline；Agent 的实现位于 DSHscan/。
本层负责选择路线，不负责模型如何阅读原页。识别只保存任务结果，入库由用户显式触发。
"""
from .basic_scan.basic_pipeline import BasicPipeline
from .recognition.recognition_routes import normalize_recognizer, recognition_route
from .basic_scan.legacy_pipeline import (
    LegacyPipeline,
    graph_matches_documents,
    mark_cached_ocr_tasks,
    source_file_matches_record,
    ocr_result_is_current,
)
from .core.pipeline_lock import (
    PipelineAlreadyRunningError,
    single_pipeline_run,
    pipeline_run_guard,
    read_pipeline_lock,
    process_is_running,
)


class DemoPipeline(BasicPipeline):
    """分发 Basic / Knowledge / Visual / Document / Agent，兼容历史路线别名。"""

    def run(self, *args, recognizer="basic", input_pdfs=None, model_profile=None, review_profile=None,
            visual_settings=None, knowledge_settings=None, document_settings=None, agent_settings=None,
            prepare_only=False, resume_from=None, page_selections=None, source_references=None, task_run_id=None, **options):
        if source_references is not None:
            from .library.source_catalog import resolve
            if not input_pdfs or len(source_references) != len(input_pdfs):
                raise ValueError('资料编号清单与任务输入不一致')
            resolved = [str(resolve(self.paths.root, ref)) for ref in source_references]
            if page_selections is not None:
                page_selections = {new: page_selections[old] for old, new in zip(input_pdfs, resolved)}
            input_pdfs = resolved
        result = self._recognize(*args, recognizer=recognizer, input_pdfs=input_pdfs,
            model_profile=model_profile, review_profile=review_profile, visual_settings=visual_settings,
            knowledge_settings=knowledge_settings, document_settings=document_settings,
            agent_settings=agent_settings, prepare_only=prepare_only, resume_from=resume_from,
            page_selections=page_selections, task_run_id=task_run_id, **options)
        if not prepare_only:
            from .recognition.recognition_scope import IMAGE_POLICY
            result['image_policy'] = IMAGE_POLICY
            result['slope_library'] = {'status': 'not_stored', 'message': '识别结果已保存，核对后可手动入库'}
        return result

    def _recognize(self, *args, recognizer="basic", input_pdfs=None, model_profile=None, review_profile=None,
            visual_settings=None, knowledge_settings=None, document_settings=None, agent_settings=None,
            prepare_only=False, resume_from=None, page_selections=None, task_run_id=None, **options):
        if any(key in options for key in ('use_llm', 'llm_model')):
            raise ValueError("旧文字deep参数已移除；多模态模型请使用model_profile")
        recognizer = normalize_recognizer(recognizer)
        if recognizer != 'agent' and (resume_from is not None or page_selections is not None):
            raise ValueError('接续选页设置需要选择自主 Agent')
        if recognizer == "basic":
            if any(v is not None for v in (input_pdfs, model_profile, review_profile, visual_settings, knowledge_settings, document_settings, agent_settings)) or prepare_only:
                raise ValueError("模型参数需要选择知联、视读或整读")
            return self.run_basic(*args, **options)
        if args:
            raise ValueError("模型路线参数必须显式命名")
        if options.get('parse_mode', 'basic') != 'basic' or options.get('reuse_parsed'):
            raise ValueError("基读 Basic 的缓存选项不能混用模型路线")
        if recognizer == 'agent':
            if any(v is not None for v in (visual_settings,knowledge_settings,document_settings,review_profile)):
                raise ValueError('自主 Agent 不能混用其他路线或复核模型设置')
            from .DSHscan.service import run_agent_recognition
            return {**run_agent_recognition(self.paths,input_pdfs=input_pdfs,model_profile=model_profile,
                agent_settings=agent_settings,prepare_only=prepare_only,progress_callback=options.get('progress_callback'),task_run_id=task_run_id,
                resume_from=resume_from,page_selections=page_selections),
                'route':recognition_route('agent').payload()}
        if agent_settings is not None:raise ValueError('自主设置需要选择自主 Agent')
        if recognizer == 'document':
            if visual_settings is not None or knowledge_settings is not None:
                raise ValueError('整读 Document 不能混用其他路线设置')
            from .document_scan.document_service import run_document_recognition
            return {**run_document_recognition(self.paths,input_pdfs=input_pdfs,model_profile=model_profile,
                review_profile=review_profile,document_settings=document_settings,prepare_only=prepare_only,
                progress_callback=options.get('progress_callback')),'route':recognition_route('document').payload()}
        if document_settings is not None:raise ValueError('整读设置需要选择整读 Document')
        if recognizer == 'knowledge':
            if visual_settings is not None:
                raise ValueError('知联 Knowledge 不能混用视读 Visual 设置')
            return self.run_knowledge(input_pdfs=input_pdfs, model_profile=model_profile,
                review_profile=review_profile, knowledge_settings=knowledge_settings, prepare_only=prepare_only,
                progress_callback=options.get('progress_callback'))
        if knowledge_settings is not None:
            raise ValueError('知识设置需要选择知联 Knowledge')
        return self.run_visual(input_pdfs=input_pdfs, model_profile=model_profile,
            review_profile=review_profile, visual_settings=visual_settings, prepare_only=prepare_only,
            progress_callback=options.get('progress_callback'))

    def run_basic(self, *args, **options):
        """基读 Basic: local parsing/OCR and deterministic extraction."""
        return {**super().run(*args, **options), 'route': recognition_route('basic').payload()}

    def run_knowledge(self, **options):
        """知联 Knowledge: document-wide discovery, ownership and reorganization."""
        from .knowledge_scan.knowledge_service import run_knowledge_recognition
        return {**run_knowledge_recognition(self.paths, **options),
                'route': recognition_route('knowledge').payload()}

    def run_visual(self, **options):
        """视读 Visual: source-page images, regions, reading and verification."""
        from .recognition.recognition import run_visual_recognition
        return {**run_visual_recognition(self.paths, **options),
                'route': recognition_route('visual').payload()}
