// Self-host Excalidraw's fonts (served at /excalidraw/fonts): File Mind runs on a LAN that may
// have no internet, and Excalidraw otherwise fetches them from a CDN. That includes Xiaolai,
// 13 MB of Chinese, Japanese and Korean glyphs in 209 small files: a browser fetches only the
// files for the characters on the board. Their licenses: public/licenses/Excalidraw-fonts.txt.
import { cpSync, rmSync } from 'node:fs'

const from = 'node_modules/@excalidraw/excalidraw/dist/prod/fonts'
const to = 'public/excalidraw/fonts'
rmSync(to, { recursive: true, force: true })
cpSync(from, to, { recursive: true })
