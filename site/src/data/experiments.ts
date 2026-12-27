import { readFileSync, statSync } from 'node:fs';
import { resolve } from 'node:path';

export type Experiment = { id: string; title: string; type: string; options?: { ranking?: 'dpi' | 'rni' }; disable_reason?: string; hasBbh?: boolean; hasHtml?: boolean; hasSvg: boolean; hasPng: boolean };

export function loadExperiments(
  configFile = process.env.EXPERIMENTS_FILE || resolve('../experiments.json'),
  plotsDir = resolve('public/plots'),
): Experiment[] {
  const config = JSON.parse(readFileSync(configFile, 'utf8'));
  if (!config || !Array.isArray(config.experiments)) {
    throw new Error('Expected an experiments array in experiments.json');
  }
  const seen = new Set<string>();
  return config.experiments.map((entry: unknown) => {
    const { id, title, type, options, disable_reason } = (entry ?? {}) as Partial<Experiment>;
    if (typeof id !== 'string' || !/^[A-Za-z0-9_-]+$/.test(id)) {
      throw new Error(`Invalid experiment id: ${id}`);
    }
    if (typeof type !== 'string' || !type.trim()) throw new Error(`Missing experiment type for ${id}`);
    if (seen.has(id)) throw new Error(`Duplicate experiment id: ${id}`);
    seen.add(id);
    if (typeof title !== 'string' || !title.trim()) {
      throw new Error(`Missing title for experiment: ${id}`);
    }
    if (Object.hasOwn(entry as object, 'disable_reason') &&
        (typeof disable_reason !== 'string' || !disable_reason.trim())) {
      throw new Error(`Invalid disable_reason for experiment: ${id}`);
    }
    return {
      ...(disable_reason === undefined ? {} : { disable_reason }),
      id,
      title,
      type: type === 'coverage_with_filter' ? 'coverage_with_filter_fast' : type,
      ...(type.endsWith('_panhard') && (options?.ranking === 'dpi' || options?.ranking === 'rni')
        ? { options: { ranking: options.ranking } } : {}),
      ...(statSync(resolve(plotsDir, `${id}.html`), { throwIfNoEntry: false })?.isFile() ? { hasHtml: true } : {}),
      ...(type === 'bbh_failure_discovery' ? {
        hasBbh: ['table-1', 'fig-2', 'fig-3', 'fig-4'].every(file =>
          statSync(resolve(plotsDir, id, 'k-all', `${file}.png`), { throwIfNoEntry: false })?.isFile()) &&
          !!statSync(resolve(plotsDir, id, 'k-all/tasks'), { throwIfNoEntry: false })?.isDirectory(),
      } : {}),
      hasSvg: statSync(resolve(plotsDir, `${id}.svg`), { throwIfNoEntry: false })?.isFile() ?? false,
      hasPng: statSync(resolve(plotsDir, `${id}.png`), { throwIfNoEntry: false })?.isFile() ?? false,
    };
  });
}
