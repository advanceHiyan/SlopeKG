"""Small synthetic fixtures and isolated workspace paths for unit tests."""
from pathlib import Path

from slopekg.config import DemoPaths


def workspace_paths(root: Path) -> DemoPaths:
    output = root / "output" / "demo"
    return DemoPaths(
        root=root, raw_dir=root / "data" / "rawPDF", output_dir=output,
        parsed_dir=output / "parsed", graph_dir=output / "graph",
        web_data_dir=output / "web" / "data", assets_dir=output / "assets",
        extracted_dir=output / "extracted", rules_dir=output / "rules",
        multimodal_dir=output / "multimodal", cache_dir=output / "cache",
        web_dir=root / "web", attribute_dictionary_file=root / "dictionary.json",
    )


def sample_graph() -> dict:
    return {"meta": {}, "nodes": [
        {"id": "s1", "type": "Slope", "label": "样例边坡", "summary": "",
         "props": {"slope_id": "S1"}},
    ], "edges": [], "evidence": [], "property_assertions": []}


def write_form_contract(workspace, manifest):
    from slopekg.DSHscan.gateway import dump
    from slopekg.DSHscan.pipeline import sha
    from slopekg.config import ATTRIBUTE_DICTIONARY_FILE
    from slopekg.library.attribute_contract import compile_dictionary
    import json

    base = json.loads(ATTRIBUTE_DICTIONARY_FILE.read_text(encoding='utf8'))
    path = workspace/'attribute-contract.json'
    dump(path,compile_dictionary(base))
    manifest['attribute_contract_sha256'] = sha(path)


def bind_fixture(paths, body):
    """Exercise the link transaction directly while setting up a test dossier."""
    from slopekg.library import slope_library
    with slope_library.database(paths) as db:
        db.execute('BEGIN IMMEDIATE')
        target = slope_library.bind_in_transaction(db, paths, body)
    if target:
        return slope_library.detail(paths, slope_id=target)
    return slope_library.detail(paths, binding_id=body['binding_id'])
