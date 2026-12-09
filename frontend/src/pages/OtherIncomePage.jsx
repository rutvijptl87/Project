import React, { useEffect, useState } from 'react';
import Swal from 'sweetalert2';
import { toast } from 'react-toastify';
import { api } from '../lib/api';
import { useAuth } from '../lib/auth';
import RecordPaymentModal from '../components/RecordPaymentModal';
import Modal from '../components/Modal';
import { Wallet, Plus, Pencil, Trash2, Calendar } from 'lucide-react';

const formatINR = (n) => `₹${Number(n || 0).toLocaleString('en-IN', { maximumFractionDigits: 2 })}`;
const MODES = { cash: 'Cash', upi: 'UPI', bank: 'Bank', cheque: 'Cheque', other: 'Other' };
const CATEGORIES = { consultancy_fee: 'Consultancy fee', site_charge: 'Site charge', misc: 'Misc.' };
const CAT_COLORS = { consultancy_fee: '#065F46', site_charge: '#B45309', misc: '#4B5563' };

const monthOptions = () => {
  const out = [{ v: '', label: 'All months' }];
  const now = new Date();
  for (let i = 0; i < 24; i++) {
    const d = new Date(now.getFullYear(), now.getMonth() - i, 1);
    out.push({ v: `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`, label: d.toLocaleString('default', { month: 'short', year: 'numeric' }) });
  }
  return out;
};

const EditModal = ({ row, onClose, onSaved }) => {
  const [f, setF] = useState({ amount: row.amount, received_date: row.received_date, received_from: row.received_from || '', mode: row.mode || 'cash', category: row.category || 'misc', notes: row.notes || '' });
  const [busy, setBusy] = useState(false);
  const save = async (e) => {
    e.preventDefault(); setBusy(true);
    try {
      await api.put(`/other-income/${row.id}`, { ...f, amount: parseFloat(f.amount) });
      toast.success('Entry updated'); onSaved(); onClose();
    } catch (err) { toast.error(err?.response?.data?.detail || 'Update failed'); }
    finally { setBusy(false); }
  };
  return (
    <Modal open onClose={onClose} title="Edit Other Income" testId="other-income-edit-modal" closeOnOverlay={false}>
      <form onSubmit={save} className="space-y-3">
        <div className="grid grid-cols-2 gap-3">
          <div><label className="label">Amount (₹)</label><input type="number" step="0.01" className="input" value={f.amount} onChange={(e) => setF({ ...f, amount: e.target.value })} data-testid="oi-edit-amount" /></div>
          <div><label className="label">Received Date</label><input type="date" className="input" value={f.received_date} onChange={(e) => setF({ ...f, received_date: e.target.value })} data-testid="oi-edit-date" /></div>
          <div><label className="label">Received from</label><input className="input" value={f.received_from} onChange={(e) => setF({ ...f, received_from: e.target.value })} data-testid="oi-edit-from" /></div>
          <div><label className="label">Mode</label><select className="input" value={f.mode} onChange={(e) => setF({ ...f, mode: e.target.value })} data-testid="oi-edit-mode">{Object.entries(MODES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></div>
          <div><label className="label">Category</label><select className="input" value={f.category} onChange={(e) => setF({ ...f, category: e.target.value })} data-testid="oi-edit-category">{Object.entries(CATEGORIES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></div>
        </div>
        <div><label className="label">Notes</label><textarea className="textarea" rows={2} value={f.notes} onChange={(e) => setF({ ...f, notes: e.target.value })} data-testid="oi-edit-notes" /></div>
        <div className="flex justify-end gap-2 pt-1">
          <button type="button" onClick={onClose} className="btn btn-outline">Cancel</button>
          <button type="submit" disabled={busy} className="btn btn-primary" data-testid="oi-edit-save">{busy ? 'Saving…' : 'Save'}</button>
        </div>
      </form>
    </Modal>
  );
};

export default function OtherIncomePage() {
  const { user } = useAuth();
  const isAdmin = user?.role === 'admin';
  const [month, setMonth] = useState('');
  const [category, setCategory] = useState('');
  const [items, setItems] = useState([]);
  const [total, setTotal] = useState(0);
  const [grandTotal, setGrandTotal] = useState(0);
  const [byCat, setByCat] = useState([]);
  const [loading, setLoading] = useState(true);
  const [showAdd, setShowAdd] = useState(false);
  const [editRow, setEditRow] = useState(null);

  const load = async () => {
    setLoading(true);
    try {
      const r = await api.get('/other-income', { params: { month: month || undefined, category: category || undefined } });
      setItems(r.data.items || []); setTotal(r.data.total || 0);
      setGrandTotal(r.data.grand_total || 0); setByCat(r.data.by_category || []);
    } catch { toast.error('Could not load other income'); }
    finally { setLoading(false); }
  };
  useEffect(() => { load(); }, [month, category]); // eslint-disable-line

  const remove = async (row) => {
    const res = await Swal.fire({ title: 'Delete this entry?', text: `${formatINR(row.amount)} from ${row.received_from || '—'} on ${row.received_date}`, icon: 'warning', showCancelButton: true, confirmButtonColor: '#d33', confirmButtonText: 'Delete' });
    if (!res.isConfirmed) return;
    try { await api.delete(`/other-income/${row.id}`); toast.success('Entry deleted'); load(); }
    catch (err) { toast.error(err?.response?.data?.detail || 'Delete failed'); }
  };

  return (
    <div className="max-w-5xl mx-auto px-4 py-6" data-testid="other-income-page">
      <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-3 mb-4">
        <div>
          <h1 className="font-head text-2xl font-bold flex items-center gap-2" style={{ color: 'var(--cc-dark-green)' }}><Wallet size={22}/> Other Income</h1>
          <p className="text-sm" style={{ color: 'var(--cc-text-muted)' }}>Cash / UPI received that isn't linked to any project, audit or invoice. Counted in Monthly Revenue.</p>
        </div>
        <div className="flex items-center gap-2">
          <Calendar size={14} style={{ color: 'var(--cc-text-muted)' }}/>
          <select className="input py-1.5 w-auto" value={month} onChange={(e) => setMonth(e.target.value)} data-testid="oi-month-select">
            {monthOptions().map((o) => <option key={o.v} value={o.v}>{o.label}</option>)}
          </select>
          <button type="button" onClick={() => setShowAdd(true)} className="btn btn-primary" data-testid="oi-add-btn"><Plus size={14}/> Add Income</button>
        </div>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-4 gap-3 mb-4" data-testid="oi-category-totals">
        <button type="button" onClick={() => setCategory('')} className="card p-3 text-left transition-colors" style={{ outline: category === '' ? '2px solid var(--cc-dark-green)' : 'none' }} data-testid="oi-cat-all">
          <div className="text-xs font-semibold uppercase tracking-wide" style={{ color: 'var(--cc-text-muted)' }}>{month ? 'All · this month' : 'All · all time'}</div>
          <div className="font-mono-data text-lg font-bold" style={{ color: 'var(--cc-dark-green)' }} data-testid="oi-total">{formatINR(grandTotal)}</div>
        </button>
        {byCat.map((c) => (
          <button key={c.key} type="button" onClick={() => setCategory(category === c.key ? '' : c.key)} className="card p-3 text-left transition-colors" style={{ outline: category === c.key ? `2px solid ${CAT_COLORS[c.key]}` : 'none' }} data-testid={`oi-cat-${c.key}`}>
            <div className="text-xs font-semibold uppercase tracking-wide" style={{ color: CAT_COLORS[c.key] }}>{c.label}</div>
            <div className="font-mono-data text-lg font-bold" data-testid={`oi-cat-total-${c.key}`}>{formatINR(c.total)}</div>
            <div className="text-[11px]" style={{ color: 'var(--cc-text-muted)' }}>{grandTotal > 0 ? Math.round((c.total / grandTotal) * 100) : 0}% of total</div>
          </button>
        ))}
      </div>
      {category && (
        <div className="text-xs mb-2 flex items-center gap-2" style={{ color: 'var(--cc-text-muted)' }} data-testid="oi-cat-filter-note">
          Showing <span className="badge badge-settled">{CATEGORIES[category]}</span> · {formatINR(total)}
          <button type="button" className="underline" onClick={() => setCategory('')} data-testid="oi-cat-clear">Clear</button>
        </div>
      )}

      <div className="card overflow-hidden">
        <div className="overflow-x-auto">
          <table className="cc-table" data-testid="other-income-table">
            <thead><tr><th>Date</th><th>Category</th><th>Received from</th><th>Mode</th><th className="text-right">Amount</th><th>Notes</th><th>By</th><th className="text-center cc-sticky-right">Actions</th></tr></thead>
            <tbody>
              {loading && <tr><td colSpan={8} className="text-center py-6 text-sm" style={{ color: 'var(--cc-text-muted)' }}>Loading…</td></tr>}
              {!loading && items.length === 0 && <tr><td colSpan={8} className="text-center py-8 text-sm italic" style={{ color: 'var(--cc-text-muted)' }} data-testid="oi-empty">No other income recorded{month ? ' this month' : ''}{category ? ` under ${CATEGORIES[category]}` : ''}. Use "Add Income".</td></tr>}
              {items.map((r) => (
                <tr key={r.id} data-testid={`oi-row-${r.id}`}>
                  <td className="font-mono-data text-xs whitespace-nowrap">{new Date(r.received_date).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' })}</td>
                  <td><span className="text-xs font-semibold px-2 py-0.5 rounded-full whitespace-nowrap" style={{ color: CAT_COLORS[r.category] || CAT_COLORS.misc, background: `${CAT_COLORS[r.category] || CAT_COLORS.misc}14` }} data-testid={`oi-category-${r.id}`}>{CATEGORIES[r.category] || CATEGORIES.misc}</span></td>
                  <td className="text-sm">{r.received_from || <span style={{ color: 'var(--cc-text-muted)' }}>—</span>}</td>
                  <td><span className="badge badge-settled">{MODES[r.mode] || r.mode}</span></td>
                  <td className="font-mono-data text-right font-semibold" data-testid={`oi-amount-${r.id}`}>{formatINR(r.amount)}</td>
                  <td className="text-xs max-w-[260px]" style={{ color: 'var(--cc-text-muted)' }}>{r.notes || '—'}</td>
                  <td className="text-xs" style={{ color: 'var(--cc-text-muted)' }}>{r.created_by_username || '—'}</td>
                  <td className="cc-sticky-right">
                    <div className="flex items-center justify-center gap-1">
                      <button type="button" onClick={() => setEditRow(r)} className="p-1.5 rounded hover:bg-gray-100" title="Edit" data-testid={`oi-edit-${r.id}`}><Pencil size={14}/></button>
                      {isAdmin && <button type="button" onClick={() => remove(r)} className="p-1.5 rounded text-red-500 hover:bg-red-50" title="Delete" data-testid={`oi-delete-${r.id}`}><Trash2 size={14}/></button>}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {showAdd && <RecordPaymentModal open onClose={() => setShowAdd(false)} allowOtherIncome startOther onSaved={load} />}
      {editRow && <EditModal row={editRow} onClose={() => setEditRow(null)} onSaved={load} />}
    </div>
  );
}
