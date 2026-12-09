"""Update local Markdown links from an exact move manifest, preserving fragments."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from urllib.parse import unquote, quote

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from slopekg.library.source_catalog import register
REPORT = ROOT / '.private/migrations/20261124_sources'


def main():
    plan_file = Path(sys.argv[1]) if len(sys.argv) > 1 else REPORT / 'migration.json'
    manifest = json.loads(plan_file.read_text(encoding='utf-8'))
    moved = {str((ROOT / r['old_path']).resolve()).casefold(): ROOT / r['new_path'] for r in manifest['files']}
    original_locations = {str((ROOT / r['new_path']).resolve()).casefold(): ROOT / r['old_path'] for r in manifest['files']}
    args = ['rg', '--files', '--hidden', '--no-ignore', '-g', '*.md',
            '-g', '!**/sealed_holdout/**', '-g', '!**/node_modules/**',
            '-g', '!**/evaluation/**', '-g', '!**/communications/**',
            '-g', '!**/agent-runtime/**', '-g', '!**/.git/**',
            'README.md', 'docs', 'data', '.private', 'outputs']
    listed = subprocess.run(args, cwd=ROOT, capture_output=True, check=True).stdout.decode('utf-8').splitlines()
    changes = []
    for relative in listed:
        path = ROOT / relative
        if path.name == 'AGENTS.md' or path.name in {'1110讨论.md', '1124讨论.md'}:
            # Communication originals are immutable; their working links are handled below without changing prose.
            pass
        before = path.read_text(encoding='utf-8-sig')
        origin = original_locations.get(str(path.resolve()).casefold(), path)
        edits = []
        def replacement(target):
            angle = target.startswith('<') and target.endswith('>')
            raw = target[1:-1] if angle else target
            decoded = unquote(raw)
            if decoded.startswith(('http:', 'https:', 'mailto:', '#')):
                return target
            content, sep, fragment = decoded.partition('#')
            content = content.removeprefix('file:///').replace('\\', '/')
            candidate = Path(content)
            if not candidate.is_absolute():
                candidate = origin.parent / candidate
            normalized = str(candidate.resolve()).casefold()
            destination = moved.get(normalized)
            if destination is None and origin != path and candidate.is_file():
                destination = candidate
            if destination is None:
                return target
            value = os.path.relpath(destination, path.parent).replace('\\', '/')
            value = quote(value, safe='/._-~') + (sep + fragment if sep else '')
            return value
        # Balanced parentheses permit filenames such as report(1).pdf.
        cursor = 0
        while True:
            start = before.find('](', cursor)
            if start < 0:
                break
            pos, depth = start + 2, 1
            while pos < len(before) and depth:
                if before[pos] == '(' and (pos == 0 or before[pos-1] != '\\'):
                    depth += 1
                elif before[pos] == ')' and (pos == 0 or before[pos-1] != '\\'):
                    depth -= 1
                pos += 1
            if depth:
                break
            old = before[start+2:pos-1]
            new = replacement(old)
            if new != old:
                edits.append((start+2, pos-1, old, new))
            cursor = pos
        # Reference-style links, preserving labels and optional titles.
        for match in re.finditer(r'^\s*\[[^\]\n]+\]:\s*(<[^>]+>|\S+)', before, re.M):
            old = match.group(1); new = replacement(old)
            if new != old:
                edits.append((*match.span(1), old, new))
        after = before
        for start, end, old, new in sorted(edits, reverse=True):
            after = after[:start] + new + after[end:]
        # Current working documentation also contains code-formatted source paths.
        # Historical exports and communication records retain their prose verbatim.
        if relative.replace('\\', '/').startswith(('docs/', 'data/')) and path.name not in {'1110讨论.md', '1124讨论.md'}:
            for row in manifest['files']:
                old, new = row['old_path'], row['new_path']
                if old in after:
                    after = after.replace(old, new)
                if old.replace('/', '\\') in after:
                    after = after.replace(old.replace('/', '\\'), new)
        if after != before:
            # Store an exact text patch, never a copy of any original attachment.
            import difflib
            changes.append({'file': relative, 'links': len(edits),
                            'patch': ''.join(difflib.unified_diff(before.splitlines(True), after.splitlines(True), fromfile=relative, tofile=relative))})
            with path.open('w', encoding='utf-8', newline='') as stream:
                stream.write(after)
            for row in manifest['files']:
                if path.resolve() == (ROOT / row['new_path']).resolve():
                    row['post_link_sha256'] = register(ROOT, path)['source_sha256']
    receipt = 'markdown-links.json' if plan_file.name == 'migration.json' else plan_file.stem + '-links.json'
    (REPORT / receipt).write_text(json.dumps(changes, ensure_ascii=False, indent=2), encoding='utf-8')
    plan_file.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps({'markdown_files': len(changes), 'links': sum(c['links'] for c in changes)}, ensure_ascii=False))


if __name__ == '__main__':
    main()
