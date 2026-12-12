import { defineConfig } from 'vitepress'

const REPO = 'https://github.com/dromara/five-api'

// Docs link to files outside docs/ (CHANGELOG, CONTRIBUTING, ...) that the site does not render.
// Point those at the repository instead of leaving dead links, so the Markdown source stays unchanged.
function repoLinks(md: any) {
  const defaultRender = md.renderer.rules.link_open ||
    ((tokens: any, idx: number, options: any, _env: any, self: any) => self.renderToken(tokens, idx, options))
  md.renderer.rules.link_open = (tokens: any, idx: number, options: any, env: any, self: any) => {
    const href = tokens[idx].attrGet('href')
    if (href && href.startsWith('../') && env.relativePath) {
      const depth = env.relativePath.split('/').length - 1
      const up = href.match(/^(?:\.\.\/)+/)![0].length / 3
      if (up > depth) {
        const target = href.slice(up * 3 - depth * 3)
        tokens[idx].attrSet('href', `${REPO}/blob/main/${target}`)
      }
    }
    return defaultRender(tokens, idx, options, env, self)
  }
}

const zhNav = [
  { text: '开始', link: '/USER_GUIDE' },
  { text: '指南', items: [
    { text: '使用指南', link: '/USER_GUIDE' },
    { text: '客户端接入', link: '/CLIENTS' },
  ] },
  { text: '运维', items: [
    { text: '运维文档', link: '/OPERATIONS' },
    { text: '压测报告', link: '/BENCHMARK' },
  ] },
  { text: 'API', link: '/DESIGN#管理-api' },
  { text: '架构', items: [
    { text: '设计文档', link: '/DESIGN' },
    { text: '计费为什么不漏账', link: '/articles/why-billing-does-not-leak' },
  ] },
  { text: '贡献', items: [
    { text: '路线图', link: '/ROADMAP' },
    { text: '贡献指南', link: `${REPO}/blob/main/CONTRIBUTING.md` },
  ] },
  { text: '更新记录', link: `${REPO}/blob/main/CHANGELOG.md` },
]

const zhSidebar = [
  { text: '开始', items: [
    { text: '使用指南', link: '/USER_GUIDE' },
    { text: '客户端接入', link: '/CLIENTS' },
  ] },
  { text: '运维', items: [
    { text: '运维文档', link: '/OPERATIONS' },
    { text: '压测报告', link: '/BENCHMARK' },
  ] },
  { text: '架构', items: [
    { text: '设计文档', link: '/DESIGN' },
    { text: '计费为什么不漏账', link: '/articles/why-billing-does-not-leak' },
  ] },
  { text: '项目', items: [
    { text: '路线图', link: '/ROADMAP' },
  ] },
]

export default defineConfig({
  base: '/five-api/',
  title: 'Five API',
  description: '自托管 AI 网关：多渠道路由、按租户计费、原生协议透传',
  lastUpdated: true,
  cleanUrls: true,
  // Internal tooling for maintainers stays on GitHub; benchmark data is not a page.
  srcExclude: ['maintainers/**', 'benchmarks/**', 'README.md', 'node_modules/**'],
  markdown: { config: repoLinks },
  themeConfig: {
    search: { provider: 'local' },
    socialLinks: [{ icon: 'github', link: REPO }],
    editLink: { pattern: `${REPO}/edit/main/docs/:path`, text: '在 GitHub 上编辑此页' },
  },
  locales: {
    root: {
      label: '简体中文',
      lang: 'zh-CN',
      themeConfig: {
        nav: zhNav,
        sidebar: zhSidebar,
        outline: { label: '本页目录' },
        docFooter: { prev: '上一页', next: '下一页' },
        darkModeSwitchLabel: '深色模式',
        sidebarMenuLabel: '菜单',
        returnToTopLabel: '回到顶部',
        lastUpdated: { text: '最后更新' },
      },
    },
    en: {
      label: 'English',
      lang: 'en-US',
      link: '/en/',
      description: 'Self-hosted AI gateway: multi-channel routing, per-tenant billing, native protocol passthrough',
      themeConfig: {
        nav: [
          { text: 'Home', link: '/en/' },
          { text: 'Quickstart', link: '/en/quickstart' },
          { text: 'API', link: '/en/api' },
          { text: 'Architecture', link: '/en/architecture' },
          { text: 'Operations', link: '/en/operations' },
          { text: 'README', link: `${REPO}/blob/main/README.en.md` },
          { text: 'Changelog', link: `${REPO}/blob/main/CHANGELOG.md` },
        ],
        sidebar: [
          { text: 'Start', items: [
            { text: 'Overview', link: '/en/' },
            { text: 'Quickstart', link: '/en/quickstart' },
          ] },
          { text: 'Reference', items: [
            { text: 'API Reference', link: '/en/api' },
            { text: 'Glossary', link: '/en/glossary' },
          ] },
          { text: 'Guides', items: [
            { text: 'Architecture', link: '/en/architecture' },
            { text: 'Operations', link: '/en/operations' },
          ] },
          { text: 'Chinese documentation', items: [
            { text: 'User guide', link: '/USER_GUIDE' },
            { text: 'Client setup', link: '/CLIENTS' },
            { text: 'Design', link: '/DESIGN' },
            { text: 'Benchmarks', link: '/BENCHMARK' },
            { text: 'Roadmap', link: '/ROADMAP' },
          ] },
        ],
      },
    },
  },
})
