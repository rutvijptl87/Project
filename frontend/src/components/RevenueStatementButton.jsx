import React, { useState } from 'react';
import { FileSpreadsheet, Download, X } from 'lucide-react';
import { toast } from 'react-toastify';
import { API } from '../lib/api';
import { downloadFile } from '../lib/download';

const pad = (n) => String(n).padStart(2, '0');
const defaultRange = () => {
  const now = new Date();
  const fyStart = now.getMonth() + 1 >= 4 ? now.getFullYear() : now.getFullYear() - 1;
  return { from: `${fyStart}-04`, to: `${now.getFullYear()}-${pad(now.getMonth() + 1)}` };
};

export default function RevenueStatementButton() {
  const [open, setOpen] = useState(false);
  const [range, setRange] = useState(defaultRange);
  const [busy, setBusy] = useState(false);

  const download = async () => {
    if (!range.from || !range.to) return toast.error('Pick both months');
    if (range.from > range.to) return toast.error('From month must not be after To month');
    setBusy(true);
    try {
      await downloadFile(`${API}/reports/revenue-statement/excel?from_month=${range.from}&to_month=${range.to}`);
      toast.success('Revenue statement downloaded');
    } catch (e) {
      let msg = 'Download failed';
      try {
        const data = e?.response?.data;
        const txt = data instanceof Blob ? await data.text() : (typeof data === 'string' ? data : JSON.stringify(data || {}));
        msg = JSON.parse(txt)?.detail || msg;
      } catch { /* ignore */ }
      if (e?.response?.status) msg = `${msg} (HTTP ${e.response.status})`;
      toast.error(msg);
    } finally { setBusy(false); }
  };

  return (
    <div className="relative" data-testid="revenue-statement-wrap">
      <button type="button" onClick={() => setOpen((o) => !o)} className="btn btn-outline btn-sm text-xs" data-testid="revenue-statement-btn">
        <FileSpreadsheet size={14} /> Revenue Statement
      </button>
      {open && (
        <div className="absolute right-0 mt-1 z-20 card p-3 shadow-lg flex items-end gap-2 w-max" style={{ borderColor: 'var(--cc-border)' }} data-testid="revenue-statement-panel">
          <div>
            <label className="label text-[11px]">From</label>
            <input type="month" className="input h-8 text-xs" value={range.from} onChange={(e) => setRange({ ...range, from: e.target.value })} data-testid="revenue-statement-from" />
          </div>
          <div>
            <label className="label text-[11px]">To</label>
            <input type="month" className="input h-8 text-xs" value={range.to} onChange={(e) => setRange({ ...range, to: e.target.value })} data-testid="revenue-statement-to" />
          </div>
          <button type="button" onClick={download} disabled={busy} className="btn btn-primary btn-sm text-xs h-8" data-testid="revenue-statement-download">
            <Download size={13} /> {busy ? 'Preparing…' : 'Download Excel'}
          </button>
          <button type="button" onClick={() => setOpen(false)} className="text-gray-400 hover:text-gray-600 h-8" data-testid="revenue-statement-close"><X size={14} /></button>
        </div>
      )}
    </div>
  );
}
