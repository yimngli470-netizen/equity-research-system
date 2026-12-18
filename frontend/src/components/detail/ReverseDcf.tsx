import type { ReverseDcfTest } from '../../api/client';

const pct = (v:number) => (100*v).toFixed(1)+'%';
const usd = new Intl.NumberFormat('en-US', {style:'currency',currency:'USD'});

export default function ReverseDcf({test:h}:{test:ReverseDcfTest}) {
  const modeled = h.mature_income > 0 ? (h.mature_income/h.year_three_income)**(1/h.years) - 1 : null;
  return <div className="reverse-dcf">
    <b>What would justify {usd.format(h.price)} under the {h.as_of} assumptions?</b>
    <p>{h.required_growth == null
      ? 'No constant net income growth rate between −100% and 100% fits this price.'
      : <>After year three, annual net income would need to grow at <strong>{pct(h.required_growth)}</strong> a year
          for {h.years} years{modeled != null && <>, compared with <strong>{pct(modeled)}</strong> in the base case</>}.</>}</p>
    <small>Holds the first three years, cash conversion and share path fixed. Discount rate {pct(h.rate)} ·
      terminal growth {pct(h.stable_growth)} · terminal value {pct(h.terminal_share)} of base present value.
      This sensitivity assumes growth requires no extra funding.</small>
  </div>;
}
