import { describe, expect, test } from 'bun:test'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'

const webRoot = join(import.meta.dir, '..')
const read = (path) => readFileSync(join(webRoot, path), 'utf8')

const orgService = read('services/settings/org.ts')
const courseService = read('services/courses/courses.ts')
const orgSettings = read('components/Dashboard/Pages/Org/OrgEditGeneral/OrgEditGeneral.tsx')
const courseRelease = read('components/Dashboard/Misc/CourseOverviewTop.tsx')
const courseAccess = read('components/Dashboard/Pages/Course/EditCourseAccess/EditCourseAccess.tsx')
const createCourse = read('components/Objects/Modals/Course/Create/CreateCourse.tsx')


describe('publication consent controls', () => {
  test('uses separate organization, access, and release commands', () => {
    expect(orgService).toContain('orgs/${org_id}/publication')
    expect(orgService).toContain("{ explore }")
    expect(courseService).toContain('courses/${course_uuid}/access')
    expect(courseService).toContain("{ public: isPublic }")
    expect(courseService).toContain('courses/${course_uuid}/publication')
    expect(courseService).toContain("{ published }")
  })

  test('requires confirmation for each sensitive dashboard transition', () => {
    expect(orgSettings).toContain('<ConfirmationModal')
    expect(orgSettings).toContain('updateOrganizationPublication')
    expect(courseRelease).toContain('<ConfirmationModal')
    expect(courseRelease).toContain('updateCoursePublication')
    expect(courseAccess).toContain('functionToExecute={() => handleSetPublic(true)}')
    expect(courseAccess).toContain('functionToExecute={() => handleSetPublic(false)}')
    expect(courseAccess).toContain('updateCourseAccess')
  })

  test('does not enqueue access or release in generic course saves', () => {
    expect(courseRelease).not.toContain("payload: { published:")
    expect(courseAccess).not.toContain('useCourseFieldSync')
    expect(courseAccess).not.toContain('syncChanges({ public:')
  })

  test('defaults new courses to private and explains separate consent levels', () => {
    expect(createCourse).toMatch(/initialValues:\s*{[\s\S]*?visibility: false/)
    expect(createCourse).toContain('Private is the secure default')
    expect(orgSettings).toContain('Each course must still be Public and Published separately')
    expect(courseAccess).toContain('Public gives anyone anonymous, free curriculum access')
    expect(courseRelease).toContain('Published releases the course')
  })
})
