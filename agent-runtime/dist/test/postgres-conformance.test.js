import { test } from "node:test";
import { createSessionRepoConformance, createStorageConformance, } from "@earendil-works/pi-agent-core/session/testing";
import { createPostgresTestDatabase } from "./postgres-test-utils.js";
const storageCases = createStorageConformance(async () => {
    const database = await createPostgresTestDatabase();
    let handle;
    try {
        handle = await database.repository.createStorage({ id: "storage" });
    }
    catch (error) {
        await database.cleanup();
        throw error;
    }
    return {
        storage: handle.storage,
        async [Symbol.asyncDispose]() {
            await database.cleanup();
        },
    };
});
for (const testCase of storageCases) {
    test(`PostgreSQL Storage conformance / ${testCase.group} / ${testCase.name}`, async () => testCase.run());
}
test("PostgreSQL SessionRepo shared conformance", async (context) => {
    let database;
    context.after(() => database?.cleanup());
    const cases = createSessionRepoConformance(async () => {
        database = await createPostgresTestDatabase();
        return database.repository;
    }, async () => {
        await database?.cleanup();
        database = undefined;
    });
    for (const testCase of cases) {
        await context.test(`${testCase.group} / ${testCase.name}`, async () => testCase.run());
    }
});
//# sourceMappingURL=postgres-conformance.test.js.map