"""Central team identity and display-label mapping for the live coaching dashboard.

Stable side identifiers (``team_a`` / ``team_b``) are the only values used to decide which
team a score, prediction, or roster belongs to. Display names are looked up here and never
compared as literals elsewhere in application code.

* ``team_a`` = live team 2 = hosted-metadata ``Team0`` = **Hidden King**
* ``team_b`` = live team 3 = hosted-metadata ``Team1`` = **The Archmother**

The frozen ICT 324 research bundle was produced under the older labels *Amber Hand* and
*Sapphire Flame*. Those legacy names remain recognised as aliases so old saved sessions,
predictions, and evidence can be shown with current names at the display boundary without
rewriting any frozen file.
"""
import copy
import math
import re

SIDE_ORDER = ('team_a', 'team_b')
SIDE_BY_TEAM_NUMBER = {2: 'team_a', 3: 'team_b'}
TEAM_NUMBER_BY_SIDE = {side: number for number, side in SIDE_BY_TEAM_NUMBER.items()}
METADATA_TEAM_BY_SIDE = {'team_a': 'Team0', 'team_b': 'Team1'}

TEAM_NAMES = {'team_a': 'Hidden King', 'team_b': 'The Archmother'}
# Names used by the frozen ICT 324 research and the first ICT 336 build (provenance only).
LEGACY_TEAM_NAMES = {'team_a': ('Amber Hand',), 'team_b': ('Sapphire Flame',)}


def _key(value):
    return re.sub(r'[^a-z0-9]', '', str(value).lower())


def _build_aliases():
    aliases = {}
    for side in SIDE_ORDER:
        number = TEAM_NUMBER_BY_SIDE[side]
        names = [
            TEAM_NAMES[side],
            *LEGACY_TEAM_NAMES[side],
            side,                                   # team_a / team_b
            f'live{number}',                        # live2 / live3
            f'live team {number}',
            f'metadata{METADATA_TEAM_BY_SIDE[side]}',  # metadataTeam0 / metadataTeam1
            f'metadata {METADATA_TEAM_BY_SIDE[side]}',
        ]
        for name in names:
            aliases[_key(name)] = side
    return aliases


_ALIASES = _build_aliases()


def side_for_team_number(team_number):
    """Map a live team number (2 or 3) to its stable side identifier."""
    return SIDE_BY_TEAM_NUMBER[team_number]


def team_number_for_side(side):
    return TEAM_NUMBER_BY_SIDE[side]


def opponent_side(side):
    if side not in TEAM_NAMES:
        raise KeyError(side)
    return 'team_b' if side == 'team_a' else 'team_a'


def team_name(side):
    """Current display name for a side identifier."""
    return TEAM_NAMES[side]


def side_for_label(label):
    """Resolve any current, legacy, or identifier alias to a side, or None if unrecognised."""
    if label is None or isinstance(label, bool):
        return None
    return _ALIASES.get(_key(label))


def display_label(label):
    """Current display name for a known alias; unknown text is returned unchanged."""
    side = side_for_label(label)
    return TEAM_NAMES[side] if side else label


def team_display_map():
    """Additive payload describing each side for the UI and saved evidence."""
    return {
        side: {
            'side': side,
            'name': TEAM_NAMES[side],
            'legacy_names': list(LEGACY_TEAM_NAMES[side]),
            'live_team': TEAM_NUMBER_BY_SIDE[side],
            'metadata_team': METADATA_TEAM_BY_SIDE[side],
        }
        for side in SIDE_ORDER
    }


def predicted_side_for_score(score_team_a, threshold):
    """Side called by a team_a score at a frozen decision threshold (``>=`` is team_a)."""
    return 'team_a' if score_team_a >= threshold else 'team_b'


def soul_lead_side(souls_difference, majority_team_a):
    """Frozen soul-lead rule: the leader wins; ties use the training majority side."""
    leader_is_a = souls_difference > 0 if souls_difference else bool(majority_team_a)
    return 'team_a' if leader_is_a else 'team_b'


def _finite_number(value):
    return (not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value))


def localize_prediction(prediction):
    """Return a display copy of a prediction with current labels and canonical side identifiers.

    The input is never mutated, so frozen manifests and saved evidence keep their original
    contents. Existing keys are retained; ``predicted_side``, ``soul_lead_side``,
    ``score_by_side`` and ``team_names`` are additive. The score stays attached to team_a:
    ``score_team_a`` is team_a's score and ``score_team_b`` is its complement.
    """
    if not isinstance(prediction, dict):
        return prediction
    result = copy.deepcopy(prediction)
    score = result.get('score_team_a')
    threshold = result.get('threshold')
    side = result.get('predicted_side')
    if side not in TEAM_NAMES:
        side = side_for_label(result.get('predicted_winner'))
    if side is None and _finite_number(score) and _finite_number(threshold):
        side = predicted_side_for_score(score, threshold)
    if side is not None:
        result['predicted_side'] = side
        result['predicted_winner'] = TEAM_NAMES[side]
    lead_side = result.get('soul_lead_side')
    if lead_side not in TEAM_NAMES:
        lead_side = side_for_label(result.get('soul_lead_winner'))
    if lead_side is not None:
        result['soul_lead_side'] = lead_side
        result['soul_lead_winner'] = TEAM_NAMES[lead_side]
    if _finite_number(score):
        result['score_by_side'] = {'team_a': score, 'team_b': 1 - score}
    result['team_names'] = dict(TEAM_NAMES)
    return result


def localize_comeback(comeback):
    """Display copy of a 12:00 comeback result using current team names."""
    if not isinstance(comeback, dict):
        return comeback
    result = copy.deepcopy(comeback)
    for field, side_field in (('trailing_team', 'trailing_side'), ('leading_team', 'leading_side')):
        side = result.get(side_field)
        if side not in TEAM_NAMES:
            side = side_for_label(result.get(field))
        if side is not None:
            result[side_field] = side
            result[field] = TEAM_NAMES[side]
    return result
