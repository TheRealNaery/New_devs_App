import React, { useEffect, useState } from "react";
import { RevenueSummary } from "./RevenueSummary";
import { SecureAPI } from "../lib/secureApi";
import { describeLoadError, LoadError, LOAD_ERROR_STYLES } from "../lib/dashboardMessages";

interface Property {
  id: string;
  name: string;
  timezone: string;
}

const Dashboard: React.FC = () => {
  // Properties come from the API, scoped to the signed-in tenant: a hard-coded list showed
  // every client's property names to everyone, and prop-001 is a different house per client.
  const [properties, setProperties] = useState<Property[]>([]);
  const [selectedProperty, setSelectedProperty] = useState('');
  const [period, setPeriod] = useState(''); // "YYYY-MM", empty = all time
  const [error, setError] = useState<LoadError | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const fetchProperties = async () => {
      setError(null);
      try {
        const list = await SecureAPI.getDashboardProperties();
        setProperties(list);
        setSelectedProperty(list[0]?.id ?? '');
      } catch (err) {
        setError(describeLoadError(err, 'property list'));
        console.error(err);
      } finally {
        setLoaded(true);
      }
    };

    fetchProperties();
  }, [attempt]);

  // Browsers without a month picker (Firefox, Safari desktop) show a text box: only a full
  // YYYY-MM in the years the API accepts (2000-2100) counts, so a half-typed value never
  // quietly shows the all-time total or an error.
  const periodYear = Number(period.slice(0, 4));
  const validPeriod = /^\d{4}-(0[1-9]|1[0-2])$/.test(period) && periodYear >= 2000 && periodYear <= 2100;
  const [year, month] = validPeriod ? period.split('-').map(Number) : [undefined, undefined];
  const selected = properties.find((p) => p.id === selectedProperty);

  return (
    <div className="p-4 lg:p-6 min-h-full">
      <div className="max-w-7xl mx-auto">
        <h1 className="text-2xl font-bold mb-6 text-gray-900">Property Management Dashboard</h1>

        <div className="bg-white rounded-lg shadow-sm border border-gray-200 p-4 lg:p-6">
          <div className="mb-6">
            <div className="flex flex-col sm:flex-row sm:justify-between sm:items-start gap-4">
              <div>
                <h2 className="text-lg lg:text-xl font-medium text-gray-900 mb-2">Revenue Overview</h2>
                <p className="text-sm lg:text-base text-gray-600">
                  Monthly performance insights for your properties
                </p>
                {selected && validPeriod && (
                  <p className="text-xs text-gray-500 mt-1">Month counted in the property's local time ({selected.timezone})</p>
                )}
              </div>

              <div className="flex flex-col sm:flex-row gap-4">
                {/* Month Selector */}
                <div className="flex flex-col sm:items-end">
                  <label className="text-xs font-medium text-gray-700 mb-1">Month (empty = all time)</label>
                  <input
                    type="month"
                    value={period}
                    placeholder="YYYY-MM"
                    onChange={(e) => setPeriod(e.target.value)}
                    className="block w-full sm:w-auto px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-blue-500 focus:border-blue-500 text-sm"
                  />
                </div>

                {/* Property Selector */}
                <div className="flex flex-col sm:items-end">
                  <label className="text-xs font-medium text-gray-700 mb-1">Select Property</label>
                  <select
                    value={selectedProperty}
                    onChange={(e) => setSelectedProperty(e.target.value)}
                    className="block w-full sm:w-auto min-w-[200px] px-3 py-2 border border-gray-300 rounded-md shadow-sm focus:outline-none focus:ring-blue-500 focus:border-blue-500 text-sm"
                  >
                    {properties.map((property) => (
                      <option key={property.id} value={property.id}>
                        {property.name}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
            </div>
          </div>

          <div className="space-y-6">
            {error && (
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
            )}
            {loaded && !error && properties.length === 0 && (
              <div className="p-4 border border-gray-200 rounded-md text-sm text-gray-600">No properties yet for your company.</div>
            )}
            {period && !validPeriod && (
              <div className="p-3 bg-amber-50 border border-amber-200 rounded-md text-sm text-amber-800">
                Enter a month between 2000-01 and 2100-12 as YYYY-MM (for example 2024-03). Showing all-time revenue until then.
              </div>
            )}
            {selectedProperty && (
              <RevenueSummary propertyId={selectedProperty} month={month} year={year} />
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export default Dashboard;
