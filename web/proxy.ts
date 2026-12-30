import { NextResponse, type NextRequest } from "next/server";

export function proxy(request: NextRequest) {
  const host = request.headers.get("host") ?? "";
  if (!/^(?:127\.0\.0\.1|localhost|\[::1\])(?::[0-9]{1,5})?$/.test(host)) {
    return new NextResponse("Use the loopback address.", { status: 400 });
  }
  if (request.method === "POST" && request.headers.get("origin") !== `http://${host}`) {
    return new NextResponse("Same-origin request required.", { status: 403 });
  }
  const headers = new Headers(request.headers);
  const correlation = headers.get("x-request-id") ?? "";
  if (!/^[A-Za-z0-9_.:-]{1,80}$/.test(correlation)) {
    headers.set("x-request-id", crypto.randomUUID());
  }
  return NextResponse.next({ request: { headers } });
}

export const config = { matcher: ["/((?!_next/static|_next/image).*)"] };
