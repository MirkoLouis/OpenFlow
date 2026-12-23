import { useQuery } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Link } from "react-router";
import { QueryStatus } from "../../components/QueryStatus";
import { useMe } from "../auth/useMe";
import { Privileges } from "./Privileges";
import {
    FORM_OPTIONS_KEY,
    USERS_KEY,
    fetchFormOptions,
    fetchUsers,
    type ManagedUser,
    type UserFormOptions,
} from "./usersApi";

// The words for each MFA state.
const MFA_LABELS: Record<ManagedUser["mfa"], string> = {
    on: "On",
    required: "Required, not set up",
    off: "Off",
};

// What to say about a temporary password, with the year only when it is not the current one.
function temporaryPasswordNote(expiresAt: string): string {
    const now = new Date();
    const expiry = new Date(expiresAt);
    if (expiry <= now) return "Temporary password expired";
    // en-GB for the day-month order of the English copy; the time zone stays the user's own.
    const date = expiry.toLocaleDateString("en-GB", {
        day: "numeric",
        month: "short",
        year: expiry.getFullYear() === now.getFullYear() ? undefined : "numeric",
    });
    return `New, password valid until ${date}`;
}

// The users whose name or username contains the search text, optionally only the active ones.
function filterUsers(users: ManagedUser[], search: string, activeOnly: boolean): ManagedUser[] {
    const needle = search.trim().toLowerCase();
    return users.filter(
        (user) =>
            (user.is_active || !activeOnly) &&
            [user.display_name, user.username].some((text) => text.toLowerCase().includes(needle)),
    );
}

interface UserRowProps {
    user: ManagedUser;
    options: UserFormOptions;
    canEdit: boolean;
}

// One user with roles, privileges, MFA state and the Edit link.
function UserRow({ user, options, canEdit }: UserRowProps) {
    const roleNames = user.role_keys.map(
        (key) => options.roles.find((role) => role.key === key)?.name ?? key,
    );
    const nameId = useId();
    return (
        <tr className="border-t border-slate-200 align-top">
            {/* Named by the name alone, so it is not all repeated for every cell. */}
            <th scope="row" aria-labelledby={nameId} className="px-3 py-2 font-normal">
                <span id={nameId} className="block font-medium text-slate-900">
                    {user.display_name}
                </span>
                <span className="block">{user.username}</span>
                {user.email && <span className="block text-slate-500">{user.email}</span>}
                {!user.is_active && <span className="block text-slate-500">Inactive</span>}
                {user.password_expires_at && (
                    <span className="block text-amber-700">
                        {temporaryPasswordNote(user.password_expires_at)}
                    </span>
                )}
            </th>
            <td className="px-3 py-2">{roleNames.join(", ") || "-"}</td>
            <td className="px-3 py-2">
                <Privileges
                    grants={user.grants}
                    areas={options.areas}
                    userName={user.display_name}
                />
            </td>
            <td className="px-3 py-2">{MFA_LABELS[user.mfa]}</td>
            <td className="px-3 py-2">
                {canEdit && (
                    <Link to={`/users/${user.id}`} className="underline">
                        Edit <span className="sr-only">{user.display_name}</span>
                    </Link>
                )}
            </td>
        </tr>
    );
}

interface UserTableProps {
    users: ManagedUser[];
    options: UserFormOptions;
    // Whether the caller may open their own entry.
    canEditSelf: boolean;
}

// The listed users, scrolling sideways in its own box on narrow screens.
function UserTable({ users, options, canEditSelf }: UserTableProps) {
    const empty = users.length === 0;
    return (
        <>
            {/* Stays mounted, so that screen readers announce the words put into it. */}
            <p role="status" className={empty ? "text-slate-500" : "sr-only"}>
                {empty && "No users match."}
            </p>
            {!empty && (
                <div className="overflow-x-auto">
                    <table className="w-full rounded border border-slate-200 bg-white text-left text-sm">
                        <thead className="text-slate-600">
                            <tr>
                                <th scope="col" className="px-3 py-2">
                                    User
                                </th>
                                <th scope="col" className="px-3 py-2">
                                    Roles
                                </th>
                                <th scope="col" className="px-3 py-2">
                                    Privileges
                                </th>
                                <th scope="col" className="px-3 py-2">
                                    MFA
                                </th>
                                <th scope="col" className="px-3 py-2">
                                    <span className="sr-only">Actions</span>
                                </th>
                            </tr>
                        </thead>
                        <tbody>
                            {users.map((user) => (
                                <UserRow
                                    key={user.id}
                                    user={user}
                                    options={options}
                                    // can_manage is never true for oneself.
                                    canEdit={user.can_manage || (user.is_self && canEditSelf)}
                                />
                            ))}
                        </tbody>
                    </table>
                </div>
            )}
        </>
    );
}

// Users: everyone in the organization with roles, privileges and MFA state.
export function UsersPage() {
    const [search, setSearch] = useState("");
    const [activeOnly, setActiveOnly] = useState(true);
    const meQuery = useMe();
    const permissions = meQuery.data?.permissions;
    // Nothing is requested for someone who may not see the list.
    const canView = Boolean(permissions?.["user.view"]);
    const users = useQuery({ queryKey: USERS_KEY, queryFn: fetchUsers, enabled: canView });
    const options = useQuery({
        queryKey: FORM_OPTIONS_KEY,
        queryFn: fetchFormOptions,
        enabled: canView,
    });

    if (!permissions) return <QueryStatus query={meQuery} what="your account" />;
    if (!canView) {
        return <p className="text-slate-500">You do not have permission to view users.</p>;
    }
    // Waits for data, not for success, so that a failed reload keeps what is shown.
    if (!users.data) return <QueryStatus query={users} what="users" />;
    if (!options.data) return <QueryStatus query={options} what="roles and permissions" />;

    return (
        <div>
            <h1 className="mb-4 text-xl font-semibold text-slate-900">Users</h1>
            <div className="mb-4 flex flex-wrap items-center gap-4 text-sm text-slate-700">
                <label className="flex items-center gap-2">
                    Search
                    <input
                        type="search"
                        value={search}
                        onChange={(event) => setSearch(event.target.value)}
                        className="rounded border border-slate-300 px-2 py-1"
                    />
                </label>
                <label className="flex items-center gap-2">
                    <input
                        type="checkbox"
                        checked={activeOnly}
                        onChange={(event) => setActiveOnly(event.target.checked)}
                    />
                    Active only
                </label>
                {permissions["user.invite"] && (
                    <Link to="/users/new" className="ml-auto underline">
                        Create user
                    </Link>
                )}
            </div>
            <UserTable
                users={filterUsers(users.data, search, activeOnly)}
                options={options.data}
                canEditSelf={Boolean(permissions["role.manage"])}
            />
        </div>
    );
}
