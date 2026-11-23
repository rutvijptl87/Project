import React, { useState } from 'react';
import Swal from 'sweetalert2';
import { toast } from 'sonner';
import { Trash2, X, CheckSquare, Square } from 'lucide-react';
import { api } from '../lib/api';

export const useTaskSelection = () => {
  const [selected, setSelected] = useState(() => new Set());
  const toggle = (id) => setSelected((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });
  const toggleAll = (ids) => setSelected((s) => (ids.every((id) => s.has(id)) ? new Set() : new Set(ids)));
  const clear = () => setSelected(new Set());
  return { selected, toggle, toggleAll, clear };
};

export const SelectAllHeader = ({ ids, selected, toggleAll, testId }) => {
  const all = ids.length > 0 && ids.every((id) => selected.has(id));
  return (
    <th style={{ width: 36 }} className="text-center">
      <button type="button" onClick={() => toggleAll(ids)} className="inline-flex p-0.5" title={all ? 'Clear selection' : 'Select all on this page'} style={{ color: 'var(--cc-dark-green)' }} data-testid={testId}>
        {all ? <CheckSquare size={16} /> : <Square size={16} />}
      </button>
    </th>
  );
};

export const SelectCell = ({ id, selected, toggle, testId }) => (
  <td className="text-center" onClick={(e) => e.stopPropagation()}>
    <input type="checkbox" className="h-4 w-4 cursor-pointer accent-emerald-700" checked={selected.has(id)} onChange={() => toggle(id)} data-testid={testId} />
  </td>
);

export const BulkDeleteBar = ({ selected, clear, onDeleted, label = 'tasks', testId = 'bulk-delete' }) => {
  const [busy, setBusy] = useState(false);
  if (selected.size === 0) return null;
  const run = async () => {
    const result = await Swal.fire({
      title: `Delete ${selected.size} ${label}?`,
      text: 'This cannot be undone.',
      icon: 'warning',
      showCancelButton: true,
      confirmButtonColor: '#d33',
      cancelButtonColor: '#6b7280',
      confirmButtonText: `Yes, delete ${selected.size}`,
    });
    if (!result.isConfirmed) return;
    setBusy(true);
    try {
      const ids = [...selected];
      const r = await api.post('/tasks/bulk-delete', { ids });
      toast.success(`${r.data.deleted} ${label} deleted.`);
      clear();
      onDeleted(ids);
    } catch (e) {
      toast.error(e?.response?.data?.detail || 'Bulk delete failed');
    } finally { setBusy(false); }
  };
  return (
    <div className="sticky top-16 z-20 mb-3 flex flex-wrap items-center justify-between gap-2 rounded-lg px-3 py-2 shadow-md" style={{ background: 'var(--cc-dark-green)', color: 'white' }} data-testid={`${testId}-bar`}>
      <span className="text-sm font-semibold" data-testid={`${testId}-count`}>{selected.size} selected</span>
      <div className="flex items-center gap-2">
        <button type="button" onClick={clear} className="btn btn-sm text-xs" style={{ background: 'rgba(255,255,255,0.15)', color: 'white' }} data-testid={`${testId}-clear`}><X size={13}/> Clear</button>
        <button type="button" onClick={run} disabled={busy} className="btn btn-sm text-xs bg-red-600 text-white hover:bg-red-700" data-testid={`${testId}-btn`}><Trash2 size={13}/> {busy ? 'Deleting…' : 'Delete selected'}</button>
      </div>
    </div>
  );
};
