"""Present recognized slopes with their explicitly related objects, without merging data."""
import re
from collections import defaultdict


# Recognition routes use Chinese labels and English identifiers. Compare whole
# types only: slope_part, survey_point and rock_mass are not worksites.
_SLOPE_KINDS = {'边坡', '高边坡', '滑坡', 'slope', 'high_slope', 'landslide'}
_HAZARD_KINDS = {'hazard_slope', '灾害边坡'}


def slope_kind(kind):
    """Return the normalized worksite type, or an empty string for other objects."""
    name = re.sub(r'[\s_-]+', '_', str(kind or '').strip().casefold())
    return name if name in _SLOPE_KINDS or name in _HAZARD_KINDS else ''


def object_roots(objects):
    """Resolve only explicit links. A shared parent cannot own a child's identity."""
    by_key = {o['key']: o for o in objects}
    worksites = {key for key, obj in by_key.items() if slope_kind(obj.get('kind'))}
    # A hazard containing several explicit slopes is context, not a slope in
    # its own right. Keep its observations separate from every child.
    parents = {by_key[key]['parent'] for key in worksites}
    for key in worksites.intersection(parents):
        if slope_kind(by_key[key].get('kind')) in _HAZARD_KINDS:
            worksites.remove(key)
            by_key[key]['context_only'] = True
    roots = {}
    for key, obj in by_key.items():
        current, seen = key, set()
        while current in by_key and current not in seen:
            if current in worksites:
                roots[key] = current
                break
            seen.add(current)
            current = by_key[current]['parent']
        else:
            roots[key] = key
    return roots


def slope_groups(items):
    """A binding family is rooted at one explicitly typed worksite."""
    groups = defaultdict(list)
    for item in items:
        groups[item['group_id']].append(item)
    result = []
    for key, members in groups.items():
        primary = next((m for m in members if m['id'] == key), None)
        obj = primary and primary['object']
        if not obj or obj.get('context_only') or not slope_kind(obj.get('kind')):
            continue
        result.append({'id': key, 'label': primary['label'], 'group_id': key,
                       'member_ids': [m['id'] for m in members],
                       'slope_id': primary.get('slope_id'),
                       'facts': sum(len(m['object'].get('facts', [])) for m in members)})
    return sorted(result, key=lambda g: g['label'])


def group_counts(cases):
    return {'recognized_slopes': len(cases),
            'linked_slopes': sum(bool(c['slope_id']) for c in cases)}
