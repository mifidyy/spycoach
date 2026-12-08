"""moments and options on a real demo (skipped when the track store is not built)"""
import os
import pytest
import demo.ptrack as P

STEM = '2026-08-25_15-23-09'
pytestmark = pytest.mark.skipif(not os.path.exists(os.path.join(P.OUT, STEM + '.npz')), reason='track store not built')


def test_moments_and_options():
    from demo.corpus import events_of
    from spycoach.app.moments import moments, options, TECH
    pt = P.PT(STEM); ev = events_of(STEM, pt)
    m = moments(pt, ev, pt.rec)
    kinds = {x['kind'] for x in m}
    assert {'stab', 'swing', 'stabbed'} <= kinds
    feed = sum(1 for e in ev if e['type'] == 'death' and e['stab'] and e['att'] == pt.rec and e['vic'] != pt.rec)
    assert sum(1 for x in m if x['kind'] == 'stab') == feed                       # every stab of the kill feed is a moment
    assert all(('normal' in x['tags']) != ('trick' in x['tags']) for x in m if x['kind'] == 'stab')
    ch = [x for x in m if x['kind'] == 'chance']
    assert all(x['at'] - x['b'] <= 10 for x in ch)                               # a chance reaches stab geometry within 0.6 s
    c = ch[0]
    o = options(pt, pt.rec, c['vs'], c['b'])
    assert [x['technique'] for x in o['opts']] == list(TECH)
    assert any(x['first'] is not None for x in o['opts'])


def test_stab_right_after_the_start_of_a_recording():
    """a stab too early to name must still be listed, and must not break the rest of the list"""
    from spycoach.app.moments import W, moments
    pt = P.PT(STEM)
    a = pt.rec
    b = next(i for i, c in enumerate(pt.cols) if i != a and c['team'] != pt.cols[a]['team'])
    ev = [dict(tick=int(pt.grid[k]), type='death', att=a, vic=b, ast=-1, w='knife', wid=7, stab=1, kill=1, dmg=0) for k in (3, W)]
    stabs = [m for m in moments(pt, ev, a) if m['kind'] == 'stab']
    assert len(stabs) == 2 and all(m['reset'] == 0 for m in stabs)
    assert all(('normal' in m['tags']) != ('trick' in m['tags']) for m in stabs)


def test_demo_levels_rules():
    """his level in a demo from your encounters: a stab weighs most, level 3 only as a habit on top of a base level, 'sure' needs >= 2 agreeing encounters"""
    from spycoach.app.moments import demo_levels
    M = lambda kind, lvl, b=0: dict(kind=kind, lvl=lvl, tags=[lvl], vs=1, b=b)
    one = demo_levels([M('stab', '1')])[1]
    assert one['level'] == '1' and not one['sure']                               # one level-1 stab: level 1 for now, unsure
    L = demo_levels([M('stab', '1i'), M('swing', '1'), M('swing', '1'), M('swing', '3'), M('swing', '0')])[1]
    assert L['level'] == '1' and L['sure']
    J = demo_levels([M('swing', '3'), M('swing', '3'), M('swing', '3j'), M('swing', '1'), M('swing', '1')])[1]
    assert J['level'] == '3/1'                                                   # juking on top of level 1
    F = demo_levels([M('fight', '4'), M('fight', '4.1'), M('swing', '4.1')])[1]
    assert F['level'] in ('4', '4.1')
    assert demo_levels([M('swing', 'mixed'), M('swing', 'still')]) == {}


FUEL = '2026-06-09_20-51-33'


@pytest.mark.skipif(not os.path.exists(os.path.join(P.OUT, FUEL + '.npz')), reason='track store not built')
def test_fuel_black_is_level_1():
    """the user's reference clip: the trickstab on Fuel-Black (12:03) is a textbook level 1 -> the demo reads him as level 1"""
    from demo.corpus import events_of
    from spycoach.app.moments import moments, demo_levels
    pt = P.PT(FUEL); ev = events_of(FUEL, pt)
    fb = next(i for i, c in enumerate(pt.cols) if c['name'] == 'Fuel-Black')
    m = moments(pt, ev, pt.rec, chances=False)
    st = [x for x in m if x['kind'] == 'stab' and x['vs'] == fb]
    assert st and st[0]['lvl'] in ('1', '1i')
    assert demo_levels(m)[fb]['level'] in ('1', '1i')
