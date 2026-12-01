// Turns a form document (JSON Schema 2020-12 plus ui_schema) into an ordered field list.

export const WIDGETS = [
    "text",
    "number",
    "date",
    "select",
    "score_1_5",
    "pass_fail_reason",
    "checklist",
] as const;

export type Widget = (typeof WIDGETS)[number];

type SchemaNode = Record<string, unknown>;

export interface FormField {
    // Dotted path of the value inside the submission data, e.g. "criteria.education".
    path: string;
    widget: Widget;
    label: string;
    help?: string;
    // Allowed values of select and checklist fields (empty for the other widgets).
    options: string[];
    // Whole numbers only (number widget over an integer schema).
    integer: boolean;
}

// Narrows an unknown value to a plain object.
function asRecord(value: unknown): SchemaNode | undefined {
    if (typeof value !== "object" || value === null || Array.isArray(value)) return undefined;
    return value as SchemaNode;
}

// Follows a local "#/a/b" $ref from the schema root; other nodes are returned unchanged.
function resolveRef(root: SchemaNode, node: SchemaNode | undefined): SchemaNode | undefined {
    const ref = node?.$ref;
    if (typeof ref !== "string" || !ref.startsWith("#/")) return node;
    let current: unknown = root;
    // Walk each pointer segment down from the root.
    for (const segment of ref.slice(2).split("/")) {
        current = asRecord(current)?.[segment];
    }
    return asRecord(current);
}

// Finds the schema node at a dotted path, resolving $refs along the way.
function nodeAtPath(root: SchemaNode, path: string): SchemaNode | undefined {
    let node: SchemaNode | undefined = resolveRef(root, root);
    // Descend through "properties" one path segment at a time.
    for (const segment of path.split(".")) {
        node = resolveRef(root, asRecord(asRecord(node?.properties)?.[segment]));
        if (!node) return undefined;
    }
    return node;
}

// Reads a list of strings, ignoring anything else.
function stringList(value: unknown): string[] {
    if (!Array.isArray(value)) return [];
    return value.filter((item): item is string => typeof item === "string");
}

// The allowed values of a select (enum) or checklist (items.enum) field.
function optionsFor(root: SchemaNode, widget: Widget, node: SchemaNode | undefined): string[] {
    if (widget === "select") return stringList(node?.enum);
    if (widget !== "checklist") return [];
    return stringList(resolveRef(root, asRecord(node?.items))?.enum);
}

// Builds the fields named by the ui_schema, sorted by ui order (ties keep ui_schema order).
export function buildFields(jsonSchema: SchemaNode, uiSchema: SchemaNode): FormField[] {
    const entries: { order: number; field: FormField }[] = [];
    // One field per ui_schema entry with a known widget.
    for (const [path, rawUi] of Object.entries(uiSchema)) {
        const ui = asRecord(rawUi);
        const widget = WIDGETS.find((candidate) => candidate === ui?.widget);
        if (!ui || !widget) continue;
        const node = nodeAtPath(jsonSchema, path);
        entries.push({
            order: typeof ui.order === "number" ? ui.order : Number.MAX_SAFE_INTEGER,
            field: {
                path,
                widget,
                label: typeof ui.label === "string" ? ui.label : path,
                help: typeof ui.help === "string" ? ui.help : undefined,
                options: optionsFor(jsonSchema, widget, node),
                integer: node?.type === "integer",
            },
        });
    }
    return entries.sort((a, b) => a.order - b.order).map((entry) => entry.field);
}

// Removes values the server should not see: empty strings, NaN, null, empty arrays and objects.
export function pruneEmpty(value: unknown): unknown {
    if (Array.isArray(value)) return value.length === 0 ? undefined : value;
    if (typeof value === "string") return value === "" ? undefined : value;
    if (typeof value === "number") return Number.isNaN(value) ? undefined : value;
    const record = asRecord(value);
    if (!record) return value ?? undefined;
    const pruned: SchemaNode = {};
    // Keep only the keys that still hold a value after pruning.
    for (const [key, child] of Object.entries(record)) {
        const kept = pruneEmpty(child);
        if (kept !== undefined) pruned[key] = kept;
    }
    return Object.keys(pruned).length === 0 ? undefined : pruned;
}
