import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import { cp, mkdtemp, mkdir, readFile, rm, stat, symlink, writeFile } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { test } from 'node:test';

const site = fileURLToPath(new URL('../', import.meta.url));
const entries = [
  { id: 'z_last', type: 'score_for_panhard', options: { ranking: 'dpi' }, title: 'A < B & "quoted"' },
  { id: 'a_first', type: 'coverage_with_filter_fast', title: 'An experiment with a long title '.repeat(10) },
];
const svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 200"><text x="20" y="100">Plot</text></svg>';
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aD1sAAAAASUVORK5CYII=', 'base64');

function elements(html, tag) {
  return [...html.matchAll(/<([a-z][\w-]*)\b((?:"[^"]*"|'[^']*'|[^'">])*)>/gi)]
    .filter(([, name]) => name === tag).map(([, , text]) =>
    Object.fromEntries([...text.matchAll(/([\w:-]+)(?:="([^"]*)"|='([^']*)'|=([^\s>]+))?/g)]
      .map(([, name, double, single, bare]) => [name, double ?? single ?? bare ?? ''])));
}

test('Astro builds an SVG gallery, full plot pages, and downloads at root and repository paths', async () => {
  const root = await mkdtemp(join(tmpdir(), 'gallery-build-'));
  try {
    await cp(join(site, 'src'), join(root, 'src'), { recursive: true });
    for (const file of ['package.json', 'astro.config.mjs']) await cp(join(site, file), join(root, file));
    await symlink(join(site, 'node_modules'), join(root, 'node_modules'), 'dir');
    await mkdir(join(root, 'public', 'plots'), { recursive: true });
    await cp(join(site, 'public', 'assets'), join(root, 'public', 'assets'), { recursive: true });
    const metadata = join(root, 'experiments.json');
    await writeFile(metadata, JSON.stringify({ experiments: entries }));
    for (const { id } of entries) {
      await writeFile(join(root, 'public', 'plots', `${id}.svg`), svg);
      await writeFile(join(root, 'public', 'plots', `${id}.png`), png);
    }
    const build = (base) => spawnSync(process.execPath, [join(site, 'node_modules', 'astro', 'bin', 'astro.mjs'), 'build'], {
      cwd: root,
      env: { ...process.env, ASTRO_TELEMETRY_DISABLED: '1', EXPERIMENTS_FILE: metadata, BASE_PATH: base, SITE_URL: 'https://example.github.io' },
      encoding: 'utf8',
      timeout: 120_000,
    });
    for (const base of ['/', '/ci-experiments/']) {
      const result = build(base);
      assert.equal(result.status, 0, result.stdout + result.stderr);
      const index = await readFile(join(root, 'dist', 'index.html'), 'utf8');
      assert.match(index, /<h1\b[^>]*>Text Set Diversity Experiments<\/h1>/);
      assert.match(index, /Latest results of 2 experiments/);
      assert.match(index, /<h2\b[^>]*>A &lt; B &amp; /);
      assert.ok(index.indexOf('z_last.svg') < index.indexOf('a_first.svg'));
      assert.deepEqual(elements(index, 'button').filter(b => b.role === 'tab').map(b => b['aria-selected']), ['true', 'false']);
      assert.deepEqual(elements(index, 'section').filter(s => s.role === 'tabpanel').map(s => 'hidden' in s), [false, true]);
      assert.match(index, />DPI</);
      const plots = elements(index, 'img').filter(img => img.loading === 'lazy');
      assert.equal(plots.length, 2);
      assert.ok(plots.every(img => img.alt));
      assert.ok(elements(index, 'img').some(img => img.src === `${base}assets/panhard-icon.svg` && img.alt === ''));
      const pages = [index];
      for (const { id } of entries) {
        const detail = await readFile(join(root, 'dist', 'experiments', id, 'index.html'), 'utf8');
        const links = elements(detail, 'a');
        assert.ok(links.some(link => link.href === base + '?type=' + entries.find(e => e.id === id).type));
        for (const ext of ['png', 'svg']) {
          assert.ok(links.some(link => link.href === `${base}plots/${id}.${ext}` && 'download' in link));
          const original = await readFile(join(root, 'dist', 'plots', `${id}.${ext}`));
          assert.deepEqual(original, ext === 'png' ? png : Buffer.from(svg));
        }
        assert.equal(elements(detail, 'img').length, 1);
        assert.ok(elements(detail, 'script').some(script => script.type === 'module'));
        assert.deepEqual(elements(detail, 'button').filter(button => 'data-zoom' in button || 'data-fit' in button).map(button => button['aria-label']), ['Fit image']);
        const sliders = elements(detail, 'input').filter(input => 'data-zoom' in input);
        assert.deepEqual(sliders.map(({ type, min, max, value, 'aria-orientation': orientation }) =>
          [type, min, max, value, orientation]), [['range', '50', '500', '100', 'vertical']]);
        assert.ok(elements(detail, 'button').some(button => 'data-fit' in button && button['aria-disabled'] === 'true'));
        assert.ok(elements(detail, 'div').some(div => div['aria-label'] === 'Plot image' && div.tabindex === '0'));
        assert.equal(links.filter(link => 'download' in link).length, 2);
        pages.push(detail);
      }
      for (const html of pages) {
        assert.equal(elements(html, 'html')[0]['data-theme'], 'light');
        assert.ok(elements(html, 'meta').some(meta => meta.name === 'color-scheme' && meta.content === 'light'));
        assert.ok(elements(html, 'link').some(link => link.rel === 'icon' && link.href === `${base}assets/panhard-icon.svg`));
        assert.ok(elements(html, 'img').every(img => img.src.endsWith('.svg') && 'alt' in img));
        assert.ok(elements(html, 'link').some(link => link.rel === 'stylesheet' && link.href.startsWith(`${base}_astro/`)));
        for (const { href, src } of [...elements(html, 'a'), ...elements(html, 'img'), ...elements(html, 'link')]) {
          const url = href ?? src;
          if (!url || url.startsWith('#')) continue;
          assert.ok(url.startsWith(base), `URL outside base: ${url}`);
          const relative = url.split('?')[0].slice(base.length);
          const target = join(root, 'dist', relative, ...(url.split('?')[0].endsWith('/') ? ['index.html'] : []));
          assert.ok((await stat(target)).isFile(), url);
        }
      }
    }
    const interactive = join(root, 'public', 'plots', 'z_last.html');
    await writeFile(interactive, '<!doctype html><title>Demo</title>');
    const interactiveBuild = build('/ci-experiments/');
    assert.equal(interactiveBuild.status, 0, interactiveBuild.stdout + interactiveBuild.stderr);
    const interactivePage = await readFile(join(root, 'dist', 'experiments', 'z_last', 'index.html'), 'utf8');
    const actionRow = interactivePage.match(/<nav[^>]*aria-label="Download plot"[^>]*>([\s\S]*?)<\/nav>/)?.[1] ?? '';
    assert.match(actionRow, />Open raw<\/a>/);
    assert.deepEqual(elements(actionRow, 'button').map(button => button['data-export']), ['png', 'svg']);
    const interactiveIndex = await readFile(join(root, 'dist', 'index.html'), 'utf8');
    assert.ok(elements(interactiveIndex, 'img').some(img => img.src === '/ci-experiments/plots/z_last.svg'));
    assert.ok(elements(interactivePage, 'input').some(input => input['data-zoom'] === '' && input.min === '50' && input.max === '500'));
    assert.deepEqual(elements(interactivePage, 'button').filter(b => b['data-dimension']).map(b => b['data-dimension']), ['width', 'height']);
    assert.match(interactivePage, /data-fit[^>]*>100<\/button>/);
    assert.ok(elements(interactivePage, 'div').some(div => div.role === 'region' && div.tabindex === '0' && div['aria-label'] === 'Plot image'));
    assert.equal(elements(interactivePage, 'iframe')[0].src, '/ci-experiments/plots/z_last.html');
    assert.deepEqual(elements(interactivePage, 'button').filter(b => b['data-export'])
      .map(b => b['data-export']), ['png', 'svg']);
    await rm(interactive);
    for (const missing of [['svg'], ['png'], ['svg', 'png']]) {
      for (const ext of missing) await rm(join(root, 'public', 'plots', `z_last.${ext}`));
      for (const base of ['/', '/ci-experiments/']) {
        const result = build(base);
        assert.equal(result.status, 0, result.stdout + result.stderr);
        const index = await readFile(join(root, 'dist', 'index.html'), 'utf8');
        assert.equal(elements(index, 'a').filter(link => link.href?.startsWith(`${base}experiments/`)).length, 2);
        assert.match(index, /Latest results of 2 experiments/);
        assert.equal(elements(index, 'img').filter(img => img.loading === 'lazy').length, missing.includes('svg') ? 1 : 2);
        assert.equal(index.includes('SVG preview unavailable'), missing.includes('svg'));
        const detail = await readFile(join(root, 'dist', 'experiments', 'z_last', 'index.html'), 'utf8');
        assert.equal(elements(detail, 'img').length, missing.includes('svg') ? 0 : 1);
        assert.equal(detail.includes('Plot .svg was not found.'), missing.includes('svg'));
        assert.equal(elements(detail, 'button').filter(button => 'data-fit' in button).length, missing.includes('svg') ? 0 : 1);
        assert.equal(elements(detail, 'input').filter(input => 'data-zoom' in input).length, missing.includes('svg') ? 0 : 1);
        const links = elements(detail, 'a');
        assert.ok(links.some(link => link.href === base + '?type=' + entries[0].type));
        for (const ext of ['png', 'svg']) {
          assert.equal(links.some(link => link.href === `${base}plots/z_last.${ext}` && 'download' in link), !missing.includes(ext));
        }
        assert.equal(elements(detail, 'button').filter(button => 'disabled' in button).length, missing.length);
      }
      for (const ext of missing) await writeFile(join(root, 'public', 'plots', `z_last.${ext}`), ext === 'png' ? png : svg);
    }
    for (const stale of [true, false]) {
      await writeFile(metadata, JSON.stringify({ experiments: [{ ...entries[0], disable_reason: 'Paused <script>alert(1)</script> & slow' }] }));
      if (!stale) {
        for (const ext of ['svg', 'png']) await rm(join(root, 'public', 'plots', `z_last.${ext}`));
      }
      const result = build('/');
      assert.equal(result.status, 0, result.stdout + result.stderr);
      for (const file of ['index.html', 'experiments/z_last/index.html']) {
        const html = await readFile(join(root, 'dist', file), 'utf8');
        assert.match(html, /Paused &lt;script&gt;alert\(1\)&lt;\/script&gt; &amp; slow/);
        if (file === 'index.html') assert.match(html, /Latest results of 1 experiment\b/);
        assert.equal(elements(html, 'img').filter(img => img.src.includes('/plots/')).length, 0);
        assert.equal(elements(html, 'input').filter(input => 'data-zoom' in input).length, 0);
        assert.equal(elements(html, 'button').filter(button => 'data-fit' in button).length, 0);
        assert.equal(elements(html, 'a').filter(link => 'download' in link).length, 0);
        assert.ok(!html.includes('SVG preview unavailable') && !html.includes('Plot .svg was not found.'));
      }
    }
    await writeFile(metadata, JSON.stringify({ experiments: [
      entries[0], { ...entries[1], options: { ranking: 1 } },
      { ...entries[0], id: 'ranked_rni', options: { ranking: 'rni' }, disable_reason: 'Paused RNI' },
    ] }));
    const grouped = build('/');
    assert.equal(grouped.status, 0, grouped.stdout + grouped.stderr);
    const groupedHtml = await readFile(join(root, 'dist', 'index.html'), 'utf8');
    const panels = [...groupedHtml.matchAll(/<section[^>]*role="tabpanel"[^>]*>([\s\S]*?)<\/section>/g)];
    assert.deepEqual(panels.map(panel => elements(panel[1], 'a').map(link => link.href)), [
      ['/experiments/z_last/', '/experiments/ranked_rni/'], ['/experiments/a_first/'],
    ]);
    assert.match(panels[0][1], /Paused RNI/);
    assert.match(panels[0][1], />RNI</);
    await writeFile(metadata, JSON.stringify({ experiments: [{ id: '../outside', title: 'Unsafe' }] }));
    const unsafe = build('/');
    assert.notEqual(unsafe.status, 0);
    assert.match(unsafe.stdout + unsafe.stderr, /Invalid experiment id/);
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});

test('Table and BBH reports render at both base paths and respect disabled entries', async () => {
  const root = await mkdtemp(join(tmpdir(), 'table-gallery-build-'));
  try {
    await cp(join(site, 'src'), join(root, 'src'), { recursive: true });
    for (const file of ['package.json', 'astro.config.mjs']) await cp(join(site, file), join(root, file));
    await symlink(join(site, 'node_modules'), join(root, 'node_modules'), 'dir');
    await mkdir(join(root, 'public', 'plots'), { recursive: true });
    const metadata = join(root, 'experiments.json');
    const active = { id: 'classification', title: 't5 classification', type: 't5_classification' };
    const disabled = { ...active, id: 'paused', disable_reason: 'Awaiting four trials <&>' };
    const bbh = { id: '36_bbh_failure_discovery', title: 'BBH', type: 'bbh_failure_discovery' };
    await writeFile(metadata, JSON.stringify({ experiments: [active, disabled, bbh] }));
    for (const k of ['10', 'all']) {
      const dir = join(root, 'public', 'plots', bbh.id, 'k-' + k);
      await mkdir(join(dir, 'tasks'), { recursive: true });
      for (const file of ['fig-2', 'fig-3', 'fig-4', 'table-1', 'tasks/navigate']) {
        await writeFile(join(dir, file + '.png'), png);
        await writeFile(join(dir, file + '.pdf'), '%PDF');
      }
      for (const file of ['apfd.csv', 'comparison.csv']) await writeFile(join(dir, file), 'task');
    }
    for (const file of ['accuracy.csv', 'wilcoxon.csv']) {
      await writeFile(join(root, 'public', 'plots', bbh.id, file), 'task');
    }
    for (const { id } of [active, disabled]) {
      await writeFile(join(root, 'public', 'plots', `${id}.html`), '<!doctype html><table></table>');
    }
    for (const base of ['/', '/ci-experiments/']) {
      const result = spawnSync(process.execPath, [join(site, 'node_modules', 'astro', 'bin', 'astro.mjs'), 'build'], {
        cwd: root,
        env: { ...process.env, ASTRO_TELEMETRY_DISABLED: '1', EXPERIMENTS_FILE: metadata, BASE_PATH: base, SITE_URL: 'https://example.github.io' },
        encoding: 'utf8',
        timeout: 120_000,
      });
      assert.equal(result.status, 0, result.stdout + result.stderr);
      const index = await readFile(join(root, 'dist', 'index.html'), 'utf8');
      assert.match(index, />Results table</);
      const report = await readFile(join(root, 'dist', 'experiments', bbh.id, 'index.html'), 'utf8');
      const prefix = base + 'plots/' + bbh.id + '/';
      for (const { href, src } of [...elements(report, 'a'), ...elements(report, 'img')]) {
        const url = href ?? src;
        if (url.startsWith('#') || url.startsWith(base + '?')) continue;
        assert.ok(url.startsWith(prefix), url);
        assert.ok((await stat(join(root, 'dist', url.slice(base.length)))).isFile(), url);
      }
      assert.ok(index.includes(prefix + 'k-10/fig-2.png'));
      assert.doesNotMatch(report, /data-export|data-zoom|data-fit|Download plot/);
      for (const k of ['10', 'all']) {
        for (const file of ['table-1.png', 'fig-2.pdf', 'fig-3.png', 'fig-4.png', 'comparison.csv', 'apfd.csv', 'tasks/navigate.png']) {
          assert.ok(report.includes(prefix + 'k-' + k + '/' + file), file);
        }
      }
      assert.ok(report.includes(prefix + 'accuracy.csv') && report.includes(prefix + 'wilcoxon.csv'));
      for (const entry of [active, disabled]) {
        const detail = await readFile(join(root, 'dist', 'experiments', entry.id, 'index.html'), 'utf8');
        assert.ok(elements(detail, 'a').some(a => a.href === `${base}?type=t5_classification`));
        assert.doesNotMatch(detail, /data-export|data-zoom|data-fit|Download plot/);
        assert.equal(elements(detail, 'script').length, 0);
        const frames = elements(detail, 'iframe');
        if (entry.disable_reason) {
          assert.match(detail, /Awaiting four trials &lt;&amp;&gt;/);
          assert.equal(frames.length, 0);
        } else {
          assert.equal(frames.length, 1);
          assert.equal(frames[0].src, `${base}plots/classification.html`);
          assert.equal(frames[0].title, active.title);
          assert.ok(!('data-figure-id' in frames[0]));
        }
      }
    }
  } finally {
    await rm(root, { recursive: true, force: true });
  }
});
