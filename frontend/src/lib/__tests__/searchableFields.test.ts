import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { expect, it } from 'vitest'

it('uses searchable dropdowns throughout the panel', async () => {
  const sources = readdirSync('src', { recursive: true, encoding: 'utf8' })
    .filter(file => /\.tsx$/.test(file) && !file.includes('__tests__'))
  expect(sources.length).toBeGreaterThan(0)
  const nativeFields: string[] = []
  for (const file of sources) {
    const source = readFileSync(join('src', file), 'utf8')
    if (!/<\s*select\b/.test(source)) continue
    // A reference to a select in documentation or a string is harmless.
    const ts = await import('typescript')
    const tree = ts.createSourceFile(file, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
    function visit(node: import('typescript').Node) {
      if ((ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) && node.tagName.getText() === 'select') {
        nativeFields.push(file + ':' + (tree.getLineAndCharacterOfPosition(node.getStart()).line + 1))
      }
      ts.forEachChild(node, visit)
    }
    visit(tree)
  }
  expect(nativeFields, 'Use SearchableSelect for dropdowns').toEqual([])
})
