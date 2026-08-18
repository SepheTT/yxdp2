export function runtimeHttpErrorStatus(error) {
    const code = error instanceof Error ? error.message : String(error);
    if (code.includes("not_found"))
        return 404;
    if (code.includes("auth") || code.includes("grant") || code.includes("attempt_mismatch"))
        return 403;
    if (code.includes("precondition_failed"))
        return 412;
    if (code.includes("conflict") || code.includes("mismatch") || code.includes("busy"))
        return 409;
    if (code.includes("invalid") || code.includes("required") || code.includes("too_large"))
        return 422;
    return 503;
}
//# sourceMappingURL=http-error.js.map