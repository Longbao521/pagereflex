// Run with `node examples/guide.js` or pass 0 to pick a free local port.
import { createServer } from 'node:http';
import { realpathSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

export function guideServer() {
  let visits = 0;
  const pages = new Map([
    ['/', ['Documentation', () => '<a href="/guide">Guide</a>']],
    ['/guide', ['Guide', () => '<a href="/installation">Installation</a>']],
    ['/installation', ['Installation', () => `<p>Live visit #${++visits}</p>`]],
  ]);
  return createServer((req, res) => {
    const page = pages.get(req.url);
    if (!page || req.method !== 'GET') return res.writeHead(404).end();
    const [title, content] = page;
    res.writeHead(200, {'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store'});
    res.end(`<!doctype html><title>${title}</title><main><h1>${title}</h1>${content()}</main>`);
  });
}

if (process.argv[1] && realpathSync(process.argv[1]) === fileURLToPath(import.meta.url)) {
  const server = guideServer();
  server.listen(Number(process.argv[2] ?? 4173), '127.0.0.1', () => {
    console.log(`http://127.0.0.1:${server.address().port}/`);
  });
}
