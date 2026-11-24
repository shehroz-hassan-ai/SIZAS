const backendApiUrl = process.env.BACKEND_API_URL ?? "http://127.0.0.1:8000";

export async function GET() {
  let response: Response;

  try {
    response = await fetch(`${backendApiUrl}/api/v1/health`, {
      cache: "no-store",
    });
  } catch {
    return Response.json(
      {
        status: "unavailable",
        detail:
          "Backend API is unavailable. Confirm it is running and BACKEND_API_URL is correct.",
      },
      { status: 502 },
    );
  }

  const body = await response.text();
  return new Response(body, {
    status: response.status,
    headers: {
      "content-type": response.headers.get("content-type") ?? "application/json",
    },
  });
}
