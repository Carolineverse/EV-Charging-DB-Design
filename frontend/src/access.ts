import type { Account, MenuGroup, MenuItem } from './types'

const legacyPages = new Set(['/dashboard', '/stations', '/notifications'])

export function flattenNavigation(groups: MenuGroup[]): MenuItem[] {
  return groups.flatMap((group) => group.items)
}

export function findModule(groups: MenuGroup[], key: string): MenuItem | undefined {
  return flattenNavigation(groups).find((item) => item.key === key)
}

export function canOpenPath(groups: MenuGroup[], path: string): boolean {
  return flattenNavigation(groups).some((item) => item.path === path)
}

export function portalRedirect(
  portal: Account['portal'],
  groups: MenuGroup[],
  target: { path: string; fullPath: string; portal?: unknown; accountHome?: unknown },
): string | undefined {
  const home = `/${portal}`
  const dashboard = `${home}/dashboard`
  const preferred = canOpenPath(groups, dashboard) ? dashboard : home
  if (target.path === '/') return preferred
  if (legacyPages.has(target.path) || target.path.startsWith('/modules/')) return `${home}${target.fullPath}`
  if (target.portal !== portal) return preferred
  if (!target.accountHome && !canOpenPath(groups, target.path)) return home
}
