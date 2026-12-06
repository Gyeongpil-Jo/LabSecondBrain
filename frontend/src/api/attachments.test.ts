import { attachmentByNameUrl, attachmentFileUrl, slideImageUrl } from '@/api/attachments'

describe('attachments api', () => {
  it('test_attachment_by_name_url_uses_encode_uri_component', () => {
    expect(attachmentByNameUrl('IV curve #1.png')).toBe('/api/attachments/by-name?name=IV%20curve%20%231.png')
  })

  it('test_attachment_file_url_encodes_path', () => {
    expect(attachmentFileUrl('_attachments/PPT_Imports/a b/slide-07.png')).toBe(
      '/api/attachments/file?path=_attachments%2FPPT_Imports%2Fa%20b%2Fslide-07.png',
    )
  })

  it('test_slide_image_url_uses_unpadded_number', () => {
    const hash = 'f'.repeat(64)
    expect(slideImageUrl(hash, 7)).toBe(`/api/attachments/slides/${hash}/7`)
  })

  it('test_slide_image_url_rejects_bad_hash_or_number', () => {
    expect(() => slideImageUrl('abc', 1)).toThrow(TypeError)
    expect(() => slideImageUrl('f'.repeat(64), 0)).toThrow(TypeError)
    expect(() => slideImageUrl('f'.repeat(64), 1.5)).toThrow(TypeError)
  })
})
