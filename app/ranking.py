"""Stable, lexicographic catalogue ordering. Missing data always sorts last."""
import math
from functools import cmp_to_key

SORT_FIELDS = ('published', 'released', 'rating', 'votes', 'reviews', 'popularity',
               'quality', 'seeders', 'releaseCount', 'title')
DEFAULT_SORT = [{'field': 'published', 'direction': 'desc'}]


def validate_sort(rules):
    if not isinstance(rules, list) or not 1 <= len(rules) <= len(SORT_FIELDS):
        raise ValueError('Scegli da 1 a 10 criteri di ordinamento.')
    seen = set()
    for rule in rules:
        if not isinstance(rule, dict) or rule.get('field') not in SORT_FIELDS or rule.get('direction') not in ('asc', 'desc'):
            raise ValueError('Criterio di ordinamento non valido.')
        if rule['field'] in seen:
            raise ValueError('Ogni criterio può essere usato una sola volta.')
        seen.add(rule['field'])
    return rules


def sort_value(item, field, minimum_votes=0):
    from core import normalized
    meta = item.get('meta', {})
    stats = meta.get('_ranking', {})
    if field == 'title':
        return normalized(meta['name']) if meta.get('name') else None
    if field == 'quality':
        values = {'2160p': 2160, '1080p': 1080, '720p': 720}
        return max((values.get(q, 0) for q in item.get('resolutions', [])), default=0) or None
    if field == 'rating':
        # Zero votes is an unrated title, not a genuine zero-star rating.
        if (stats.get('votes') or 0) < max(1, minimum_votes):
            return None
    value = (item.get(field) if field in ('published', 'releaseCount') else
             item.get('maxSeeders') if field == 'seeders' else stats.get(field))
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        return None
    return value


def sort_items(items, catalog):
    rules = catalog.get('sortBy', DEFAULT_SORT)
    minimum_votes = catalog.get('minVotes', 0)
    def compare(a, b):
        for rule in rules:
            av, bv = sort_value(a, rule['field'], minimum_votes), sort_value(b, rule['field'], minimum_votes)
            if av is None or bv is None:
                if av is None and bv is None:
                    continue
                return 1 if av is None else -1
            if av != bv:
                order = (av > bv) - (av < bv)
                return -order if rule['direction'] == 'desc' else order
        # Preserve the site's chronological tie order when all chosen values agree.
        ak = (-a.get('published', 0), a.get('sourceRank', 10**12), str(a.get('meta', {}).get('id', '')))
        bk = (-b.get('published', 0), b.get('sourceRank', 10**12), str(b.get('meta', {}).get('id', '')))
        return (ak > bk) - (ak < bk)
    return sorted(items, key=cmp_to_key(compare))


def missing_sort_data(items, catalog):
    return {rule['field']: sum(sort_value(item, rule['field'], catalog.get('minVotes', 0)) is None for item in items)
            for rule in catalog.get('sortBy', DEFAULT_SORT)}


def stremio_meta(meta):
    return {key: value for key, value in meta.items() if key != 'tmdbId' and not key.startswith('_')}
