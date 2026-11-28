import { Card, CardDescription, CardHeader, CardTitle } from '@/components/ui/card'

export function LibraryPage() {
  return (
    <Card className="w-full">
      <CardHeader>
        <CardTitle>Library</CardTitle>
        <CardDescription>Your Collections will appear here.</CardDescription>
      </CardHeader>
    </Card>
  )
}
