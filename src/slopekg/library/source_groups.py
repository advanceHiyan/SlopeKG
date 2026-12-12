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


def slope_groups(items):
    """Items contain binding metadata and the normalized object of one source version."""
    groups = defaultdict(list)
    for item in items:
        groups[item.get('group_id') or item['id']].append(item)
    result = []
    for key, members in groups.items():
        # A hazard slope can be the only worksite in a design. When it is
        # the parent of explicit slopes, show those instead of counting it twice.
        slopes = [m for m in members if slope_kind(m.get('object', {}).get('kind'))]
        if len(slopes) > 1:
            slopes = [m for m in slopes if m['id'] != key or
                      slope_kind(m['object']['kind']) not in _HAZARD_KINDS]
        if not slopes:
            slopes = [m for m in members if m['id'] == key and
                      not m.get('object', {}).get('kind') and '边坡' in m['label']]
        if not slopes:
            continue
        for primary in slopes:
            # Multiple explicit slopes under one hazard must remain separate.
            selected = members if len(slopes) == 1 else [primary]
            result.append({'id': primary['id'], 'label': primary['label'], 'group_id': key,
                           'member_ids': [m['id'] for m in selected],
                           'slope_id': primary.get('slope_id'),
                           'facts': sum(len(m.get('object', {}).get('facts', [])) for m in selected)})
    return sorted(result, key=lambda g: g['label'])


def group_counts(cases):
    return {'recognized_slopes': len(cases),
            'linked_slopes': sum(bool(c['slope_id']) for c in cases)}
