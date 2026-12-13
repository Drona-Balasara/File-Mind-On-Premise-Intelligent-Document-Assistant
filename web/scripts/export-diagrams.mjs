// Draw each docs/architecture/*.excalidraw as an SVG beside it, for GitHub, which cannot show
// .excalidraw files. Excalidraw's own exporter runs in a browser on a Vite server, so the SVG
// looks as it does in Excalidraw, with its fonts embedded. Run: npm run diagrams
import { readdir, readFile, writeFile } from 'node:fs/promises'
import path from 'node:path'
import { fileURLToPath } from 'node:url'
import { chromium } from '@playwright/test'
import { createServer } from 'vite'

const web = fileURLToPath(new URL('..', import.meta.url))
const docs = path.join(web, '..', 'docs', 'architecture')

const server = await createServer({ root: web, logLevel: 'error', server: { port: 0 } })
await server.listen()
// The installed Edge when there is one, else Playwright's Chromium.
const browser = await chromium.launch({ channel: 'msedge' }).catch(() => chromium.launch())
try {
  const page = await browser.newPage()
  await page.goto(new URL('scripts/diagrams.html', server.resolvedUrls.local[0]).href)
  await page.waitForFunction(() => window.excalidraw)
  for (const name of (await readdir(docs)).filter((f) => f.endsWith('.excalidraw'))) {
    const scene = JSON.parse(await readFile(path.join(docs, name), 'utf8'))
    const svg = await page.evaluate(async ({ elements, appState, files }) => {
      const out = await window.excalidraw.exportToSvg({
        elements,
        appState: { ...appState, exportBackground: true, exportWithDarkMode: false },
        files: files ?? {},
      })
      return out.outerHTML
    }, scene)
    const target = name.replace(/\.excalidraw$/, '.svg')
    await writeFile(path.join(docs, target), `${svg}\n`)
    console.log(`docs/architecture/${target}`)
  }
} finally {
  await browser.close()
  await server.close()
}
