"""Outcome-availability purging shared by main partitions and forward CV folds."""
from datetime import datetime


def timestamp(value):
    parsed=datetime.fromisoformat(str(value))
    if parsed.tzinfo is None:
        raise ValueError('An explicit timezone is required for evaluation boundaries')
    return parsed.timestamp()


def available_before(games,boundary):
    bound=timestamp(boundary) if isinstance(boundary,str) else float(boundary)
    kept=[g for g in games if timestamp(g['outcome_available_at_utc'])<bound]
    removed=[int(g['match_id']) for g in games if timestamp(g['outcome_available_at_utc'])>=bound]
    return kept,removed


def purged_partitions(games,final_not_before):
    """Split by start, then purge each stage against the next decision boundary.

    created_at is a conservative observed availability upper bound; unlike game
    duration alone it includes actual provider/publication/processing delay.
    """
    ordered=sorted(games,key=lambda g:(timestamp(g['start_time_utc']),int(g['match_id'])))
    if len({int(g['match_id']) for g in ordered})!=len(ordered):
        raise ValueError('Repeated game IDs')
    if len(ordered)<8:
        raise ValueError('Insufficient development games for three partitions')
    if timestamp(final_not_before)<=timestamp(ordered[-1]['start_time_utc']):
        raise ValueError('Final boundary must follow all development starts')
    # Wider tuning/calibration windows retain usable support after availability
    # purges on dense, few-date browser parts. Fixed before any model fitting.
    a=int(.60*len(ordered));b=a+int(.20*len(ordered))
    initial={'fit':ordered[:a],'tune':ordered[a:b],'calibrate':ordered[b:]}
    bounds={'fit':initial['tune'][0]['start_time_utc'],
            'tune':initial['calibrate'][0]['start_time_utc'],'calibrate':final_not_before}
    result={};purged={}
    for stage,rows in initial.items():
        result[stage],purged[stage]=available_before(rows,bounds[stage])
        assert all(timestamp(g['outcome_available_at_utc'])<timestamp(bounds[stage])
                   for g in result[stage])
    return {'splits':{k:[int(g['match_id']) for g in v] for k,v in result.items()},
            'purged_ids':purged,'boundaries':bounds,
            'initial_fractions':{'fit':.60,'tune':.20,'calibrate':.20},
            'counts':{k:len(v) for k,v in result.items()},
            'availability_basis':'max observed latest-row created_at; conservative upper bound, not guessed pause time'}


def expanding_folds(games,n_folds=5):
    ordered=sorted(games,key=lambda g:(timestamp(g['start_time_utc']),int(g['match_id'])))
    initial=len(ordered)//2;pool=ordered[initial:]
    sizes=[len(pool)//n_folds+int(i<len(pool)%n_folds) for i in range(n_folds)]
    folds=[];offset=0
    for size in sizes:
        validation=pool[offset:offset+size]
        if not validation:
            continue
        bound=validation[0]['start_time_utc']
        train,purged=available_before(ordered[:initial+offset],bound)
        folds.append({'fold':len(folds),'train_ids':[int(g['match_id']) for g in train],
                      'validation_ids':[int(g['match_id']) for g in validation],
                      'purged_ids':purged,'decision_boundary':bound})
        offset+=size
    return folds
