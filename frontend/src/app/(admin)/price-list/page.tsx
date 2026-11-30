"use client";

import { Pencil, Plus, Search, Tags } from "lucide-react";
import { useState } from "react";

import { SimpleFormModal, type FieldSpec } from "@/components/SimpleFormModal";
import { Alert, Badge, Button, Card, CardHeader, EmptyState, Input, Pagination, Select, Spinner } from "@/components/ui";
import { useAuth } from "@/context/AuthContext";
import { formatMoney2, SERVICE_CATEGORIES } from "@/lib/hms";
import type { ServiceCharge, TaxRate } from "@/lib/types";
import { useDebounced, useList, usePage, useResource } from "@/lib/useList";

const PAGE_SIZE = 20;

const SERVICE_FIELDS: FieldSpec[] = [
  { name: "code", label: "Code", required: true, span: 1, placeholder: "e.g. ECG" },
  { name: "category", label: "Category", type: "select", options: SERVICE_CATEGORIES, required: true, span: 1 },
  { name: "name", label: "Service name", required: true },
  { name: "price", label: "Price", type: "number", step: "0.01", min: "0", required: true, span: 1 },
  { name: "taxable", label: "VAT applies", type: "checkbox", span: 1 },
  { name: "is_active", label: "Available on new invoices", type: "checkbox" },
];

const TAX_FIELDS: FieldSpec[] = [
  { name: "name", label: "Name", required: true, span: 1, placeholder: "e.g. VAT 5%" },
  { name: "percent", label: "Percent", type: "number", step: "0.01", min: "0", required: true, span: 1 },
  { name: "is_default", label: "Use on new invoices by default", type: "checkbox" },
  { name: "is_active", label: "Active", type: "checkbox" },
];

export default function PriceListPage() {
  const { can } = useAuth();
  const canEdit = can("billing.manage");
  const [searchInput, setSearchInput] = useState("");
  const search = useDebounced(searchInput.trim());
  const [category, setCategory] = useState("");
  const [page, setPage] = usePage(search, category);
  const { data, error, reload } = useList<ServiceCharge>("/service-charges/", { page, page_size: PAGE_SIZE, search, category, ordering: "name" });
  const taxes = useResource<TaxRate[]>("/tax-rates/");
  const [editing, setEditing] = useState<ServiceCharge | null | undefined>(undefined);
  const [editingTax, setEditingTax] = useState<TaxRate | null | undefined>(undefined);

  return (
    <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_340px]">
      <div className="space-y-4">
        <div className="flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
          <div className="flex flex-col gap-3 sm:flex-row">
            <div className="relative sm:w-72">
              <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-muted" />
              <Input placeholder="Search code or name" value={searchInput} onChange={(e) => setSearchInput(e.target.value)} className="pl-9" />
            </div>
            <Select value={category} onChange={(e) => setCategory(e.target.value)} className="sm:w-48" aria-label="Category">
              <option value="">All categories</option>
              {SERVICE_CATEGORIES.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
            </Select>
          </div>
          {canEdit && (
            <Button onClick={() => setEditing(null)}>
              <Plus className="h-4 w-4" /> Add service
            </Button>
          )}
        </div>
        {error && <Alert>{error}</Alert>}
        <Card className="overflow-hidden">
          {!data ? (
            <div className="flex justify-center py-20"><Spinner /></div>
          ) : data.results.length === 0 ? (
            <EmptyState icon={<Tags className="h-6 w-6" />} title="No services found">
              {canEdit ? "Add procedures and services so they can be put on invoices." : "Try another search."}
            </EmptyState>
          ) : (
            <>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[640px] text-left text-sm">
                  <thead className="bg-surface-muted text-xs text-muted">
                    <tr>
                      <th className="px-5 py-3 font-semibold">Code</th>
                      <th className="px-5 py-3 font-semibold">Service</th>
                      <th className="px-5 py-3 font-semibold">Category</th>
                      <th className="px-5 py-3 text-right font-semibold">Price</th>
                      {canEdit && <th className="w-12 px-5 py-3" />}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-border">
                    {data.results.map((s) => (
                      <tr key={s.id} className={`hover:bg-surface-muted ${s.is_active ? "" : "text-muted"}`}>
                        <td className="px-5 py-3 font-mono text-xs font-semibold">{s.code}</td>
                        <td className="px-5 py-3">
                          <p className="font-medium">{s.name}</p>
                          <p className="flex gap-1">
                            {s.taxable && <Badge tone="info">VAT</Badge>}
                            {!s.is_active && <Badge tone="neutral">Off</Badge>}
                          </p>
                        </td>
                        <td className="px-5 py-3 text-muted">{s.category_label}</td>
                        <td className="px-5 py-3 text-right font-semibold tabular-nums">{formatMoney2(s.price)}</td>
                        {canEdit && (
                          <td className="px-5 py-3 text-right">
                            <button onClick={() => setEditing(s)} className="rounded p-1 text-muted hover:text-primary" title="Edit">
                              <Pencil className="h-4 w-4" />
                            </button>
                          </td>
                        )}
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

      <Card className="h-fit">
        <CardHeader
          title="VAT rates"
          subtitle="Applied to items marked VAT"
          action={canEdit && (
            <Button variant="secondary" className="px-3 py-1.5" onClick={() => setEditingTax(null)}>
              <Plus className="h-4 w-4" /> Add
            </Button>
          )}
        />
        <ul className="divide-y divide-border px-5 pb-4">
          {taxes.error && <li className="py-2"><Alert>{taxes.error}</Alert></li>}
          {(taxes.data ?? []).map((t) => (
            <li key={t.id} className="flex items-center gap-3 py-3">
              <div className="min-w-0 flex-1">
                <p className={`font-semibold ${t.is_active ? "" : "text-muted line-through"}`}>{t.name}</p>
                <p className="text-xs text-muted">{Number(t.percent)}%</p>
              </div>
              {t.is_default && <Badge tone="primary">Default</Badge>}
              {canEdit && (
                <button onClick={() => setEditingTax(t)} className="rounded p-1 text-muted hover:text-primary" title="Edit">
                  <Pencil className="h-4 w-4" />
                </button>
              )}
            </li>
          ))}
          {taxes.data && taxes.data.length === 0 && <li className="py-3 text-sm text-muted">No VAT rates set.</li>}
        </ul>
      </Card>

      {editing !== undefined && (
        <SimpleFormModal
          title={editing ? `Edit ${editing.name}` : "Add service"}
          fields={SERVICE_FIELDS}
          initial={editing ? (editing as unknown as Record<string, unknown>) : { category: "procedure", is_active: true, taxable: false }}
          path={editing ? `/service-charges/${editing.id}/` : "/service-charges/"}
          method={editing ? "PATCH" : "POST"}
          onClose={() => setEditing(undefined)}
          onSaved={() => {
            setEditing(undefined);
            reload();
          }}
        >
          {editing && <p className="text-sm text-muted">Changing a price affects new invoices only. Existing invoices keep the price they were made with.</p>}
        </SimpleFormModal>
      )}
      {editingTax !== undefined && (
        <SimpleFormModal
          title={editingTax ? `Edit ${editingTax.name}` : "Add VAT rate"}
          fields={TAX_FIELDS}
          initial={editingTax ? (editingTax as unknown as Record<string, unknown>) : { is_active: true, is_default: false }}
          path={editingTax ? `/tax-rates/${editingTax.id}/` : "/tax-rates/"}
          method={editingTax ? "PATCH" : "POST"}
          onClose={() => setEditingTax(undefined)}
          onSaved={() => {
            setEditingTax(undefined);
            taxes.reload();
          }}
        />
      )}
    </div>
  );
}
