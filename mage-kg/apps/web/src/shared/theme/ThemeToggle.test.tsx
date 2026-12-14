import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { TooltipProvider } from '@/components/ui/tooltip'
import { setMediaFeatures } from '@/test/matchMedia'
import { ThemeProvider } from './ThemeProvider'
import { ThemeToggle } from './ThemeToggle'

beforeEach(() => {
  localStorage.clear()
})

afterEach(() => {
  document.documentElement.classList.remove('dark')
  document.documentElement.style.colorScheme = ''
  localStorage.clear()
})

function renderToggle(stored?: string) {
  if (stored) localStorage.setItem('mage-theme', stored)
  render(
    <ThemeProvider>
      <TooltipProvider>
        <ThemeToggle />
      </TooltipProvider>
    </ThemeProvider>,
  )
  return userEvent.setup()
}

describe('ThemeToggle', () => {
  it('offers dark while the light theme shows', () => {
    renderToggle('light')

    const toggle = screen.getByRole('button', {
      name: 'Switch to dark theme',
    })
    // lucide names each icon in a class; there is no accessible query for a glyph.
    expect(toggle.querySelector('svg')).toHaveClass('lucide-sun')
  })

  it('offers light while the dark theme shows', () => {
    renderToggle('dark')

    const toggle = screen.getByRole('button', {
      name: 'Switch to light theme',
    })
    expect(toggle.querySelector('svg')).toHaveClass('lucide-moon')
  })

  it('switches to dark and stores the choice', async () => {
    const user = renderToggle('light')

    await user.click(
      screen.getByRole('button', { name: 'Switch to dark theme' }),
    )

    expect(document.documentElement).toHaveClass('dark')
    expect(localStorage.getItem('mage-theme')).toBe('dark')
    expect(
      screen.getByRole('button', { name: 'Switch to light theme' }),
    ).toBeInTheDocument()
  })

  it('switches from system to the opposite of what shows', async () => {
    setMediaFeatures({ prefersDark: true })
    const user = renderToggle('system')

    await user.click(
      screen.getByRole('button', { name: 'Switch to light theme' }),
    )

    expect(document.documentElement).not.toHaveClass('dark')
    expect(localStorage.getItem('mage-theme')).toBe('light')
  })
})
