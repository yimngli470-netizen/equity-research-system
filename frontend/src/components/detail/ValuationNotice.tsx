import type { ValuationNotice as Notice } from '../../api/client';
import './ValuationNotice.css';

export default function ValuationNotice({ value, inHistory = false }: { value: Notice; inHistory?: boolean }) {
  return <section className="valuation-notice" aria-label="House valuation status">
    <div>
      <strong>{inHistory ? 'Why there’s no house target' : value.title}</strong>
      <p>{value.reason}</p>
    </div>
    <div>
      <strong>{value.evidence ? 'Next evidence' : 'What happens next'}</strong>
      <p>{value.evidence || value.action}</p>
    </div>
    {value.evidence && <small>{value.action}</small>}
    {value.detail && <details>
      <summary>Judge’s reasoning</summary>
      <p>{value.detail}</p>
    </details>}
  </section>;
}
