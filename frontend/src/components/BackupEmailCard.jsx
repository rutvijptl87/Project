import React, { useEffect, useState } from 'react';
import { api, API } from '../lib/api';
import { downloadFile } from '../lib/download';
import { Mail, Send, Download, CheckCircle2, AlertCircle, Clock, History } from 'lucide-react';

const fmtBytes = (n) => {
  if (n == null) return '—';
  if (n < 1024) return `${n} B`;
  if (n < 1048576) return `${(n / 1024).toFixed(0)} KB`;
  return `${(n / 1048576).toFixed(2)} MB`;
};

const fmt = (iso) => {
  if (!iso) return 'never';
  try { return new Date(iso).toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }); } catch { return iso; }
};

const BackupEmailCard = () => {
  const [cfg, setCfg] = useState({ email: '', enabled: true, last_sent_at: null, last_error: null });
  const [email, setEmail] = useState('');
  const [enabled, setEnabled] = useState(true);
  const [saving, setSaving] = useState(false);
  const [sending, setSending] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [msg, setMsg] = useState(null);

  const [history, setHistory] = useState([]);

  const load = async () => {
    try {
      const [r, h] = await Promise.all([api.get('/backup/email-settings'), api.get('/backup/email-history', { params: { limit: 7 } })]);
      setCfg(r.data); setEmail(r.data.email || ''); setEnabled(r.data.enabled !== false);
      setHistory(h.data || []);
    } catch { /* non-admin or not configured */ }
  };
  useEffect(() => { load(); }, []);

  const dirty = email.trim().toLowerCase() !== (cfg.email || '') || enabled !== (cfg.enabled !== false);

  const save = async () => {
    setSaving(true); setMsg(null);
    try {
      const r = await api.put('/backup/email-settings', { email: email.trim(), enabled, app_url: window.location.origin });
      setCfg(r.data);
      setMsg({ type: 'success', text: r.data.email ? `Daily backup will be emailed to ${r.data.email} at 6:00 AM IST.` : 'Backup email cleared — daily emails are off.' });
    } catch (e) { setMsg({ type: 'error', text: e?.response?.data?.detail || 'Could not save.' }); }
    finally { setSaving(false); }
  };

  const sendNow = async () => {
    setSending(true); setMsg(null);
    try {
      const r = await api.post('/backup/email-now');
      setMsg({ type: 'success', text: `Backup emailed to ${r.data.to} (${(r.data.size_bytes / 1024).toFixed(0)} KB). Check your inbox.` });
      load();
    } catch (e) { setMsg({ type: 'error', text: e?.response?.data?.detail || 'Could not send the backup email.' }); load(); }
    finally { setSending(false); }
  };

  const downloadNow = async () => {
    setDownloading(true); setMsg(null);
    try { await downloadFile(`${API}/backup/download-latest`); }
    catch { setMsg({ type: 'error', text: 'Download failed.' }); }
    finally { setDownloading(false); }
  };

  return (
    <div className="card p-6 mb-4" data-testid="backup-email-card">
      <h2 className="font-head text-xl font-bold mb-1 flex items-center gap-2" style={{ color: 'var(--cc-dark-green)' }}><Mail size={16}/> Daily Backup by Email</h2>
      <p className="text-sm mb-4" style={{ color: 'var(--cc-text-muted)' }}>
        Every day at 6:00 AM IST a complete, restorable backup (zip) is created and a secure 7-day download link is emailed to this address.
      </p>
      <div className="flex flex-col sm:flex-row gap-2 mb-3">
        <input type="email" className="input flex-1" value={email} onChange={(e) => setEmail(e.target.value)} placeholder="you@company.com" data-testid="backup-email-input" />
        <label className="inline-flex items-center gap-2 text-sm px-1 whitespace-nowrap" style={{ color: 'var(--cc-text-muted)' }}>
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} data-testid="backup-email-enabled" /> Daily email on
        </label>
        <button type="button" onClick={save} disabled={saving || !dirty} className="btn btn-primary" data-testid="backup-email-save">{saving ? 'Saving…' : 'Save'}</button>
      </div>
      <div className="flex flex-wrap gap-2 mb-3">
        <button type="button" onClick={sendNow} disabled={sending || !cfg.email} className="btn btn-outline" title={cfg.email ? '' : 'Save an email address first'} data-testid="backup-email-send-now">
          <Send size={14}/> {sending ? 'Sending…' : 'Send backup now'}
        </button>
        <button type="button" onClick={downloadNow} disabled={downloading} className="btn btn-outline" data-testid="backup-download-now">
          <Download size={14}/> {downloading ? 'Preparing…' : 'Download backup (.zip)'}
        </button>
      </div>
      <div className="text-xs flex flex-wrap items-center gap-x-4 gap-y-1" style={{ color: 'var(--cc-text-muted)' }} data-testid="backup-email-status">
        <span className="inline-flex items-center gap-1"><Clock size={12}/> Last emailed: {fmt(cfg.last_sent_at)}</span>
        {cfg.last_error && <span className="inline-flex items-center gap-1 text-red-600"><AlertCircle size={12}/> Last error: {cfg.last_error}</span>}
      </div>
      {msg && (
        <div className={`mt-3 text-sm flex items-center gap-2 ${msg.type === 'success' ? 'text-emerald-700' : 'text-red-600'}`} data-testid="backup-email-msg">
          {msg.type === 'success' ? <CheckCircle2 size={14}/> : <AlertCircle size={14}/>} {msg.text}
        </div>
      )}
      <div className="mt-5" data-testid="backup-email-history">
        <div className="text-[11px] font-semibold uppercase tracking-wide mb-2 flex items-center gap-1.5" style={{ color: 'var(--cc-text-muted)' }}><History size={12}/> Last 7 backup emails</div>
        {history.length === 0 ? (
          <div className="text-xs italic" style={{ color: 'var(--cc-text-muted)' }} data-testid="backup-email-history-empty">No backup emails sent yet.</div>
        ) : (
          <div className="rounded-md border overflow-x-auto" style={{ borderColor: 'var(--cc-border)' }}>
            <table className="w-full text-xs">
              <thead>
                <tr className="text-left" style={{ background: 'var(--cc-surface)', color: 'var(--cc-text-muted)' }}>
                  <th className="px-3 py-1.5 font-semibold">Date</th>
                  <th className="px-3 py-1.5 font-semibold">Size</th>
                  <th className="px-3 py-1.5 font-semibold">Sent to</th>
                  <th className="px-3 py-1.5 font-semibold">Type</th>
                </tr>
              </thead>
              <tbody>
                {history.map((h, i) => (
                  <tr key={h.filename || i} className="border-t" style={{ borderColor: 'var(--cc-border)' }} data-testid={`backup-email-history-row-${i}`}>
                    <td className="px-3 py-1.5 whitespace-nowrap">{fmt(h.created_at)}</td>
                    <td className="px-3 py-1.5 whitespace-nowrap">{fmtBytes(h.size_bytes)}</td>
                    <td className="px-3 py-1.5 truncate max-w-[220px]">{h.emailed_to}</td>
                    <td className="px-3 py-1.5 capitalize" style={{ color: 'var(--cc-text-muted)' }}>{h.trigger}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
};

export default BackupEmailCard;
