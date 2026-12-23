import { ApiError, TenantIsolationError } from './secureApi';

export type LoadErrorKind = 'no-tenant' | 'unavailable' | 'other';

export interface LoadError {
  kind: LoadErrorKind;
  message: string;
  /** Worth offering a "Try again": the cause is on our side and may pass. */
  retryable: boolean;
}

/**
 * Turns an API failure into a message a client can act on, instead of one generic
 * "failed to load" for every cause.
 */
export function describeLoadError(err: unknown, what: string): LoadError {
  if (err instanceof TenantIsolationError) {
    return {
      kind: 'no-tenant',
      message: `Your account isn't linked to a company yet, so there is no ${what} to show. Please contact support to have it set up.`,
      retryable: false,
    };
  }
  if (err instanceof ApiError && err.status >= 500) {
    return {
      kind: 'unavailable',
      message: `${what[0].toUpperCase()}${what.slice(1)} is temporarily unavailable. Nothing is lost; please try again in a moment.`,
      retryable: true,
    };
  }
  if (err instanceof ApiError) {
    // FastAPI validation errors (422) carry a list, not a sentence, in `detail`.
    const reason = typeof err.detail === 'string' && err.detail ? err.detail : 'the request was not valid';
    return { kind: 'other', message: `Could not load ${what}: ${reason}`, retryable: false };
  }
  if (err instanceof Error && err.message.includes('Authentication failed')) {
    return { kind: 'other', message: 'Your session has expired. Please sign in again.', retryable: false };
  }
  return {
    kind: 'unavailable',
    message: 'Could not reach the server. Please check your connection and try again.',
    retryable: true,
  };
}

/** Tailwind classes per kind: info for an account issue, red for a failure. */
export const LOAD_ERROR_STYLES: Record<LoadErrorKind, string> = {
  'no-tenant': 'bg-blue-50 border-blue-200 text-blue-800',
  unavailable: 'bg-red-50 border-red-200 text-red-700',
  other: 'bg-red-50 border-red-200 text-red-700',
};

/**
 * Formats an exact decimal string from the API ("1234.50") as "1,234.50" without
 * going through a float.
 */
export function formatMoney(amount: string): string {
  const [whole, cents = ''] = amount.split('.');
  const negative = whole.startsWith('-');
  const grouped = BigInt(negative ? whole.slice(1) : whole).toLocaleString('en-US');
  return `${negative ? '-' : ''}${grouped}.${cents.padEnd(2, '0').slice(0, 2)}`;
}
