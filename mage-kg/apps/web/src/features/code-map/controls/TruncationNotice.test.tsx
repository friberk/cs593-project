import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import type { Level } from '../projection/types'
import { TruncationNotice } from './TruncationNotice'

function notice({
  shown = 1500,
  truncated = 840,
  level = 'module',
}: {
  shown?: number
  truncated?: number
  level?: Level
} = {}) {
  const onShowPackages = vi.fn()
  render(
    <TruncationNotice
      shown={shown}
      truncated={truncated}
      level={level}
      onShowPackages={onShowPackages}
    />,
  )
  return { onShowPackages, user: userEvent.setup() }
}

describe('the truncation notice', () => {
  it('appears only when the node limit truncates', () => {
    notice({ truncated: 0 })

    expect(screen.queryByRole('status')).toBeNull()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('says how many nodes are drawn of how many there are, and how to see the rest', () => {
    notice({ shown: 1500, truncated: 840 })

    expect(screen.getByRole('status')).toHaveTextContent(
      'Showing 1,500 of 2,340 nodes. Close packages or switch to Packages to see the rest.',
    )
  })

  it('counts a cut of one', () => {
    notice({ shown: 1500, truncated: 5 })

    expect(screen.getByRole('status')).toHaveTextContent(
      'Showing 1,500 of 1,505 nodes.',
    )
  })

  it('writes its figures in the interface font, with tabular figures', () => {
    notice({ shown: 1500, truncated: 840 })

    // numbers in the chrome are the interface font with tabular figures: monospace is for code
    expect(screen.getByText('1,500')).toHaveClass('font-sans', 'tabular-nums')
    expect(screen.getByText('2,340')).toHaveClass('font-sans', 'tabular-nums')
    expect(screen.getByText('1,500')).not.toHaveClass('font-mono')
  })

  it('offers Show packages at the Modules level, and switches to it', async () => {
    const { user, onShowPackages } = notice()

    await user.click(screen.getByRole('button', { name: 'Show packages' }))

    expect(onShowPackages).toHaveBeenCalledOnce()
  })

  it('offers nothing at the Packages level, which is where it sends the user', () => {
    notice({ level: 'package' })

    expect(screen.getByRole('status')).toBeVisible()
    expect(screen.queryByRole('button', { name: 'Show packages' })).toBeNull()
  })
})
