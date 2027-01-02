import { ApiError, getReviewQuiz } from "@/lib/api";

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** A review card's quiz, for the browser. Outside /api/ for the same reason as /audio/[taskId]; behind the site login (proxy.ts). */
export async function GET(_: Request, { params }: { params: Promise<{ cardId: string }> }) {
  const { cardId } = await params;
  if (!UUID.test(cardId)) return Response.json({ ok: false, error: "Invalid card id" }, { status: 400 });
  try {
    return Response.json({ ok: true, data: await getReviewQuiz(cardId) });
  } catch (e) {
    return Response.json({ ok: false, error: e instanceof ApiError ? e.message : "Could not load the quiz; answer in your own words." }, { status: 502 });
  }
}
