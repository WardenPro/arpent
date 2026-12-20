import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { renderHook, waitFor } from '@testing-library/react'
import { createElement, type ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { makeDocument } from '../../test/utils'
import {
  KEEP_BYTES,
  MAX_SIDE,
  pastedName,
  shrinkImage,
  toRef,
  uploadForChat,
  useUploadForChat,
} from './images'

const png = (size = 10, name = 'image.png', type = 'image/png') =>
  new File([new Uint8Array(size)], name, { type })

/** A browser that draws: `createImageBitmap` of `width`×`height`, blobs of `sizes` bytes in turn. */
function drawing(width: number, height: number, sizes: (number | null)[] = [100]) {
  const close = vi.fn()
  vi.stubGlobal(
    'createImageBitmap',
    vi.fn(() => Promise.resolve({ width, height, close })),
  )
  const drawImage = vi.fn()
  vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue({
    drawImage,
  } as unknown as CanvasRenderingContext2D)
  const asked: [string, number | undefined][] = []
  vi.spyOn(HTMLCanvasElement.prototype, 'toBlob').mockImplementation(function (
    this: HTMLCanvasElement,
    done: BlobCallback,
    type?: string,
    quality?: number,
  ) {
    asked.push([type ?? '', quality])
    const size = asked.length <= sizes.length ? (sizes[asked.length - 1] as number | null) : 100
    done(size === null ? null : new Blob([new Uint8Array(size)], { type }))
  })
  return { close, drawImage, asked }
}

afterEach(() => {
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('shrinkImage', () => {
  it('sends the file as it is, renamed, where the browser cannot draw it', async () => {
    const out = await shrinkImage(png(), 'capture.png')
    expect(out.name).toBe('capture.png')
    expect(out.type).toBe('image/png')
    expect(out.size).toBe(10)
  })

  it('sends the file as it is when the browser cannot read it', async () => {
    vi.stubGlobal(
      'createImageBitmap',
      vi.fn(() => Promise.reject(new Error('illisible'))),
    )
    const out = await shrinkImage(png(12, 'a.webp', 'image/webp'))
    expect([out.name, out.type, out.size]).toEqual(['a.webp', 'image/webp', 12])
  })

  it('keeps a small, light image of a kept type untouched', async () => {
    const { close, drawImage } = drawing(MAX_SIDE, 10)
    const out = await shrinkImage(png(KEEP_BYTES, 'anim.gif', 'image/gif'))
    expect([out.name, out.type, out.size]).toEqual(['anim.gif', 'image/gif', KEEP_BYTES])
    expect(close).toHaveBeenCalled()
    expect(drawImage).not.toHaveBeenCalled()
  })

  it('redraws a large screenshot at MAX_SIDE as a sharp PNG', async () => {
    const { drawImage, asked, close } = drawing(MAX_SIDE * 2, MAX_SIDE)
    const out = await shrinkImage(png(), 'tableau.v2.webp')
    expect(HTMLCanvasElement.prototype.getContext).toHaveBeenCalledWith('2d')
    expect(drawImage).toHaveBeenCalledWith(expect.anything(), 0, 0, MAX_SIDE, MAX_SIDE / 2)
    expect(asked).toEqual([['image/png', 0.9]])
    expect([out.name, out.type, out.size]).toEqual(['tableau.v2.png', 'image/png', 100])
    expect(close).toHaveBeenCalled()
  })

  it('redraws an image too heavy to keep, even when small', async () => {
    const { drawImage } = drawing(10, 10)
    await shrinkImage(png(KEEP_BYTES + 1))
    expect(drawImage).toHaveBeenCalledWith(expect.anything(), 0, 0, 10, 10)
  })

  it('redraws a type the models do not read', async () => {
    const { asked } = drawing(10, 10)
    const out = await shrinkImage(png(10, 'scan.bmp', 'image/bmp'))
    expect(asked).toEqual([['image/png', 0.9]])
    expect(out.name).toBe('scan.png')
  })

  it('keeps a photo a JPEG', async () => {
    const { asked } = drawing(4000, 3000)
    const out = await shrinkImage(png(10, 'photo.jpeg', 'image/jpeg'))
    expect(asked).toEqual([['image/jpeg', 0.9]])
    expect([out.name, out.type]).toEqual(['photo.jpg', 'image/jpeg'])
  })

  it('falls back to a JPEG when the PNG is too heavy for the server', async () => {
    const { asked } = drawing(4000, 3000, [4.5 * 1024 * 1024 + 1, 200])
    const out = await shrinkImage(png())
    expect(asked).toEqual([
      ['image/png', 0.9],
      ['image/jpeg', 0.85],
    ])
    expect([out.type, out.size]).toEqual(['image/jpeg', 200])
  })

  it('takes a PNG exactly at the limit', async () => {
    const { asked } = drawing(4000, 3000, [4.5 * 1024 * 1024])
    expect((await shrinkImage(png())).type).toBe('image/png')
    expect(asked).toHaveLength(1)
  })

  it('falls back to a JPEG when the PNG cannot be made, then to the file', async () => {
    drawing(4000, 3000, [null, 300])
    expect((await shrinkImage(png())).type).toBe('image/jpeg')
    vi.restoreAllMocks()
    drawing(4000, 3000, [null, null])
    const out = await shrinkImage(png(), 'b.png')
    expect([out.name, out.type, out.size]).toEqual(['b.png', 'image/png', 10])
  })

  it('sends the file as it is without a 2D context', async () => {
    drawing(4000, 3000)
    vi.spyOn(HTMLCanvasElement.prototype, 'getContext').mockReturnValue(null)
    const out = await shrinkImage(png(), 'c.png')
    expect([out.name, out.type, out.size]).toEqual(['c.png', 'image/png', 10])
  })
})

describe('pastedName', () => {
  const at = new Date(2026, 11, 18, 9, 5)
  it('names a pasted image by the time', () => {
    expect(pastedName(png(), at)).toBe('Image collée 09h05.png')
    expect(pastedName(png(10, ''), at)).toBe('Image collée 09h05.png')
  })
  it('keeps a real name', () => {
    expect(pastedName(png(10, 'dépenses.png'), at)).toBe('dépenses.png')
  })
})

describe('toRef and uploadForChat', () => {
  it('says whether a document is an image', () => {
    expect(toRef(makeDocument('a'))).toEqual({
      id: 'a'.padEnd(32, '0'),
      name: 'a.pdf',
      image: false,
    })
    expect(toRef(makeDocument('b', { media_type: 'image/png' })).image).toBe(true)
  })

  it('names and shrinks an image before sending it, and sends a PDF untouched', async () => {
    const names: string[] = []
    const chatOnly: (string | null)[] = []
    const memory: (string | null)[] = []
    vi.stubGlobal(
      'fetch',
      vi.fn((_url: string, init: RequestInit) => {
        const form = init.body as FormData
        names.push((form.get('file') as File).name)
        chatOnly.push(form.get('chat_only') as string | null)
        memory.push(form.get('memory') as string | null)
        return Promise.resolve(new Response(JSON.stringify(makeDocument('x')), { status: 201 }))
      }),
    )
    await uploadForChat(png())
    await uploadForChat(new File(['%PDF'], 'offre.pdf', { type: 'application/pdf' }))
    expect(names[0]).toMatch(/^Image collée \d\dh\d\d\.png$/)
    expect(names[1]).toBe('offre.pdf')
    // The image stays in its conversation; the PDF joins the documents.
    expect(chatOnly).toEqual(['true', null])
    // Nothing sent from a chat goes into memory unasked.
    expect(memory).toEqual(['false', 'false'])
  })
})

describe('useUploadForChat', () => {
  it('has the Documents page list the new file', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve(new Response(JSON.stringify(makeDocument('x')), { status: 201 })),
      ),
    )
    const client = new QueryClient()
    const invalidate = vi.spyOn(client, 'invalidateQueries')
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(QueryClientProvider, { client }, children)
    const { result } = renderHook(() => useUploadForChat(), { wrapper })
    result.current.mutate(new File(['%PDF'], 'a.pdf', { type: 'application/pdf' }))
    await waitFor(() => expect(invalidate).toHaveBeenCalledWith({ queryKey: ['documents'] }))
  })
})
