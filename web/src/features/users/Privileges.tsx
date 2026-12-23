import { useState } from "react";
import type { Grants, PermissionArea, Scope } from "./usersApi";

// The words for each scope, after "A checkbox alone isn't enough" in docs/blueprint.md.
const SCOPE_LABELS: Record<Scope, string> = {
    all: "All",
    assigned: "Assigned jobs",
    own: "Own",
};

// Holding any of these means the user can take data out of the app.
const EXPORT_PERMISSIONS = ["candidate.export", "report.export"];

// The granted permissions per area, leaving out areas without any.
function grantedAreas(grants: Grants, areas: PermissionArea[]) {
    return areas
        .map(({ area, permissions }) => ({
            area,
            granted: permissions.flatMap(({ key, label }) => {
                const scope = grants[key];
                return scope ? [{ key, label, scope }] : [];
            }),
        }))
        .filter(({ granted }) => granted.length > 0);
}

interface PrivilegesProps {
    grants: Grants;
    areas: PermissionArea[];
    // Whose privileges these are, for the toggle's accessible name.
    userName: string;
}

// How many permissions a user has, whether they can export data, and the full list on demand.
export function Privileges({ grants, areas, userName }: PrivilegesProps) {
    const [open, setOpen] = useState(false);
    const granted = grantedAreas(grants, areas);
    const count = granted.reduce((sum, entry) => sum + entry.granted.length, 0);
    const total = areas.reduce((sum, entry) => sum + entry.permissions.length, 0);
    const summary = count === total ? `All ${total}` : `${count} of ${total}`;

    return (
        <div>
            <button
                type="button"
                aria-expanded={open}
                onClick={() => setOpen(!open)}
                className="underline"
            >
                {`${summary} · ${open ? "hide" : "show"}`}{" "}
                <span className="sr-only">privileges of {userName}</span>
            </button>
            {EXPORT_PERMISSIONS.some((key) => grants[key]) && (
                <p className="text-amber-700">Can export data</p>
            )}
            {open && (
                <ul className="mt-2 space-y-2">
                    {granted.map((entry) => (
                        <li key={entry.area}>
                            <span className="font-medium">{entry.area}</span>
                            <ul>
                                {entry.granted.map((item) => (
                                    <li key={item.key}>
                                        {`${item.label}: ${SCOPE_LABELS[item.scope]}`}
                                    </li>
                                ))}
                            </ul>
                        </li>
                    ))}
                </ul>
            )}
        </div>
    );
}
