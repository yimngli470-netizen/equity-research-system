const usd = new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' });
export const money = (v?: number | null) => v == null ? '—' : usd.format(v);
export const change = (v: number) => Math.abs(v) < 0.005 ? '$0.00' : (v > 0 ? '+' : '−') + money(Math.abs(v));
export const pct = (v: number) => +(v * 100).toFixed(2) + '%';
export const billions = (v: number) => money(v / 1000) + 'B';
export const title = (key: string) => key[0].toUpperCase() + key.slice(1);
