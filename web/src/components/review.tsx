"use client";

import { useState } from "react";
import { AnimatePresence, motion } from "motion/react";
import { Check, LoaderCircle, Lock, ShieldCheck, ShieldX, UserCheck, X } from "lucide-react";
import { toast } from "sonner";
import { api, ApiError, type Approval, type Run } from "@/lib/api";
import { cn } from "@/lib/ui";

const REVIEWER_KEY = "horizon.reviewer";

const when = (iso?: string) =>
  iso ? new Date(iso).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) : "";

/**
 * The human release gate. While a run awaits approval the deck is withheld; a named reviewer approves or rejects it here.
 * Once decided, it shows who decided, when and why.
 */
export function ReviewGate({
  id,
  approval,
  onDecided,
}: {
  id: string;
  approval: Approval;
  onDecided: (run: Run, approval: Approval) => void;
}) {
  if (approval.status === "approved" || approval.status === "rejected") return <Decision approval={approval} />;
  if (approval.status !== "awaiting_approval") return null;
  return <ReviewForm id={id} onDecided={onDecided} requested={approval.requested_utc} />;
}

function Decision({ approval }: { approval: Approval }) {
  const ok = approval.status === "approved";
  return (
    <motion.div
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      className={cn(
        "flex items-start gap-3 rounded-xl border p-4 text-[13px]",
        ok ? "border-pass/25 bg-pass/[0.05]" : "border-fail/30 bg-fail/[0.05]",
      )}
    >
      {ok ? <ShieldCheck className="mt-0.5 size-4 shrink-0 text-pass" /> : <ShieldX className="mt-0.5 size-4 shrink-0 text-fail" />}
      <div className="min-w-0">
        <p className={cn("font-medium", ok ? "text-pass" : "text-fail")}>
          {ok ? "Released" : "Rejected"} by {approval.reviewer}
          <span className="font-normal text-faint"> · {when(approval.decided_utc)}</span>
        </p>
        <p className="mt-0.5 text-muted">
          {ok
            ? "A named reviewer approved this deck, so it can be downloaded. The decision is in the audit log."
            : "A named reviewer rejected this deck. It stays withheld; start a new proposal or a client change instead."}
        </p>
        {approval.note && <p className="mt-2 border-l-2 border-line-strong pl-3 text-fg/85">“{approval.note}”</p>}
      </div>
    </motion.div>
  );
}

function ReviewForm({ id, requested, onDecided }: { id: string; requested?: string; onDecided: (run: Run, a: Approval) => void }) {
  // Remember the last reviewer on this browser: a partner reviews many decks. (Rendered only after a client fetch.)
  const [reviewer, setReviewer] = useState(() =>
    typeof window === "undefined" ? "" : (window.localStorage.getItem(REVIEWER_KEY) ?? ""),
  );
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState<"approve" | "reject" | null>(null);
  const [confirmReject, setConfirmReject] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const named = reviewer.trim().length > 0;

  async function decide(decision: "approve" | "reject") {
    if (!named) {
      setError("Type your name first: the release is recorded against a named person.");
      return;
    }
    setBusy(decision);
    setError(null);
    try {
      const res = await (decision === "approve" ? api.approve : api.reject)(id, reviewer.trim(), note.trim());
      window.localStorage.setItem(REVIEWER_KEY, reviewer.trim());
      toast.success(decision === "approve" ? "Deck released" : "Deck rejected", {
        description: decision === "approve" ? "It can now be downloaded." : "It stays withheld.",
      });
      onDecided(res.run, res.approval);
    } catch (e) {
      const msg =
        e instanceof ApiError
          ? e.status === 409
            ? `Someone has already decided on this deck (${e.detail}). Reload to see the decision.`
            : e.detail
          : (e as Error).message;
      setError(msg);
    } finally {
      setBusy(null);
      setConfirmReject(false);
    }
  }

  return (
    <motion.section
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      className="overflow-hidden rounded-2xl border border-warn/30 bg-warn/[0.05]"
    >
      <div className="flex items-start gap-3 p-4 md:p-5">
        <span className="grid size-10 shrink-0 place-items-center rounded-xl bg-warn/15 text-warn">
          <Lock className="size-5" />
        </span>
        <div className="min-w-0">
          <p className="text-[15px] font-medium">Waiting for a named reviewer</p>
          <p className="mt-0.5 text-[13px] leading-relaxed text-muted">
            The deck is written and checked, but it is withheld until a named reviewer approves it. Read the overview and the
            review, then approve or reject below. Your decision is added to the audit log.
            {requested && <span className="text-faint"> Requested {when(requested)}.</span>}
          </p>
        </div>
      </div>
      <div className="grid gap-3 border-t border-warn/15 bg-black/10 p-4 md:grid-cols-[minmax(0,240px)_1fr_auto] md:items-end md:p-5">
        <label className="block text-[12px]">
          <span className="text-muted">Reviewer name</span>
          <input
            value={reviewer}
            onChange={(e) => setReviewer(e.target.value)}
            placeholder="Your full name"
            autoComplete="name"
            className="mt-1 w-full rounded-lg border border-line-strong bg-ink/60 px-3 py-2 text-[13px] outline-none transition placeholder:text-faint focus:border-warn/50"
          />
        </label>
        <label className="block text-[12px]">
          <span className="text-muted">
            Note <span className="text-faint">(optional)</span>
          </span>
          <input
            value={note}
            onChange={(e) => setNote(e.target.value)}
            placeholder="What you checked, or what must change"
            className="mt-1 w-full rounded-lg border border-line-strong bg-ink/60 px-3 py-2 text-[13px] outline-none transition placeholder:text-faint focus:border-warn/50"
          />
        </label>
        <div className="flex flex-wrap gap-2">
          <AnimatePresence mode="wait" initial={false}>
            {confirmReject ? (
              <motion.div key="confirm" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="flex gap-2">
                <button
                  onClick={() => decide("reject")}
                  disabled={busy != null}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-fail px-3.5 py-2 text-[12.5px] font-medium text-ink transition hover:bg-fail/90 disabled:opacity-50"
                >
                  {busy === "reject" ? <LoaderCircle className="size-3.5 animate-spin" /> : <X className="size-3.5" />}
                  Yes, reject
                </button>
                <button
                  onClick={() => setConfirmReject(false)}
                  className="rounded-lg border border-line-strong px-3 py-2 text-[12.5px] text-muted hover:text-fg"
                >
                  Keep
                </button>
              </motion.div>
            ) : (
              <motion.div key="actions" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }} className="flex gap-2">
                <button
                  onClick={() => (named ? setConfirmReject(true) : decide("reject"))}
                  disabled={busy != null}
                  className="inline-flex items-center gap-1.5 rounded-lg border border-fail/40 px-3.5 py-2 text-[12.5px] text-fail transition hover:bg-fail/10 disabled:opacity-50"
                >
                  <X className="size-3.5" /> Reject
                </button>
                <button
                  onClick={() => decide("approve")}
                  disabled={busy != null}
                  className="inline-flex items-center gap-1.5 rounded-lg bg-fg px-3.5 py-2 text-[12.5px] font-medium text-ink transition hover:bg-white disabled:opacity-50"
                >
                  {busy === "approve" ? <LoaderCircle className="size-3.5 animate-spin" /> : <Check className="size-3.5" />}
                  Approve and release
                </button>
              </motion.div>
            )}
          </AnimatePresence>
        </div>
        {confirmReject && (
          <p className="text-[12px] text-fail md:col-span-3">Rejecting can&apos;t be undone: this deck will never be released.</p>
        )}
        {error && <p className="text-[12px] text-fail md:col-span-3">{error}</p>}
      </div>
    </motion.section>
  );
}

/** Shown in place of a download link while the deck is withheld. */
export function WithheldButton({ rejected, label = "Deck withheld" }: { rejected?: boolean; label?: string }) {
  return (
    <span
      title={rejected ? "A reviewer rejected this deck" : "Released once a named reviewer approves it"}
      className="inline-flex cursor-not-allowed items-center gap-1.5 rounded-lg border border-warn/30 bg-warn/[0.06] px-3.5 py-2 text-[12.5px] text-warn"
    >
      {rejected ? <ShieldX className="size-3.5" /> : <UserCheck className="size-3.5" />}
      {rejected ? "Deck rejected" : label}
    </span>
  );
}
