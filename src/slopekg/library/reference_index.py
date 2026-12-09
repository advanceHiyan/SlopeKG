"""Reference lookup for one immutable deletion snapshot; nothing is persisted.

Legacy payloads encode references as IDs, object keys, paths and URL parameters.
Extract those tokens once per payload, then traverse edges rather than repeatedly
searching every payload for every possible evidence ID.
"""
import json
from collections import defaultdict
from pathlib import Path
import re
from urllib.parse import unquote


_SEPARATORS = re.compile(r'[/\\?&=:#]')


def reference_tokens(value):
    tokens = set()
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, str):
            tokens.add(item)
            if _SEPARATORS.search(item):
                for part in _SEPARATORS.split(unquote(item)):
                    tokens.add(part)
                    tokens.add(Path(part).stem)
        elif isinstance(item, dict):
            tokens.update(item.keys())
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
    return frozenset(tokens)


class ReferenceIndex:
    """Request-local cache; hold objects so Python cannot recycle their IDs."""

    def __init__(self):
        self._payloads = {}
        self._tokens = {}

    def payload(self, row):
        identity = id(row)
        if identity not in self._payloads:
            try:
                value = json.loads(row.get('payload', '{}'))
            except ValueError:
                value = {}
            self._payloads[identity] = (row, value)
        return self._payloads[identity][1]

    def tokens(self, value):
        identity = id(value)
        if identity not in self._tokens:
            self._tokens[identity] = (value, reference_tokens(value))
        return self._tokens[identity][1]

    def references(self, value, ids):
        return bool(ids) and not self.tokens(value).isdisjoint(ids)

    def graph(self, rows):
        edges = defaultdict(set)
        for row in rows:
            edges[row['record_id']].update(self.tokens(self.payload(row)))
        return ReferenceGraph(edges)


class ReferenceGraph:
    def __init__(self, edges):
        self.edges = edges
        self.reverse = defaultdict(set)
        for owner, references in edges.items():
            for reference in references:
                self.reverse[reference].add(owner)

    def dependents(self, seeds):
        """All owners reached by following incoming references, including seeds."""
        reached = set(seeds)
        pending = list(reached)
        while pending:
            for owner in self.reverse.get(pending.pop(), ()):
                if owner not in reached:
                    reached.add(owner)
                    pending.append(owner)
        return reached

    def reachable(self, seeds):
        """Only graph records reachable from the supplied reference tokens."""
        reached = set(seeds).intersection(self.edges)
        pending = list(reached)
        while pending:
            for reference in self.edges[pending.pop()]:
                if reference in self.edges and reference not in reached:
                    reached.add(reference)
                    pending.append(reference)
        return reached
