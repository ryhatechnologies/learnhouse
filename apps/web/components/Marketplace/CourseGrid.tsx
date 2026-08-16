import type { MarketplaceCourseCard as Course } from '@/types/marketplace'
import MarketplaceCourseCard from './CourseCard'

export default function MarketplaceCourseGrid({ courses }: { courses: Course[] }) {
  return (
    <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
      {courses.map((course) => (
        <MarketplaceCourseCard key={course.identifier} course={course} />
      ))}
    </div>
  )
}
