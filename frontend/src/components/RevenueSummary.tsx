import React, { useEffect, useState } from 'react';
import { SecureAPI } from '../lib/secureApi';
import { describeLoadError, formatMoney, LoadError, LOAD_ERROR_STYLES } from '../lib/dashboardMessages';

interface CurrencyTotal {
    currency: string;
    total_revenue: string; // exact decimal string, already rounded to cents
    reservations_count: number;
}

interface RevenueData {
    property_id: string;
    total_revenue: string | null; // null when bookings are in more than one currency
    currency: string | null;
    reservations_count: number;
    totals: CurrencyTotal[];
}

interface RevenueSummaryProps {
    propertyId?: string;
    month?: number;
    year?: number;
    debugTenant?: string;
    showRaw?: boolean;
}

export const RevenueSummary: React.FC<RevenueSummaryProps> = ({ propertyId = 'prop-001', month, year, debugTenant, showRaw }) => {
    const [data, setData] = useState<RevenueData | null>(null);
    const [loading, setLoading] = useState(true);
    const [error, setError] = useState<LoadError | null>(null);
    const [attempt, setAttempt] = useState(0);

    const activeTenant = debugTenant || 'candidate';

    useEffect(() => {
        // A slower, older response must not overwrite the property or month picked since.
        let ignore = false;

        const fetchRevenue = async () => {
            setLoading(true);
            setError(null);
            try {
                // Use SecureAPI to handle authentication automatically
                // We pass the simulatedTenant option which SecureAPI will attach as a header
                const response = await SecureAPI.getDashboardSummary(propertyId, {
                    simulatedTenant: activeTenant,
                    timestamp: Date.now(),
                    month,
                    year
                });
                if (!ignore) setData(response);
            } catch (err) {
                console.error(err);
                if (!ignore) {
                    setData(null);
                    setError(describeLoadError(err, 'revenue data'));
                }
            } finally {
                if (!ignore) setLoading(false);
            }
        };

        fetchRevenue();
        return () => { ignore = true; };
    }, [propertyId, month, year, activeTenant, attempt]);

    if (loading) {
        return (
            <div className="bg-white p-6 rounded-xl shadow-sm border border-gray-200">
                <div className="animate-pulse space-y-4">
                    <div className="h-4 bg-gray-100 rounded w-1/4"></div>
                    <div className="h-8 bg-gray-100 rounded w-1/2"></div>
                    <div className="flex gap-4 pt-4">
                        <div className="h-12 bg-gray-100 rounded flex-1"></div>
                        <div className="h-12 bg-gray-100 rounded flex-1"></div>
                    </div>
                </div>
            </div>
        );
    }

    if (error) {
        return (
            <div role="alert" className={`p-4 border rounded-md flex items-start justify-between gap-4 ${LOAD_ERROR_STYLES[error.kind]}`}>
                <p className="text-sm">{error.message}</p>
                {error.retryable && (
                    <button
                        type="button"
                        onClick={() => setAttempt((n) => n + 1)}
                        className="shrink-0 px-3 py-1.5 text-sm font-medium rounded-md border border-current hover:bg-white/60"
                    >
                        Try again
                    </button>
                )}
            </div>
        );
    }
    if (!data) return null;

    // Each currency is totalled on its own; amounts in different currencies are never added.
    const mixedCurrencies = data.totals.length > 1;

    return (
        <div className="bg-white rounded-xl shadow-sm border border-gray-200 overflow-hidden hover:shadow-md transition-shadow duration-300">
            {showRaw && (
                <div className="p-3 bg-gray-50 text-xs font-mono border-b border-gray-100 overflow-auto max-h-32">
                    <strong className="block mb-1 text-gray-500 uppercase tracking-wider text-[10px]">Raw API Response</strong>
                    <pre className="text-gray-700">{JSON.stringify(data, null, 2)}</pre>
                </div>
            )}

            <div className="p-6">
                <div className="flex items-center justify-between mb-6">
                    <div>
                        <h2 className="text-sm font-medium text-gray-500 uppercase tracking-wide">
                            {mixedCurrencies ? 'Total Revenue by Currency' : 'Total Revenue'}
                        </h2>
                        {mixedCurrencies ? (
                            <ul className="mt-1 space-y-1">
                                {data.totals.map((t) => (
                                    <li key={t.currency} className="flex items-baseline gap-3">
                                        <span className="text-3xl font-bold text-gray-900 tracking-tight">
                                            {t.currency} {formatMoney(t.total_revenue)}
                                        </span>
                                        <span className="text-sm text-gray-400">{t.reservations_count} {t.reservations_count === 1 ? 'booking' : 'bookings'}</span>
                                    </li>
                                ))}
                            </ul>
                        ) : (
                            <div className="flex items-baseline gap-2 mt-1">
                                <span className="text-3xl font-bold text-gray-900 tracking-tight">
                                    {data.currency} {formatMoney(data.total_revenue ?? '0')}
                                </span>
                            </div>
                        )}
                    </div>
                </div>

                {mixedCurrencies && (
                    <div className="mb-4 p-3 bg-amber-50 border border-amber-200 rounded-md text-sm text-amber-800">
                        Bookings for this property are in more than one currency ({data.totals.map((t) => t.currency).join(', ')}),
                        so each currency is totalled on its own. They are never added together.
                    </div>
                )}

                <div className="grid grid-cols-2 gap-4 pt-4 border-t border-gray-100">
                    <div>
                        <p className="text-xs text-gray-500 font-medium uppercase tracking-wider">Property ID</p>
                        <p className="text-sm font-semibold text-gray-700 font-mono mt-1">{data.property_id}</p>
                    </div>
                    <div>
                        <p className="text-xs text-gray-500 font-medium uppercase tracking-wider">Reservations</p>
                        <p className="text-sm font-semibold text-gray-700 mt-1">{data.reservations_count} <span className="font-normal text-gray-400">bookings</span></p>
                    </div>
                </div>
            </div>
        </div>
    );
};
