import React, { useState } from 'react';
import SearchableSelect from './SearchableSelect';
import { Briefcase, X, Wand2 } from 'lucide-react';

const lineTotalOf = (item) => (item.qty === '' ? 1 : parseFloat(item.qty) || 0) * (parseFloat(item.rate) || 0);

export default function ItemProjectLinks({ item, idx, projects, onChange, formatINR }) {
  const links = item.project_links || [];
  const [open, setOpen] = useState(links.length > 0);
  const lineTotal = lineTotalOf(item);
  const allocated = links.reduce((a, l) => a + (parseFloat(l.amount) || 0), 0);
  const remaining = Math.round((lineTotal - allocated) * 100) / 100;
  const balanced = links.length === 0 || Math.abs(remaining) <= 0.5;
  const options = projects
    .filter((p) => !links.some((l) => l.project_id === p.id))
    .map((p) => ({ value: p.id, label: `${p.job_no || p.project_code} — ${p.name}${p.client_name ? ` · ${p.client_name}` : ''}` }));

  const add = (pid) => {
    if (!pid) return;
    onChange([...links, { project_id: pid, amount: links.length === 0 ? lineTotal : Math.max(remaining, 0) }]);
  };
  const setAmount = (i, v) => {
    if (v !== '' && !/^\d*\.?\d{0,2}$/.test(v)) return;
    const next = links.map((l, j) => (j === i ? { ...l, amount: v } : l));
    onChange(next);
  };
  const splitEqually = () => {
    if (!links.length) return;
    const share = Math.floor((lineTotal / links.length) * 100) / 100;
    const next = links.map((l) => ({ ...l, amount: share }));
    next[next.length - 1].amount = Math.round((lineTotal - share * (links.length - 1)) * 100) / 100;
    onChange(next);
  };

  if (!open && links.length === 0) {
    return (
      <button type="button" onClick={() => setOpen(true)} className="mt-3 text-xs font-semibold flex items-center gap-1 text-emerald-700 hover:underline" data-testid={`item-link-projects-toggle-${idx}`}>
        <Briefcase size={12} /> Link project(s) to this description
      </button>
    );
  }

  return (
    <div className="mt-3 rounded border p-3 space-y-2" style={{ borderColor: 'var(--cc-border)', background: 'var(--cc-surface)' }} data-testid={`item-project-links-${idx}`}>
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-bold flex items-center gap-1" style={{ color: 'var(--cc-dark-green)' }}><Briefcase size={12} /> Linked projects</span>
        {links.length > 1 && (
          <button type="button" onClick={splitEqually} className="text-[11px] flex items-center gap-1 text-emerald-700 hover:underline" data-testid={`item-split-equally-${idx}`}><Wand2 size={11} /> Split equally</button>
        )}
      </div>
      {links.map((l, i) => {
        const p = projects.find((x) => x.id === l.project_id);
        return (
          <div key={l.project_id} className="flex items-center gap-2" data-testid={`item-link-row-${idx}-${i}`}>
            <div className="flex-1 min-w-0 text-xs truncate">
              <span className="font-mono-data font-semibold">{p?.job_no || p?.project_code || '—'}</span> <span className="text-gray-600">{p?.name || 'Project'}</span>
            </div>
            <div className="relative w-36">
              <span className="absolute left-2 top-1.5 text-xs text-gray-400">₹</span>
              <input className="input h-8 pl-5 text-xs font-mono-data" value={l.amount} onChange={(e) => setAmount(i, e.target.value)} placeholder="0" data-testid={`item-link-amount-${idx}-${i}`} />
            </div>
            <button type="button" onClick={() => onChange(links.filter((_, j) => j !== i))} className="text-red-500 hover:text-red-700" data-testid={`item-link-remove-${idx}-${i}`}><X size={14} /></button>
          </div>
        );
      })}
      <SearchableSelect options={options} value="" onChange={add} placeholder={options.length ? 'Add a project…' : 'No more projects for this client'} disabled={!options.length} />
      {links.length > 0 && (
        <div className={`text-[11px] font-mono-data ${balanced ? 'text-emerald-700' : 'text-red-600'}`} data-testid={`item-link-balance-${idx}`}>
          Allocated {formatINR(allocated)} of {formatINR(lineTotal)}{balanced ? ' ✓' : ` · ${remaining > 0 ? 'remaining' : 'over by'} ${formatINR(Math.abs(remaining))}`}
        </div>
      )}
    </div>
  );
}
