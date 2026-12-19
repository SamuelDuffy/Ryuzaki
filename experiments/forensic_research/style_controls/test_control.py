import numpy as np

from experiments.forensic_research.style_controls.control import project, scenario_trace


def test_project_modes_drop_prespecified_axes():
    points = np.array([[2, 2, 2, 0, 4], [3, -3, 3, 0, 0]])
    np.testing.assert_array_equal(project(points, "reduced")[0], [2, 2, 0])
    np.testing.assert_allclose(project(points, "contrast")[:, 0], [0, -6 / np.sqrt(2)])


def test_aligned_switch_observational_equivalence():
    aligned, a_cut = scenario_trace(13000, 32, "aligned_switch")
    register, r_cut = scenario_trace(13000, 32, "register")
    assert a_cut == r_cut
    np.testing.assert_array_equal(aligned, register)
