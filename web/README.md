# Horizon Agent Studio (web console)

Next.js 16 / React 19 front end for the RFP agent pipeline. It talks to the Python API
(`uv run horizon serve`, port 8000) and streams run events over Server-Sent Events.

```bash
npm install
npm run dev            # http://localhost:3000  (API URL: NEXT_PUBLIC_API_URL, default http://127.0.0.1:8000)
npx tsc --noEmit && npx eslint src
```

| Path | What it does |
|---|---|
| `src/lib/api.ts` | Typed client for the API and the run artefacts |
| `src/lib/run-stream.ts` | `useRunStream`: EventSource + reducer that turns events into graph, timeline, gate and cost state |
| `src/components/pipeline-graph.tsx` | React Flow graph; topology comes from `/api/graph`, so it can't drift from the backend |
| `src/components/timeline.tsx` | Step timeline with per-step model calls, tokens, latency and cost |
| `src/components/gates.tsx` | Gate pass/fail by QA round; Partner and CEO checklists |
| `src/components/slides.tsx` | 16:9 slide previews (container-query units), lightbox and provenance inspector |
| `src/components/run-view.tsx` | Run page: live view, deck, quality, traceability, cost, changes |
| `src/app/revise/page.tsx` | Revised requirement: propose typed diff, confirm, re-run |
