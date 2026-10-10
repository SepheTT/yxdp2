import { Compile } from "typebox/compile";
const validators = new WeakMap();
function validator(schema, root = schema) {
    let compiled = validators.get(schema);
    if (!compiled) {
        compiled = Compile({ ...schema, ...(root.$defs ? { $defs: root.$defs } : {}), ...(root.definitions ? { definitions: root.definitions } : {}) });
        validators.set(schema, compiled);
    }
    return compiled;
}
function resolveSchema(schema, root) {
    if (typeof schema.$ref !== "string" || !schema.$ref.startsWith("#/"))
        return schema;
    return schema.$ref.slice(2).split("/").reduce((node, key) => node?.[key.replace(/~1/g, "/").replace(/~0/g, "~")], root) ?? schema;
}
function types(schema, root, seen = new Set()) {
    schema = resolveSchema(schema, root);
    if (seen.has(schema))
        return [];
    seen.add(schema);
    const direct = typeof schema.type === "string" ? [schema.type] : Array.isArray(schema.type) ? schema.type : [];
    return [...direct, ...["oneOf", "anyOf", "allOf"].flatMap(key => (schema[key] ?? []).flatMap((branch) => types(branch, root, new Set(seen))))];
}
function containerType(value) {
    return Array.isArray(value) ? "array" : value !== null && typeof value === "object" ? "object" : undefined;
}
// JSON.parse alone can silently discard duplicate keys or round a numeric
// literal. Refuse those encodings rather than presenting a lossy restoration.
function decimalIdentity(literal) {
    const [mantissa = "", exponent = "0"] = literal.toLowerCase().split("e");
    const negative = mantissa.startsWith("-");
    const unsigned = negative ? mantissa.slice(1) : mantissa;
    const [whole = "", fraction = ""] = unsigned.split(".");
    let digits = (whole + fraction).replace(/^0+/, "");
    if (!digits)
        return "0";
    let power = BigInt(exponent) - BigInt(fraction.length);
    while (digits.endsWith("0")) {
        digits = digits.slice(0, -1);
        power += 1n;
    }
    return `${negative ? "-" : ""}${digits}e${power}`;
}
function parseLosslessContainer(encoded) {
    const parsed = JSON.parse(encoded);
    const lexemes = encoded.match(/"(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|[{}\[\]:,]|true|false|null/g) ?? [];
    const stack = [];
    for (let index = 0; index < lexemes.length; index += 1) {
        const lexeme = lexemes[index];
        if (lexeme === "{")
            stack.push(new Set());
        else if (lexeme === "[")
            stack.push(null);
        else if (lexeme === "}" || lexeme === "]")
            stack.pop();
        else if (lexeme.startsWith('"') && lexemes[index + 1] === ":") {
            const key = JSON.parse(lexeme);
            const keys = stack.at(-1);
            if (keys?.has(key))
                throw new Error("duplicate JSON property");
            keys?.add(key);
        }
        else if (/^-?\d/.test(lexeme)) {
            const number = Number(lexeme);
            if (!Number.isFinite(number) || decimalIdentity(lexeme) !== decimalIdentity(String(number))) {
                throw new Error("lossy JSON number");
            }
        }
    }
    return parsed;
}
/** Decode each container field once. Never coerce primitives or invent fields. */
function restore(value, schema, root, path) {
    schema = resolveSchema(schema, root);
    const expected = types(schema, root);
    if (typeof value === "string" && !expected.includes("string") && expected.some(type => type === "object" || type === "array")) {
        let parsed;
        try {
            parsed = parseLosslessContainer(value);
        }
        catch { /* Original schema still rejects this string. */ }
        const kind = containerType(parsed);
        if (!kind || !expected.includes(kind)) {
            throw new Error(`${path}: expected ${expected.filter(type => type === "object" || type === "array").join(" or ")} rather than string; 该字段应为对象或数组而非字符串，请提交合法 JSON 容器。`);
        }
        value = parsed;
    }
    for (const branch of schema.allOf ?? [])
        value = restore(value, branch, root, path);
    const union = schema.oneOf ?? schema.anyOf;
    if (Array.isArray(union)) {
        // A string alternative is intentional; preserve the exact supplied string.
        if (typeof value === "string" && expected.includes("string"))
            return value;
        const candidates = [];
        const failures = [];
        for (const branch of union) {
            try {
                const candidate = restore(structuredClone(value), branch, root, path);
                if (validator(resolveSchema(branch, root), root).Check(candidate)) {
                    value = candidate;
                    candidates.length = 0;
                    break;
                }
                candidates.push(candidate);
            }
            catch (error) {
                if (error instanceof Error)
                    failures.push(error);
            }
        }
        if (failures.length === union.length)
            throw failures[0];
        if (candidates.length && candidates.every(candidate => JSON.stringify(candidate) === JSON.stringify(candidates[0])))
            value = candidates[0];
    }
    if (containerType(value) === "object") {
        const object = value;
        for (const key of Object.keys(object)) {
            const child = schema.properties?.[key] ?? (typeof schema.additionalProperties === "object" ? schema.additionalProperties : undefined);
            if (child)
                object[key] = restore(object[key], child, root, `${path}.${key}`);
        }
    }
    else if (Array.isArray(value)) {
        value = value.map((item, index) => {
            const child = schema.prefixItems?.[index] ?? (Array.isArray(schema.items) ? schema.items[index] : schema.items);
            return child && typeof child === "object" ? restore(item, child, root, `${path}.${index}`) : item;
        });
    }
    return value;
}
/** Pi's prepareToolCall calls prepareArguments before its schema validator. */
export function withToolArgumentRecovery(tool) {
    return {
        ...tool,
        prepareArguments: (raw) => {
            const schema = tool.parameters;
            const restored = restore(structuredClone(raw), schema, schema, "arguments");
            // Strictly validate recovered values before Pi's legacy primitive coercion.
            // Calls without a container encoding retain the existing validation path.
            if (JSON.stringify(restored) !== JSON.stringify(raw) && !validator(schema).Check(restored)) {
                const errors = validator(schema).Errors(restored).map(error => `${error.instancePath}: ${error.message}`).join("; ");
                throw new Error(`Validation failed for tool "${tool.name}" after JSON container restoration: ${errors}`);
            }
            return tool.prepareArguments ? tool.prepareArguments(restored) : restored;
        },
    };
}
//# sourceMappingURL=tool-argument-recovery.js.map