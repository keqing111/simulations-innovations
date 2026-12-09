"""Prospectively fixed, model-applicability gate; never inspect run timings.

The historical second phase evaluates a ONE-slot dependency objective. Use it
only in that model; for more slots retain the already-frozen first-phase plan.
This is a candidate simplification, not a proven no-regression guarantee.
"""


def source_method(endpoint_slots):
    if type(endpoint_slots) is not int or endpoint_slots < 1:
        raise ValueError('endpoint_slots must be a positive integer')
    return 'leximax' if endpoint_slots == 1 else 'cover-joint'


def select_record(records, *, topology, seed, endpoint_slots):
    method = source_method(endpoint_slots)
    matches = [r for r in records if r['topology'] == topology and
               int(r['seed']) == seed and int(r['slots']) == endpoint_slots and
               r['method'] == method]
    if len(matches) > 1:
        raise ValueError('duplicate paired input record')
    # Missing/failed source stays missing/failed. Never substitute a faster or
    # successful alternative after observing performance or a timeout.
    return matches[0] if matches else None
