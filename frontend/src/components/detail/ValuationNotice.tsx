import type { ValuationNotice as Notice } from '../../api/client';
import './ValuationNotice.css';

export default function ValuationNotice({ value, inHistory = false }: { value: Notice; inHistory?: boolean }) {
  const estimate = value.earnings;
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
    {estimate && <details>
      <summary>Separate P/E estimate · ${estimate.base.toFixed(2)} · comparison only</summary>
      <p>By {estimate.due} · Bear ${estimate.bear.toFixed(2)} · Base ${estimate.base.toFixed(2)} · Bull ${estimate.bull.toFixed(2)}</p>
      <p>Base uses ${estimate.eps.toFixed(2)} of forecast trailing GAAP earnings per share and the company’s historical {estimate.pe.toFixed(2)}× P/E. Assumes no buybacks. It does not establish that reinvestment can be funded.</p>
    </details>}
    {value.detail && <details>
      <summary>Judge’s reasoning</summary>
      <p>{value.detail}</p>
    </details>}
  </section>;
}
