"use client";

import { Search, Undo2, Wallet } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { RefundModal } from "@/components/billing/BillingModals";
import { Alert, Badge, Card, EmptyState, Input, Pagination, Select, Spinner, Tabs } from "@/components/ui";
import { useAuth } from "@/context/AuthContext";
import { formatDateTime, formatMoney2, PAYMENT_METHODS } from "@/lib/hms";
import type { PaymentRecord, RefundRecord } from "@/lib/types";
import { useDebounced, useList, usePage } from "@/lib/useList";

const PAGE_SIZE = 15;
const METHOD_OPTIONS = [...PAYMENT_METHODS, { value: "sslcommerz", label: "Online (SSLCommerz)" }];
const STATUS_TONE = { completed: "success", pending: "warning", failed: "danger", cancelled: "neutral" } as const;

function PaymentsTab() {
  const { can } = useAuth();
  const [searchInput, setSearchInput] = useState("");
  const search = useDebounced(searchInput.trim());
  const [method, setMethod] = useState("");
  const [status, setStatus] = useState("completed");
  const [dateFrom, setDateFrom] = useState("");
  const [dateTo, setDateTo] = useState("");
  const [page, setPage] = usePage(search, method, status, dateFrom, dateTo);
  const [refunding, setRefunding] = useState<PaymentRecord | null>(null);
  const { data, error, reload } = useList<PaymentRecord>("/payments/", {
    page, page_size: PAGE_SIZE, search, method, status, date_from: dateFrom, date_to: dateTo, ordering: "-created_at",
  });
  const pageTotal = (data?.results ?? []).filter((p) => p.status === "completed").reduce((s, p) => s + Number(p.amount), 0);

  return (
    <div className="space-y-4">
      <div className="flex flex-col gap-3 md:flex-row md:flex-wrap">
        <div className="relative md:w-72">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
          <Input placeholder="Payment no., reference, invoice, patient" value={searchInput} onChange={(e) => setSearchInput(e.target.value)} className="pl-9" />
        </div>
        <Select value={method} onChange={(e) => setMethod(e.target.value)} className="md:w-48" aria-label="Method">
          <option value="">All methods</option>
          {METHOD_OPTIONS.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
        </Select>
        <Select value={status} onChange={(e) => setStatus(e.target.value)} className="md:w-40" aria-label="Status">
          <option value="">All status</option>
          <option value="completed">Completed</option>
          <option value="pending">Pending</option>
          <option value="failed">Failed</option>
          <option value="cancelled">Cancelled</option>
        </Select>
        <Input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} className="md:w-40" aria-label="From date" />
        <Input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} className="md:w-40" aria-label="To date" />
      </div>
      {error && <Alert>{error}</Alert>}
      <Card className="overflow-hidden">
        {!data ? (
          <div className="flex justify-center py-20"><Spinner /></div>
        ) : data.results.length === 0 ? (
          <EmptyState icon={<Wallet className="h-6 w-6" />} title="No payments found">Payments taken on invoices appear here.</EmptyState>
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[960px] text-left text-sm">
                <thead className="bg-surface-muted text-xs text-muted">
                  <tr>
                    <th className="px-5 py-3 font-semibold">Payment</th>
                    <th className="px-5 py-3 font-semibold">Patient</th>
                    <th className="px-5 py-3 font-semibold">Method</th>
                    <th className="px-5 py-3 font-semibold">When</th>
                    <th className="px-5 py-3 font-semibold">Status</th>
                    <th className="px-5 py-3 text-right font-semibold">Amount</th>
                    <th className="w-12 px-5 py-3" />
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {data.results.map((p) => (
                    <tr key={p.id} className="hover:bg-surface-muted">
                      <td className="px-5 py-3">
                        <p className="font-semibold">{p.payment_no}</p>
                        <Link href={`/billing/${p.invoice}`} className="text-xs text-primary hover:underline">{p.invoice_no}</Link>
                      </td>
                      <td className="px-5 py-3">
                        <p className="font-medium">{p.patient_name}</p>
                        <p className="text-xs text-muted">{p.patient_mrn}</p>
                      </td>
                      <td className="px-5 py-3">
                        <p>{p.method_label}{p.gateway_card_type && ` · ${p.gateway_card_type}`}</p>
                        {p.reference && <p className="font-mono text-xs text-muted">{p.reference}</p>}
                      </td>
                      <td className="whitespace-nowrap px-5 py-3 text-muted">
                        {formatDateTime(p.paid_at ?? p.created_at)}
                        {p.received_by_name && <p className="text-xs">by {p.received_by_name}</p>}
                      </td>
                      <td className="px-5 py-3">
                        <Badge tone={STATUS_TONE[p.status]}>{p.status_label}</Badge>
                        {Number(p.amount_refunded) > 0 && <p className="mt-1 text-xs text-violet">−{formatMoney2(p.amount_refunded)} refunded</p>}
                        {p.notes && <p className="mt-1 max-w-[200px] truncate text-xs text-danger" title={p.notes}>{p.notes}</p>}
                      </td>
                      <td className="px-5 py-3 text-right font-bold tabular-nums">{formatMoney2(p.amount)}</td>
                      <td className="px-5 py-3 text-right">
                        {can("billing.refund") && Number(p.refundable) > 0 && (
                          <button onClick={() => setRefunding(p)} className="rounded p-1 text-muted hover:text-violet" title="Refund">
                            <Undo2 className="h-4 w-4" />
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr className="border-t border-border bg-surface-muted text-sm">
                    <td colSpan={5} className="px-5 py-3 font-semibold text-muted">Completed on this page</td>
                    <td className="px-5 py-3 text-right font-extrabold tabular-nums text-navy">{formatMoney2(pageTotal)}</td>
                    <td />
                  </tr>
                </tfoot>
              </table>
            </div>
            <Pagination page={page} pageSize={PAGE_SIZE} count={data.count} onChange={setPage} />
          </>
        )}
      </Card>
      {refunding && <RefundModal payment={refunding} onClose={() => setRefunding(null)} onSaved={() => { setRefunding(null); reload(); }} />}
    </div>
  );
}

function RefundsTab() {
  const [searchInput, setSearchInput] = useState("");
  const search = useDebounced(searchInput.trim());
  const [page, setPage] = usePage(search);
  const { data, error } = useList<RefundRecord>("/refunds/", { page, page_size: PAGE_SIZE, search });

  return (
    <div className="space-y-4">
      <div className="relative md:w-72">
        <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
        <Input placeholder="Refund no., reason, invoice" value={searchInput} onChange={(e) => setSearchInput(e.target.value)} className="pl-9" />
      </div>
      {error && <Alert>{error}</Alert>}
      <Card className="overflow-hidden">
        {!data ? (
          <div className="flex justify-center py-20"><Spinner /></div>
        ) : data.results.length === 0 ? (
          <EmptyState icon={<Undo2 className="h-6 w-6" />} title="No refunds yet" />
        ) : (
          <>
            <div className="overflow-x-auto">
              <table className="w-full min-w-[860px] text-left text-sm">
                <thead className="bg-surface-muted text-xs text-muted">
                  <tr>
                    <th className="px-5 py-3 font-semibold">Refund</th>
                    <th className="px-5 py-3 font-semibold">Patient</th>
                    <th className="px-5 py-3 font-semibold">Reason</th>
                    <th className="px-5 py-3 font-semibold">Paid back by</th>
                    <th className="px-5 py-3 font-semibold">When</th>
                    <th className="px-5 py-3 text-right font-semibold">Amount</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-border">
                  {data.results.map((r) => (
                    <tr key={r.id} className="hover:bg-surface-muted">
                      <td className="px-5 py-3">
                        <p className="font-semibold">{r.refund_no}</p>
                        <Link href={`/billing/${r.invoice}`} className="text-xs text-primary hover:underline">{r.invoice_no} · {r.payment_no}</Link>
                      </td>
                      <td className="px-5 py-3 font-medium">{r.patient_name}</td>
                      <td className="max-w-[260px] px-5 py-3">{r.reason}</td>
                      <td className="px-5 py-3 text-muted">{r.method_label}{r.reference && ` · ${r.reference}`}</td>
                      <td className="whitespace-nowrap px-5 py-3 text-muted">
                        {formatDateTime(r.created_at)}
                        {r.refunded_by_name && <p className="text-xs">by {r.refunded_by_name}</p>}
                      </td>
                      <td className="px-5 py-3 text-right font-bold tabular-nums text-violet">−{formatMoney2(r.amount)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <Pagination page={page} pageSize={PAGE_SIZE} count={data.count} onChange={setPage} />
          </>
        )}
      </Card>
    </div>
  );
}

export default function PaymentsPage() {
  const [tab, setTab] = useState<"payments" | "refunds">("payments");
  return (
    <div className="space-y-4">
      <Tabs label="Payments" value={tab} onChange={setTab} options={[{ value: "payments", label: "Payments" }, { value: "refunds", label: "Refunds" }]} />
      {tab === "payments" ? <PaymentsTab /> : <RefundsTab />}
    </div>
  );
}
