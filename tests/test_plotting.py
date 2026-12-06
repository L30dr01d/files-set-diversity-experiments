from experiment_runner.plotting import tool_color


def test_known_measures_keep_fixed_cycle_slots():
    assert tool_color("panhard-measure", 3) == "#1f77b4"
    assert tool_color("levassor-measure", 0) == "#ff7f0e"
    assert tool_color("poisson-measure", 0) == "#2ca02c"
    assert tool_color("ncd1-measure", 0) == "#d62728"


def test_unknown_measure_uses_index():
    assert tool_color("fake-measure", 0) == "#1f77b4"
    assert tool_color("other-measure", 1) == "#ff7f0e"


def test_first_decrease_requires_adjacent_scores():
    from experiment_runner.plotting import first_decrease_position

    assert first_decrease_position([10, 9, 8, 7, 6], [5, 5, None, 4, 3]) == 6
    assert first_decrease_position([10, 9], [5, 4]) == 9
    for values in ([], [1], [1, 1], [None, None], [3, None, 1]):
        assert first_decrease_position(range(len(values)), values) is None
