import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { api } from '../lib/api';
import Modal from './Modal';
import SearchableSelect from './SearchableSelect';
import CreatableSearchableSelect from './CreatableSearchableSelect';
import { Plus, Trash2, Layers, Copy, Search, CheckSquare, Square, AlertTriangle } from 'lucide-react';

const projectLabel = (p) => [
  p.job_no ? `${p.name} (Job: ${p.job_no})` : (p.project_code ? `${p.name} (${p.project_code})` : p.name),
  p.client_name, p.architect_name, p.site_location,
].filter(Boolean).join(' — ');

const newRow = () => ({ key: Math.random().toString(36).slice(2), project_id: '', work: '', assigned_to_user_id: '', date: '' });

const WorkInput = ({ options, value, onChange, testId }) => (
  <div data-testid={testId}>
    {options.length
      ? <CreatableSearchableSelect options={options} value={value} onChange={onChange} placeholder="Select or type work…" />
      : <input className="input" value={value} onChange={(e) => onChange(e.target.value)} placeholder="Work / task…" />}
  </div>
);

const BulkTaskModal = ({ open, onClose, onSaved, category, users = [], projects = [], workOptions = [] }) => {
  const isEng = category === 'engineering';
  const dateLabel = isEng ? 'Due date' : 'Follow-up date';
  const projectList = Array.isArray(projects) ? projects : (projects?.data || []);
  const userList = (Array.isArray(users) ? users : (users?.data || [])).filter((u) =>
    isEng ? ['admin', 'engineer', 'draftsman'].includes(u.role) : ['admin', 'account', 'accountant'].includes(u.role)
  );
  const projectOpts = useMemo(() => projectList.map((p) => ({ value: p.id, label: projectLabel(p) })), [projectList]);

  const [mode, setMode] = useState('rows');
  const [rows, setRows] = useState([newRow(), newRow(), newRow()]);
  const [shared, setShared] = useState({ work: '', assigned_to_user_id: '', date: '', notes: '' });
  const [picked, setPicked] = useState([]);
  const [search, setSearch] = useState('');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState('');
  const [confirmDiscard, setConfirmDiscard] = useState(false);
  const [sameAssignee, setSameAssignee] = useState(false);
  const [sharedAssignee, setSharedAssignee] = useState('');
  const [sameDate, setSameDate] = useState(false);
  const [sharedDate, setSharedDate] = useState('');
  const tid = `bulk-${category}`;

  useEffect(() => {
    if (!open) return;
    setMode('rows'); setRows([newRow(), newRow(), newRow()]);
    setShared({ work: '', assigned_to_user_id: '', date: '', notes: '' });
    setPicked([]); setSearch(''); setError(''); setConfirmDiscard(false);
    setSameAssignee(false); setSharedAssignee(''); setSameDate(false); setSharedDate('');
  }, [open]);

  const setRow = (key, k, v) => setRows((rs) => rs.map((r) => (r.key === key ? { ...r, [k]: v } : r)));
  const applySharedAssignee = (uid) => {
    setSharedAssignee(uid);
    setRows((rs) => rs.map((r) => ({ ...r, assigned_to_user_id: uid })));
  };
  const applySharedDate = (d) => {
    setSharedDate(d);
    setRows((rs) => rs.map((r) => ({ ...r, date: d })));
  };
  const addRow = () => setRows((rs) => [...rs, { ...newRow(), assigned_to_user_id: sameAssignee ? sharedAssignee : '', date: sameDate ? sharedDate : '' }]);
  const duplicateRow = (key) => setRows((rs) => {
    const i = rs.findIndex((r) => r.key === key);
    const src = rs[i];
    const copy = { ...src, key: newRow().key, project_id: '' };
    return [...rs.slice(0, i + 1), copy, ...rs.slice(i + 1)];
  });

  const toPayload = (project_id, work, assigned_to_user_id, date, notes = '') => {
    const proj = projectList.find((p) => p.id === project_id);
    const site = proj?.site_location || (isEng ? '' : 'Office');
    return isEng
      ? { category, project_id: project_id || null, audit_id: null, site_location: site, work: work.trim(), description: '', start_date: null, due_date: date || null, assigned_to_user_id: assigned_to_user_id || null }
      : { category, project_id: project_id || null, audit_id: null, site_location: site, work: work.trim(), notes: notes.trim(), contact_name: proj?.client_name || '', contact_no: '', follow_up_date: date || null, assigned_to_user_id: assigned_to_user_id || null };
  };

  const buildTasks = () => {
    if (mode === 'rows') {
      const filled = rows.filter((r) => r.project_id || r.work.trim());
      if (!filled.length) throw new Error('Add at least one row with a project and work.');
      const bad = filled.find((r) => !r.project_id || !r.work.trim() || (!isEng && !r.assigned_to_user_id));
      if (bad) throw new Error(isEng ? 'Every row needs a project and work.' : 'Every row needs a project, work and an assignee.');
      return filled.map((r) => toPayload(r.project_id, r.work, r.assigned_to_user_id, r.date));
    }
    if (!shared.work.trim()) throw new Error('Enter the work to copy to each project.');
    if (!isEng && !shared.assigned_to_user_id) throw new Error('Choose who the tasks are assigned to.');
    if (!picked.length) throw new Error('Tick at least one project.');
    return picked.map((pid) => toPayload(pid, shared.work, shared.assigned_to_user_id, shared.date, shared.notes));
  };

  const handleSave = async () => {
    setError('');
    let tasks;
    try { tasks = buildTasks(); } catch (e) { setError(e.message); return; }
    setSaving(true);
    try {
      const r = await api.post('/tasks/bulk', { tasks });
      if (r.data.errors?.length) setError(`${r.data.created} created, ${r.data.errors.length} failed: ${r.data.errors[0].detail}`);
      onSaved(r.data.created);
      if (!r.data.errors?.length) onClose();
    } catch (e) {
      setError(e?.response?.data?.detail || 'Failed to create tasks');
    } finally {
      setSaving(false);
    }
  };

  const visibleProjects = projectList.filter((p) => !search.trim() || projectLabel(p).toLowerCase().includes(search.toLowerCase()));
  const togglePick = (id) => setPicked((ps) => (ps.includes(id) ? ps.filter((x) => x !== id) : [...ps, id]));
  const count = mode === 'rows' ? rows.filter((r) => r.project_id && r.work.trim()).length : (shared.work.trim() ? picked.length : 0);
  const isDirty = mode === 'rows'
    ? rows.some((r) => r.project_id || r.work.trim() || r.assigned_to_user_id || r.date)
    : Boolean(shared.work.trim() || shared.assigned_to_user_id || shared.date || shared.notes.trim() || picked.length);
  const requestClose = useCallback(() => {
    if (isDirty) setConfirmDiscard(true); else onClose();
  }, [isDirty, onClose]);

  return (
    <Modal open={open} onClose={requestClose} title={`Add Multiple ${isEng ? 'Engineering' : 'Accounting'} Tasks`} testId={`${tid}-modal`} maxWidth="1040px" closeOnOverlay={false}>
      {confirmDiscard && (
        <div className="mb-4 p-3 rounded-lg border flex flex-col sm:flex-row sm:items-center gap-3" style={{ borderColor: '#fca5a5', background: '#fef2f2' }} data-testid={`${tid}-discard-confirm`}>
          <div className="flex items-start gap-2 flex-1">
            <AlertTriangle size={18} className="text-red-600 shrink-0 mt-0.5" />
            <div>
              <div className="text-sm font-semibold text-red-700">Discard these tasks?</div>
              <div className="text-xs text-red-600">You have unsaved rows. Closing will lose what you've entered.</div>
            </div>
          </div>
          <div className="flex gap-2 shrink-0">
            <button type="button" onClick={() => setConfirmDiscard(false)} className="btn btn-outline btn-sm" data-testid={`${tid}-discard-keep`}>Keep editing</button>
            <button type="button" onClick={() => { setConfirmDiscard(false); onClose(); }} className="btn btn-sm bg-red-600 text-white hover:bg-red-700" data-testid={`${tid}-discard-confirm-btn`}>Discard</button>
          </div>
        </div>
      )}
      <div className="flex gap-1 p-1 rounded-lg mb-4" style={{ background: 'var(--cc-surface)' }}>
        <button type="button" onClick={() => setMode('rows')} className={`flex-1 inline-flex items-center justify-center gap-1.5 text-sm font-semibold py-2 rounded-md transition-colors ${mode === 'rows' ? 'bg-white shadow-sm' : 'opacity-60 hover:opacity-100'}`} style={{ color: 'var(--cc-dark-green)' }} data-testid={`${tid}-mode-rows`}>
          <Layers size={14} /> One row per task
        </button>
        <button type="button" onClick={() => setMode('copy')} className={`flex-1 inline-flex items-center justify-center gap-1.5 text-sm font-semibold py-2 rounded-md transition-colors ${mode === 'copy' ? 'bg-white shadow-sm' : 'opacity-60 hover:opacity-100'}`} style={{ color: 'var(--cc-dark-green)' }} data-testid={`${tid}-mode-copy`}>
          <Copy size={14} /> Same task → many projects
        </button>
      </div>

      {mode === 'rows' ? (
        <div className="space-y-2" data-testid={`${tid}-rows`}>
          <div className="flex flex-col sm:flex-row sm:flex-wrap sm:items-center gap-x-6 gap-y-2 p-2 rounded-md border" style={{ borderColor: 'var(--cc-border)', background: 'var(--cc-surface)' }}>
            <div className="flex flex-col sm:flex-row sm:items-center gap-2">
              <button type="button" onClick={() => setSameAssignee((v) => !v)} className="inline-flex items-center gap-2 text-sm font-semibold" style={{ color: 'var(--cc-dark-green)' }} data-testid={`${tid}-same-assignee-toggle`}>
                {sameAssignee ? <CheckSquare size={16} /> : <Square size={16} />} Same person for all
              </button>
              {sameAssignee && (
                <select className="input sm:max-w-[200px]" value={sharedAssignee} onChange={(e) => applySharedAssignee(e.target.value)} data-testid={`${tid}-same-assignee-select`}>
                  <option value="">{isEng ? '— Unassigned —' : '— Select —'}</option>
                  {userList.map((u) => <option key={u.id} value={u.id}>{u.name || u.username}</option>)}
                </select>
              )}
            </div>
            <div className="flex flex-col sm:flex-row sm:items-center gap-2">
              <button type="button" onClick={() => setSameDate((v) => !v)} className="inline-flex items-center gap-2 text-sm font-semibold whitespace-nowrap" style={{ color: 'var(--cc-dark-green)' }} data-testid={`${tid}-same-date-toggle`}>
                {sameDate ? <CheckSquare size={16} /> : <Square size={16} />} Same {dateLabel.toLowerCase()} for all
              </button>
              {sameDate && (
                <input type="date" className="input sm:max-w-[170px]" value={sharedDate} onChange={(e) => applySharedDate(e.target.value)} data-testid={`${tid}-same-date-input`} />
              )}
            </div>
          </div>
          <div className="hidden md:grid grid-cols-[1.6fr_1.3fr_1fr_0.8fr_56px] gap-2 text-[10px] font-semibold uppercase tracking-wide px-1" style={{ color: 'var(--cc-text-muted)' }}>
            <span>Project</span><span>Work</span><span>Assign to</span><span>{dateLabel}</span><span />
          </div>
          {rows.map((r, idx) => (
            <div key={r.key} className="grid grid-cols-1 md:grid-cols-[1.6fr_1.3fr_1fr_0.8fr_56px] gap-2 items-center rounded-md p-2 md:p-0 border md:border-0" style={{ borderColor: 'var(--cc-border)' }} data-testid={`${tid}-row-${idx}`}>
              <SearchableSelect options={projectOpts} value={r.project_id} onChange={(v) => setRow(r.key, 'project_id', v)} placeholder="Project…" />
              <WorkInput options={workOptions} value={r.work} onChange={(v) => setRow(r.key, 'work', v)} testId={`${tid}-row-work-${idx}`} />
              <select className="input" value={r.assigned_to_user_id} disabled={sameAssignee} onChange={(e) => setRow(r.key, 'assigned_to_user_id', e.target.value)} data-testid={`${tid}-row-assignee-${idx}`}>
                <option value="">{isEng ? '— Unassigned —' : '— Select —'}</option>
                {userList.map((u) => <option key={u.id} value={u.id}>{u.name || u.username}</option>)}
              </select>
              <input type="date" className="input" value={r.date} disabled={sameDate} onChange={(e) => setRow(r.key, 'date', e.target.value)} data-testid={`${tid}-row-date-${idx}`} />
              <div className="flex items-center justify-end gap-0.5">
                <button type="button" onClick={() => duplicateRow(r.key)} className="p-1.5 rounded hover:bg-emerald-50" style={{ color: 'var(--cc-dark-green)' }} title="Duplicate row (pick a new project)" data-testid={`${tid}-row-duplicate-${idx}`}>
                  <Copy size={14} />
                </button>
                <button type="button" onClick={() => setRows((rs) => (rs.length > 1 ? rs.filter((x) => x.key !== r.key) : rs))} className="p-1.5 rounded text-red-500 hover:bg-red-50" title="Remove row" data-testid={`${tid}-row-remove-${idx}`}>
                  <Trash2 size={14} />
                </button>
              </div>
            </div>
          ))}
          <button type="button" onClick={addRow} className="btn btn-outline btn-sm" data-testid={`${tid}-add-row`}>
            <Plus size={13} /> Add row
          </button>
        </div>
      ) : (
        <div className="grid grid-cols-1 lg:grid-cols-2 gap-4" data-testid={`${tid}-copy`}>
          <div className="space-y-3">
            <div>
              <label className="label">Work <span style={{ color: '#DC2626' }}>*</span></label>
              <WorkInput options={workOptions} value={shared.work} onChange={(v) => setShared((s) => ({ ...s, work: v }))} testId={`${tid}-shared-work`} />
            </div>
            {!isEng && (
              <div>
                <label className="label">Notes</label>
                <textarea className="input" rows={2} value={shared.notes} onChange={(e) => setShared((s) => ({ ...s, notes: e.target.value }))} data-testid={`${tid}-shared-notes`} />
              </div>
            )}
            <div className="grid grid-cols-2 gap-3">
              <div>
                <label className="label">Assign to{!isEng && <span style={{ color: '#DC2626' }}> *</span>}</label>
                <select className="input" value={shared.assigned_to_user_id} onChange={(e) => setShared((s) => ({ ...s, assigned_to_user_id: e.target.value }))} data-testid={`${tid}-shared-assignee`}>
                  <option value="">{isEng ? '— Unassigned —' : '— Select —'}</option>
                  {userList.map((u) => <option key={u.id} value={u.id}>{u.name || u.username}</option>)}
                </select>
              </div>
              <div>
                <label className="label">{dateLabel}</label>
                <input type="date" className="input" value={shared.date} onChange={(e) => setShared((s) => ({ ...s, date: e.target.value }))} data-testid={`${tid}-shared-date`} />
              </div>
            </div>
          </div>
          <div>
            <div className="flex items-center justify-between mb-1.5">
              <label className="label mb-0">Projects <span className="text-xs font-normal" style={{ color: 'var(--cc-text-muted)' }}>({picked.length} selected)</span></label>
              <button type="button" className="text-xs font-semibold hover:underline" style={{ color: 'var(--cc-dark-green)' }} onClick={() => setPicked(picked.length === visibleProjects.length ? [] : visibleProjects.map((p) => p.id))} data-testid={`${tid}-pick-all`}>
                {picked.length === visibleProjects.length && visibleProjects.length ? 'Clear all' : 'Select all shown'}
              </button>
            </div>
            <div className="relative mb-2">
              <Search size={14} className="absolute left-2.5 top-1/2 -translate-y-1/2" style={{ color: 'var(--cc-text-muted)' }} />
              <input className="input pl-8" placeholder="Search project, client, architect, site…" value={search} onChange={(e) => setSearch(e.target.value)} data-testid={`${tid}-project-search`} />
            </div>
            <div className="border rounded-md max-h-64 overflow-y-auto divide-y" style={{ borderColor: 'var(--cc-border)' }} data-testid={`${tid}-project-list`}>
              {visibleProjects.map((p) => {
                const on = picked.includes(p.id);
                return (
                  <button type="button" key={p.id} onClick={() => togglePick(p.id)} className={`w-full text-left px-3 py-2 text-sm flex items-start gap-2 hover:bg-gray-50 ${on ? 'bg-emerald-50/60' : ''}`} data-testid={`${tid}-pick-${p.id}`}>
                    {on ? <CheckSquare size={15} className="mt-0.5 shrink-0" style={{ color: 'var(--cc-dark-green)' }} /> : <Square size={15} className="mt-0.5 shrink-0 text-gray-300" />}
                    <span>
                      <span className="font-medium">{p.name}</span>
                      {p.job_no && <span className="text-xs ml-1.5 font-mono-data" style={{ color: 'var(--cc-text-muted)' }}>#{p.job_no}</span>}
                      <span className="block text-xs" style={{ color: 'var(--cc-text-muted)' }}>{[p.client_name, p.site_location].filter(Boolean).join(' · ')}</span>
                    </span>
                  </button>
                );
              })}
              {!visibleProjects.length && <div className="px-3 py-4 text-sm text-center" style={{ color: 'var(--cc-text-muted)' }}>No projects match.</div>}
            </div>
          </div>
        </div>
      )}

      {error && <div className="text-sm text-red-600 mt-3" data-testid={`${tid}-error`}>{error}</div>}
      <div className="flex items-center justify-between gap-2 pt-4 mt-2 border-t" style={{ borderColor: 'var(--cc-border)' }}>
        <span className="text-xs" style={{ color: 'var(--cc-text-muted)' }} data-testid={`${tid}-count`}>{count} task{count === 1 ? '' : 's'} will be created</span>
        <div className="flex gap-2">
          <button type="button" onClick={requestClose} className="btn btn-outline" data-testid={`${tid}-cancel`}>Cancel</button>
          <button type="button" onClick={handleSave} disabled={saving || count === 0} className="btn btn-primary" data-testid={`${tid}-save`}>
            {saving ? 'Creating…' : `Create ${count || ''} task${count === 1 ? '' : 's'}`}
          </button>
        </div>
      </div>
    </Modal>
  );
};

export default BulkTaskModal;
