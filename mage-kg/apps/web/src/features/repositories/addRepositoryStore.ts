import { create } from 'zustand'

interface AddRepositoryDialogState {
  open: boolean
  setOpen: (open: boolean) => void
}

/**
 * Whether the Add repository dialog is open. The sidebar action, the landing button and the
 * command palette all open the one dialog the shell mounts, so they share this switch.
 */
export const useAddRepositoryDialog = create<AddRepositoryDialogState>(
  (set) => ({
    open: false,
    setOpen: (open) => set({ open }),
  }),
)
