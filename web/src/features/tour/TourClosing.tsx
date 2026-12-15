import { ResetHint } from "./TourAlert";
import { PRIMARY_BUTTON, SECONDARY_BUTTON } from "./tourStyles";
import { TOUR_STEPS } from "./steps";

// The three commands side by side, as in the README.
const COMMAND_ROWS: ReadonlyArray<{ label: string; cells: readonly [string, string, string] }> = [
    { label: "For", cells: ["Learning what OpenFlow does", "Changing the code", "Real hiring"] },
    {
        label: "Runs",
        cells: [
            "The finished build, with the tour",
            "Live source, hot reload",
            "The finished build, no tour",
        ],
    },
    {
        label: "Address",
        cells: ["http://localhost:8080", "http://localhost:5173", "Set by the operator"],
    },
    {
        label: "Data",
        cells: ["Sample data in .demo-data", "Sample data in .pgdata", "The organization's own"],
    },
    {
        label: "Email",
        cells: ["Local inbox, 30% of sends fail on purpose", "Local inbox", "Really sent"],
    },
];

interface TourClosingProps {
    onBack: () => void;
    onExplore: () => void;
}

// The last page: what was covered, what separates the commands and how to start over.
export function TourClosing({ onBack, onExplore }: TourClosingProps) {
    return (
        <div className="space-y-3">
            <h2 tabIndex={-1} className="font-semibold text-slate-900">
                You finished the tour
            </h2>
            <p>
                You did the work of a hiring team in {TOUR_STEPS.length} steps: jobs, moves, email,
                gates, forms, history, documents, notifications, background work, roles and
                organizations.
            </p>
            <div className="overflow-x-auto">
                <table className="w-full border-collapse text-left text-xs">
                    <caption className="pb-1 text-left font-medium text-slate-700">
                        What separates the commands
                    </caption>
                    <thead>
                        <tr>
                            <td />
                            <th scope="col" className="p-1 align-top">
                                <code>nix run .#demo</code>
                            </th>
                            <th scope="col" className="p-1 align-top">
                                <code>nix run .#dev</code>
                            </th>
                            <th scope="col" className="p-1 align-top">
                                <code>nix run .#prod</code> (planned)
                            </th>
                        </tr>
                    </thead>
                    <tbody>
                        {/* One row per difference. */}
                        {COMMAND_ROWS.map((row) => (
                            <tr key={row.label} className="border-t border-slate-200">
                                <th scope="row" className="p-1 align-top font-medium">
                                    {row.label}
                                </th>
                                {row.cells.map((cell) => (
                                    <td key={cell} className="p-1 align-top">
                                        {cell}
                                    </td>
                                ))}
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
            <p>
                <ResetHint />
            </p>
            <div className="flex flex-wrap gap-2">
                <button type="button" onClick={onExplore} className={PRIMARY_BUTTON}>
                    Explore freely
                </button>
                <button type="button" onClick={onBack} className={SECONDARY_BUTTON}>
                    Back
                </button>
            </div>
        </div>
    );
}
