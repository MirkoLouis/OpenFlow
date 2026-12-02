import { Link, Outlet, useParams } from "react-router";
import { QueryStatus, hasNoData } from "../../components/QueryStatus";
import { BoardColumn } from "./BoardColumn";
import { useBoard } from "./queries";

// Job board: a column per stage; the application side panel renders in the Outlet.
export function BoardPage() {
    const { jobId = "" } = useParams();
    const boardQuery = useBoard(jobId);
    const board = boardQuery.data;

    // Loading or error state.
    if (hasNoData(boardQuery) || !board) return <QueryStatus query={boardQuery} what="the board" />;

    return (
        <div className="flex flex-col gap-4">
            <div className="flex items-baseline gap-3">
                <Link to="/jobs" className="text-sm text-slate-600 underline">
                    All jobs
                </Link>
                <h1 className="text-xl font-semibold text-slate-900">{board.job.title}</h1>
            </div>
            {/* Empty state: a pipeline without stages. */}
            {board.columns.length === 0 && (
                <p className="text-slate-500">This pipeline has no stages.</p>
            )}
            <div className="flex items-start gap-4 lg:flex-row">
                <div className="flex min-w-0 flex-1 gap-3 overflow-x-auto pb-2">
                    {board.columns.map((column) => (
                        <BoardColumn key={column.stage_key} jobId={jobId} column={column} />
                    ))}
                </div>
                <Outlet />
            </div>
        </div>
    );
}
