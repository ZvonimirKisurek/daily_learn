import { ApiError, getAudioBytes } from "@/lib/api";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * The lesson's MP3 for the <audio> player. Lives outside /api/ on purpose: the server's Caddy sends /api/* straight to
 * FastAPI, which wants the API token the browser never has. This route is behind the site login (proxy.ts) and adds the
 * token on the server. It answers Range requests (206) because Safari on iPhone will not play audio without them.
 */
export async function GET(request: Request, { params }: { params: Promise<{ taskId: string }> }) {
  const { taskId } = await params;
  if (!UUID.test(taskId)) return new Response("not found", { status: 404 });
  let mp3: ArrayBuffer;
  try {
    mp3 = await getAudioBytes(taskId);
  } catch (e) {
    const status = e instanceof ApiError && e.status ? e.status : 502;
    return new Response("audio unavailable", { status });
  }
  const size = mp3.byteLength;
  const download = new URL(request.url).searchParams.has("download");
  const base: Record<string, string> = {
    "Content-Type": "audio/mpeg", "Accept-Ranges": "bytes", "Cache-Control": "private, max-age=86400",
    ...(download ? { "Content-Disposition": `attachment; filename="lesson-${taskId.slice(0, 8)}.mp3"` } : {}),
  };
  const m = /^bytes=(\d*)-(\d*)$/.exec(request.headers.get("range") ?? "");
  if (!m || (m[1] === "" && m[2] === "")) return new Response(mp3, { headers: { ...base, "Content-Length": String(size) } });
  let start = m[1] === "" ? size - Number(m[2]) : Number(m[1]);
  let end = m[1] === "" || m[2] === "" ? size - 1 : Math.min(Number(m[2]), size - 1);
  start = Math.max(0, start);
  if (start >= size || start > end) return new Response(null, { status: 416, headers: { ...base, "Content-Range": `bytes */${size}` } });
  end = Math.max(start, end);
  return new Response(mp3.slice(start, end + 1), {
    status: 206, headers: { ...base, "Content-Range": `bytes ${start}-${end}/${size}`, "Content-Length": String(end - start + 1) },
  });
}
