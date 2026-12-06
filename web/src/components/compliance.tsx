"use client";

import { useEffect, useState } from "react";
import { motion } from "motion/react";
import {
  CircleAlert,
  Download,
  EyeOff,
  FileText,
  Fingerprint,
  Globe2,
  Info,
  LoaderCircle,
  ShieldCheck,
  ShieldX,
  UserCheck,
} from "lucide-react";
import { api, type AuditVerify, type ComplianceReport } from "@/lib/api";
import { cn, countryName, residencyLabel } from "@/lib/ui";

const FW_STATUS: Record<string, [string, string]> = {
  met: ["bg-pass/10 text-pass", "met"],
  pending: ["bg-warn/10 text-warn", "pending"],
  partial: ["bg-warn/10 text-warn", "partial"],
  client: ["bg-white/5 text-muted", "client's duty"],
};

const REVIEW_COPY: Record<string, [string, string]> = {
  awaiting_approval: ["text-warn", "Waiting for a reviewer"],
  approved: ["text-pass", "Approved"],
  rejected: ["text-fail", "Rejected"],
  not_required: ["text-muted", "Not required"],
};

const nice = (k: string) => k.replace(/_/g, " ");
const INPUT_LABEL: Record<string, string> = {
  rfp: "Client brief (RFP)",
  revision_request: "Client change request",
  evidence_pack: "Evidence pack",
  business_case_assumptions: "Business-case assumptions",
  benchmarks: "Benchmarks",
};
const regionName = (r: string | null | undefined) => (r ? `${countryName(r)} (${r})` : "–");

/** Per-run compliance: where data went, what was masked or refused, who signed off, and the audit-log check. */
export function CompliancePanel({ id }: { id: string }) {
  const [rep, setRep] = useState<ComplianceReport | null>(null);
  const [missing, setMissing] = useState(false);
  const [verify, setVerify] = useState<AuditVerify | null>(null);
  const [checking, setChecking] = useState(false);
  const [verifyError, setVerifyError] = useState<string | null>(null);

  useEffect(() => {
    api
      .compliance(id)
      .then(setRep)
      .catch(() => setMissing(true));
  }, [id]);

  async function runVerify() {
    setChecking(true);
    setVerifyError(null);
    try {
      setVerify(await api.verifyAudit(id));
    } catch (e) {
      setVerifyError((e as Error).message);
    } finally {
      setChecking(false);
    }
  }

  if (missing)
    return (
      <div className="card flex items-start gap-3 p-5 text-[13px] text-muted">
        <Info className="mt-0.5 size-4 shrink-0 text-faint" />
        This proposal was made before compliance reports existed, so there is no report for it. New proposals get one
        automatically.
      </div>
    );
  if (!rep) return <div className="card h-64 animate-pulse" />;

  const res = residencyLabel(rep.residency.profile, rep.residency.home_region);
  const regions = rep.slide.processing_regions;
  const redactions = Object.entries(rep.redaction.totals);
  const redTotal = redactions.reduce((a, [, n]) => a + n, 0);
  const review = rep.human_review;
  const [revCls, revText] = REVIEW_COPY[review.status] ?? ["text-muted", nice(review.status)];
  const usedModels = rep.models.filter((m) => m.live_calls || m.cache_hits);

  return (
    <div className="space-y-6">
      <p className="max-w-3xl text-[13px] leading-relaxed text-muted">
        Where the client&apos;s data was processed, what was masked before any AI model saw it, what the policy refused, and who
        signed off. Generated from the run&apos;s own tamper-evident log, not written by the AI.
      </p>

      {/* At a glance */}
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Fact
          icon={Globe2}
          label="Residency profile"
          value={res.name}
          sub={
            rep.residency.profile === "global"
              ? "Models may run outside the GCC. Fine for synthetic or public data; GCC client data needs the GCC profile."
              : res.where || rep.residency.description
          }
          tone={rep.residency.profile === "global" ? "warn" : undefined}
        />
        <Fact
          icon={Globe2}
          label="Processed in"
          value={regions.length ? regions.map((r) => countryName(r)).join(", ") : "No live model calls"}
          sub={
            regions.length
              ? rep.slide.all_processing_in_gcc
                ? "All inside the GCC"
                : "Includes regions outside the GCC"
              : "Answers came from the recorded cache or a test model"
          }
          tone={regions.length && !rep.slide.all_processing_in_gcc && rep.residency.profile !== "global" ? "warn" : undefined}
        />
        <Fact
          icon={EyeOff}
          label="Masked before sending"
          value={`${redTotal} item${redTotal === 1 ? "" : "s"}`}
          sub={rep.redaction.enabled ? "Personal data and secrets are masked" : "Masking was switched off"}
          tone={rep.redaction.enabled ? undefined : "fail"}
        />
        <Fact
          icon={ShieldX}
          label="Refused by policy"
          value={`${rep.policy.violations} call${rep.policy.violations === 1 ? "" : "s"}`}
          sub={rep.policy.violations ? "Blocked before any data left" : "Nothing needed blocking"}
          tone={rep.policy.violations ? "warn" : undefined}
        />
      </div>

      <div className="grid gap-6 lg:grid-cols-2">
        {/* Data */}
        <section className="card min-w-0 p-5">
          <p className="text-[15px] font-medium">Data handled</p>
          <p className="mt-1 text-[12.5px] text-muted">
            Highest class sent to a model: <span className="text-fg">{rep.data.highest_class}</span>. Personal data sent to
            models: <span className={rep.data.personal_data_sent_to_models ? "text-warn" : "text-fg"}>{rep.data.personal_data_sent_to_models ? "yes" : "no"}</span>.
          </p>
          <table className="mt-4 w-full text-[12.5px]">
            <thead>
              <tr className="text-left text-[11px] text-faint">
                <th className="pb-2 font-normal">Input</th>
                <th className="pb-2 text-right font-normal">Classified as</th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(rep.data.inputs).map(([k, v]) => (
                <tr key={k} className="border-t border-line">
                  <td className="py-2">{INPUT_LABEL[k] ?? nice(k)}</td>
                  <td className="py-2 text-right">
                    <ClassChip c={v} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
          {redactions.length > 0 && (
            <div className="mt-4 border-t border-line pt-3">
              <p className="text-[11px] text-faint">Masked, by type</p>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {redactions.map(([k, n]) => (
                  <span key={k} className="rounded-full border border-line px-2 py-0.5 text-[11.5px] text-muted">
                    {nice(k)} <span className="font-mono text-fg">{n}</span>
                  </span>
                ))}
              </div>
            </div>
          )}
          {rep.policy.refusals.length > 0 && (
            <div className="mt-4 border-t border-line pt-3">
              <p className="text-[11px] text-faint">Refused calls</p>
              <ul className="mt-2 space-y-1.5 text-[12px]">
                {rep.policy.refusals.map((r, i) => (
                  <li key={i}>
                    <span className="font-mono text-faint">
                      {r.agent}/{r.purpose}
                    </span>{" "}
                    <span className="text-muted">{r.reason}</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </section>

        {/* Human review + audit */}
        <div className="space-y-6">
          <section className="card p-5">
            <p className="flex items-center gap-2 text-[15px] font-medium">
              <UserCheck className="size-4 text-qa" /> Human review
            </p>
            <p className={cn("mt-2 text-[14px]", revCls)}>
              {revText}
              {review.reviewer && <span className="text-muted"> by {review.reviewer}</span>}
            </p>
            <p className="mt-1 text-[12.5px] text-muted">
              {review.required
                ? "This proposal needed a named reviewer before the deck could be released."
                : "Release did not require a reviewer for this proposal."}
            </p>
            {review.note && <p className="mt-2 border-l-2 border-line-strong pl-3 text-[12.5px] text-fg/85">“{review.note}”</p>}
          </section>

          <section className="card p-5">
            <div className="flex flex-wrap items-start justify-between gap-3">
              <div>
                <p className="flex items-center gap-2 text-[15px] font-medium">
                  <Fingerprint className="size-4 text-research" /> Audit log
                </p>
                <p className="mt-1 text-[12.5px] text-muted">
                  Every model call and decision is chained by hash, so a changed or deleted record shows up.{" "}
                  {rep.audit.keyed ? "Signed with a secret key." : "Plain hash chain (no secret key set)."}
                </p>
              </div>
              <button
                onClick={runVerify}
                disabled={checking}
                className="inline-flex shrink-0 items-center gap-1.5 rounded-lg border border-line-strong bg-white/[0.03] px-3 py-2 text-[12.5px] transition hover:bg-white/[0.07] disabled:opacity-50"
              >
                {checking ? <LoaderCircle className="size-3.5 animate-spin" /> : <ShieldCheck className="size-3.5" />}
                Verify audit log
              </button>
            </div>
            {verify && (
              <motion.div
                initial={{ opacity: 0, y: 4 }}
                animate={{ opacity: 1, y: 0 }}
                className={cn(
                  "mt-4 flex items-start gap-3 rounded-lg border p-3 text-[13px]",
                  verify.ok ? "border-pass/25 bg-pass/[0.06]" : "border-fail/30 bg-fail/[0.06]",
                )}
              >
                {verify.ok ? (
                  <ShieldCheck className="mt-0.5 size-4 shrink-0 text-pass" />
                ) : (
                  <ShieldX className="mt-0.5 size-4 shrink-0 text-fail" />
                )}
                <div className="min-w-0">
                  <p className={cn("font-medium", verify.ok ? "text-pass" : "text-fail")}>
                    {verify.ok ? "Pass: the log is intact" : "Fail: the log has been altered"}
                  </p>
                  <p className="mt-0.5 text-muted">
                    {verify.records} record{verify.records === 1 ? "" : "s"} checked · head{" "}
                    <span className="font-mono text-[11.5px] text-faint">{verify.head.slice(0, 16)}…</span>
                  </p>
                  {verify.errors.length > 0 && (
                    <ul className="mt-2 space-y-1 font-mono text-[11.5px] text-fail/90">
                      {verify.errors.slice(0, 6).map((e, i) => (
                        <li key={i}>{e}</li>
                      ))}
                    </ul>
                  )}
                </div>
              </motion.div>
            )}
            {verifyError && <p className="mt-3 text-[12px] text-fail">Could not check the log: {verifyError}</p>}
            <div className="mt-4 flex flex-wrap gap-2 border-t border-line pt-4">
              <DownloadLink href={api.fileUrl(id, "compliance.md")} icon={FileText} label="Compliance report (.md)" />
              <DownloadLink href={api.fileUrl(id, "audit.jsonl")} icon={Download} label="Audit log (.jsonl)" />
            </div>
          </section>
        </div>
      </div>

      {/* Frameworks */}
      <section className="card min-w-0 p-5">
        <p className="text-[15px] font-medium">Regulatory checklist</p>
        <p className="mt-1 text-[12.5px] text-muted">
          What GCC data and AI rules ask for, and where this run stands. &ldquo;Client&apos;s duty&rdquo; items are contracts,
          officers or filings that software can&apos;t do. Not legal advice.
        </p>
        <ul className="mt-4 divide-y divide-line md:hidden">
          {rep.frameworks.map((f, i) => (
            <li key={i} className="py-3">
              <div className="flex items-start justify-between gap-3">
                <span className="text-[13px]">{f.requirement}</span>
                <StatusChip s={f.status} />
              </div>
              <p className="mt-1 text-[11.5px] text-faint">{f.framework}</p>
            </li>
          ))}
        </ul>
        <div className="mt-4 hidden overflow-x-auto md:block">
          <table className="w-full min-w-[640px] text-[12.5px]">
            <thead>
              <tr className="text-left text-[11px] text-faint">
                <th className="pb-2 font-normal">Framework</th>
                <th className="pb-2 font-normal">Requirement</th>
                <th className="pb-2 font-normal">Status</th>
                <th className="pb-2 font-normal">Evidence</th>
              </tr>
            </thead>
            <tbody>
              {rep.frameworks.map((f, i) => (
                <tr key={i} className="border-t border-line align-top">
                  <td className="whitespace-nowrap py-2 pr-4 text-muted">{f.framework}</td>
                  <td className="py-2 pr-4">{f.requirement}</td>
                  <td className="py-2 pr-4">
                    <StatusChip s={f.status} />
                  </td>
                  <td className="py-2 text-[12px] text-faint">{f.evidence.replace(/`/g, "")}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>

      {/* Models */}
      <section className="card min-w-0 p-5">
        <p className="text-[15px] font-medium">AI models used</p>
        {usedModels.length === 0 ? (
          <p className="mt-2 text-[12.5px] text-muted">
            No AI model was called live for this proposal: every answer came from a recorded run or a test model, so no data left
            this system.
          </p>
        ) : (
          <div className="mt-4 overflow-x-auto">
            <table className="w-full min-w-[560px] text-[12.5px]">
              <thead>
                <tr className="text-left text-[11px] text-faint">
                  <th className="pb-2 font-normal">Model</th>
                  <th className="pb-2 font-normal">Run by</th>
                  <th className="pb-2 font-normal">Processed in</th>
                  <th className="pb-2 font-normal">Trains on prompts</th>
                  <th className="pb-2 text-right font-normal">Calls</th>
                </tr>
              </thead>
              <tbody>
                {usedModels.map((m) => (
                  <tr key={m.endpoint + m.model} className="border-t border-line">
                    <td className="py-2 pr-3 font-mono text-[12px]">{m.model}</td>
                    <td className="py-2 pr-3 text-muted">{m.operator ?? m.endpoint}</td>
                    <td className={cn("py-2 pr-3", m.in_gcc ? "text-fg" : "text-warn")}>{regionName(m.region)}</td>
                    <td className={cn("py-2 pr-3", m.training_on_data === "false" ? "text-muted" : "text-warn")}>
                      {m.training_on_data === "false" ? "no" : (m.training_on_data ?? "unknown")}
                    </td>
                    <td className="py-2 text-right font-mono text-muted">
                      {m.live_calls}
                      {m.cache_hits ? <span className="text-faint"> +{m.cache_hits} cached</span> : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {rep.findings.length > 0 && (
          <ul className="mt-4 space-y-1.5 border-t border-line pt-3">
            {rep.findings.map((f) => (
              <li key={f.code + f.message} className="flex gap-2 text-[12px]">
                {f.severity === "warning" ? (
                  <CircleAlert className="mt-0.5 size-3.5 shrink-0 text-warn" />
                ) : (
                  <Info className="mt-0.5 size-3.5 shrink-0 text-faint" />
                )}
                <span className="text-muted">{f.message}</span>
              </li>
            ))}
          </ul>
        )}
      </section>
    </div>
  );
}

function Fact({
  icon: Icon,
  label,
  value,
  sub,
  tone,
}: {
  icon: typeof Globe2;
  label: string;
  value: string;
  sub?: string;
  tone?: "warn" | "fail";
}) {
  return (
    <div className="card min-w-0 p-4">
      <p className="flex items-center gap-1.5 text-[11px] text-faint">
        <Icon className="size-3.5" /> {label}
      </p>
      <p className={cn("mt-1.5 text-[15px] font-medium", tone === "warn" && "text-warn", tone === "fail" && "text-fail")}>
        {value}
      </p>
      {sub && <p className="mt-0.5 line-clamp-3 text-[11.5px] leading-snug text-muted">{sub}</p>}
    </div>
  );
}

function StatusChip({ s }: { s: string }) {
  const [cls, label] = FW_STATUS[s] ?? ["bg-white/5 text-muted", s];
  return <span className={cn("inline-block whitespace-nowrap rounded-full px-2 py-0.5 text-[11px]", cls)}>{label}</span>;
}

function ClassChip({ c }: { c: string }) {
  const cls =
    c === "public" ? "text-muted" : c === "confidential" ? "text-research" : c === "personal" || c === "restricted" ? "text-warn" : "text-fg";
  return <span className={cn("rounded-full border border-line px-2 py-0.5 text-[11px]", cls)}>{c}</span>;
}

function DownloadLink({ href, icon: Icon, label }: { href: string; icon: typeof Download; label: string }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="inline-flex items-center gap-1.5 rounded-lg border border-line px-3 py-1.5 text-[12px] text-muted transition hover:bg-white/[0.04] hover:text-fg"
    >
      <Icon className="size-3.5" /> {label}
    </a>
  );
}
