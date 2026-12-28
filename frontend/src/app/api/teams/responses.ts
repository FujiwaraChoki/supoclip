import { NextResponse } from "next/server";
import { TeamError } from "@/server/teams";

export function teamErrorResponse(
  error: unknown,
  fallback: string,
  { includeDetails = false, logMessage = fallback } = {},
) {
  if (error instanceof TeamError) {
    return NextResponse.json(
      { error: error.message, code: error.code, ...(includeDetails && error.details) },
      { status: error.status },
    );
  }
  console.error(logMessage, error);
  return NextResponse.json({ error: fallback }, { status: 500 });
}
