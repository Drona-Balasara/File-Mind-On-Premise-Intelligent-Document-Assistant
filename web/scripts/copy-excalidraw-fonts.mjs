// Self-host Excalidraw's fonts (served at /excalidraw/fonts): File Mind runs on a LAN that may
// have no internet, and Excalidraw otherwise fetches them from a CDN. Xiaolai (13 MB of CJK
// glyphs) is left out: for CJK text Excalidraw then tries esm.sh (font files only, never board
// content), and offline it falls back to the system font.
import { cpSync, rmSync } from 'node:fs'

const from = 'node_modules/@excalidraw/excalidraw/dist/prod/fonts'
const to = 'public/excalidraw/fonts'
rmSync(to, { recursive: true, force: true })
cpSync(from, to, { recursive: true, filter: (src) => !/[\\/]Xiaolai([\\/]|$)/.test(src) })
