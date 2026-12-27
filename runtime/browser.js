import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { mkdtemp, rm } from 'node:fs/promises';
import { chromium } from 'playwright';
import { Failure } from './core.js';
import { adapter, executable, withAdapter } from './adapters.js';

const systemBrowsers = [
  '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
  '/Applications/Chromium.app/Contents/MacOS/Chromium',
  '/usr/bin/google-chrome-stable', '/usr/bin/google-chrome', '/usr/bin/chromium',
  '/usr/bin/chromium-browser', '/snap/bin/chromium',
];

export function findChrome(env = process.env, candidates = systemBrowsers) {
  if (env.PAGEREFLEX_CHROMIUM) {
    if (!executable(env.PAGEREFLEX_CHROMIUM)) throw new Failure('Invalid PAGEREFLEX_CHROMIUM path');
    return env.PAGEREFLEX_CHROMIUM;
  }
  return [...candidates, chromium.executablePath()].find(executable);
}

let installing;
async function ensureChrome() {
  const file = findChrome();
  if (file) return file;
  if (process.env.PAGEREFLEX_OFFLINE === '1') throw new Failure('No Chrome found in offline mode');
  const cli = fileURLToPath(new URL('cli.js', import.meta.resolve('playwright/package.json')));
  try {
    installing ??= promisify(execFile)(process.execPath, [cli, 'install', 'chromium', '--no-shell'],
      {timeout: 300000, maxBuffer: 4 * 1024 * 1024});
    await installing;
    if (executable(chromium.executablePath())) return chromium.executablePath();
  } catch {
    // Avoid writing download progress to the MCP transport.
  } finally {
    installing = undefined;
  }
  throw new Failure('Chromium installation failed. Check network or set PAGEREFLEX_CHROMIUM.');
}

export function address(raw, allowed) {
  let url;
  try { url = new URL(raw); } catch { throw new Failure('Invalid URL'); }
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password ||
      (allowed && !allowed.has(url.origin))) throw new Failure('Origin not allowed');
  return url;
}

export function originOf(raw) {
  const url = address(raw);
  if (url.href !== url.origin + '/') throw new Failure('Expected an origin without path or query');
  return url.origin;
}

// Playwright follows redirects on route.continue(). Inspect the first response
// ourselves so a redirect can never silently expand the host's origin grant.
async function restrict(context, origin) {
  await context.routeWebSocket('**/*', socket => socket.close());
  await context.route('**/*', async route => {
    const req = route.request();
    try {
      if (req.method() === 'GET' && address(req.url()).origin === origin) {
        const response = await route.fetch({maxRedirects: 0, timeout: 15000});
        try {
          if (response.status() < 300 || response.status() >= 400) {
            await route.fulfill({response});
            return;
          }
        } finally {
          await response.dispose();
        }
      }
    } catch {
      // Block unsupported requests and transport failures.
    }
    await route.abort().catch(() => {});
  });
}

export async function visit(url, driver, run) {
  const tool = adapter(driver);
  const executablePath = await ensureChrome();
  // A short private directory keeps the optional adapters' Unix socket paths valid.
  const home = await mkdtemp('/tmp/pagereflex-');
  const profile = join(home, 'profile');
  let context;
  try {
    const proxy = process.env.PAGEREFLEX_PROXY;
    context = await chromium.launchPersistentContext(profile, {
      ...(proxy ? {proxy: {server: proxy, bypass: '127.0.0.1,localhost,[::1]'}} : {}),
      headless: true, executablePath, serviceWorkers: 'block', acceptDownloads: false,
      locale: 'zh-CN', viewport: {width: 1280, height: 900},
      env: {HOME: home, PATH: process.env.PATH, LANG: 'en_US.UTF-8'},
      args: tool ? ['--remote-debugging-port=0'] : [],
    });
    context.setDefaultTimeout(12000);
    await restrict(context, url.origin);
    const loaded = new Set();
    context.on('response', res => {
      if (res.ok() && res.request().isNavigationRequest()) loaded.add(res.url());
    });
    const ready = async () => {
      const pages = context.pages().filter(p => p.url() === url.href);
      if (pages.length !== 1 || !loaded.has(url.href.split('#')[0])) {
        throw new Failure('Expected one successful navigation to the requested URL');
      }
      const [page] = pages;
      await page.waitForLoadState('domcontentloaded');
      if (page.url() !== url.href) throw new Failure('Unexpected page change');
      return run(page);
    };
    if (tool) return await withAdapter(driver, tool, home, profile, url.href, ready);
    const [page] = context.pages();
    await page.goto(url.href, {waitUntil: 'domcontentloaded', timeout: 20000});
    return await ready();
  } catch (error) {
    if (error instanceof Failure) throw error;
    throw new Failure('Browser operation failed. Check Chrome, page availability and origin restrictions.');
  } finally {
    await context?.close().catch(() => {});
    await rm(home, {recursive: true, force: true});
  }
}
