import React, { useEffect, useState } from 'react';
import { api } from '../lib/api';
import { ListChecks, Plus, Trash2, Save, CheckCircle2, ArrowUp, ArrowDown, Pencil } from 'lucide-react';

const WorkOptionsCard = () => {
  const [options, setOptions] = useState([]);
  const [saved, setSaved] = useState([]);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState(null);
  const [editIdx, setEditIdx] = useState(null);
  const [editVal, setEditVal] = useState('');

  useEffect(() => {
    api.get('/settings/work-options').then((r) => { setOptions(r.data.options || []); setSaved(r.data.options || []); }).catch(() => {});
  }, []);

  const dirty = JSON.stringify(options) !== JSON.stringify(saved);

  const add = () => {
    const v = draft.trim();
    if (!v) return;
    if (options.some((o) => o.toLowerCase() === v.toLowerCase())) { setMsg({ type: 'error', text: `"${v}" is already in the list.` }); return; }
    setOptions([...options, v]); setDraft(''); setMsg(null);
  };
  const remove = (i) => setOptions(options.filter((_, idx) => idx !== i));
  const startEdit = (i) => { setEditIdx(i); setEditVal(options[i]); setMsg(null); };
  const commitEdit = () => {
    if (editIdx === null) return;
    const v = editVal.trim();
    if (!v) { setEditIdx(null); return; }
    if (options.some((o, idx) => idx !== editIdx && o.toLowerCase() === v.toLowerCase())) { setMsg({ type: 'error', text: `"${v}" is already in the list.` }); return; }
    setOptions(options.map((o, idx) => (idx === editIdx ? v : o)));
    setEditIdx(null);
  };
  const move = (i, dir) => {
    const j = i + dir;
    if (j < 0 || j >= options.length) return;
    const next = [...options]; [next[i], next[j]] = [next[j], next[i]]; setOptions(next);
  };

  const save = async () => {
    setBusy(true); setMsg(null);
    try {
      const r = await api.put('/settings/work-options', { options });
      setOptions(r.data.options); setSaved(r.data.options);
      setMsg({ type: 'success', text: `${r.data.options.length} work options saved. They appear in the Engineering task forms.` });
    } catch (e) {
      setMsg({ type: 'error', text: e?.response?.data?.detail || 'Could not save.' });
    } finally { setBusy(false); }
  };

  return (
    <div className="card p-6 mb-4" data-testid="work-options-card">
      <h2 className="font-head text-xl font-bold mb-1 flex items-center gap-2" style={{ color: 'var(--cc-dark-green)' }}><ListChecks size={16}/> Engineering Work List</h2>
      <p className="text-sm mb-4" style={{ color: 'var(--cc-text-muted)' }}>
        The dropdown options shown in the Work field when adding a single or multiple Engineering tasks. Custom text can still be typed in the task form.
      </p>
      <div className="flex gap-2 mb-3">
        <input className="input flex-1" value={draft} onChange={(e) => setDraft(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); add(); } }} placeholder="New work option, e.g. Staircase Details" data-testid="work-option-input" />
        <button type="button" onClick={add} disabled={!draft.trim()} className="btn btn-outline" data-testid="work-option-add"><Plus size={14}/> Add</button>
      </div>
      <ul className="divide-y rounded-md border mb-3" style={{ borderColor: 'var(--cc-border)' }} data-testid="work-options-list">
        {options.length === 0 && <li className="p-3 text-sm" style={{ color: 'var(--cc-text-muted)' }}>No options yet — add one above.</li>}
        {options.map((o, i) => (
          <li key={i} className="flex items-center gap-2 px-3 py-2 text-sm" data-testid={`work-option-row-${i}`}>
            {editIdx === i ? (
              <input
                autoFocus
                className="input flex-1 py-1"
                value={editVal}
                onChange={(e) => setEditVal(e.target.value)}
                onBlur={commitEdit}
                onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); commitEdit(); } if (e.key === 'Escape') setEditIdx(null); }}
                data-testid={`work-option-edit-input-${i}`}
              />
            ) : (
              <button type="button" onClick={() => startEdit(i)} className="flex-1 truncate text-left rounded px-1 -mx-1 hover:bg-gray-100 inline-flex items-center gap-2 group" title="Click to rename" data-testid={`work-option-label-${i}`}>
                <span className="truncate">{o}</span>
                <Pencil size={11} className="opacity-0 group-hover:opacity-60 shrink-0" />
              </button>
            )}
            <button type="button" onClick={() => move(i, -1)} disabled={i === 0} className="p-1 rounded hover:bg-gray-100 disabled:opacity-30" title="Move up" data-testid={`work-option-up-${i}`}><ArrowUp size={13}/></button>
            <button type="button" onClick={() => move(i, 1)} disabled={i === options.length - 1} className="p-1 rounded hover:bg-gray-100 disabled:opacity-30" title="Move down" data-testid={`work-option-down-${i}`}><ArrowDown size={13}/></button>
            <button type="button" onClick={() => remove(i)} className="p-1 rounded text-red-500 hover:bg-red-50" title="Remove" data-testid={`work-option-remove-${i}`}><Trash2 size={13}/></button>
          </li>
        ))}
      </ul>
      <div className="flex items-center justify-between gap-3">
        <span className="text-xs" style={{ color: 'var(--cc-text-muted)' }}>{options.length} option{options.length === 1 ? '' : 's'}{dirty ? ' · unsaved changes' : ''}</span>
        <button type="button" onClick={save} disabled={busy || !dirty} className="btn btn-primary" data-testid="work-options-save"><Save size={14}/> {busy ? 'Saving…' : 'Save'}</button>
      </div>
      {msg && (
        <div className={`mt-3 text-sm flex items-center gap-2 ${msg.type === 'success' ? 'text-emerald-700' : 'text-red-600'}`} data-testid="work-options-msg">
          {msg.type === 'success' && <CheckCircle2 size={14}/>} {msg.text}
        </div>
      )}
    </div>
  );
};

export default WorkOptionsCard;
