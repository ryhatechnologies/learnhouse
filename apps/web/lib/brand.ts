/**
 * Outbound brand links, in one place.
 *
 * These were previously hardcoded to the upstream project's domains across six
 * components — a watermark, three menus, and two pricing panels. Every one of
 * them navigated our users to a different company's marketing site from inside
 * our own product.
 *
 * Each value falls back to a LOCAL route rather than to an external site, so a
 * deployment that has not configured its marketing domain keeps users on the
 * platform instead of sending them somewhere unrelated.
 */

/** Marketing/docs site, when this deployment has one. */
const DOCS_URL = process.env.NEXT_PUBLIC_BRAND_DOCS_URL?.trim()
const WEBSITE_URL = process.env.NEXT_PUBLIC_BRAND_WEBSITE_URL?.trim()

/**
 * Documentation link. Falls back to the in-app home: a help menu that goes
 * nowhere useful is better than one that promotes another product.
 */
export const brandDocsUrl = (): string => DOCS_URL || '/'

/** Public website. Falls back to the app root. */
export const brandWebsiteUrl = (): string => WEBSITE_URL || '/'

/**
 * Community chat invite, or null when this deployment has none.
 *
 * Returns null rather than a fallback because, unlike docs or a website, there is
 * no local equivalent of a chat server — and the alternative was worse than
 * nothing: the menu item pointed at the upstream project's Discord, so our users
 * would land in a different project's support channel and ask maintainers who
 * have never heard of us for help. Callers must hide the entry when this is null.
 */
const COMMUNITY_URL = process.env.NEXT_PUBLIC_BRAND_COMMUNITY_URL?.trim()

export const brandCommunityUrl = (): string | null => COMMUNITY_URL || null

/**
 * Where enterprise / business enquiries go.
 *
 * Falls back to a mailto on the configured contact address rather than to a
 * marketing path, because a "contact sales" button that 404s loses the lead
 * entirely. The links this replaces pointed at the upstream project's sales
 * page, so every enterprise enquiry from our pricing page was being handed to
 * another company.
 */
const CONTACT_URL = process.env.NEXT_PUBLIC_BRAND_CONTACT_URL?.trim()
const CONTACT_EMAIL = process.env.NEXT_PUBLIC_BRAND_CONTACT_EMAIL?.trim()

export const brandContactUrl = (): string =>
  CONTACT_URL || (CONTACT_EMAIL ? `mailto:${CONTACT_EMAIL}` : '/')

/**
 * Whether an outbound link should open in a new tab.
 *
 * Only true for genuinely external destinations. A local fallback opening in a
 * new tab would spawn a duplicate of the app the user is already in.
 */
export const isExternalBrandLink = (url: string): boolean =>
  url.startsWith('http://') || url.startsWith('https://')

/**
 * Props for an anchor to a brand destination, so callers do not each re-derive
 * the target/rel pair and get it inconsistently wrong.
 */
export const brandLinkProps = (
  url: string
): { readonly href: string; readonly target?: '_blank'; readonly rel?: string } =>
  isExternalBrandLink(url)
    ? { href: url, target: '_blank', rel: 'noopener noreferrer' }
    : { href: url }
