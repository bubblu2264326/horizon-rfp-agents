/** Liveness for the web container (Kubernetes / compose probes). Never touches the Python API. */
export const dynamic = "force-dynamic";

export function GET() {
  return Response.json({ ok: true });
}
