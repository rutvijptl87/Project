import React from 'react';
import { History } from 'lucide-react';
import { formatINR, formatDate } from '../lib/format';

// Small "Edited" chip; hover shows every old → new change for a payment row.
const PaymentEditBadge = ({ history, testId }) => {
  if (!Array.isArray(history) || history.length === 0) return null;
  const lines = history.map((h) => {
    const parts = [];
    if (h.old_amount !== h.new_amount) parts.push(`${formatINR(h.old_amount)} → ${formatINR(h.new_amount)}`);
    if ((h.old_date || '').slice(0, 10) !== (h.new_date || '').slice(0, 10)) parts.push(`date ${formatDate(h.old_date)} → ${formatDate(h.new_date)}`);
    if ((h.old_notes || '') !== (h.new_notes || '')) parts.push(`note "${h.old_notes || '—'}" → "${h.new_notes || '—'}"`);
    return `${formatDate(h.at)}${h.by_username ? ` · ${h.by_username}` : ''}: ${parts.join(', ') || 'no change'}`;
  });
  const last = history[history.length - 1];
  return (
    <span
      className="inline-flex items-center gap-1 ml-2 px-1.5 py-0.5 rounded text-[10px] font-semibold cursor-help align-middle"
      style={{ background: '#FFFBEB', color: '#92400E', border: '1px solid #FCD34D' }}
      title={lines.join('\n')}
      data-testid={testId}
    >
      <History size={10} />
      Edited{history.length > 1 ? ` ×${history.length}` : ''}
      {last && last.old_amount !== last.new_amount && (
        <span className="font-mono-data font-normal">({formatINR(last.old_amount, { withSymbol: false })} → {formatINR(last.new_amount, { withSymbol: false })})</span>
      )}
    </span>
  );
};

export default PaymentEditBadge;
