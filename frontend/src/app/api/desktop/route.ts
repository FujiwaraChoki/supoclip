import { NextResponse } from "next/server";

/**
 * Where this web app's API is, for the desktop app. Whoever runs a server knows
 * the address they open in the browser; the app finds the API from it.
 */
export function GET() {
  return NextResponse.json({
    name: "SupoClip",
    api_url: process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000",
  });
}
