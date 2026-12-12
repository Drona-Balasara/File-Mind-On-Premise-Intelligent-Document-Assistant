/** A stable rough.js seed from a name, so a border never wiggles between renders. */
export function seedOf(name: string): number {
  let h = 2166136261 // FNV-1a
  for (let i = 0; i < name.length; i++) {
    h ^= name.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  return (h >>> 0) % 2147483646 + 1 // rough.js wants a positive 31-bit seed
}
