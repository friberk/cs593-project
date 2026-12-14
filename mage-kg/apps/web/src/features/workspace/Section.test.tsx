import { render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import { Section } from './Section'

describe('a section of the details card', () => {
  it('names itself by its label, and draws its count beside it', () => {
    render(
      <Section label="Imports" count={3}>
        <p>rows</p>
      </Section>,
    )

    expect(screen.getByRole('region', { name: 'Imports' })).toBeVisible()
    expect(screen.getByText('3')).toBeVisible()
  })

  it('sets its count in Geist with tabular figures: a count is not code', () => {
    render(
      <Section label="Imports" count={3}>
        <p>rows</p>
      </Section>,
    )

    const count = screen.getByText('3')
    expect(count).toHaveClass('font-sans', 'tabular-nums')
    expect(count).not.toHaveClass('font-mono')
  })

  it('draws no count when it has none', () => {
    render(
      <Section label="Source" heading={false}>
        <p>rows</p>
      </Section>,
    )

    expect(screen.getByRole('region', { name: 'Source' })).toBeVisible()
    expect(screen.queryByText(/^\d+$/)).toBeNull()
  })
})
