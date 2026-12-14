import { Skeleton } from '@/components/ui/skeleton'

/** Where the canvas will be, while it loads or lays out: four node-shaped bars in two rows. */
export function CodeMapSkeleton() {
  return (
    <output
      aria-busy="true"
      aria-label="Loading the code map"
      className="grid w-fit grid-cols-2 gap-6 p-6"
    >
      <Skeleton className="h-8 w-44" />
      <Skeleton className="h-8 w-44" />
      <Skeleton className="h-8 w-44" />
      <Skeleton className="h-8 w-44" />
    </output>
  )
}
