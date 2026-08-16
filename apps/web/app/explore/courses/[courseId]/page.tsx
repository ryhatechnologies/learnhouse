import type { Metadata } from 'next'
import MarketplaceCourseDetail from '@components/Marketplace/CourseDetail'

interface CoursePageProps {
  params: Promise<{ courseId: string }>
}

export async function generateMetadata({ params }: CoursePageProps): Promise<Metadata> {
  const { courseId } = await params
  const canonical = `/explore/courses/${encodeURIComponent(courseId)}`
  return {
    title: 'Public course',
    description: 'Explore this free public course on LearnHouse.',
    alternates: { canonical },
    openGraph: {
      title: 'Public course on LearnHouse',
      description: 'Explore this free public course on LearnHouse.',
      type: 'website',
      url: canonical,
    },
  }
}

export default async function MarketplaceCoursePage({ params }: CoursePageProps) {
  const { courseId } = await params
  return <MarketplaceCourseDetail key={courseId} identifier={courseId} />
}
