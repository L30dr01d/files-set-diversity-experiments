from experiment_runner.plotting import tool_color


def test_known_measures_keep_fixed_cycle_slots():
    assert tool_color("panhard-measure", 3) == "#1f77b4"
    assert tool_color("levassor-measure", 0) == "#ff7f0e"
    assert tool_color("levassor-v4", 0) == "#e377c2"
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


def test_plot_number_thresholds():
    from experiment_runner.plot_numbers import plot_number

    assert plot_number(2733.648328607, precision=3) == "2730"
    assert [plot_number(v) for v in (0, 0.0001, -0.001, 2730, 9999, -10000)] == [
        "0", "1e-04", "-0.001", "2730", "9999", "-1e+04"
    ]


def test_numeric_hover_coordinates_and_boxes():
    import plotly.graph_objects as go
    from experiment_runner.plot_numbers import format_figure

    fig = format_figure(go.Figure([go.Scatter(x=[0.0001], y=[20000]), go.Box(y=[0.0001, 20000])]))
    assert "1e-04" in fig.data[0].customdata[0]
    assert fig.data[1].yhoverformat == ".8e"


def test_formatted_ticks_retain_axis_units():
    import plotly.graph_objects as go
    from experiment_runner.plot_numbers import numeric_ticks

    axis = go.layout.XAxis(ticksuffix="%")
    numeric_ticks(axis, (0, 100))
    assert axis.ticktext[-1] == "100%"


def test_hover_formatting_preserves_numeric_metadata():
    import plotly.graph_objects as go
    from experiment_runner.plot_numbers import format_figure

    fig = go.Figure(go.Bar(x=["dataset"], y=[1], customdata=[[12345, 0.0001]],
                           hovertemplate="%{customdata[0]} · %{customdata[1]}"))
    trace, = format_figure(fig).data
    assert list(trace.customdata[0]) == [12345, 0.0001, "1.2345e+04", "1e-04"]
    assert trace.hovertemplate == "%{customdata[2]} · %{customdata[3]}"


def test_adjusted_scores():
    from experiment_runner.plotting import adjusted_scores

    assert adjusted_scores([.5, .75], [.25, .125]) == [.5, .625]
    assert adjusted_scores([.5, .75], [None, .125]) == [None, None]
    assert adjusted_scores([.5, None, .75], [.25, .125, None]) == [.5, None, None]


def test_current_levassor_plot_labels():
    from pathlib import Path

    import matplotlib.pyplot as plt
    from experiment_runner.config import load_config
    from experiment_runner.plotly_figures import build_figure
    from experiment_runner.score_per_measure import plot_scores

    experiments = load_config(Path(__file__).resolve().parents[1])
    scores = next(e for e in experiments if e.id == "01_different_sv_sets")
    results = {ds: {tool: {"value": 0.5} for tool in scores.tools} for ds in scores.datasets}
    fig = plot_scores(results, scores)
    titles = [ax.get_title() for ax in fig.axes]
    plt.close(fig)

    random = next(e for e in experiments if e.id == "31_score_for_pure_random")
    measures = {tool: {"value": 0.5, "residual": 0} for tool in random.tools}
    steps = [{"remaining_count": n, "measures": measures} for n in (3, 2)]
    payload = {"runs": [{"seed": 0, "steps": steps}]}
    chart = build_figure(random, {(random.datasets[0], tool): payload for tool in random.tools})
    for labels in (titles, [trace.name for trace in chart.data if trace.name]):
        assert "levassor-measure" in labels
        assert "levassor-v4" in labels
        assert all("levassor-v3" not in label.lower() for label in labels)
