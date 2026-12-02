import { NavLink } from "react-router";
import type { BoardCardData } from "./queries";

// One applicant on the board; links to the application side panel.
export function ApplicationCard({ jobId, card }: { jobId: string; card: BoardCardData }) {
    return (
        <NavLink
            to={`/jobs/${jobId}/applications/${card.id}`}
            className={({ isActive }) =>
                `block rounded border bg-white p-3 shadow-sm hover:border-slate-400 ${
                    isActive ? "border-slate-900" : "border-slate-200"
                }`
            }
        >
            <span className="block font-medium text-slate-900">{card.candidate_name}</span>
            <span className="block text-sm text-slate-600">
                {card.days_in_stage} {card.days_in_stage === 1 ? "day" : "days"} in stage
            </span>
        </NavLink>
    );
}
