import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { AnchoredMenu } from '../AnchoredMenu'

describe('AnchoredMenu', () => {
  let main: DOMRect
  let anchor: DOMRect
  const disconnect = vi.fn()

  beforeEach(() => {
    main = new DOMRect(0, 0, 360, 700)
    anchor = new DOMRect(12, 72, 83, 36)
    vi.stubGlobal('visualViewport', undefined)
    vi.stubGlobal('ResizeObserver', class {
      observe() {}
      disconnect = disconnect
    })
    vi.spyOn(HTMLElement.prototype, 'getBoundingClientRect').mockImplementation(function (this: HTMLElement) {
      return this.tagName === 'MAIN' ? main : anchor
    })
  })

  afterEach(() => {
    vi.restoreAllMocks()
    vi.unstubAllGlobals()
  })

  function show() {
    const { unmount } = render(<main><div><AnchoredMenu className="menu">Filters</AnchoredMenu></div></main>)
    return { menu: screen.getByText('Filters'), unmount }
  }

  it('keeps the whole menu visible on a phone and moves it past a sidebar on resize', () => {
    const { menu, unmount } = show()
    expect(menu).toHaveStyle({ left: '8px', width: '320px', top: '112px' })
    main = new DOMRect(224, 0, 544, 700)
    anchor = new DOMRect(245, 100, 120, 40)
    fireEvent(window, new Event('resize'))
    expect(menu).toHaveStyle({ left: '232px', width: '320px', top: '144px' })
    unmount()
    expect(disconnect).toHaveBeenCalled()
  })

  it('shrinks to the available width and opens above the trigger after scrolling', () => {
    main = new DOMRect(0, 0, 300, 600)
    const { menu } = show()
    expect(menu).toHaveStyle({ width: '284px' })
    anchor = new DOMRect(190, 500, 94, 40)
    fireEvent.scroll(document)
    expect(menu).toHaveStyle({ top: '496px', maxHeight: '488px', transform: 'translateY(-100%)' })
  })

  it('fits a compact visual viewport when the on-screen keyboard opens', () => {
    const viewport = Object.assign(new EventTarget(), { offsetLeft: 0, offsetTop: 0, width: 360, height: 700 })
    vi.stubGlobal('visualViewport', viewport)
    const { menu } = show()
    Object.assign(viewport, { offsetTop: 20, height: 200 })
    viewport.dispatchEvent(new Event('resize'))
    expect(menu).toHaveStyle({ top: '28px', maxHeight: '184px' })
  })
})
