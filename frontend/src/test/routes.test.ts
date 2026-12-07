// @vitest-environment node
import {
  backendRoutes,
  findBackendRoute,
  isApiPath,
  patternSegments,
  requestSegments,
  type BackendRoute,
} from '@/test/routes'

const ROUTES: BackendRoute[] = [
  { method: 'GET', path: '/api/jobs' },
  { method: 'GET', path: '/api/jobs/{job_id}' },
  { method: 'PUT', path: '/api/profiles/active' },
  { method: 'GET', path: '/api/profiles/{profile_id}' },
  { method: 'GET', path: '/api/files/{rest:path}' },
]

describe('backend route list', () => {
  it('test_route_list_loads_sorted_api_routes_from_backend_data', () => {
    const routes = backendRoutes()
    expect(routes.length).toBeGreaterThan(0)
    expect(routes.every((route) => isApiPath(route.path))).toBe(true)
    expect(routes).toContainEqual({ method: 'GET', path: '/api/jobs/{job_id}' })
    expect(routes.some((route) => route.path.includes('{rest:path}'))).toBe(false)
  })

  it('test_request_path_matches_literal_and_parameter_segments', () => {
    expect(findBackendRoute('GET', requestSegments('/api/jobs'), ROUTES)?.path).toBe('/api/jobs')
    expect(findBackendRoute('GET', requestSegments('/api/jobs/a%2Fb'), ROUTES)?.path).toBe('/api/jobs/{job_id}')
    expect(findBackendRoute('PUT', requestSegments('/api/profiles/active'), ROUTES)?.path).toBe('/api/profiles/active')
    expect(findBackendRoute('GET', requestSegments('/api/profiles/active'), ROUTES)?.path).toBe(
      '/api/profiles/{profile_id}',
    )
    expect(findBackendRoute('GET', requestSegments('/api/files/a/b.png'), ROUTES)?.path).toBe('/api/files/{rest:path}')
  })

  it('test_request_path_with_wrong_method_or_shape_matches_nothing', () => {
    expect(findBackendRoute('POST', requestSegments('/api/jobs'), ROUTES)).toBeUndefined()
    expect(findBackendRoute('GET', requestSegments('/api/jobs/'), ROUTES)).toBeUndefined()
    expect(findBackendRoute('GET', requestSegments('/api/jobs/1/log'), ROUTES)).toBeUndefined()
    expect(findBackendRoute('GET', requestSegments('/api/files'), ROUTES)).toBeUndefined()
    expect(findBackendRoute('GET', requestSegments('/api/job'), ROUTES)).toBeUndefined()
  })

  it('test_pattern_parameter_matches_only_backend_parameter', () => {
    expect(findBackendRoute('GET', patternSegments('/api/jobs/:id'), ROUTES)?.path).toBe('/api/jobs/{job_id}')
    expect(findBackendRoute('PUT', patternSegments('/api/profiles/:id'), ROUTES)).toBeUndefined()
    expect(findBackendRoute('GET', patternSegments('/api/:area'), ROUTES)).toBeUndefined()
  })

  it('test_api_path_excludes_socket_and_static_files', () => {
    expect(isApiPath('/api')).toBe(true)
    expect(isApiPath('/api/status')).toBe(true)
    expect(isApiPath('/ws/events')).toBe(false)
    expect(isApiPath('/assets/index.js')).toBe(false)
    expect(isApiPath('/apis')).toBe(false)
  })
})
