#!/usr/bin/env node
/*
 * Copies casebook-core's shared look into src/core/, at one of its tags:
 *
 *     node tools/update_core.mjs v0.2.5 [path to a casebook-core clone]
 *
 * The copies are committed, so build.py needs neither Node nor the network. Don't edit them here: change casebook-core,
 * tag it, and run this again. Needs Node 22.13 or later.
 */
import { execFileSync } from 'node:child_process';
import { mkdirSync, writeFileSync } from 'node:fs';
import { stripTypeScriptTypes } from 'node:module';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const STYLES = ['tokens', 'buttons', 'fields', 'slides', 'overlays'];
const here = dirname(fileURLToPath(import.meta.url));
const [tag, clone = resolve(here, '../../casebook-core')] = process.argv.slice(2);
if (!/^v\d+\.\d+\.\d+$/.test(tag ?? '')) {
  console.error('Which version? For example: node tools/update_core.mjs v0.2.5');
  process.exit(1);
}
const read = (path) => execFileSync('git', ['-C', clone, 'show', `${tag}:${path}`], { encoding: 'utf8' });
const note = `/* casebook-core ${tag}, copied by tools/update_core.mjs. Don't edit it here. */\n`;
const out = resolve(here, '../src/core');
mkdirSync(out, { recursive: true });
for (const name of STYLES) writeFileSync(`${out}/${name}.css`, note + read(`styles/${name}.css`));
// Types come out as spaces: close them up, and drop the blank lines where an interface was.
const slides = stripTypeScriptTypes(read('src/slides.ts'))
  .replace(/^export /gm, '')
  .replace(/(\S) {3,}(?=[(),])/g, '$1')
  .replace(/ {3,}(?==>)/g, ' ')
  .replace(/[ \t]+$/gm, '')
  .replace(/\n{3,}/g, '\n\n');
writeFileSync(`${out}/slides.js`, note + slides);
console.log(`src/core is casebook-core ${tag}`);
