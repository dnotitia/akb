import { cleanup, render, waitFor } from '@testing-library/react'
import { userEvent } from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'

import { MarkdownEditor, MarkdownViewer } from '../src/index.js'

async function renderViewerLink(markdown: string) {
  const { container } = render(<MarkdownViewer markdown={markdown} />)
  await waitFor(() => expect(container.querySelector('.ProseMirror a')).toBeInTheDocument())
  return container.querySelector<HTMLAnchorElement>('.ProseMirror a')!
}

describe('rendered link policy', () => {
  afterEach(cleanup)

  it.each([
    ['javascript', '[Open](javascript:alert(1))'],
    ['mixed-case javascript', '[Open](JaVaScRiPt:alert(1))'],
    ['data', '[Open](data:text/html;base64,PHNjcmlwdD5hbGVydCgxKTwvc2NyaXB0Pg==)'],
    ['vbscript', '[Open](vbscript:msgbox(1))'],
    ['tab-split javascript', '[Open](<java\tscript:alert(1)>)'],
    ['space-prefixed javascript', '[Open](< javascript:alert(1)>)'],
    ['control-prefixed javascript', '[Open](<\u0001javascript:alert(1)>)'],
    ['protocol-relative', '[Open](//example.com/path)'],
  ])('renders a %s destination as text without an href', async (_name, markdown) => {
    const link = await renderViewerLink(markdown)

    expect(link).toHaveTextContent('Open')
    expect(link).not.toHaveAttribute('href')
  })

  it('renders a javascript autolink as text without an href', async () => {
    const link = await renderViewerLink('<javascript:alert(1)>')

    expect(link).toHaveTextContent('javascript:alert(1)')
    expect(link).not.toHaveAttribute('href')
  })

  it.each([
    'https://example.com/guide',
    'HTTP://example.com',
    'mailto:owner@example.com',
    'tel:+15550100',
    'akb://team/coll/notes/doc/guide.md',
    '/vault/team',
    'docs/guide.md',
    '../guide.md',
    '#section',
    '?page=2',
  ])('keeps %s navigable', async href => {
    const link = await renderViewerLink(`[Open](${href})`)

    expect(link).toHaveTextContent('Open')
    expect(link).toHaveAttribute('href', href)
  })

  it.each([
    ['does not open a refused', '[Open](javascript:alert(1))', []],
    ['opens an allowed', '[Open](https://example.com)', [['https://example.com/', '_blank']]],
  ])('%s link clicked in the editor', async (_name, markdown, calls) => {
    const user = userEvent.setup()
    const open = vi.spyOn(window, 'open').mockReturnValue(null)
    const { container } = render(<MarkdownEditor markdown={markdown} />)
    await waitFor(() => expect(container.querySelector('.ProseMirror a')).toBeInTheDocument())

    await user.click(container.querySelector('.ProseMirror a')!)

    expect(open.mock.calls).toEqual(calls)
  })

  it('keeps a refused destination in canonical Markdown after an edit', async () => {
    const user = userEvent.setup()
    const onChange = vi.fn()
    const { container } = render(
      <MarkdownEditor markdown="[Open](javascript:alert(1))" onChange={onChange} />,
    )
    const editor = container.querySelector<HTMLElement>('.ProseMirror')!
    await waitFor(() => expect(editor.querySelector('a')).toBeInTheDocument())
    expect(editor.querySelector('a')).not.toHaveAttribute('href')

    await user.click(editor)
    await user.keyboard('!')

    await waitFor(() => expect(onChange).toHaveBeenCalled())
    const markdown = String(onChange.mock.lastCall?.[0])
    expect(markdown).toContain('!')
    expect(markdown).toContain('](javascript:alert(1))')
  })
})
