export type NavigationName =
  | 'Dashboard'
  | 'Insights'
  | 'Onboarding'
  | 'Channels'
  | 'Models'
  | 'ApiKeys'
  | 'Accounts'
  | 'ModelGroups'
  | 'ModelQuality'
  | 'ModelPrices'
  | 'Logs'
  | 'Audit'
  | 'Security'
  | 'Settings'

export type NavigationIcon =
  | 'dashboard'
  | 'insights'
  | 'onboarding'
  | 'channels'
  | 'models'
  | 'quality'
  | 'keys'
  | 'teams'
  | 'groups'
  | 'pricing'
  | 'logs'
  | 'audit'
  | 'security'
  | 'admins'
  | 'settings'

export interface NavigationItem {
  path: string
  name: NavigationName
  titleKey: 'nav.overview' | 'nav.insights' | 'nav.reconcile' | 'nav.onboarding' | 'nav.channels' | 'nav.models' | 'nav.modelQuality' | 'nav.keys' | 'nav.accounts' | 'nav.groups' | 'nav.pricing' | 'nav.logs' | 'nav.audit' | 'nav.security' | 'nav.settings'
  tenantAccess?: boolean
  icon: NavigationIcon
}

export interface NavigationGroup {
  id: string
  titleKey?: 'nav.upstream' | 'nav.billingGroup' | 'nav.access' | 'nav.operations' | 'nav.system'
  // Shown instead of titleKey to tenants, who see only part of the group.
  tenantTitleKey?: 'nav.accessTenant'
  items: NavigationItem[]
}

export const navigationGroups: NavigationGroup[] = [
  {
    id: 'overview',
    items: [
      { path: '/', name: 'Dashboard', titleKey: 'nav.overview', icon: 'dashboard' },
      { path: '/insights', name: 'Insights', titleKey: 'nav.insights', icon: 'insights' },
    ],
  },
  {
    // Where requests are served from: the upstream channels, what they offer, and how good it is.
    id: 'upstream',
    titleKey: 'nav.upstream',
    items: [
      { path: '/channels', name: 'Channels', titleKey: 'nav.channels', icon: 'channels' },
      { path: '/models', name: 'Models', titleKey: 'nav.models', icon: 'models' },
      { path: '/model-quality', name: 'ModelQuality', titleKey: 'nav.modelQuality', icon: 'quality' },
    ],
  },
  {
    // What customers are charged and which models a key may use: configuration of prices and model groups.
    id: 'billing',
    titleKey: 'nav.billingGroup',
    items: [
      { path: '/model-prices', name: 'ModelPrices', titleKey: 'nav.pricing', icon: 'pricing' },
      { path: '/model-groups', name: 'ModelGroups', titleKey: 'nav.groups', icon: 'groups' },
    ],
  },
  {
    // The customers and how they connect. A tenant only has API Key here, so the title reads "Access" for them.
    id: 'access',
    titleKey: 'nav.access',
    tenantTitleKey: 'nav.accessTenant',
    items: [
      // Tenant accounts and platform admins are two tabs of one page.
      { path: '/accounts', name: 'Accounts', titleKey: 'nav.accounts', icon: 'teams' },
      { path: '/onboarding', name: 'Onboarding', titleKey: 'nav.onboarding', icon: 'onboarding' },
      { path: '/keys', name: 'ApiKeys', tenantAccess: true, titleKey: 'nav.keys', icon: 'keys' },
    ],
  },
  {
    id: 'operations',
    titleKey: 'nav.operations',
    items: [
      { path: '/logs', name: 'Logs', titleKey: 'nav.logs', icon: 'logs' },
      { path: '/audit', name: 'Audit', titleKey: 'nav.audit', icon: 'audit' },
      { path: '/security', name: 'Security', titleKey: 'nav.security', icon: 'security' },
    ],
  },
  {
    id: 'system',
    titleKey: 'nav.system',
    items: [
      { path: '/settings', name: 'Settings', titleKey: 'nav.settings', icon: 'settings' },
    ],
  },
]

export const navigationItems = navigationGroups.flatMap(group => group.items)

export function firstAllowedPath(isPlatformAdmin: boolean): string {
  return isPlatformAdmin ? '/' : '/keys'
}
