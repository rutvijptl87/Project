import React, { useState } from 'react';
import Swal from 'sweetalert2';
import { toast } from 'react-toastify';
import { Trash2, X, CheckSquare, Square, CheckCircle2, PauseCircle, PlayCircle, CalendarClock } from 'lucide-react';
import { api } from '../lib/api';

export const useTaskSelection = () => {
  const [selected, setSelected] = useState(() => new Set());
  const toggle = (id) => setSelected((s) => { const n = new Set(s); n.has(id) ? n.delete(id) : n.add(id); return n; });
  // Toggles only the ids on the current page; selections from other pages are kept.
  const toggleAll = (ids) => setSelected((s) => {
    const n = new Set(s);
    if (ids.length && ids.every((id) => n.has(id))) ids.forEach((id) => n.delete(id)); else ids.forEach((id) => n.add(id));
    return n;
  });
  const addMany = (ids) => setSelected((s) => { const n = new Set(s); ids.forEach((id) => n.add(id)); return n; });
  const clear = () => setSelected(new Set());
  return { selected, toggle, toggleAll, addMany, clear };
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

export const BulkDeleteBar = ({ selected, clear, onDeleted, onChanged, users = [], label = 'tasks', testId = 'bulk-delete', total = 0, fetchAllIds, addMany }) => {
  const [busy, setBusy] = useState(false);
  const [holdOpen, setHoldOpen] = useState(false);
  const [holdReason, setHoldReason] = useState('');
  const [dueOpen, setDueOpen] = useState(false);
  const [dueDate, setDueDate] = useState('');
  const [shiftDays, setShiftDays] = useState('');
  if (selected.size === 0) return null;
  const ids = () => [...selected];
  const done = (r, verb) => { toast.success(`${r.data.updated} ${label} ${verb}.`); clear(); onChanged?.(); };
  const selectAllMatching = async () => {
    if (!fetchAllIds) return;
    setBusy(true);
    try { addMany(await fetchAllIds()); } catch { toast.error('Could not load all matching tasks'); }
    finally { setBusy(false); }
  };
  const applyDue = async () => {
    setBusy(true);
    try {
      const body = dueDate ? { ids: ids(), mode: 'set', date: dueDate } : { ids: ids(), mode: 'shift', days: parseInt(shiftDays, 10) };
      const r = await api.post('/tasks/bulk-due-date', body);
      const skipped = r.data.skipped ? ` (${r.data.skipped} without a due date skipped)` : '';
      toast.success(`${r.data.updated} ${label} due date ${dueDate ? 'set' : 'shifted'}${skipped}.`);
      clear(); onChanged?.(); setDueOpen(false); setDueDate(''); setShiftDays('');
    } catch (e) { toast.error(e?.response?.data?.detail || 'Due date update failed'); }
    finally { setBusy(false); }
  };
  const setStatus = async (status, hold_reason) => {
    setBusy(true);
    try {
      const r = await api.post('/tasks/bulk-status', { ids: ids(), status, hold_reason });
      done(r, status === 'done' ? 'marked done' : status === 'hold' ? 'put on hold' : 'set to in progress');
      setHoldOpen(false); setHoldReason('');
    } catch (e) { toast.error(e?.response?.data?.detail || 'Status update failed'); }
    finally { setBusy(false); }
  };
  const reassign = async (uid) => {
    if (!uid) return;
    const u = users.find((x) => x.id === uid);
    const result = await Swal.fire({
      title: `Reassign ${selected.size} ${label}?`,
      text: `They will move to ${u?.name || u?.username || 'the selected user'}.`,
      icon: 'question', showCancelButton: true, confirmButtonColor: '#10b981', confirmButtonText: 'Yes, reassign',
    });
    if (!result.isConfirmed) return;
    setBusy(true);
    try {
      const r = await api.post('/tasks/bulk-assign', { ids: ids(), assigned_to_user_id: uid });
      done(r, `reassigned to ${u?.name || u?.username || 'user'}`);
    } catch (e) { toast.error(e?.response?.data?.detail || 'Reassign failed'); }
    finally { setBusy(false); }
  };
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
      const sel = ids();
      const r = await api.post('/tasks/bulk-delete', { ids: sel });
      toast.success(`${r.data.deleted} ${label} deleted.`);
      clear();
      onDeleted(sel);
    } catch (e) {
      toast.error(e?.response?.data?.detail || 'Bulk delete failed');
    } finally { setBusy(false); }
  };
  const ghost = { background: 'rgba(255,255,255,0.15)', color: 'white' };
  return (
    <div className="sticky top-16 z-20 mb-3 rounded-lg px-3 py-2 shadow-md" style={{ background: 'var(--cc-dark-green)', color: 'white' }} data-testid={`${testId}-bar`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-sm font-semibold flex items-center gap-2 flex-wrap" data-testid={`${testId}-count`}>
          {selected.size} selected
          {fetchAllIds && total > selected.size && (
            <button type="button" disabled={busy} onClick={selectAllMatching} className="text-xs underline underline-offset-2 font-medium" style={{ color: '#A7F3D0' }} data-testid={`${testId}-select-matching`}>
              Select all {total} matching
            </button>
          )}
        </span>
        <div className="flex flex-wrap items-center gap-2">
          <button type="button" disabled={busy} onClick={() => setStatus('done')} className="btn btn-sm text-xs" style={ghost} data-testid={`${testId}-done`}><CheckCircle2 size={13}/> Mark Done</button>
          <button type="button" disabled={busy} onClick={() => { setHoldOpen((o) => !o); setDueOpen(false); }} className="btn btn-sm text-xs" style={ghost} data-testid={`${testId}-hold`}><PauseCircle size={13}/> Hold…</button>
          <button type="button" disabled={busy} onClick={() => setStatus('in progress')} className="btn btn-sm text-xs" style={ghost} data-testid={`${testId}-inprogress`}><PlayCircle size={13}/> In Progress</button>
          <button type="button" disabled={busy} onClick={() => { setDueOpen((o) => !o); setHoldOpen(false); }} className="btn btn-sm text-xs" style={ghost} data-testid={`${testId}-due`}><CalendarClock size={13}/> Due date…</button>
          {users.length > 0 && (
            <select className="input text-xs py-1 h-8 w-auto max-w-[180px]" value="" disabled={busy} onChange={(e) => reassign(e.target.value)} data-testid={`${testId}-reassign`}>
              <option value="">Reassign to…</option>
              {users.map((u) => <option key={u.id} value={u.id}>{u.name || u.username}</option>)}
            </select>
          )}
          <button type="button" onClick={clear} className="btn btn-sm text-xs" style={ghost} data-testid={`${testId}-clear`}><X size={13}/> Clear</button>
          <button type="button" onClick={run} disabled={busy} className="btn btn-sm text-xs bg-red-600 text-white hover:bg-red-700" data-testid={`${testId}-btn`}><Trash2 size={13}/> {busy ? 'Working…' : 'Delete selected'}</button>
        </div>
      </div>
      {holdOpen && (
        <div className="mt-2 flex flex-col sm:flex-row gap-2 sm:items-center" data-testid={`${testId}-hold-panel`}>
          <input autoFocus className="input text-sm py-1 flex-1" placeholder="Reason for hold (required)" value={holdReason} onChange={(e) => setHoldReason(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && holdReason.trim()) setStatus('hold', holdReason.trim()); }} data-testid={`${testId}-hold-reason`} />
          <button type="button" disabled={busy || !holdReason.trim()} onClick={() => setStatus('hold', holdReason.trim())} className="btn btn-sm text-xs bg-amber-500 text-white hover:bg-amber-600" data-testid={`${testId}-hold-confirm`}>Put {selected.size} on hold</button>
        </div>
      )}
      {dueOpen && (
        <div className="mt-2 flex flex-col sm:flex-row gap-2 sm:items-center" data-testid={`${testId}-due-panel`}>
          <label className="text-xs font-semibold whitespace-nowrap">Set to</label>
          <input type="date" className="input text-sm py-1 sm:w-44" value={dueDate} onChange={(e) => { setDueDate(e.target.value); if (e.target.value) setShiftDays(''); }} data-testid={`${testId}-due-date`} />
          <span className="text-xs opacity-80">or shift by</span>
          <input type="number" className="input text-sm py-1 w-24" placeholder="± days" value={shiftDays} onChange={(e) => { setShiftDays(e.target.value); if (e.target.value) setDueDate(''); }} data-testid={`${testId}-due-shift`} />
          <span className="text-xs opacity-80">days (e.g. 7 or -3)</span>
          <button type="button" disabled={busy || (!dueDate && !parseInt(shiftDays, 10))} onClick={applyDue} className="btn btn-sm text-xs bg-sky-600 text-white hover:bg-sky-700" data-testid={`${testId}-due-confirm`}>
            Apply to {selected.size}
          </button>
        </div>
      )}
    </div>
  );
};
