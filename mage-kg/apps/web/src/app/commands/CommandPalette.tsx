import { type RefObject, useId } from 'react'
import {
  CommandDialog,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
  Command as CommandRoot,
  CommandShortcut,
} from '@/components/ui/command'
import {
  ariaKeyShortcut,
  type Command,
  type CommandContext,
  detectPlatform,
  type CommandGroup as GroupName,
  searchScore,
} from '@/shared/commands/registry'
import { ShortcutKeys } from '@/shared/commands/ShortcutKeys'

const GROUP_ORDER: GroupName[] = [
  'Navigation',
  'View',
  'Code map',
  'Theme',
  'Repository',
]

type CommandPaletteProps = {
  open: boolean
  onOpenChange: (open: boolean) => void
  commands: Command[]
  ctx: CommandContext
  /** What had focus before the palette opened; it gets focus back when the palette closes. */
  returnFocusTo?: RefObject<HTMLElement | null>
}

export function CommandPalette({
  open,
  onOpenChange,
  commands,
  ctx,
  returnFocusTo,
}: CommandPaletteProps) {
  const listed = commands.filter(
    (command) => command.inPalette !== false && command.isAvailable(ctx),
  )

  function run(command: Command) {
    onOpenChange(false)
    command.run(ctx)
  }

  return (
    <CommandDialog
      open={open}
      onOpenChange={onOpenChange}
      title="Command palette"
      description="Type to filter commands, then press Enter to run one."
      className="sm:max-w-lg"
      // Focusing the input on mount means the dialog never sees what had focus before it.
      finalFocus={() => returnFocusTo?.current ?? true}
    >
      {/* cmdk's Ctrl+K and Ctrl+P move the selection; Mod+K belongs to the palette toggle. */}
      <CommandRoot
        label="Search commands"
        vimBindings={false}
        // cmdk's own fuzzy match lets scattered letters through ("add" finds Go to home).
        filter={(value, search, keywords) =>
          searchScore(value, search, keywords)
        }
      >
        {/* Focused on mount, not after the dialog's own focus step: the keys typed right after
            Mod+K would otherwise go to the page behind. */}
        <CommandInput placeholder="Type a command or search…" autoFocus />
        {/* Tall enough for every command now; taller lists scroll within the viewport. */}
        <CommandList className="max-h-[min(24rem,60svh)]">
          <CommandEmpty>No matching commands</CommandEmpty>
          {GROUP_ORDER.map((group) => {
            const inGroup = listed.filter((command) => command.group === group)
            if (inGroup.length === 0) return null
            return (
              <CommandGroup key={group} heading={group}>
                {inGroup.map((command) => (
                  <PaletteItem
                    key={command.id}
                    command={command}
                    ctx={ctx}
                    onRun={run}
                  />
                ))}
              </CommandGroup>
            )
          })}
        </CommandList>
      </CommandRoot>
    </CommandDialog>
  )
}

function PaletteItem({
  command,
  ctx,
  onRun,
}: {
  command: Command
  ctx: CommandContext
  onRun: (command: Command) => void
}) {
  const reasonId = useId()
  const enabled = command.isEnabled?.(ctx) ?? true
  const reason = enabled ? undefined : command.disabledReason

  return (
    <CommandItem
      value={command.title}
      keywords={command.keywords}
      disabled={!enabled}
      onSelect={() => onRun(command)}
      aria-keyshortcuts={
        command.shortcut
          ? ariaKeyShortcut(command.shortcut, detectPlatform())
          : undefined
      }
      aria-describedby={reason ? reasonId : undefined}
      // The reason stays at full strength; only the title dims.
      className="data-[disabled=true]:opacity-100"
    >
      <span className="group-data-[disabled=true]/command-item:opacity-50">
        {command.title}
      </span>
      {reason ? (
        // Read as the item's description, not as part of its name.
        <span
          id={reasonId}
          aria-hidden="true"
          className="flex-1 text-right text-muted-foreground"
        >
          {reason}
        </span>
      ) : null}
      {command.shortcut ? (
        <CommandShortcut>
          <ShortcutKeys shortcut={command.shortcut} aria-hidden="true" />
        </CommandShortcut>
      ) : null}
    </CommandItem>
  )
}
