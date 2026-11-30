"""Causal coarse-snapshot projection of live core data into frozen metadata features.

This prepares the economy/death groups; it does not certify live objective
history or authorize the larger model to score unverified inputs.
"""
import copy
import math

from .bulk.features import feature_row, GROUPS
from .state import validate_players


class LiveMetadataProjection:
    def __init__(self, cadence_seconds=180):
        if cadence_seconds not in (180, 300):
            raise ValueError('Use an observed source cadence of 180 or 300 seconds')
        self.cadence_seconds = cadence_seconds
        self.generation = None
        self.identities = None
        self.observations = []
        self.row = None
        self.reason = 'Waiting for a complete, fresh live roster and clock.'
        self.current_valid = False

    def reset(self, generation=None, reason=None):
        self.generation = generation
        self.identities = None
        self.observations = []
        self.row = None
        self.reason = reason or 'History reset; a new causal observation is required.'
        self.current_valid = False

    def observe(self, snapshot, *, generation, stale=False):
        self.current_valid = False
        if self.generation != generation:
            self.reset(generation)
        if stale or not snapshot:
            self.reason = 'Live core data is stale or unavailable.'
            return None
        if snapshot.get('paused') is True:
            self.reason = 'Game clock is paused; no new coarse observation is committed.'
            return None
        try:
            t = snapshot['observed_seconds']
            if isinstance(t,bool) or not isinstance(t,(int,float)) or not math.isfinite(t) or t <= 0:
                raise ValueError('Invalid observed match time')
            players = snapshot['players']
            validate_players(players)
            if any(p.get('controller_stale') is True for p in players):
                raise ValueError('Disconnected controller economy must not enter the projection')
            identities = tuple(sorted((p['slot'],p['team'],p['hero_id']) for p in players))
            if self.identities is not None and self.identities != identities:
                self.reset(generation, 'Roster identity changed; history discarded.')
            self.identities = identities
            if self.observations:
                previous = self.observations[-1]
                if t < previous['observed_seconds']:
                    raise ValueError('Out-of-order observation rejected; no future history may be used')
                if t-previous['observed_seconds'] < self.cadence_seconds:
                    self.current_valid = True
                    self.reason = 'Waiting for the next actual coarse observation; no interpolation.'
                    return self.row
                earlier={p['slot']:p for p in previous['players']}
                if any(p['deaths'] < earlier[p['slot']]['deaths'] for p in players):
                    self.reset(generation, 'Cumulative death count regressed; history discarded.')
                    raise ValueError('Cumulative death count regressed')
            self.observations.append({'observed_seconds':float(t),'players':copy.deepcopy(players)})
            # The frozen formula needs the previous sample and exact t-180 only.
            self.observations = self.observations[-4:]
            stats=[]
            for current in sorted(players,key=lambda p:p['slot']):
                history=[next(p for p in obs['players'] if p['slot']==current['slot']) for obs in self.observations]
                row={'team':'Team0' if current['team']==2 else 'Team1',
                     'stats.time_stamp_s':[obs['observed_seconds'] for obs in self.observations],
                     'objectives.destroyed_time_s':None,'objectives.team':None,'objectives.team_objective':None,
                     'items.game_time_s':None,'items.sold_time_s':None}
                for source,target in [('souls','net_worth'),('kills','kills'),('deaths','deaths'),('assists','assists')]:
                    row['stats.'+target]=[p[source] for p in history]
                stats.append(row)
            all_features=feature_row(stats,float(t))
            self.row={key:all_features[key] for key in GROUPS['base']+GROUPS['death']+GROUPS['objectives']}
            self.row['observed_seconds']=float(t)
            self.reason='Core features projected from actual observations; objective history and live source parity remain unverified.'
            self.current_valid = True
            return self.row
        except (KeyError,TypeError,ValueError) as error:
            self.reason=str(error)
            return None

    def status(self):
        return {'observed_seconds':self.row.get('observed_seconds') if self.row else None,
                'generation':self.generation,'coarse_cadence_seconds':self.cadence_seconds,
                'retained_observations':len(self.observations),
                'core_feature_columns':list(GROUPS['base']+GROUPS['death']),
                'objective_feature_columns_unverified':list(GROUPS['objectives']),
                'core_projection_ready':self.row is not None,
                'current_observation_accepted':self.current_valid,
                'live_source_parity_verified':False,'reason':self.reason}
