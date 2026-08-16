import { describe, expect, test } from 'bun:test'

import {
  getMarketplacePageItems,
  marketplacePageHref,
} from '../components/Marketplace/paginationUtils.ts'

describe('marketplace pagination', () => {
  test('has no controls for empty and single-page results', () => {
    expect(getMarketplacePageItems(1, 0)).toEqual([])
    expect(getMarketplacePageItems(1, 1)).toEqual([1])
  })

  test('keeps the current page in a deterministic window', () => {
    expect(getMarketplacePageItems(1, 10)).toEqual([1, 2, 3, 4, 5, 'ellipsis-end', 10])
    expect(getMarketplacePageItems(5, 10)).toEqual([1, 'ellipsis-start', 4, 5, 6, 'ellipsis-end', 10])
    expect(getMarketplacePageItems(10, 10)).toEqual([1, 'ellipsis-start', 6, 7, 8, 9, 10])
  })

  test('preserves search and omits the default page from links', () => {
    expect(marketplacePageHref('/explore', 1, 'typescript')).toBe('/explore?q=typescript')
    expect(marketplacePageHref('/explore', 3, 'typescript')).toBe('/explore?q=typescript&page=3')
    expect(marketplacePageHref('/explore', 2)).toBe('/explore?page=2')
  })
})
