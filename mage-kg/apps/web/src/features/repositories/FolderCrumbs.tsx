import { Fragment } from 'react'
import {
  Breadcrumb,
  BreadcrumbEllipsis,
  BreadcrumbItem,
  BreadcrumbLink,
  BreadcrumbList,
  BreadcrumbPage,
  BreadcrumbSeparator,
} from '@/components/ui/breadcrumb'
import { Button } from '@/components/ui/button'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@/components/ui/dropdown-menu'
import { useMediaQuery } from '@/shared/hooks/useMediaQuery'
import { type Crumb, pathCrumbs } from './pathCrumbs'

const WIDE_QUERY = '(min-width: 640px)'

const MENU_ITEM = 'font-mono'

/**
 * The path bar: the filesystem root, an ellipsis that lists the folders it hides, and the last
 * folders (two, one on a narrow screen).
 */
export function FolderCrumbs({
  path,
  disabled = false,
  onNavigate,
}: {
  path: string
  /** The folder cannot change now (a request that depends on it is on its way). */
  disabled?: boolean
  onNavigate: (path: string) => void
}) {
  const wide = useMediaQuery(WIDE_QUERY)
  const [root, ...below] = pathCrumbs(path)
  const keep = wide ? 2 : 1
  const hidden = below.length > keep ? below.slice(0, below.length - keep) : []
  const shown = below.slice(hidden.length)

  return (
    <Breadcrumb className="min-w-0 flex-1">
      <BreadcrumbList className="min-w-0 flex-nowrap gap-0.5 font-mono sm:gap-0.5">
        <BreadcrumbItem className="min-w-0">
          {below.length === 0 ? (
            <BreadcrumbPage title={root.path} className="px-1">
              {root.name}
            </BreadcrumbPage>
          ) : (
            <FolderLink
              crumb={root}
              disabled={disabled}
              onNavigate={onNavigate}
            />
          )}
        </BreadcrumbItem>
        {hidden.length > 0 ? (
          <>
            <BreadcrumbSeparator />
            <BreadcrumbItem>
              <DropdownMenu>
                <DropdownMenuTrigger
                  disabled={disabled}
                  render={
                    <Button
                      variant="ghost"
                      size="icon-sm"
                      aria-label="Show hidden folders"
                    />
                  }
                >
                  <BreadcrumbEllipsis />
                </DropdownMenuTrigger>
                <DropdownMenuContent className="w-auto">
                  {hidden.map((crumb) => (
                    <DropdownMenuItem
                      key={crumb.path}
                      className={MENU_ITEM}
                      onClick={() => onNavigate(crumb.path)}
                    >
                      {crumb.name}
                    </DropdownMenuItem>
                  ))}
                </DropdownMenuContent>
              </DropdownMenu>
            </BreadcrumbItem>
          </>
        ) : null}
        {shown.map((crumb, index) => (
          <Fragment key={crumb.path}>
            <BreadcrumbSeparator />
            <BreadcrumbItem className="min-w-0">
              {index === shown.length - 1 ? (
                // Long names give way from the start, so the folder the user is in stays readable;
                // the full path is the title.
                <BreadcrumbPage
                  title={crumb.path}
                  className="block max-w-48 truncate text-left [direction:rtl] sm:max-w-64"
                >
                  <bdi dir="ltr">{crumb.name}</bdi>
                </BreadcrumbPage>
              ) : (
                <FolderLink
                  crumb={crumb}
                  disabled={disabled}
                  onNavigate={onNavigate}
                />
              )}
            </BreadcrumbItem>
          </Fragment>
        ))}
      </BreadcrumbList>
    </Breadcrumb>
  )
}

function FolderLink({
  crumb,
  disabled,
  onNavigate,
}: {
  crumb: Crumb
  disabled: boolean
  onNavigate: (path: string) => void
}) {
  return (
    <BreadcrumbLink
      render={<button type="button" title={crumb.path} disabled={disabled} />}
      onClick={() => onNavigate(crumb.path)}
      className="block max-w-24 truncate rounded-sm px-1 outline-none focus-visible:ring-2 focus-visible:ring-ring"
    >
      {crumb.name}
    </BreadcrumbLink>
  )
}
