import { NextRequest, NextResponse } from 'next/server';

/** Compatibility for bookmarks; creation and revision now live in the form. */
export function GET(request: NextRequest) {
  const source = request.nextUrl.searchParams;
  const target = new URL('/skill-studio/create', request.url);
  for (const key of ['skill_id', 'version_id']) {
    const values = source.getAll(key);
    if (values.length === 1 && values[0]) target.searchParams.set(key, values[0]);
  }
  if (source.get('kind') === 'workflow' || source.get('object_type') === 'workflow') {
    target.searchParams.set('mode', 'workflow');
  }
  // Relative Location: behind a reverse proxy request.url carries the internal host.
  return new NextResponse(null, { status: 307, headers: { Location: target.pathname + target.search } });
}
