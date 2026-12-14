import { Link } from '@tanstack/react-router'
import {
  Breadcrumb,
  BreadcrumbItem,
  BreadcrumbList,
  BreadcrumbPage,
} from '@/components/ui/breadcrumb'
import { buttonVariants } from '@/components/ui/button'
import {
  Empty,
  EmptyContent,
  EmptyDescription,
  EmptyHeader,
  EmptyTitle,
} from '@/components/ui/empty'
import { ShellHeader } from '@/shared/layout/ShellHeader'

// Rendered inside the shell's <main>, so it brings no landmark of its own. It has the header strip
// every page opens with: the sidebar toggle, the window's drag region and the shell's alerts.
export function NotFound() {
  return (
    <>
      <ShellHeader>
        <Breadcrumb>
          <BreadcrumbList>
            <BreadcrumbItem>
              <BreadcrumbPage>Not found</BreadcrumbPage>
            </BreadcrumbItem>
          </BreadcrumbList>
        </Breadcrumb>
      </ShellHeader>
      <div className="flex min-h-0 flex-1 overflow-auto">
        <Empty>
          <EmptyHeader>
            <EmptyTitle>
              <h1>Page not found</h1>
            </EmptyTitle>
            <EmptyDescription>
              There is nothing at this address.
            </EmptyDescription>
          </EmptyHeader>
          <EmptyContent>
            <Link to="/" className={buttonVariants({ variant: 'outline' })}>
              Go to home
            </Link>
          </EmptyContent>
        </Empty>
      </div>
    </>
  )
}
