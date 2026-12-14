export interface Crumb {
  /** What the crumb shows: the filesystem root in full, then one folder name. */
  name: string
  /** The folder the crumb goes to. */
  path: string
}

function trimmed(path: string, separator: string): string {
  return path.length > 1 && path.endsWith(separator) ? path.slice(0, -1) : path
}

/**
 * The breadcrumb for `path`: the filesystem root (`/`, or a Windows drive such as `C:\`), then one
 * crumb per folder below it. The chain always starts at the top, so the path bar can go up to it.
 * A path with backslashes and no slash is a Windows path.
 */
export function pathCrumbs(path: string): Crumb[] {
  const separator = path.includes('\\') && !path.includes('/') ? '\\' : '/'
  const segments = trimmed(path, separator).split(separator).filter(Boolean)

  // A drive is its own first segment on Windows; everywhere else the root is the separator.
  const root =
    separator === '\\' ? `${segments.shift() ?? ''}${separator}` : separator

  const crumbs: Crumb[] = [{ name: root, path: root }]
  let walked = root
  for (const name of segments) {
    walked = walked.endsWith(separator)
      ? walked + name
      : walked + separator + name
    crumbs.push({ name, path: walked })
  }
  return crumbs
}
