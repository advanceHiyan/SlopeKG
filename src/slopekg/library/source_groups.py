"""Present recognized slopes with their explicitly related objects, without merging data."""
import re
from collections import defaultdict


def slope_groups(items):
    """Items contain binding metadata and the normalized object of one source version."""
    groups = defaultdict(list)
    for item in items:
        groups[item.get('group_id') or item['id']].append(item)
    result = []
    for key, members in groups.items():
        # A slope and its parent hazard are one review group, never two slopes.
        slopes = [m for m in members if re.fullmatch(r'边坡|高边坡|slope|landslide|滑坡',
                  str(m.get('object', {}).get('kind', '')), re.I)]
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
