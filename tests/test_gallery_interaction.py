"""Exercise the built gallery and real iframe sizing in a browser."""

import asyncio
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import os
from pathlib import Path
import shutil
import subprocess
from threading import Thread

import pytest


def test_history_and_autosized_plot(tmp_path):
    import choreographer
    from choreographer.browsers.chromium import Chromium

    root = Path(__file__).resolve().parents[1]
    astro = root / "site/node_modules/astro/bin/astro.mjs"
    if not astro.exists() or not shutil.which("node") or not Chromium.find_browser(skip_local=False):
        pytest.skip("Gallery dependencies and Chrome required")
    site = tmp_path / "site"
    shutil.copytree(root / "site/src", site / "src")
    for filename in ("package.json", "astro.config.mjs"):
        shutil.copy(root / "site" / filename, site)
    (site / "node_modules").symlink_to(root / "site/node_modules")
    plots = site / "public/plots"
    plots.mkdir(parents=True)
    from experiment_runner.config import TIMING_TYPE, load_experiments
    from experiment_runner.plotly_figures import build_figure
    from experiment_runner.plot_numbers import ZOOM_TICKS

    exp = next(e for e in load_experiments(root / "experiments.json") if e.type == TIMING_TYPE)
    cells = {(dataset, "panhard"): {"panhard_seconds": seconds}
             for dataset, seconds in zip(exp.datasets, [108, 807, 2733.648], strict=True)}
    build_figure(exp, cells).write_html(plots / (exp.id + ".html"), include_plotlyjs="directory",
                                       post_script=ZOOM_TICKS)
    subprocess.run(["node", str(astro), "build"], cwd=site, check=True, capture_output=True,
                   env={**os.environ, "EXPERIMENTS_FILE": str(root / "experiments.json"), "BASE_PATH": "/"})
    handler = partial(SimpleHTTPRequestHandler, directory=site / "dist")
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = Thread(target=server.serve_forever, daemon=True)
        thread.start()
        base = f"http://127.0.0.1:{server.server_port}"
        try:
            asyncio.run(check_browser(choreographer.Browser, base))
        finally:
            server.shutdown()
            thread.join()


async def check_browser(browser_class, base):
    async with browser_class() as browser:
        tab = await browser.create_tab()
        # At this viewport the previous embed alternated between 1107 and 1122 px.
        await tab.send_command("Emulation.setDeviceMetricsOverride", {
            "width": 1261, "height": 727, "deviceScaleFactor": 1, "mobile": False,
        })
        async def js(expression):
            result = await tab.send_command("Runtime.evaluate", {
                "expression": expression, "awaitPromise": True, "returnByValue": True,
            })
            assert "exceptionDetails" not in result["result"], result
            return result["result"]["result"].get("value")

        async def wait_for(expression):
            for _ in range(100):
                if await js(expression):
                    return
                await asyncio.sleep(.05)
            pytest.fail(expression)

        await tab.send_command("Page.navigate", {"url": base + "/?keep=1&type=unknown"})
        await wait_for("document.querySelector('[aria-selected=true]')?.dataset.type === 'score_per_measure'")
        await js("document.querySelector('[data-type=timing_panhard_vs_fast_adequate]').click()")
        await wait_for("location.search.includes('type=timing_panhard_vs_fast_adequate')")
        assert await js("new URL(location.href).searchParams.get('keep')") == "1"
        await js("document.querySelector('[role=tabpanel]:not([hidden]) a').click()")
        await wait_for("""document.querySelector('iframe')?.style.height ===
                           document.querySelector('.plot-scroll')?.offsetHeight + 'px'""")
        assert await js("""getComputedStyle(document.querySelector('.frame-size'), '::after')
                              .borderTopStyle === 'solid'""")
        assert await js("""document.querySelector('.frame-size').getBoundingClientRect().right <=
                           document.querySelector('.zoom-controls').getBoundingClientRect().left""")
        for action in ("", "[data-dimension=width]", "[data-dimension=height]", "[data-fit]"):
            if action:
                await js(f"document.querySelector('{action}').click()")
            states = await js("""new Promise(resolve => {
                const frame = document.querySelector('iframe');
                const sizes = [];
                function sample() {
                    sizes.push([frame.offsetWidth, frame.offsetHeight, frame.parentElement.offsetWidth,
                                frame.parentElement.offsetHeight].join('/'));
                    if (sizes.length < 20) requestAnimationFrame(sample);
                    else resolve(sizes);
                }
                sample();
            })""")
            assert len(set(states[-10:])) == 1
        await js("""(() => {
            const slider = document.querySelector('[data-zoom]');
            slider.value = '150'; slider.dispatchEvent(new Event('input'));
        })()""")
        await wait_for("!!document.querySelector('[data-zoomed]')")
        await tab.send_command("Emulation.setDeviceMetricsOverride", {
            "width": 800, "height": 600, "deviceScaleFactor": 1, "mobile": False,
        })
        await wait_for("""document.querySelector('iframe').style.height ===
                           document.querySelector('.plot-scroll').offsetHeight + 'px'""")
        await js("history.back()")
        await wait_for("document.querySelector('[aria-selected=true]')?.dataset.type === 'timing_panhard_vs_fast_adequate'")
