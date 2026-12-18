"""Lightweight service identity for launchers; never loads recognition data."""
from .provenance import SOURCE_ROOT, runtime_identity, source_revision


def service_health(paths):
    from ..assessment.analysis_jobs import busy
    loaded = runtime_identity()
    disk = source_revision(SOURCE_ROOT)
    return {'app': 'SlopeKG', 'analysis_busy': busy(), 'protocol_version': 1, 'root': str(paths.root.resolve()),
            'status': 'ready' if loaded['code_revision'] == disk else 'restart_required',
            'runtime': loaded, 'disk_code_revision': disk,
            'capabilities': ['recognition_debug', 'debug_datasets', 'debug_history',
                             'agent_recognition', 'slope_library', 'slope_identity',
                             'professional_analysis', 'safe_deletion', 'slope_form', 'persistent_recognition_jobs']}
