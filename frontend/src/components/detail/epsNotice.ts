import type { Decision, PriceTargetInfo } from '../../api/client';

type EpsReview = {
  status: 'unused' | 'verified' | 'warning' | 'blocked';
  summary: string;
  historical: boolean;
};

/** A dated recheck explains a recorded decision. It never changes its rating. */
export function epsNotice(decision: Decision | null): string | null {
  const target: (PriceTargetInfo & {eps_review?: EpsReview}) | null = decision?.price_target ?? null;
  if (!target || target.as_of !== decision?.date) return null;
  const review = target.eps_review;
  if (!review?.summary || (review.status === 'verified' && !review.historical)) return null;
  return review.historical ? review.summary + ' The original rating is unchanged.' : review.summary;
}
