import { XIcon } from 'lucide-react'
import { useRef, useState } from 'react'
import { Button } from '@/components/ui/button'
import {
  Sheet,
  SheetClose,
  SheetContent,
  SheetTitle,
} from '@/components/ui/sheet'
import { type DetailsCardProps, focusAfterClosing } from './DetailsCard'
import { NodeDetails } from './NodeDetails'
import { NodeHead } from './NodeHead'

/**
 * The details below 768 px, where a card over the map would cover it: the same head and the same
 * body in a sheet from the right. It is open while a node is selected. Closing it (✕, Escape, a
 * click outside) clears the selection and gives focus back to the node, or to the map's tab stop
 * when the node is not drawn (`focusAfterClosing`).
 */
export function DetailsSheet({
  repositoryId,
  map,
  behind,
  model,
  selected,
  level,
  onSelect,
}: Omit<DetailsCardProps, 'selected'> & { selected: string | null }) {
  // The node to give focus to is found before the selection is cleared, and handed to the sheet,
  // which returns focus when it has closed (it would otherwise send it to the page).
  const returnTo = useRef<HTMLElement | null>(null)
  // The sheet slides out for a moment after the selection is gone: it keeps showing the node it
  // was showing rather than an empty sheet.
  const [shown, setShown] = useState(selected)
  if (selected !== null && selected !== shown) setShown(selected)
  return (
    <Sheet
      open={selected !== null}
      onOpenChange={(open) => {
        if (open || selected === null) return
        returnTo.current = focusAfterClosing(selected)
        onSelect(null)
      }}
    >
      <SheetContent
        side="right"
        showCloseButton={false}
        finalFocus={returnTo}
        className="w-80 gap-0 p-0 sm:max-w-80"
      >
        {shown === null ? null : (
          <>
            <div className="flex h-11 shrink-0 items-center gap-2 border-b pr-2 pl-3">
              <NodeHead
                repositoryId={repositoryId}
                map={map}
                model={model}
                selected={shown}
                Title={SheetHeading}
              />
              <SheetClose
                render={
                  <Button
                    variant="ghost"
                    size="icon-sm"
                    aria-label="Close details"
                    className="ml-auto text-muted-foreground"
                  />
                }
              >
                <XIcon className="size-3.5" />
              </SheetClose>
            </div>
            <div className="min-h-0 flex-1 overflow-y-auto">
              <NodeDetails
                repositoryId={repositoryId}
                map={map}
                behind={behind}
                model={model}
                selected={shown}
                level={level}
                onSelect={onSelect}
              />
            </div>
          </>
        )}
      </SheetContent>
    </Sheet>
  )
}

// The sheet's heading, in the card's measure: it names the dialog and truncates with the name whole
// in its tooltip.
function SheetHeading(props: React.ComponentProps<typeof SheetTitle>) {
  return <SheetTitle className="min-w-0 truncate" {...props} />
}
