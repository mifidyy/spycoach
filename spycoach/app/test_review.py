import numpy as np
from spycoach.app import review as R


class FakePT:
    def __init__(self, n=120):
        self.block_s = 0.06
        x = np.zeros((n, 2)); y = np.zeros((n, 2)); z = np.zeros((n, 2)); yaw = np.zeros((n, 2))
        x[:, 0] = 300.0; y[:, 0] = 50.0                      # spy 300 u in front of him, slightly to his left
        yaw[:, 0] = 180.0                                      # looking at him
        x[:, 1] = 0.0; yaw[:, 1] = 0.0                         # victim at the origin, standing, looking along +x (towards the spy)
        self.A = dict(x=x, y=y, z=z, yaw=yaw)
        self.cols = [dict(cls=8), dict(cls=8)]


def test_geometry():
    assert R.geometry_ok(np.array([0., 0.]), 0.0, np.array([60., 0.]), 0.0)          # behind him, within reach
    assert not R.geometry_ok(np.array([0., 0.]), 0.0, np.array([60., 0.]), 180.0)    # he faces me
    assert not R.geometry_ok(np.array([0., 0.]), 0.0, np.array([150., 0.]), 0.0)     # out of reach


def test_runs():
    m = np.array([0, 1, 1, 0, 1, 0, 1, 1, 1], bool)
    assert R.runs(m, 2) == [(1, 3), (6, 9)]


def test_circle_ghost_finds_the_back_of_a_standing_victim():
    pt = FakePT()
    g = R.ghost(pt, 0, 1, 8, 110, 'circle', delay=2)
    assert g['first_geometry_block'] is not None, 'a committed circle around a standing player must reach his back'
