import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { pageHeading, pageHeadingRef } from './pageHeading'

function Page({ name }: { name: string }) {
  return (
    <h1 ref={pageHeadingRef} tabIndex={-1}>
      {name}
    </h1>
  )
}

describe('pageHeading', () => {
  it('is the heading of the page that is on screen', () => {
    render(<Page name="First" />)
    expect(pageHeading()).toBe(screen.getByRole('heading', { name: 'First' }))
  })

  it('is nothing once the page is gone', () => {
    const { unmount } = render(<Page name="First" />)
    unmount()
    expect(pageHeading()).toBeNull()
  })

  it('stays the new page’s heading when the old page goes after the new one arrived', () => {
    const { unmount } = render(<Page name="Old" />)
    render(<Page name="New" />)

    unmount()

    expect(pageHeading()).toBe(screen.getByRole('heading', { name: 'New' }))
  })
})
