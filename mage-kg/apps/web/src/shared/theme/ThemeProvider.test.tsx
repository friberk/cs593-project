import { act, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { setMediaFeatures } from '@/test/matchMedia'
import { ThemeProvider, useTheme } from './ThemeProvider'

function Probe() {
  const { theme, resolvedTheme, setTheme } = useTheme()
  return (
    <>
      <p>
        theme:{theme} resolved:{resolvedTheme}
      </p>
      <button type="button" onClick={() => setTheme('dark')}>
        Choose dark
      </button>
      <button type="button" onClick={() => setTheme('system')}>
        Choose system
      </button>
    </>
  )
}

function renderProbe() {
  return render(
    <ThemeProvider>
      <Probe />
    </ThemeProvider>,
  )
}

const root = document.documentElement

afterEach(() => {
  vi.restoreAllMocks()
  root.classList.remove('dark')
  root.style.colorScheme = ''
})

describe('ThemeProvider', () => {
  it('follows the system preference by default', () => {
    setMediaFeatures({ prefersDark: true })
    renderProbe()
    expect(root).toHaveClass('dark')
    expect(screen.getByText('theme:system resolved:dark')).toBeInTheDocument()
  })

  it('follows a live system change while theme is system', () => {
    renderProbe()
    expect(root).not.toHaveClass('dark')
    act(() => setMediaFeatures({ prefersDark: true }))
    expect(root).toHaveClass('dark')
    expect(screen.getByText('theme:system resolved:dark')).toBeInTheDocument()
    act(() => setMediaFeatures({ prefersDark: false }))
    expect(root).not.toHaveClass('dark')
  })

  it('ignores a live system change once the theme is explicit', async () => {
    renderProbe()
    await userEvent.click(screen.getByRole('button', { name: 'Choose dark' }))
    act(() => setMediaFeatures({ prefersDark: true }))
    act(() => setMediaFeatures({ prefersDark: false }))
    expect(root).toHaveClass('dark')
  })

  it('returns to the current system preference when switching back to system', async () => {
    renderProbe()
    await userEvent.click(screen.getByRole('button', { name: 'Choose dark' }))
    act(() => setMediaFeatures({ prefersDark: true }))
    await userEvent.click(screen.getByRole('button', { name: 'Choose system' }))
    expect(root).toHaveClass('dark')
    expect(screen.getByText('theme:system resolved:dark')).toBeInTheDocument()
  })

  it('throws when useTheme is used outside a ThemeProvider', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    expect(() => render(<Probe />)).toThrow(
      'useTheme must be used inside a ThemeProvider',
    )
  })

  it('persists an explicit choice', async () => {
    const first = renderProbe()
    await userEvent.click(screen.getByRole('button', { name: 'Choose dark' }))
    expect(localStorage.getItem('mage-theme')).toBe('dark')
    first.unmount()
    renderProbe()
    expect(screen.getByText('theme:dark resolved:dark')).toBeInTheDocument()
  })

  it('ignores an unknown stored value', () => {
    localStorage.setItem('mage-theme', 'blue')
    renderProbe()
    expect(screen.getByText('theme:system resolved:light')).toBeInTheDocument()
  })

  it('works when storage throws', async () => {
    vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
      throw new Error('blocked')
    })
    renderProbe()
    await userEvent.click(screen.getByRole('button', { name: 'Choose dark' }))
    expect(root).toHaveClass('dark')
    expect(screen.getByText('theme:dark resolved:dark')).toBeInTheDocument()
  })

  it('sets color-scheme on the root', async () => {
    renderProbe()
    expect(root.style.colorScheme).toBe('light')
    await userEvent.click(screen.getByRole('button', { name: 'Choose dark' }))
    expect(root.style.colorScheme).toBe('dark')
  })

  describe('when another tab changes the theme', () => {
    function storageChange(key: string | null, newValue: string | null) {
      act(() => {
        window.dispatchEvent(new StorageEvent('storage', { key, newValue }))
      })
    }

    it('follows a new explicit theme', () => {
      renderProbe()
      expect(root).not.toHaveClass('dark')
      storageChange('mage-theme', 'dark')
      expect(root).toHaveClass('dark')
      expect(screen.getByText('theme:dark resolved:dark')).toBeInTheDocument()
    })

    it('ignores an unknown value', () => {
      renderProbe()
      storageChange('mage-theme', 'dark')
      storageChange('mage-theme', 'blue')
      expect(screen.getByText('theme:dark resolved:dark')).toBeInTheDocument()
    })

    it('ignores other keys', () => {
      renderProbe()
      storageChange('mage-layout', 'dark')
      expect(
        screen.getByText('theme:system resolved:light'),
      ).toBeInTheDocument()
    })

    it('goes back to system when the key is removed', () => {
      setMediaFeatures({ prefersDark: true })
      renderProbe()
      storageChange('mage-theme', 'light')
      expect(root).not.toHaveClass('dark')
      storageChange('mage-theme', null)
      expect(root).toHaveClass('dark')
      expect(screen.getByText('theme:system resolved:dark')).toBeInTheDocument()
    })

    it('stops listening when it unmounts', () => {
      const { unmount } = renderProbe()
      unmount()
      storageChange('mage-theme', 'dark')
      expect(root).not.toHaveClass('dark')
    })
  })
})
