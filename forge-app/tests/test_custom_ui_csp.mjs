import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import test from 'node:test';

const STATIC_ROOT = path.resolve('forge-app/static');

for (const appName of ['console', 'replay']) {
  test(`Custom UI ${appName} complies with Forge strict CSP (no inline styles/scripts)`, () => {
    const htmlPath = path.join(STATIC_ROOT, appName, 'index.html');
    const html = fs.readFileSync(htmlPath, 'utf-8');

    // Forge blocks inline style="" and inline <script>...</script> under strict CSP
    assert.equal(/\sstyle\s*=/.test(html), false, `${appName}/index.html must not contain inline style="..."`);
    assert.equal(/<script(?![^>]*\bsrc=)[^>]*>/i.test(html), false, `${appName}/index.html must not contain inline <script>`);

    // Verify all referenced local assets exist
    for (const match of html.matchAll(/(?:src|href)="([^"]+)"/g)) {
      const rel = match[1];
      if (/^https?:\/\//.test(rel)) continue;
      const assetPath = path.join(STATIC_ROOT, appName, rel);
      assert.equal(fs.existsSync(assetPath), true, `Missing referenced asset: ${assetPath}`);
    }
  });
}
