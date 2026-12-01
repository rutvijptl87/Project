import React, { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { BarChart, Bar, XAxis, YAxis, Tooltip, Legend, CartesianGrid, ResponsiveContainer } from 'recharts';
import { api } from '../lib/api';
import { Calendar, Users, ChevronDown, ChevronRight, ExternalLink, Filter } from 'lucide-react';

const monthOptions = () => {
  const out = [];
  const now = new Date();
  for (let i = 0; i < 12; i++) {
    const d = new Date(now.getFullYear(), now.getMonth() - i, 1);
    out.push({ v: `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`, label: d.toLocaleString('default', { month: 'short', year: 'numeric' }) });
  }
  return out;
};

const fmtDate = (d) => (d ? new Date(d).toLocaleDateString('en-IN', { day: 'numeric', month: 'short' }) : '—');

const EngineerRow = ({ e, max, active, onSelect }) => {
  const [open, setOpen] = useState(false);
  const pct = max ? Math.round((e.total / max) * 100) : 0;
  return (
    <div className="border-t" style={{ borderColor: 'var(--cc-border)' }} data-testid={`sv-team-eng-${e.user_id}`}>
      <button type="button" onClick={() => setOpen((o) => !o)} className="w-full flex items-center gap-3 py-2 text-left" data-testid={`sv-team-eng-toggle-${e.user_id}`}>
        {open ? <ChevronDown size={14} style={{ color: 'var(--cc-text-muted)' }}/> : <ChevronRight size={14} style={{ color: 'var(--cc-text-muted)' }}/>}
        <span className="font-semibold text-sm w-40 truncate flex items-center gap-1" style={{ color: 'var(--cc-dark-green)' }}>
          {e.name}
          {onSelect && (
            <span role="button" tabIndex={0} onClick={(ev) => { ev.stopPropagation(); onSelect(active ? null : e); }} onKeyDown={(ev) => { if (ev.key === 'Enter') { ev.stopPropagation(); onSelect(active ? null : e); } }}
              className="ml-1 inline-flex items-center gap-0.5 rounded-full px-1.5 py-0.5 text-[10px] font-semibold"
              style={{ background: active ? 'var(--cc-dark-green)' : 'rgba(16,185,129,0.12)', color: active ? 'white' : 'var(--cc-dark-green)' }}
              title={active ? 'Clear filter' : 'Filter the list below to this engineer'} data-testid={`sv-team-eng-filter-${e.user_id}`}>
              <Filter size={9}/> {active ? 'Filtered' : 'Filter list'}
            </span>
          )}
        </span>
        <div className="flex-1 h-2 rounded-full overflow-hidden" style={{ background: 'var(--cc-surface)' }}>
          <div className="h-full rounded-full" style={{ width: `${pct}%`, background: '#10B981', transition: 'width 300ms' }} />
        </div>
        <span className="font-mono-data text-sm font-bold w-8 text-right" data-testid={`sv-team-eng-total-${e.user_id}`}>{e.total}</span>
        <span className="text-[10px] w-28 text-right" style={{ color: 'var(--cc-text-muted)' }}>{e.submitted} submitted · {e.draft} draft</span>
      </button>
      {open && (
        <ul className="mb-2 ml-7 rounded-md border divide-y text-xs" style={{ borderColor: 'var(--cc-border)' }} data-testid={`sv-team-eng-list-${e.user_id}`}>
          {e.visits.map((v) => (
            <li key={v.id} className="flex items-center gap-3 px-3 py-1.5">
              <span className="font-mono-data w-20" style={{ color: 'var(--cc-text-muted)' }}>{fmtDate(v.date)}</span>
              <span className="font-mono-data font-semibold w-24" style={{ color: 'var(--cc-dark-green)' }}>{v.project_code || '—'}</span>
              <span className="w-16" style={{ color: 'var(--cc-text-muted)' }}>{v.project_visit_no ? `Visit ${v.project_visit_no}` : v.visit_code}</span>
              <span className="flex-1 truncate">{v.title}</span>
              <span className={`badge ${v.status === 'submitted' ? 'badge-settled' : 'badge-outstanding'}`}>{v.status}</span>
              <Link to={`/site-visits/${v.id}`} className="inline-flex items-center gap-1 hover:underline" style={{ color: 'var(--cc-dark-green)' }} data-testid={`sv-team-open-${v.id}`}>Open <ExternalLink size={10}/></Link>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
};

const TeamSvMonthlyCard = ({ activeEngineerId = '', onEngineerSelect }) => {
  const [month, setMonth] = useState(() => { const d = new Date(); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`; });
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    setLoading(true);
    api.get('/dashboard/sv-team-monthly', { params: { month } }).then((r) => setData(r.data)).catch(() => setData(null)).finally(() => setLoading(false));
  }, [month]);

  if (loading && !data) return <div className="card p-4 animate-pulse h-[220px]" data-testid="sv-team-loading" />;
  if (!data) return null;
  const max = data.engineers.length ? data.engineers[0].total : 0;

  return (
    <div className="card p-4 mb-4" data-testid="sv-team-monthly-card">
      <div className="flex flex-col sm:flex-row sm:items-end sm:justify-between gap-2 mb-3">
        <div>
          <h3 className="font-head text-base font-bold flex items-center gap-2" style={{ color: 'var(--cc-dark-green)' }}><Users size={16}/> Team Visits This Month</h3>
          <p className="text-xs" style={{ color: 'var(--cc-text-muted)' }}>
            <strong style={{ color: 'var(--cc-dark-green)' }} data-testid="sv-team-total">{data.total}</strong> visits by <strong>{data.engineers.length}</strong> engineer{data.engineers.length === 1 ? '' : 's'} · {data.submitted} submitted · {data.draft} draft
          </p>
        </div>
        <div className="flex items-center gap-1.5">
          <Calendar size={12} style={{ color: 'var(--cc-text-muted)' }}/>
          <select value={month} onChange={(e) => setMonth(e.target.value)} className="select select-sm" data-testid="sv-team-month-select">
            {monthOptions().map((o) => <option key={o.v} value={o.v}>{o.label}</option>)}
          </select>
        </div>
      </div>
      <div style={{ width: '100%', height: 150 }}>
        <ResponsiveContainer>
          <BarChart data={data.weeks} margin={{ top: 4, right: 8, left: -20, bottom: 0 }}>
            <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#eee" />
            <XAxis dataKey="week" tick={{ fontSize: 10 }} />
            <YAxis allowDecimals={false} tick={{ fontSize: 10 }} />
            <Tooltip contentStyle={{ fontSize: 11 }} />
            <Legend wrapperStyle={{ fontSize: 10 }} />
            <Bar dataKey="draft" stackId="a" name="Draft" fill="#F59E0B" />
            <Bar dataKey="submitted" stackId="a" name="Submitted" fill="#10B981" radius={[3, 3, 0, 0]} />
          </BarChart>
        </ResponsiveContainer>
      </div>
      <div className="mt-3" data-testid="sv-team-engineers">
        <div className="text-[10px] font-semibold uppercase tracking-wide mb-1" style={{ color: 'var(--cc-text-muted)' }}>Visits by engineer — click a name for the list</div>
        {data.engineers.length === 0 && <div className="text-xs italic py-2" style={{ color: 'var(--cc-text-muted)' }}>No site visits recorded this month.</div>}
        {data.engineers.map((e) => <EngineerRow key={e.user_id} e={{ ...e, month: data.month }} max={max} active={activeEngineerId === e.user_id} onSelect={onEngineerSelect} />)}
      </div>
    </div>
  );
};

export default TeamSvMonthlyCard;
